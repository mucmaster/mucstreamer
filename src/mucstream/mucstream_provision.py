#!/usr/bin/env python3
"""MucStream Bluetooth LE Wi-Fi provisioning service.

Runs once at boot (via systemd). If no saved Wi-Fi network is in range it
opens setup right away. If some are, it tries each of them once (strongest
first) and opens setup only when all have failed, with BOOT_WAIT seconds as
a cap. If Wi-Fi connects it exits without advertising. Otherwise it advertises a
GATT service that lets a phone read the visible SSIDs and write an SSID and
password. It exits as soon as Wi-Fi is connected, whether through the new
credentials or because the normal network came back on its own.

Depends on BlueZ, NetworkManager (nmcli) and python3-dbus-next.
"""

import asyncio
import hashlib
import json
import logging
import re
import secrets
import socket
import sys
import time

from dbus_next import BusType, DBusError, Variant

import mucstream_ca as ca  # installed alongside this script
import mucstream_identify as identify
from dbus_next.aio import MessageBus
from dbus_next.constants import PropertyAccess
from dbus_next.service import ServiceInterface, dbus_property, method

BOOT_WAIT = 30           # cap on trying saved Wi-Fi networks at boot
DEVICE_WAIT = 10         # seconds to wait for the Wi-Fi device to become usable
HW_WAIT = 60             # seconds to wait for the Wi-Fi and Bluetooth hardware to appear at boot
WIFI_POLL = 5            # seconds between "is Wi-Fi up?" checks
SCAN_INTERVAL = 20       # seconds between background Wi-Fi scans
CONNECT_TIMEOUT = 45     # seconds nmcli may spend bringing a network up
MAX_VALUE = 512          # max GATT attribute value length
PROFILE_PREFIX = "mucstream-"
ADV_MIN_MS, ADV_MAX_MS = 100, 150  # fast advertising so phones find us quickly
MANUFACTURER_ID = 0xFFFF  # "no company" ID, reserved for testing / internal use
PIN_KEY_PREFIX = b"mucstream-provision-pin:"
HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")   # as mucstream_settings.set_name
MAX_PIN_FAILURES = 5     # wrong PINs in a row before a lockout
LOCKOUT_SECONDS = 60

SERVICE_UUID = "8f1d0001-6c2b-4c9e-9a3f-6d7563737472"
NETWORKS_UUID = "8f1d0002-6c2b-4c9e-9a3f-6d7563737472"  # read: JSON array of SSIDs
CREDS_UUID = "8f1d0003-6c2b-4c9e-9a3f-6d7563737472"     # write: {"ssid":..,"password":..,"pin":..,"name"?:..}
STATUS_UUID = "8f1d0004-6c2b-4c9e-9a3f-6d7563737472"    # read/notify: status text
NAME_UUID = "8f1d0005-6c2b-4c9e-9a3f-6d7563737472"      # read: the streamer's hostname
COMMAND_UUID = "8f1d0006-6c2b-4c9e-9a3f-6d7563737472"   # write: {"cmd":"shutdown"|"identify","pin":..,"seconds"?:..}
CA_UUID = "8f1d0007-6c2b-4c9e-9a3f-6d7563737472"        # read: sha256 of this streamer's CA certificate, hex

BLUEZ = "org.bluez"
APP_PATH = "/com/mucstream"
ADV_PATH = APP_PATH + "/advert0"

log = logging.getLogger("mucstream-provision")


def new_pin():
    return "%06d" % secrets.randbelow(1_000_000)


def encode_pin(pin, mac):
    """Obfuscate the PIN for the advert. This is obscurity, not encryption:
    anyone with the app (or this code) and the advertised address can
    decode it. 4 bytes: PIN as 3 big-endian bytes plus a check byte,
    XORed with a key derived from the Bluetooth address."""
    mac_bytes = bytes.fromhex(mac.replace(":", ""))
    key = hashlib.sha256(PIN_KEY_PREFIX + mac_bytes).digest()
    pin3 = int(pin).to_bytes(3, "big")
    check = hashlib.sha256(key + pin3).digest()[0]
    return bytes(a ^ b for a, b in zip(pin3 + bytes([check]), key))


