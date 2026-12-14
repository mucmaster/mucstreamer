"""Music side of the MucStream control service.

- Finds this streamer's UPnP renderer (upmpdcli) and the media servers
  (NAS, upmpdcli's own Qobuz server) so the app doesn't have to: SSDP
  multicast doesn't cross networks, and the phone may sit on a different
  one than the NAS. Servers that never answer SSDP (MiniDLNA across a
  router) are listed by URL in LIBRARIES_FILE (`mucstream-library add`).
"""
import glob
import gzip
import hashlib
import json
import logging
import os
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request

import mucstream_svcconf as svcconf
import xml.etree.ElementTree as ET

log = logging.getLogger("mucstream-control")

LIBRARIES_FILE = "/etc/mucstream/libraries"
SSDP_ADDR = ("239.255.255.250", 1900)
MEDIA_SERVER = "urn:schemas-upnp-org:device:MediaServer:1"
OH_PLAYLIST = "urn:av-openhome-org:service:Playlist:1"
DEV_NS = "{urn:schemas-upnp-org:device-1-0}"
CACHE_SECONDS = 30
# Where servers commonly keep their device description, for `mucstream-library add HOST`.
KNOWN_DESCRIPTIONS = [
    ":8200/rootDesc.xml",              # MiniDLNA / ReadyMedia
    ":9791/",                          # MinimServer (redirects)
    ":50001/desc/device.xml",          # Synology / Twonky variants
    ":9000/dms/description.xml",       # Twonky
    ":32469/DeviceDescription.xml",    # Plex
    ":8895/description.xml",           # Jellyfin plugin
]


# ------------------------------------------------------------------ SSDP

def ssdp_search(st, wait=2.0, target=SSDP_ADDR):
    """M-SEARCH out of every network port (multicast only leaves by one, and with
    Ethernet and Wi-Fi both up our own devices may be on the other); returns
    {location: {ST, ...}} from every answer."""
    import select
    msg = ("M-SEARCH * HTTP/1.1\r\n"
           f"HOST: {target[0]}:{target[1]}\r\n"
           'MAN: "ssdp:discover"\r\n'
           f"MX: {max(1, int(wait))}\r\n"
           f"ST: {st}\r\n\r\n").encode()
    found = {}
    addrs = [a for a in local_addresses() if not a.startswith("127.")] if target == SSDP_ADDR else []
    socks = []
    for a in addrs or [None]:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            if a:
                s.bind((a, 0))
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(a))
            s.sendto(msg, target)
            s.sendto(msg, target)  # UDP: one retry costs nothing
            socks.append(s)
        except OSError as e:
            log.info("ssdp search via %s failed: %s", a, e)
            s.close()
    try:
        end = time.time() + wait
        while socks and time.time() < end:
            ready, _, _ = select.select(socks, [], [], max(0.0, min(0.3, end - time.time())))
            for s in ready:
                try:
                    data, _ = s.recvfrom(4096)
                except OSError:
                    continue
                headers = parse_ssdp(data)
                loc = headers.get("location")
                if loc:
                    found.setdefault(loc, set()).add(headers.get("st", ""))
    finally:
        for s in socks:
            s.close()
    return found


def parse_ssdp(data):
    lines = data.decode("utf-8", "replace").split("\r\n")
    out = {}
    for line in lines[1:]:
        k, sep, v = line.partition(":")
        if sep:
            out[k.strip().lower()] = v.strip()
    return out


# ------------------------------------------------------ device descriptions