# --------------------------------------------------------------------------
# NetworkManager helpers
# --------------------------------------------------------------------------

async def run(*args, timeout=60):
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", "timed out"
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def split_terse(line):
    """Split an `nmcli -t` line on unescaped colons and unescape fields."""
    parts = re.split(r"(?<!\\):", line)
    return [p.replace("\\:", ":").replace("\\\\", "\\") for p in parts]


async def wifi_device():
    rc, out, _ = await run("nmcli", "-t", "-f", "DEVICE,TYPE", "device", "status")
    for line in out.splitlines():
        fields = split_terse(line)
        if len(fields) >= 2 and fields[1] == "wifi":
            return fields[0]
    return None


async def wifi_connected():
    rc, out, _ = await run("nmcli", "-t", "-f", "TYPE,STATE", "device", "status")
    return any(split_terse(l)[:2] == ["wifi", "connected"] for l in out.splitlines())


async def active_ssid():
    """SSID wlan0 is associated with, or None."""
    rc, out, _ = await run("nmcli", "-t", "-f", "ACTIVE,SSID", "device", "wifi", "list", "--rescan", "no")
    for line in out.splitlines():
        f = split_terse(line)
        if len(f) >= 2 and f[0] == "yes" and f[1]:
            return f[1]
    return None


async def visible_networks(rescan="yes"):
    """Return {ssid: (signal, security)} for visible, non-hidden networks."""
    rc, out, err = await run("nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY",
                             "device", "wifi", "list", "--rescan", rescan)
    if rc != 0:
        log.warning("scan failed: %s", err.strip())
        return None
    best = {}
    for line in out.splitlines():
        fields = split_terse(line)
        if len(fields) < 3 or not fields[0]:
            continue
        try:
            sig = int(fields[1])
        except ValueError:
            sig = 0
        if fields[0] not in best or sig > best[fields[0]][0]:
            best[fields[0]] = (sig, fields[2])
    return best


async def scan_ssids():
    """Return visible WPA-PSK SSIDs, strongest first. Hidden and open are skipped."""
    nets = await visible_networks()
    if nets is None:
        return None
    ok = {s: v for s, v in nets.items() if "WPA" in v[1] and "802.1X" not in v[1]}
    return sorted(ok, key=lambda s: -ok[s][0])


def saved_wifi_profiles_from_files(directory="/etc/NetworkManager/system-connections"):
    """Read {profile name: ssid} straight from NetworkManager's keyfiles,
    which is much quicker than one nmcli call per profile at boot."""
    import configparser, glob
    profiles = {}
    for path in glob.glob(directory + "/*.nmconnection"):
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            cp.read(path)
        except (OSError, configparser.Error):
            continue
        if cp.get("connection", "type", fallback="") not in ("wifi", "802-11-wireless"):
            continue
        name, ssid = cp.get("connection", "id", fallback=""), cp.get("wifi", "ssid", fallback="")
        if name and ssid and not ssid.endswith(";"):  # ";"-terminated = raw bytes form
            profiles[name] = ssid
    return profiles


async def saved_wifi_profiles():
    """Return {profile name: ssid} for every saved Wi-Fi connection."""
    profiles = saved_wifi_profiles_from_files()
    if profiles:
        return profiles
    rc, out, _ = await run("nmcli", "-t", "-f", "NAME,TYPE", "connection", "show")
    names = [f[0] for f in map(split_terse, out.splitlines())
             if len(f) >= 2 and f[1] == "802-11-wireless"]
    profiles = {}
    for name in names:
        rc, out, _ = await run("nmcli", "-g", "802-11-wireless.ssid",
                               "connection", "show", "id", name)
        ssid = out.strip().replace("\\:", ":").replace("\\\\", "\\")
        if rc == 0 and ssid:
            profiles[name] = ssid
    return profiles


async def wait_for_wifi_device(seconds):
    """Wait until the Wi-Fi device is managed and able to scan."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while loop.time() < deadline:
        rc, out, _ = await run("nmcli", "-t", "-f", "TYPE,STATE", "device", "status")
        states = [f[1] for f in map(split_terse, out.splitlines())
                  if len(f) >= 2 and f[0] == "wifi"]
        if any(st not in ("unavailable", "unmanaged") for st in states):
            return True
        await asyncio.sleep(1)
    return False


async def try_saved_networks(cap):
    """Boot check. Returns True if Wi-Fi is connected, False when setup
    should open: no saved network in range, or each one in range has been
    tried once and failed, or `cap` seconds have passed."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + cap
    if await wifi_connected():
        return True
    profiles = await saved_wifi_profiles()
    if not profiles:
        log.info("no saved Wi-Fi networks")
        return False
    if not await wait_for_wifi_device(DEVICE_WAIT):
        log.warning("Wi-Fi device not ready after %d s", DEVICE_WAIT)
    # NetworkManager scans on its own at boot; its cached list is instant.
    # Only pay for a fresh scan when the cache shows none of our networks.
    nets = await visible_networks("no") or {}
    if not any(ssid in nets for ssid in profiles.values()):
        nets = await visible_networks("yes") or nets
    candidates = sorted((n for n, ssid in profiles.items() if ssid in nets),
                        key=lambda n: -nets[profiles[n]][0])
    if not candidates:
        log.info("none of the %d saved Wi-Fi networks is in range", len(profiles))
        return await wifi_connected()
    log.info("saved networks in range: %s", ", ".join(profiles[n] for n in candidates))
    for name in candidates:
        if await wifi_connected():
            return True
        remaining = deadline - loop.time()
        if remaining <= 1:
            log.info("gave up on saved networks after %d s", cap)
            break
        log.info("trying saved network %s", profiles[name])
        wait = int(max(1, min(20, remaining)))
        rc, _, err = await run("nmcli", "--wait", str(wait), "connection", "up", "id", name,
                               timeout=wait + 5)
        if rc == 0 and await wifi_connected():
            log.info("connected to %s", profiles[name])
            return True
        log.info("could not join %s: %s", profiles[name], err.strip() or "failed")
    return await wifi_connected()


async def try_connect(ifname, ssid, password):
    """Create our own NM profile for the network and bring it up.
    The profile is removed again if the connection fails."""
    name = PROFILE_PREFIX + ssid
    await run("nmcli", "connection", "delete", "id", name)
    rc, _, err = await run(
        "nmcli", "connection", "add", "type", "wifi", "con-name", name,
        "ifname", ifname, "ssid", ssid,
        "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password,
        "connection.autoconnect", "yes", "connection.autoconnect-priority", "10")
    if rc != 0:
        return False, err.strip() or "could not create profile"
    rc, _, err = await run("nmcli", "--wait", str(CONNECT_TIMEOUT),
                           "connection", "up", "id", name,
                           timeout=CONNECT_TIMEOUT + 10)
    if rc != 0:
        await run("nmcli", "connection", "delete", "id", name)
        return False, err.strip() or "connection failed"
    return True, ""


# --------------------------------------------------------------------------
# BlueZ GATT objects
# --------------------------------------------------------------------------

class Advertisement(ServiceInterface):
    def __init__(self, manufacturer_data: bytes):
        super().__init__("org.bluez.LEAdvertisement1")
        self.manufacturer_data = manufacturer_data

    @dbus_property(access=PropertyAccess.READ)
    def Type(self) -> "s":
        return "peripheral"

    @dbus_property(access=PropertyAccess.READ)
    def ServiceUUIDs(self) -> "as":
        return [SERVICE_UUID]

    # No LocalName: flags + 128-bit UUID + manufacturer data fill the
    # 31-byte advert. The app finds the streamer by service UUID.
    @dbus_property(access=PropertyAccess.READ)
    def ManufacturerData(self) -> "a{qv}":
        return {MANUFACTURER_ID: Variant("ay", self.manufacturer_data)}

    # Honoured by bluetoothd when run with --experimental; ignored otherwise.
    # set_fast_advertising() below covers the default case.
    @dbus_property(access=PropertyAccess.READ)
    def MinInterval(self) -> "u":
        return ADV_MIN_MS

    @dbus_property(access=PropertyAccess.READ)
    def MaxInterval(self) -> "u":
        return ADV_MAX_MS

    @method()
    def Release(self):
        log.info("advertisement released")