def fetch(url, timeout=4):
    req = urllib.request.Request(url, headers={"User-Agent": "mucstream"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl(), r.read(256 * 1024)


def describe(location):
    """{name, location, udn, type, services:[type]} or None."""
    try:
        final, body = fetch(location)
        root = ET.fromstring(body)
    except (OSError, ET.ParseError, ValueError) as e:
        log.info("no description at %s: %s", location, e)
        return None
    dev = root.find(f"{DEV_NS}device")
    if dev is None:
        return None
    services = [s.findtext(f"{DEV_NS}serviceType", "") for s in dev.iter(f"{DEV_NS}service")]
    return {
        "name": dev.findtext(f"{DEV_NS}friendlyName", "").strip(),
        "location": final,
        "udn": dev.findtext(f"{DEV_NS}UDN", "").strip(),
        "type": dev.findtext(f"{DEV_NS}deviceType", "").strip(),
        "model": dev.findtext(f"{DEV_NS}modelName", "").strip(),
        "services": services,
    }


def local_addresses():
    out = subprocess.run(["ip", "-4", "-o", "addr"], capture_output=True, text=True).stdout
    return {line.split()[3].split("/")[0] for line in out.splitlines() if len(line.split()) > 3}


def is_local(location, mine):
    host = urllib.parse.urlsplit(location).hostname or ""
    return host in mine or host.startswith("127.")


# --------------------------------------------------------- configured list

def configured():
    try:
        with open(LIBRARIES_FILE) as f:
            return [l.strip() for l in f if l.strip() and not l.startswith("#")]
    except OSError:
        return []


def save_configured(urls):
    os.makedirs(os.path.dirname(LIBRARIES_FILE), exist_ok=True)
    tmp = LIBRARIES_FILE + ".tmp"
    with open(tmp, "w") as f:
        f.write("# Media servers the streamer lists for the app (device description URLs).\n")
        f.write("# Managed with: sudo mucstream-library add|remove|list\n")
        for u in urls:
            f.write(u + "\n")
    os.replace(tmp, LIBRARIES_FILE)


def find_description(host):
    """A host (name or IP, optional :port) or URL -> its description info, or None."""
    if "://" in host:
        return describe(host)
    # Ask the host directly first (unicast M-SEARCH), then try the usual places.
    hostname = host.split(":")[0]
    try:
        ip = socket.gethostbyname(hostname)
    except OSError:
        return None
    for loc in ssdp_search(MEDIA_SERVER, 2, (ip, 1900)):
        info = describe(loc)
        if info:
            return info
    tries = [f"http://{host}/rootDesc.xml"] if ":" in host else [f"http://{hostname}{p}" for p in KNOWN_DESCRIPTIONS]
    for url in tries:
        info = describe(url)
        if info and "MediaServer" in info["type"]:
            return info
    return None


# --------------------------------------------------------------- the API

_cache = {"at": 0.0, "value": None}
_cache_lock = threading.Lock()


def music(fresh=False):
    """What GET /music returns: this streamer's player and the libraries it knows."""
    with _cache_lock:
        if not fresh and _cache["value"] and time.time() - _cache["at"] < CACHE_SECONDS:
            return _cache["value"]
    mine = local_addresses()
    found = ssdp_search("ssdp:all", 2)   # one search for both kinds
    renderer = None
    for loc, sts in found.items():
        if OH_PLAYLIST in sts and is_local(loc, mine):
            info = describe(loc)
            if info and OH_PLAYLIST in info["services"]:
                renderer = info
                break
    servers, seen = [], set()
    added = configured()
    for loc in added + [l for l, sts in found.items() if MEDIA_SERVER in sts]:
        info = describe(loc)
        if not info or info["udn"] in seen or "MediaServer" not in info["type"]:
            continue
        local = is_local(loc, mine)
        if not local and loc not in added and "upmpdcli" in info["model"].lower():
            continue   # another streamer's own Qobuz server: this one has its own
        seen.add(info["udn"])
        servers.append({k: info[k] for k in ("name", "location", "udn")} | {"local": local})
    value = {
        "renderer": {k: renderer[k] for k in ("name", "location", "udn")} if renderer else None,
        "libraries": servers,
    }
    if renderer and servers:   # a half answer (services restarting) isn't kept
        with _cache_lock:
            _cache.update(at=time.time(), value=value)
    return value


# --------------------------------------------------- sound card hand-off

def mpd_command(*cmds, timeout=3):
    """Sends commands to mpd; returns the reply text ('' if mpd is down)."""
    try:
        s = socket.create_connection(("127.0.0.1", 6600), timeout=timeout)
    except OSError:
        try:
            s = socket.socket(socket.AF_UNIX)
            s.settimeout(timeout)
            s.connect("/run/mpd/socket")
        except OSError:
            return ""
    with s:
        f = s.makefile("rwb")
        f.readline()  # OK MPD x.y.z
        out = []
        for c in cmds:
            f.write(c.encode() + b"\n")
            f.flush()
            while True:
                line = f.readline().decode("utf-8", "replace")
                if not line or line.startswith("OK") or line.startswith("ACK"):
                    break
                out.append(line)
        return "".join(out)


def card_output():
    """{rate, bits, format, owner} of the open playback stream: what the DAC is sent. {} if idle."""
    for params in glob.glob("/proc/asound/card*/pcm*p/sub*/hw_params"):
        try:
            with open(params) as f:
                kv = dict(l.split(":", 1) for l in f.read().splitlines() if ":" in l)
        except OSError:
            continue
        kv = {k.strip(): v.strip() for k, v in kv.items()}
        if "rate" not in kv:
            continue   # "closed"
        fmt = kv.get("format", "")
        bits = next((b for b in (32, 24, 16, 8) if str(b) in fmt), 0)
        rate = int(kv["rate"].split()[0])
        return {"rate": rate, "bits": bits, "format": fmt, "owner": card_owner()}
    return {}


def card_owner():
    """Name of the process holding an ALSA playback stream, or ''."""
    for status in glob.glob("/proc/asound/card*/pcm*p/sub*/status"):
        try:
            with open(status) as f:
                text = f.read()
        except OSError:
            continue
        for line in text.splitlines():
            if line.startswith("owner_pid"):
                pid = line.split(":")[1].strip()
                try:
                    with open(f"/proc/{pid}/comm") as c:
                        return c.read().strip()
                except OSError:
                    return ""
    return ""


def struct_ids(b64):
    """OpenHome IdArray (base64 of big-endian uint32s) -> list of ints. Used by tests."""
    import base64
    raw = base64.b64decode(b64)
    return list(struct.unpack(f">{len(raw) // 4}I", raw))


# ------------------------------------------------------------- CLI: library

def library_main(args):
    if not args or args[0] in ("list", "--list"):
        conf = configured()
        listed = music(fresh=True)["libraries"]
        if not listed:
            print("No media servers found.")
        for lib in listed:
            mark = "*" if lib["location"] in conf or any(c in lib["location"] for c in conf) else " "
            print(f"{mark} {lib['name']:<28} {lib['location']}")
        if conf:
            print("* = added with mucstream-library add")
        return 0
    if args[0] == "add" and len(args) == 2:
        info = find_description(args[1])
        if not info:
            print(f"No media server found at {args[1]}.")
            return 1
        urls = [u for u in configured() if u != info["location"]] + [info["location"]]
        save_configured(urls)
        print(f"Added {info['name']}: {info['location']}")
        return 0
    if args[0] == "remove" and len(args) == 2:
        which = args[1]
        keep = []
        for u in configured():
            info = describe(u)
            if which in (u, (info or {}).get("name")):
                print(f"Removed {u}")
            else:
                keep.append(u)
        save_configured(keep)
        return 0
    print("usage: mucstream-library [list | add HOST[:PORT]|URL | remove NAME|URL]")
    return 2


# ------------------------------------------------- install: audio settings

BOOT_CONFIG = next((p for p in ("/boot/firmware/config.txt", "/boot/config.txt") if os.path.exists(p)),
                   "/boot/firmware/config.txt")
CARD = "hw:CARD=sndrpihifiberry,DEV=0"


def _output_of(name):
    """"spdif" for a HiFiBerry Digi board, "analog" for a DAC board, "" for anything else."""
    name = name.lower()
    if "digi" in name:
        return "spdif"
    if "dac" in name:
        return "analog"
    return ""


def output_kind(hat_dir="/proc/device-tree/hat", config=None):
    """What the streamer's sound card puts out, for the app's model mark: "spdif", "analog" or "".
    From the board's ID chip (product "Digi2 Pro", "DAC+"...) if the firmware read one,
    else from config.txt's hifiberry overlay line (e.g. hifiberry-digi-pro, hifiberry-dacplus)."""
    try:
        with open(os.path.join(hat_dir, "vendor")) as f:
            vendor = f.read().strip("\0 \n").lower()
        with open(os.path.join(hat_dir, "product")) as f:
            product = f.read().strip("\0 \n")
        if "hifiberry" in vendor and _output_of(product):
            return _output_of(product)
    except OSError:
        pass
    try:
        with open(config or BOOT_CONFIG) as f:
            lines = f.read().splitlines()
    except OSError:
        return ""
    for line in lines:
        bare = line.split("#", 1)[0].strip()
        if bare.startswith("dtoverlay=hifiberry"):
            kind = _output_of(bare.split("=", 1)[1].split(",", 1)[0])
            if kind:
                return kind
    return ""


def configure_board():
    """The HiFiBerry as the only sound card (mpd's side is in mucstream_svcconf).
    Without an overlay line or a HiFiBerry ID chip, sets up the Digi+ Pro /
    Digi2 Pro. Returns True if config.txt changed (takes effect after a reboot)."""
    try:
        with open(BOOT_CONFIG) as f:
            lines = f.read().splitlines()
    except OSError:
        return False
    out, changed = [], False
    has_overlay = any(l.strip().startswith("dtoverlay=hifiberry") for l in lines)
    try:   # "Detect from the board's ID chip" chosen in the web settings: no overlay line
        with open("/etc/mucstream/board") as f:
            has_overlay = has_overlay or f.read().strip() == "auto"
    except OSError:
        pass
    try:   # the firmware read a HiFiBerry ID chip (vendor "HiFiBerry", product "DAC+",
        # "Digi2 Pro"...): it loads the right overlay itself, so add none
        with open("/proc/device-tree/hat/vendor") as f:
            has_overlay = has_overlay or "hifiberry" in f.read().lower()
    except OSError:
        pass
    for line in lines:
        bare = line.strip()
        if bare == "dtparam=audio=on":            # the Pi's own headphone audio
            line, changed = "#" + line + "  # MucStream: the HiFiBerry is the only sound card", True
        elif bare.startswith("dtoverlay=vc4-kms-v3d") and "noaudio" not in bare:
            line, changed = line.rstrip() + ",noaudio", True   # no HDMI audio card either
        out.append(line)
    if not has_overlay:
        last = next((l.strip() for l in reversed(out) if l.strip()), "")
        out += ([] if last == "[all]" else ["", "[all]"]) + \
            ["# MucStream: HiFiBerry Digi+ Pro / Digi2 Pro (S/PDIF)", "dtoverlay=hifiberry-digi-pro"]
        changed = True
    if changed:
        with open(BOOT_CONFIG, "w") as f:
            f.write("\n".join(out) + "\n")
        print(f"{BOOT_CONFIG}: HiFiBerry set up; reboot to use it")
    return changed


# HiFiBerry DAC boards (PCM512x: DAC+, DAC+ Pro, DAC2 Pro...): the DAC chip's own
# volume and filters. mpd has no mixer, so these are the only level controls:
# keep them at 0 dB, and de-emphasis (a treble cut meant for pre-emphasised CDs)
# off. The Digi boards have none of these controls, so this does nothing there.
DAC_LEVELS = [
    ("Digital Playback Volume", "207"),          # 0 dB (-103.5 dB + 207 x 0.5 dB)
    ("Digital Playback Switch", "on"),
    ("Analogue Playback Volume", "1"),           # 0 dB (the other step is -6 dB)
    ("Analogue Playback Boost Volume", "0"),     # no +0.8 dB boost
    ("Deemphasis Switch", "off"),
]


def dac_levels(quiet=False):
    """Set the DAC's controls to DAC_LEVELS. Returns True if any changed."""
    card = "sndrpihifiberry"
    r = subprocess.run(["amixer", "-c", card, "controls"], capture_output=True, text=True)
    if r.returncode != 0 or "Deemphasis Switch" not in r.stdout:
        return False
    changed = False
    for name, value in DAC_LEVELS:
        if f"name='{name}'" not in r.stdout:
            continue
        cur = subprocess.run(["amixer", "-c", card, "cget", f"name={name}"],
                             capture_output=True, text=True).stdout
        want = ",".join([value] * (2 if "values=2" in cur else 1))
        if f": values={want}" in cur:
            continue
        subprocess.run(["amixer", "-q", "-c", card, "cset", f"name={name}", value])
        changed = True
        if not quiet:
            print(f"DAC: {name} set to {value}")
    if changed:
        subprocess.run(["alsactl", "store", card], capture_output=True)   # keep it across restarts
    return changed


def write_service_configs(host=None, wait=True):
    """MUCstreamer's own mpd and upmpdcli files (mucstream_svcconf); restarts the
    services whose file changed (wait=False: queue the restarts, as the control service does at boot,
    so it never waits on a unit that is still starting). Returns their names."""
    host = host or socket.gethostname()
    qobuz = os.path.isdir(QOBUZ_PLUGIN)
    changed = svcconf.write_all(host, qobuz, os.path.exists("/proc/asound/sndrpihifiberry"))
    for unit in changed:
        print(f"{unit}: reads /etc/mucstream (named {host}; no mixer, resampling, ReplayGain, "
              "normalisation or dither)")
        subprocess.run(["systemctl", "restart", unit] + ([] if wait else ["--no-block"]), timeout=60)
    return changed


def configure_audio():
    """Called by the package's postinst (and by hand). Prints what it changed."""
    if configure_board():
        print("Restart the streamer once to switch to the HiFiBerry.")
    dac_levels()
    configure_qobuz()
    if "upmpdcli" in write_service_configs():
        time.sleep(3)   # let upmpdcli announce itself before qobuz-proxy looks for it
    pin_qobuz_proxy()


def pin_qobuz_proxy(quiet=False):
    """qobuz-proxy picks the first MediaRenderer at our IP; with OpenHome on there
    are two, so point it at the one with AVTransport (and its address), and restart
    it if that changed. Run at install and every few minutes: the device moves when
    the Pi's address or network port changes (its UUID follows the port's MAC)."""
    say = (lambda m: log.info(m)) if quiet else print
    path = "/var/lib/qobuz-proxy/config.yaml"  # = mucstream_settings.QOBUZ_PROXY_CONF
    if not os.path.exists(path):
        return
    mine = local_addresses()
    av = None
    for loc in ssdp_search("urn:schemas-upnp-org:service:AVTransport:1", 3):
        if is_local(loc, mine) and not loc.startswith("http://127."):
            av = loc
            break
    if not av:
        say("qobuz-proxy: renderer not found, left as it was")
        return
    host = urllib.parse.urlsplit(av).hostname
    with open(path) as f:
        text = f.read()
    lines = text.splitlines()
    out, port_lines = [], 0
    for line in lines:
        bare = line.strip()
        indent = line[:len(line) - len(line.lstrip())]
        if bare.startswith("dlna_description_url:"):
            continue
        if bare.startswith("dlna_ip:"):
            line = f"{indent}dlna_ip: {host}"
        out.append(line)
        if bare.startswith("dlna_port:"):
            port_lines += 1
            out.append(f"{indent}dlna_description_url: {av}")
    if port_lines != 1:
        say("qobuz-proxy: config has no single speaker entry, left as it was")
        return
    new = "\n".join(out) + "\n"
    if new == text:
        return
    with open(path, "r+") as f:
        f.seek(0)
        f.write(new)
        f.truncate()
    # try-restart: only if Qobuz Connect is on (a start is a Qobuz sign-in; it is off after every boot)
    subprocess.run(["systemctl", "try-restart", "qobuz-proxy"])
    say(f"qobuz-proxy: pinned to {av}")


# ------------------------------------------------------------- qobuz login

UPMPD_CONF = svcconf.UPMPD_CONF   # MUCstreamer's own copy (the distribution's is never edited)


QOBUZ_PLUGIN = "/usr/share/upmpdcli/cdplugins/qobuz"
QOBUZ_DIR = "/var/cache/upmpdcli/qobuz"
QOBUZ_TOKEN = QOBUZ_DIR + "/config"
QOBUZ_UNAVAILABLE = "Qobuz sign-in unavailable"
_qobuz_app = {"id": None, "at": 0.0}
_qobuz_app_lock = threading.Lock()   # one scrape at a time; the app asks every few seconds


def qobuz_signed_in():
    """upmpdcli 1.10 signs in with a token that Qobuz's web sign-in hands it (no password)."""
    keys = {}
    try:
        with open(QOBUZ_TOKEN) as f:
            for line in f:
                k, sep, v = line.partition("=")
                if sep:
                    keys[k.strip()] = v.strip()
    except OSError:
        return False
    return bool(keys.get("user_auth_token")) and bool(keys.get("user_id"))


def qobuz_app_id():
    """The app id the plugin's sign-in uses, which the plugin scrapes from play.qobuz.com; cached for
    6 hours. MUCstreamer carries no built-in id: if the scrape fails this is "" (tried again in 5 minutes)
    and sign-in is unavailable."""
    with _qobuz_app_lock:
        return _qobuz_app_id()


def _qobuz_app_id():
    if time.time() - _qobuz_app["at"] < (6 * 3600 if _qobuz_app["id"] else 300):
        return _qobuz_app["id"] or ""
    code = ("import sys; sys.path[:0] = [%r, %r]; from api.bundle import Bundle; print(Bundle().get_app_id())"
            % (QOBUZ_PLUGIN, os.path.join(os.path.dirname(QOBUZ_PLUGIN), "pycommon")))
    try:
        out = subprocess.run(["python3", "-c", code], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    app = out.splitlines()[-1] if out and out.splitlines()[-1].isdigit() else ""
    _qobuz_app.update(id=app or None, at=time.time())
    return app


def url_host(address):
    """An address as a URL host: IPv4-mapped IPv6 (a dual-stack socket's ::ffff:a.b.c.d) as plain IPv4,
    other IPv6 in brackets (zone dropped). Already-bracketed or other input is returned unchanged."""
    addr = address.strip("[]")
    if addr.lower().startswith("::ffff:") and "." in addr:
        return addr[7:]
    if ":" in addr:
        return "[" + addr.split("%")[0] + "]"
    return address


def qobuz_status(address):
    """{signedIn, link, unavailable}: link is Qobuz's sign-in page, which sends the browser back to
    upmpdcli on [address] (the Pi's address the phone used) with a one-time code. Without an app id
    from the plugin, link is "" and unavailable says why."""
    if not os.path.isdir(QOBUZ_PLUGIN):
        return {"signedIn": False, "link": "", "unavailable": ""}
    signed_in = qobuz_signed_in()
    app = qobuz_app_id()
    if not app:
        return {"signedIn": signed_in, "link": "", "unavailable": QOBUZ_UNAVAILABLE}
    port = conf_value(UPMPD_CONF, "plgmicrohttpport") or "49149"
    redirect = f"http://{url_host(address)}:{port}/qobuz/oauth/"
    link = "https://www.qobuz.com/signin/oauth?ext_app_id=" + app + "&redirect_url=" + redirect
    return {"signedIn": signed_in, "link": link, "unavailable": ""}


def qobuz_sign_out():
    try:
        os.remove(QOBUZ_TOKEN)
    except FileNotFoundError:
        pass
    subprocess.run(["systemctl", "restart", "upmpdcli"], timeout=60)


def conf_value(path, key):
    try:
        with open(path) as f:
            for line in f:
                k, sep, v = line.partition("=")
                if sep and k.strip() == key and not line.lstrip().startswith("#"):
                    return v.strip()
    except OSError:
        pass
    return ""


def configure_qobuz():
    """Keeps the Qobuz token private: folder 700, token file 600. The plugin writes the file with
    upmpdcli's umask (0077 in MUCstreamer's drop-in; older installs left it 644), so fix any file
    already there. The Qobuz media server's settings are in MUCstreamer's upmpdcli file (mucstream_svcconf)."""
    if not os.path.isdir(QOBUZ_PLUGIN):
        return
    import pwd
    u = pwd.getpwnam("upmpdcli")
    os.makedirs(QOBUZ_DIR, exist_ok=True)
    os.chown(QOBUZ_DIR, u.pw_uid, u.pw_gid)
    os.chmod(QOBUZ_DIR, 0o700)
    try:
        os.chmod(QOBUZ_TOKEN, 0o600)
    except FileNotFoundError:
        pass


def qobuz_main(args):
    """`mucstream-qobuz`: Qobuz sign-in from the command line."""
    if os.geteuid() != 0:
        print("Run it with sudo.")
        return 1
    if args[:1] == ["--off"]:
        qobuz_sign_out()
        print("Signed out of Qobuz.")
        return 0
    if args:
        print("usage: sudo mucstream-qobuz [--off]")
        return 2
    configure_qobuz()
    write_service_configs()   # restarts upmpdcli if its file changed
    if qobuz_signed_in():
        print("Signed in to Qobuz.")
        return 0
    addr = next(iter(sorted(a for a in local_addresses() if not a.startswith("127."))), "127.0.0.1")
    status = qobuz_status(addr)
    if not status["link"]:
        print(status["unavailable"] or QOBUZ_UNAVAILABLE)
        return 1
    print("Open this in a browser and sign in to Qobuz:")
    print(status["link"])
    return 0


# ------------------------------------------------------------ search index

DIDL_NS = {
    "d": "urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "upnp": "urn:schemas-upnp-org:metadata-1-0/upnp/",
}
CD_TYPE = "urn:schemas-upnp-org:service:ContentDirectory:1"


def fold(s):
    """Lower case, no accents: what search compares."""
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").casefold()
    return "".join(c for c in s if not unicodedata.combining(c))


def soap(url, action, args, timeout=30, service=CD_TYPE):
    body = ('<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{service}">'
            + "".join(f"<{k}>{xml_escape(str(v))}</{k}>" for k, v in args)
            + f"</u:{action}></s:Body></s:Envelope>").encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{service}#{action}"'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        root = ET.fromstring(r.read())
    out = {}
    for el in root.iter():
        if el.tag.endswith(action + "Response"):
            for c in el:
                out[c.tag.split("}")[-1]] = c.text or ""
    return out


def xml_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def didl_entries(xml):
    """DIDL-Lite -> list of plain dicts (the fields the app's Entry has)."""
    if not xml:
        return []
    root = ET.fromstring(xml)
    out = []
    for el in root:
        kind = el.tag.split("}")[-1]
        if kind not in ("container", "item"):
            continue
        t = lambda path: (el.findtext(path, None, DIDL_NS) or "").strip()
        e = {"id": el.get("id", ""), "parentId": el.get("parentID", ""), "title": t("dc:title"),
             "class": t("upnp:class"), "container": kind == "container"}
        artist = t("upnp:artist") or t("dc:creator")
        if artist:
            e["artist"] = artist
        for k, path in (("album", "upnp:album"), ("art", "upnp:albumArtURI")):
            if t(path):
                e[k] = t(path)
        if t("upnp:originalTrackNumber").isdigit():
            e["track"] = int(t("upnp:originalTrackNumber"))
        if el.get("childCount", "").isdigit():
            e["childCount"] = int(el.get("childCount"))
        res = el.find("d:res", DIDL_NS)
        if res is not None and (res.text or "").strip():
            r = {"url": res.text.strip(), "protocolInfo": res.get("protocolInfo", "")}
            for k, a in (("duration", "duration"), ("sampleRate", "sampleFrequency"),
                         ("bitsPerSample", "bitsPerSample"), ("bitrate", "bitrate")):
                v = res.get(a)
                if v:
                    r[k] = int(v) if v.isdigit() else v
            e["res"] = r
        out.append(e)
    return out


# The catalogue of each indexed library, so search and whole lists are ready seconds after
# boot instead of after a full rebuild (minutes for 30,000 tracks). Root only.
LIBRARY_DIR = os.environ.get("MUCSTREAM_LIBRARY_DIR", "/var/lib/mucstream/library")
LIBRARY_FORMAT = 1


def list_version(items):
    """Changes exactly when the list's content does, so an unchanged rebuild costs the phone nothing."""
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()[:16]


class LibraryIndex:
    """Everything on one media server, in memory, so search is instant.

    MiniDLNA takes about a second per UPnP Search and serves one request at a
    time, which makes search-as-you-type crawl. Paging through its whole
    library with large Searches takes under a minute, a few times a day.
    """

    REBUILD = 6 * 3600
    PAGE = 500

    def __init__(self, location, udn=""):
        self.location = location
        self.udn = udn
        self.saved_hash = None
        self.ready = False
        self.albums, self.artists, self.tracks = [], [], []
        self.built = 0.0
        self.update_id = None
        self.lock = threading.Lock()
        # Whole lists the phone can take in one reply instead of paging the server:
        # name -> {"container": the server's container id it stands for, "version", "items"}.
        self.lists = {}

    def control(self):
        _, body = fetch(self.location)
        root = ET.fromstring(body)
        for s in root.iter(f"{DEV_NS}service"):
            if "ContentDirectory" in s.findtext(f"{DEV_NS}serviceType", ""):
                return urllib.parse.urljoin(self.location, s.findtext(f"{DEV_NS}controlURL", ""))
        raise OSError("no ContentDirectory")

    def everything(self, url, cls, limit=100_000):
        out, start = [], 0
        while len(out) < limit:
            r = soap(url, "Search", [("ContainerID", "0"), ("SearchCriteria", f'upnp:class derivedfrom "{cls}"'),
                                     ("Filter", "*"), ("StartingIndex", start), ("RequestedCount", self.PAGE),
                                     ("SortCriteria", "")], timeout=60)
            page = didl_entries(r.get("Result", ""))
            out += page
            start += len(page)
            if not page or start >= int(r.get("TotalMatches") or 0):
                break
        return out

    def stale(self, url):
        try:
            uid = soap(url, "GetSystemUpdateID", []).get("Id")
        except (OSError, ET.ParseError):
            uid = None
        old = time.time() - self.built > self.REBUILD
        return not self.ready or old or (uid is not None and uid != self.update_id), uid

    def build(self):
        url = self.control()
        stale, uid = self.stale(url)
        if not stale:
            return False
        t0 = time.time()
        tracks = [e for e in self.everything(url, "object.item.audioItem") if "res" in e]
        albums = self.everything(url, "object.container.album.musicAlbum")
        artists = self.everything(url, "object.container.person.musicArtist")
        # MiniDLNA puts art on tracks only: give each album its first track's art.
        art = {}
        for t in tracks:
            if t.get("art"):
                art.setdefault((fold(t.get("album")), fold(t.get("artist"))), t["art"])
                art.setdefault((fold(t.get("album")), ""), t["art"])
        for a in albums:
            a.setdefault("art", art.get((fold(a["title"]), fold(a.get("artist")))) or art.get((fold(a["title"]), "")))
            if a["art"] is None:
                del a["art"]
        dedup = {}
        for a in albums:  # the same album shows up under several trees
            dedup.setdefault((fold(a["title"]), fold(a.get("artist"))), a)
        try:
            containers = self.find_containers(url)
        except (OSError, ET.ParseError, ValueError) as e:
            log.info("no album/artist containers on %s: %s", self.location, e)
            containers = {}
        # Whole lists are the server's own containers, browsed in full: Search finds albums under
        # each artist (MiniDLNA 1$6$artist$album), which hold only that artist's tracks and repeat
        # an album once per artist. Music > Album (1$7) has each album once, with all its tracks.
        lists = {}
        for name, cid in containers.items():
            items = [e for e in self.browse_all(url, cid) if e["container"]]
            for a in items:
                if name == "albums" and not a.get("art"):
                    found = art.get((fold(a["title"]), fold(a.get("artist")))) or art.get((fold(a["title"]), ""))
                    if found:
                        a["art"] = found
            lists[name] = {"container": cid, "version": list_version(items), "items": items}
        if "albums" in lists:  # search finds the same whole albums the list opens
            dedup = {(fold(a["title"]), fold(a.get("artist"))): a for a in lists["albums"]["items"]}
        artists = list({fold(a["title"]): a for a in artists}.values())
        self.install(tracks, list(dedup.values()), artists, lists, uid, time.time())
        log.info("indexed %s: %d tracks, %d albums, %d artists in %.0f s (update id %s)", self.location,
                 len(tracks), len(dedup), len(artists), time.time() - t0, uid)
        return True

    def install(self, tracks, albums, artists, lists, uid, built):
        """Swap in a whole new catalogue at once: until then the old one keeps answering."""
        tracks = [(fold(t["title"]) + "\x00" + fold(t.get("artist")), t) for t in tracks]
        albums = [(fold(a["title"]) + "\x00" + fold(a.get("artist")), a) for a in albums]
        artists = [(fold(a["title"]), a) for a in artists]
        with self.lock:
            self.lists, self.tracks, self.albums, self.artists = lists, tracks, albums, artists
            self.ready, self.built, self.update_id = True, built, uid

    def path(self):
        return os.path.join(LIBRARY_DIR, hashlib.sha256(self.udn.encode()).hexdigest()[:16] + ".json.gz")

    def save(self):
        """Writes the catalogue to the SD card if it differs from the copy there (never on an
        unchanged rebuild). Temp file, fsync, rename: a power cut leaves the last good copy."""
        if not self.udn or not self.ready:
            return False
        with self.lock:
            state = {"format": LIBRARY_FORMAT, "udn": self.udn, "location": self.location, "lists": self.lists,
                     "tracks": [e for _, e in self.tracks], "albums": [e for _, e in self.albums],
                     "artists": [e for _, e in self.artists]}
            built, uid = self.built, self.update_id
        # The catalogue only: MiniDLNA's update id moves on changes that don't touch it
        # (seen every 10 minutes on duet), and a stale one only costs a rebuild after boot.
        digest = hashlib.sha256(json.dumps(state, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if digest == self.saved_hash:
            return False
        state.update(built=built, update_id=uid, hash=digest)
        os.makedirs(LIBRARY_DIR, mode=0o700, exist_ok=True)
        path = self.path()
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(gzip.compress(json.dumps(state, separators=(",", ":")).encode(), 6))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        self.saved_hash = digest
        log.info("saved the catalogue of %s to %s", self.location, path)
        return True

    @classmethod
    def load(cls, path):
        """The index saved at [path], ready to answer, or None if it can't be read."""
        try:
            with open(path, "rb") as f:
                state = json.loads(gzip.decompress(f.read()))
            if state.get("format") != LIBRARY_FORMAT or not state.get("udn"):
                return None
            idx = cls(state["location"], state["udn"])
            idx.install(state["tracks"], state["albums"], state["artists"], state["lists"],
                        state.get("update_id"), float(state.get("built") or 0))
            idx.saved_hash = state.get("hash")
            return idx
        except (OSError, ValueError, KeyError, TypeError, EOFError) as e:
            log.warning("ignoring saved catalogue %s: %s", path, e)
            return None

    def browse_all(self, url, oid, limit=100_000):
        """Every child of a container, in the server's order."""
        out = []
        while len(out) < limit:
            r = soap(url, "Browse", [("ObjectID", oid), ("BrowseFlag", "BrowseDirectChildren"), ("Filter", "*"),
                                     ("StartingIndex", len(out)), ("RequestedCount", self.PAGE),
                                     ("SortCriteria", "")], timeout=60)
            page = didl_entries(r.get("Result", ""))
            out += page
            if not page or len(out) >= int(r.get("TotalMatches") or 0):
                break
        return out

    def find_containers(self, url):
        """The server's own "all albums" / "all artists" containers, so the phone knows which
        list each whole list replaces. MiniDLNA: Music > Album and Music > Artist (by title)."""
        def children(oid):
            r = soap(url, "Browse", [("ObjectID", oid), ("BrowseFlag", "BrowseDirectChildren"), ("Filter", "*"),
                                     ("StartingIndex", 0), ("RequestedCount", 50), ("SortCriteria", "")], timeout=30)
            return [e for e in didl_entries(r.get("Result", "")) if e["container"]]
        out = {}
        for top in children("0"):
            if fold(top["title"]) != "music":
                continue
            for c in children(top["id"]):
                name = {"album": "albums", "artist": "artists"}.get(fold(c["title"]))
                if name:
                    out.setdefault(name, c["id"])
        return out

    def summary(self):
        """{ready, lists: {name: {container, version, count}}}"""
        with self.lock:
            return {"ready": self.ready, "lists": {n: {"container": v["container"], "version": v["version"],
                                                       "count": len(v["items"])} for n, v in self.lists.items()}}

    def listing(self, name, have=""):
        """One whole list: {ready, container, version, items}, or {..., unchanged: true} when the
        phone already has this version. None if there is no such list."""
        with self.lock:
            v = self.lists.get(name)
            if v is None:
                return None
            out = {"ready": self.ready, "container": v["container"], "version": v["version"]}
            if have and have == v["version"]:
                out["unchanged"] = True
            else:
                out["items"] = v["items"]
            return out

    def search(self, q):
        q = fold(q).strip()
        if not q:
            return {"ready": self.ready, "albums": [], "artists": [], "tracks": []}

        def hits(rows, n):
            # Title matches first (key before \0), then the rest; prefix matches first within each.
            first, rest = [], []
            for key, e in rows:
                title, _, extra = key.partition("\x00")
                if q in title:
                    (first if title.startswith(q) or (" " + q) in title else rest).append(e)
                elif q in extra:
                    rest.append(e)
                if len(first) >= n:
                    break
            return (first + rest)[:n]

        with self.lock:
            return {"ready": self.ready, "albums": hits(self.albums, 30), "artists": hits(self.artists, 20),
                    "tracks": hits(self.tracks, 50)}


class Indexer(threading.Thread):
    """Keeps a LibraryIndex for every remote library (not upmpdcli's own Qobuz server)."""

    def __init__(self):
        super().__init__(daemon=True, name="indexer")
        self.indexes = {}   # udn -> LibraryIndex
        self.wake = threading.Event()

    def get(self, udn):
        return self.indexes.get(udn)

    def load_saved(self):
        """The catalogues saved last time: search and whole lists answer at once after boot,
        while the loop below checks them against the servers in the background."""
        for path in sorted(glob.glob(os.path.join(LIBRARY_DIR, "*.json.gz"))):
            idx = LibraryIndex.load(path)
            if idx:
                self.indexes.setdefault(idx.udn, idx)
                log.info("loaded the saved catalogue of %s (%d tracks)", idx.location, len(idx.tracks))

    def run(self):
        try:
            self.load_saved()
        except Exception as e:  # never let the thread die
            log.warning("loading saved catalogues: %s", e)
        time.sleep(20)  # let the network and upmpdcli settle after boot
        while True:
            try:
                pin_qobuz_proxy(quiet=True)
            except Exception as e:
                log.warning("qobuz-proxy pin: %s", e)
            try:
                for lib in music(fresh=True)["libraries"]:
                    if lib["local"]:
                        continue
                    idx = self.indexes.setdefault(lib["udn"], LibraryIndex(lib["location"], lib["udn"]))
                    idx.location = lib["location"]
                    try:
                        if idx.build():
                            idx.save()
                    except (OSError, ET.ParseError, ValueError) as e:
                        log.info("indexing %s failed: %s", lib["name"], e)
            except Exception as e:  # never let the thread die
                log.warning("indexer: %s", e)
            self.wake.wait(600)
            self.wake.clear()


INDEXER = Indexer()