class GattService(ServiceInterface):
    def __init__(self, path, uuid):
        super().__init__("org.bluez.GattService1")
        self.path, self.uuid = path, uuid

    @dbus_property(access=PropertyAccess.READ)
    def UUID(self) -> "s":
        return self.uuid

    @dbus_property(access=PropertyAccess.READ)
    def Primary(self) -> "b":
        return True


class Characteristic(ServiceInterface):
    def __init__(self, path, uuid, flags, service_path, on_write=None):
        super().__init__("org.bluez.GattCharacteristic1")
        self.path, self.uuid, self.flags = path, uuid, flags
        self.service_path = service_path
        self.on_write = on_write
        self.value = b""
        self.notifying = False
        self._buf = bytearray()

    def set_value(self, value: bytes):
        self.value = value[:MAX_VALUE]
        if self.notifying:
            self.emit_properties_changed({"Value": self.value})

    @method()
    def ReadValue(self, options: "a{sv}") -> "ay":
        offset = options["offset"].value if "offset" in options else 0
        return self.value[offset:]

    @method()
    def WriteValue(self, value: "ay", options: "a{sv}"):
        """Credentials arrive as one or more frames so no frame needs an
        ATT long (prepared) write: byte 0 is 0x01 if more frames follow,
        0x00 for the last one; the rest is payload."""
        if self.on_write is None:
            raise DBusError("org.bluez.Error.NotSupported", "not writable")
        offset = options["offset"].value if "offset" in options else 0
        log.info("write to %s: %d bytes at offset %d (mtu %s)", self.uuid[:8],
                 len(value), offset, options["mtu"].value if "mtu" in options else "?")
        if offset != 0 or not value:
            raise DBusError("org.bluez.Error.InvalidOffset", "send framed writes")
        if len(self._buf) + len(value) - 1 > MAX_VALUE:
            self._buf = bytearray()
            raise DBusError("org.bluez.Error.InvalidValueLength", "too long")
        more, chunk = value[0], bytes(value[1:])
        self._buf += chunk
        if more:
            return
        data, self._buf = bytes(self._buf), bytearray()
        try:
            self.on_write(data)
        except DBusError:
            raise
        except Exception:
            log.exception("credential handling failed")
            raise DBusError("org.bluez.Error.Failed", "internal error")

    @method()
    def StartNotify(self):
        self.notifying = True
        self.emit_properties_changed({"Notifying": True})

    @method()
    def StopNotify(self):
        self.notifying = False
        self.emit_properties_changed({"Notifying": False})

    @dbus_property(access=PropertyAccess.READ)
    def UUID(self) -> "s":
        return self.uuid

    @dbus_property(access=PropertyAccess.READ)
    def Service(self) -> "o":
        return self.service_path

    @dbus_property(access=PropertyAccess.READ)
    def Flags(self) -> "as":
        return self.flags

    @dbus_property(access=PropertyAccess.READ)
    def Notifying(self) -> "b":
        return self.notifying

    # BlueZ sends notifications from PropertiesChanged on Value, and
    # dbus-next only emits properties that are declared here.
    @dbus_property(access=PropertyAccess.READ)
    def Value(self) -> "ay":
        return self.value


class ObjectManager(ServiceInterface):
    def __init__(self, service, chars):
        super().__init__("org.freedesktop.DBus.ObjectManager")
        self.service, self.chars = service, chars

    @method()
    def GetManagedObjects(self) -> "a{oa{sa{sv}}}":
        objs = {
            self.service.path: {"org.bluez.GattService1": {
                "UUID": Variant("s", self.service.uuid),
                "Primary": Variant("b", True),
            }}
        }
        for c in self.chars:
            objs[c.path] = {"org.bluez.GattCharacteristic1": {
                "UUID": Variant("s", c.uuid),
                "Service": Variant("o", c.service_path),
                "Flags": Variant("as", c.flags),
            }}
        return objs


# --------------------------------------------------------------------------
# Provisioner
# --------------------------------------------------------------------------

class Provisioner:
    def __init__(self, ifname, pin):
        self.ifname = ifname
        self.pin = pin
        self.pin_failures = 0
        self.locked_until = 0.0
        self.done = asyncio.Event()
        self.busy = False
        svc_path = APP_PATH + "/service0"
        self.service = GattService(svc_path, SERVICE_UUID)
        self.networks = Characteristic(svc_path + "/char0", NETWORKS_UUID, ["read"], svc_path)
        self.creds = Characteristic(svc_path + "/char1", CREDS_UUID, ["write"], svc_path,
                                    on_write=self.on_credentials)
        self.status = Characteristic(svc_path + "/char2", STATUS_UUID, ["read", "notify"], svc_path)
        self.name = Characteristic(svc_path + "/char3", NAME_UUID, ["read"], svc_path)
        self.name.set_value(socket.gethostname().encode()[:MAX_VALUE])
        self.command = Characteristic(svc_path + "/char4", COMMAND_UUID, ["write"], svc_path,
                                      on_write=self.on_command)
        self.ca = Characteristic(svc_path + "/char5", CA_UUID, ["read"], svc_path)
        try:
            ca.ensure_ca()
            self.ca.set_value(ca.ca_fingerprint().encode())
        except Exception:
            log.exception("could not prepare the certificate authority")
        self.chars = [self.networks, self.creds, self.status, self.name, self.command, self.ca]
        self.shutting_down = asyncio.Event()
        self.set_status("waiting")
        self.networks.set_value(b"[]")

    def set_status(self, text):
        log.info("status: %s", text)
        self.status.set_value(text.encode()[:MAX_VALUE])

    def set_networks(self, ssids):
        while True:
            data = json.dumps(ssids, ensure_ascii=False).encode()
            if len(data) <= MAX_VALUE or not ssids:
                break
            ssids = ssids[:-1]
        self.networks.set_value(data)

    def on_credentials(self, raw):
        try:
            msg = json.loads(raw.decode())
            ssid, password = str(msg["ssid"]), str(msg["password"])
            pin = str(msg.get("pin", ""))
            name = str(msg.get("name") or "").strip().lower()
        except (ValueError, KeyError, TypeError, AttributeError):
            log.warning("credentials payload is not valid JSON")
            self.set_status("failed: bad request from app")
            return
        self.check_pin(pin)
        if msg.get("pubkey"):
            # The phone proved itself with the setup PIN; let it collect its
            # certificate over Wi-Fi once the streamer is online.
            try:
                ca.preauthorize(str(msg["pubkey"]))
                log.info("approved the app's key for Wi-Fi pairing")
            except (ValueError, OSError) as e:
                log.warning("could not approve the app's key: %s", e)
        if not 1 <= len(ssid.encode()) <= 32:
            raise DBusError("org.bluez.Error.InvalidValueLength", "bad SSID")
        if not (8 <= len(password) <= 63 or re.fullmatch(r"[0-9a-fA-F]{64}", password)):
            self.set_status("failed: password must be 8-63 characters")
            return
        if name and not HOST_RE.match(name):
            self.set_status("failed: the name must be letters, digits and hyphens")
            return
        if self.busy:
            raise DBusError("org.bluez.Error.InProgress", "already connecting")
        self.busy = True
        asyncio.get_running_loop().create_task(self.connect(ssid, password, name))

    def check_pin(self, pin):
        if time.monotonic() < self.locked_until:
            self.set_status("failed: too many wrong PINs, wait a minute")
            raise DBusError("org.bluez.Error.NotAuthorized", "locked out")
        if pin != self.pin:
            self.pin_failures += 1
            log.warning("wrong PIN (%d in a row)", self.pin_failures)
            if self.pin_failures >= MAX_PIN_FAILURES:
                self.pin_failures = 0
                self.locked_until = time.monotonic() + LOCKOUT_SECONDS
            self.set_status("failed: wrong PIN")
            raise DBusError("org.bluez.Error.NotAuthorized", "wrong PIN")
        self.pin_failures = 0

    def on_command(self, raw):
        try:
            msg = json.loads(raw.decode())
            cmd, pin = str(msg["cmd"]), str(msg.get("pin", ""))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise DBusError("org.bluez.Error.InvalidValueLength", "bad command")
        self.check_pin(pin)
        if cmd == "identify":   # blink, so the person knows which box this is
            identify.start(msg.get("seconds", identify.SECONDS))
            log.info("identify from the app")
            return
        if cmd != "shutdown":
            raise DBusError("org.bluez.Error.NotSupported", "unknown command")
        log.info("shutdown requested from the app")
        self.set_status("shutting down")
        self.shutting_down.set()
        asyncio.get_running_loop().create_task(self.power_off())

    async def power_off(self):
        await asyncio.sleep(2)  # let the reply and the status notification go out
        rc, _, err = await run("systemctl", "poweroff")
        if rc != 0:
            log.error("poweroff failed: %s", err.strip())

    async def rename(self, name):
        """The name chosen in the app, before joining Wi-Fi: the network then hears the new name
        (DHCP, .local) from the start."""
        if not name or name == socket.gethostname():
            return True
        import mucstream_settings   # heavier imports; only needed here
        try:
            await asyncio.get_running_loop().run_in_executor(None, mucstream_settings.set_name, name)
        except Exception as e:   # keeps the old name; the app says so and the person tries again
            log.warning("could not rename to %s: %s", name, e)
            return False
        log.info("renamed to %s", name)
        self.name.set_value(name.encode()[:MAX_VALUE])
        return True

    async def connect(self, ssid, password, name=""):
        self.set_status("connecting: " + ssid)
        if not await self.rename(name):
            self.busy = False
            self.set_status("failed: could not take the name " + name)
            return
        try:
            ok, err = await try_connect(self.ifname, ssid, password)
        finally:
            self.busy = False
        if ok:
            self.set_status("connected: " + ssid)
            self.done.set()
        else:
            log.warning("connect to %s failed: %s", ssid, err)
            self.set_status("failed: could not join " + ssid)

    async def scan_loop(self):
        while not self.done.is_set():
            if not self.busy:
                ssids = await scan_ssids()
                if ssids is not None:
                    self.set_networks(ssids)
            try:
                await asyncio.wait_for(self.done.wait(), SCAN_INTERVAL)
            except asyncio.TimeoutError:
                pass

    async def wifi_watch(self):
        while not self.done.is_set():
            if not self.busy and await wifi_connected():
                # NetworkManager joined a network on its own (a saved
                # profile). Say which, so the app doesn't guess.
                ssid = await active_ssid()
                log.info("Wi-Fi came up on its own: %s", ssid or "unknown network")
                self.set_status("connected: " + ssid if ssid else "connected")
                self.done.set()
                return
            try:
                await asyncio.wait_for(self.done.wait(), WIFI_POLL)
            except asyncio.TimeoutError:
                pass


def set_fast_advertising(adapter_path):
    """Lower the kernel's default advertising interval (1.28 s) so phones
    see the streamer within a fraction of a second. Best effort: needs
    debugfs, which Raspberry Pi OS mounts by default."""
    hci = adapter_path.rsplit("/", 1)[-1]
    base = "/sys/kernel/debug/bluetooth/" + hci
    try:
        for name, ms in (("adv_min_interval", ADV_MIN_MS), ("adv_max_interval", ADV_MAX_MS)):
            with open(f"{base}/{name}", "w") as f:
                f.write(str(int(ms / 0.625)))
        log.info("advertising interval set to %d-%d ms", ADV_MIN_MS, ADV_MAX_MS)
    except OSError as e:
        log.warning("could not set advertising interval: %s", e)


async def find_adapter(bus):
    try:
        intro = await bus.introspect(BLUEZ, "/")
    except DBusError:
        return None  # bluetoothd not on the bus yet
    om = bus.get_proxy_object(BLUEZ, "/", intro).get_interface(
        "org.freedesktop.DBus.ObjectManager")
    for path, ifaces in (await om.call_get_managed_objects()).items():
        if "org.bluez.GattManager1" in ifaces and "org.bluez.LEAdvertisingManager1" in ifaces:
            return path
    return None


async def prepare_ble():
    """Everything up to (not including) advertising, so it can run while
    the Wi-Fi check is still going."""
    # At boot the Wi-Fi device and the Bluetooth adapter can show up a
    # while after NetworkManager and bluetoothd have started, so wait.
    loop = asyncio.get_running_loop()
    deadline = loop.time() + HW_WAIT
    while not (ifname := await wifi_device()):
        if loop.time() > deadline:
            raise RuntimeError("no Wi-Fi device found")
        await asyncio.sleep(1)
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    while not (adapter_path := await find_adapter(bus)):
        if loop.time() > deadline:
            raise RuntimeError("no BLE-capable Bluetooth adapter found")
        await asyncio.sleep(1)
    try:
        await run("rfkill", "unblock", "bluetooth", timeout=5)
    except OSError:
        pass  # rfkill not installed
    adapter_obj = bus.get_proxy_object(BLUEZ, adapter_path,
                                       await bus.introspect(BLUEZ, adapter_path))
    adapter = adapter_obj.get_interface("org.bluez.Adapter1")
    while True:
        try:
            await adapter.set_powered(True)
            break
        except DBusError as e:
            if loop.time() > deadline:
                raise RuntimeError(f"could not power on Bluetooth: {e}")
            await asyncio.sleep(1)
    mac = await adapter.get_address()

    pin = new_pin()
    prov = Provisioner(ifname, pin)
    bus.export(APP_PATH, ObjectManager(prov.service, prov.chars))
    bus.export(prov.service.path, prov.service)
    for c in prov.chars:
        bus.export(c.path, c)
    bus.export(ADV_PATH, Advertisement(encode_pin(pin, mac)))
    set_fast_advertising(adapter_path)
    gatt_mgr = adapter_obj.get_interface("org.bluez.GattManager1")
    adv_mgr = adapter_obj.get_interface("org.bluez.LEAdvertisingManager1")
    await gatt_mgr.call_register_application(APP_PATH, {})
    log.info("Bluetooth ready on %s (adapter %s)", adapter_path, mac)
    return prov, gatt_mgr, adv_mgr, pin, ifname


async def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    log.info("starting")

    # A wired streamer with no Wi-Fi hardware (a Pi 2 on Ethernet) has nothing
    # to set up: stop cleanly, so systemd doesn't restart us.
    loop = asyncio.get_running_loop()
    deadline = loop.time() + HW_WAIT
    while not await wifi_device():
        if loop.time() > deadline:
            log.info("no Wi-Fi device after %d s; nothing to provision", HW_WAIT)
            return 0
        await asyncio.sleep(1)

    ble = asyncio.create_task(prepare_ble())
    if await try_saved_networks(BOOT_WAIT):
        log.info("Wi-Fi is connected; nothing to provision")
        ble.cancel()
        return 0
    try:
        prov, gatt_mgr, adv_mgr, pin, ifname = await ble
    except Exception as e:
        log.exception("Bluetooth setup failed: %s", e)
        return 1

    await adv_mgr.call_register_advertisement(ADV_PATH, {})
    log.info("advertising; setup PIN for this session: %s; Wi-Fi device %s", pin, ifname)

    await asyncio.gather(prov.scan_loop(), prov.wifi_watch())

    # Wi-Fi works: from here the app talks to the streamer over Wi-Fi.
    await asyncio.sleep(3)  # let the phone receive the final status notification
    for call in (adv_mgr.call_unregister_advertisement(ADV_PATH),
                 gatt_mgr.call_unregister_application(APP_PATH)):
        try:
            await call
        except DBusError as e:
            log.warning("unregister: %s", e)
    log.info("Wi-Fi is up; provisioning closed")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
