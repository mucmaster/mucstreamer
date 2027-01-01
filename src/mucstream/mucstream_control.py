#!/usr/bin/env python3
"""MucStream control service.

Lets Conductor, the Android app, find the streamer on the local network
(mDNS `_mucstream._tcp`, announced by avahi) and control it over Wi-Fi.

Security: each streamer is its own small CA (see mucstream_ca.py). The app
and streamer talk HTTPS with mutual TLS: the app pins this streamer's CA,
and every request except /pair must present a phone certificate that this
CA issued and that is still in the paired-phones list.

Endpoints (JSON):
    POST /pair      {"pubkey": b64 SPKI, "name": "...", "code"?: "123456"}
                    -> {"cert": b64 DER, "ca": b64 DER}. Allowed when the
                    key was approved during Bluetooth setup, with a one-time
                    code (from a paired phone or `sudo mucstream-pair`), or
                    within 2 minutes of power-on while no phone is paired yet.
    POST /pair/code {"role"?: "phone"|"assistant"} -> {code, expires}: a one-time
                    code (5 minutes) for adding another phone ("Add a phone" in the
                    app), or an assistant (a voice assistant or local AI) that may use
                    only ASSISTANT_ROUTES. Assistants can't make codes.
    GET  /status    -> name, ssid, addresses, uptime, temperature, power,
                       disk, services, version, output ("spdif", "analog" or
                       "": the sound card's output, for the app's model mark),
                       signin: [{pin, name, address, expires}] browsers waiting
                       to sign in to the web settings (mucstream_browsers.py)
    POST /net/start, POST /net/stop  start or stop network sampling for this
                       phone (it also stops 15 s after the phone's last GET /net)
    GET  /net?after=N -> {seq, interval, samples}: 1 s network samples, up to
                       5 minutes (see mucstream_netmon.py)
    GET  /phones    -> [{id, name, kind, added, seen, you}]: paired phones, then
                       signed-in browsers (kind "browser")
    POST /phones/remove {"id"}  a phone or a browser
    POST /unpair    removes the calling phone (the app's Forget)
    GET  /music?fresh=1 -> {renderer: {name, location, udn} | null,
                       libraries: [{name, location, udn, local}]}: this
                       streamer's OpenHome player and the media servers it
                       knows (discovered, plus `mucstream-library add`)
    GET  /search?udn=U&q=Q -> {ready, albums, artists, tracks}: instant search
                       of a remote library from the streamer's in-memory index
                       (404 if that library isn't indexed)
    GET  /library?udn=U -> {ready, lists: {albums|artists: {container, version, count}}}
    GET  /library?udn=U&list=L&v=V -> {ready, container, version, items}: a whole
                       list from the index in one reply (gzip if the phone accepts it),
                       or {..., unchanged: true} if the phone has version V already
                       (404 if that library isn't indexed or has no such list)
    GET  /output    -> {rate, bits, format, owner}: what the sound card is being sent ({} if idle);
                       and "paused", for how many seconds, while the music is
    GET  /volume    -> {enabled, level}: the optional volume control (mucstream_volume.py), off by
                       default; level is 0-100, or null while it is off or mpd isn't answering
    POST /volume    {"enabled"?: bool, "level"?: 0-100} -> the same. Switching restarts mpd; turning
                       it off pauses music playing below 100
    GET  /updates   -> {settings: {mode, window, every, autoRestart}, level, running, lastCheck,
                       lastUpdate, result, pending, securityPending, changed, check, waiting,
                       restartNeeded}: software updates (mucstream_update.py)
    POST /updates   {mode?, window?, every?, autoRestart?} -> the same
    POST /updates/run -> starts Update now (202)
    GET  /wifi      -> visible networks
    POST /wifi      {"ssid", "password"} -> switches network (202)
    POST /service/restart {"name"}
    POST /shutdown, POST /reboot
    POST /identify  {"seconds"?: 30} -> {until}: blinks the green light and shows the name on an
                       HDMI screen (mucstream_identify); 0 stops it
    POST /name      {"name"} -> {name}: renames the streamer (hostname, player, .local name)
    GET  /libraries -> {libraries: [{name, location, udn, local, added, offline?}]}: media servers;
                       "added" ones were added by address (the web settings' Library page, shared)
    POST /libraries/add {"host"} -> {name, location}; POST /libraries/remove {"location"}
    POST /factory-reset {"name"} -> 202: [name] must be this streamer's name; it forgets everything
                       of its owner's and restarts as a new "mucstreamer" (mucstream_reset)
    POST /factory-reset/deny  ends a reset the web settings asked for (its PIN is in GET /status "reset")
    GET  /player    -> {name, state, source, track, seconds, duration, queue, output}
    GET  /player/label -> {lines, phrases}: the record that stands in for a cover, its label's lines laid
                       out and coloured (mucstream_label.py); read about every 2 s while it shows.
                       ?idle=1: in the colours of the purple one, for when there is nothing to play
    POST /player    {"action": play|pause|stop|next|previous|seek, "seconds"?} -> the same
    POST /player/play {"query", "kind"?: auto|album|artist|track, "mode"?: replace|next|end}
                    -> {matched, queued, player}: finds it in the library index and plays it
    GET  /player/streamers -> [{name, location}]: the other streamers' players
    POST /player/move {"to": name} -> {to, tracks}: moves the queue and place there
    GET  /favorites -> {favorites: [{fav, kind: album|track, source, udn, available, ...entry}],
                       tabs: [{id, name, items: [the same]}]}: this streamer's favorite albums and
                       tracks, and the tabs its owner made, in order (mucstream_favorites.py); and
                       "played": [the same, and "saved": in one of those]: the tracks played since
                       3:30 this morning, the latest first (mucstream_played.py)
    POST /favorites/add {"entry": an entry as in /search, "udn"?: its library, "tab"?: a tab's id}
                       -> the same, and "added": its id (the one it has, if it is there already)
    POST /favorites/remove {"fav"} -> the same
    POST /favorites/move {"fav", "before"?: fav} -> the same: to just above another, or the end
    POST /favorites/send {"fav", "tab"?: a tab's id, else the favorites, "copy"?: true} -> the same
    POST /favorites/tabs/add {"name"} -> the same, and "added": the tab's id
    POST /favorites/tabs/rename {"tab", "name"}, /favorites/tabs/remove {"tab"} -> the same
    (mucstream_player.py; docs/developer-guide.md describes all of these for other developers)
"""
import base64
import hmac
import gzip
import json
import logging
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography import x509
from cryptography.hazmat.primitives import serialization

import mucstream_admin
import mucstream_browsers as browsers
import mucstream_buildinfo
import mucstream_ca as ca
import mucstream_favorites as favorites
import mucstream_identify
import mucstream_mdnsname
import mucstream_music
import mucstream_label
import mucstream_netmon
import mucstream_played
import mucstream_player as player
import mucstream_reset
import mucstream_settings
import mucstream_update
import mucstream_volume as volume

PORT = 47120
PAIR_FILE = "/run/mucstream/pair-code"   # "<code> <expiry unix time> [role]"
PAIR_WINDOW = 180   # seconds after this service starts at boot when pairing needs no code
                    # (only while no phone is paired). Counted from the service start, not
                    # power-on: a Pi 2 takes about a minute to get this far.
BOOT_START = 600    # ... and only if the service started within this long of power-on
STARTED = time.monotonic()
PAIR_CODE_SECONDS = 300
MAX_BODY = 8192
SERVICES = ["mpd", "upmpdcli"]
# What an assistant (a client paired with an assistant code) may do: play music and read status,
# never change the network, pairing, updates or power. Everything else answers 403 for it.
ASSISTANT_ROUTES = {
    ("GET", "/status"), ("GET", "/output"), ("GET", "/music"), ("GET", "/search"), ("GET", "/library"),
    ("GET", "/updates"),
    ("GET", "/player"), ("POST", "/player"), ("POST", "/player/play"), ("GET", "/player/streamers"),
    ("POST", "/player/move"), ("POST", "/unpair"),
}
log = logging.getLogger("mucstream-control")


def bundle_version():
    """Version of the installed Pi bundle (BUILD-INFO, else VERSION; see mucstream_buildinfo)."""
    return mucstream_buildinfo.read()["version"]


def build_info():
    """What the installed package was built from: version, commit, branch, build time."""
    return mucstream_buildinfo.read()


# ------------------------------------------------------------ system info

def run(*args, timeout=10):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def split_terse(line):
    out, cur, esc = [], "", False
    for ch in line:
        if esc:
            cur += ch
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


def current_ssid():
    _, out, _ = run("nmcli", "-t", "-f", "ACTIVE,SSID", "device", "wifi")
    for line in out.splitlines():
        f = split_terse(line)
        if len(f) >= 2 and f[0] == "yes":
            return f[1]
    return ""


def addresses():
    _, out, _ = run("ip", "-br", "-4", "addr")
    res = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] != "lo":
            res[parts[0]] = parts[2].split("/")[0]
    return res


def pair_window_open():
    """The no-code pairing window: the first minutes after the service started at boot."""
    since_start = time.monotonic() - STARTED
    return since_start < PAIR_WINDOW and uptime() - since_start < BOOT_START


def recover_from_card():
    """Locked out, in either first-pairing mode: the file mucstreamer-signin on the SD card's boot
    partition (mucstream_browsers.RECOVER_FLAG) unpairs every phone and assistant and signs every
    browser out, once (the file is deleted). With nobody left, the power-on window then lets the
    first phone (App first-pairing) or browser (Browser first-pairing) in. Only someone holding
    the SD card can do it. Returns (phones, browsers) removed, or None with no file."""
    n = browsers.recover_from_card()
    if n is None:
        return None
    return ca.remove_all_phones(), n


def first_pairing_open():
    """Pairing with no code: only in the power-on window, and only while nobody is in. Once a phone
    is paired or a browser signed in (mucstream_browsers), others need a code; otherwise anyone on
    the network could pair after any restart. Never on a browser-first streamer: there the first
    browser is the one that lets others in (mucstream_browsers.browser_led)."""
    return (pair_window_open() and not browsers.browser_led()
            and not ca.phones() and not browsers.browsers())


def uptime():
    try:
        with open("/proc/uptime") as f:
            return int(float(f.read().split()[0]))
    except OSError:
        return 0


def temperature():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return round(int(f.read()) / 1000, 1)
    except (OSError, ValueError):
        return None


def power():
    """Undervoltage now / since boot, from the Pi firmware."""
    rc, out, _ = run("vcgencmd", "get_throttled")
    if rc != 0 or "=" not in out:
        return None
    bits = int(out.split("=")[1], 16)
    return {"undervoltage_now": bool(bits & 0x1), "undervoltage_since_boot": bool(bits & 0x10000)}


def disk():
    st = os.statvfs("/")
    return {"free_mb": st.f_bavail * st.f_frsize // 2**20, "total_mb": st.f_blocks * st.f_frsize // 2**20}


def services():
    """State of the music services installed on this streamer."""
    res = {}
    for name in SERVICES:
        if run("systemctl", "cat", name)[0] != 0:
            continue  # not installed
        _, out, _ = run("systemctl", "is-active", name)
        res[name] = out.strip() or "unknown"
    return res


def visible_networks():
    _, out, _ = run("nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "auto",
                    timeout=20)
    best = {}
    for line in out.splitlines():
        f = split_terse(line)
        if len(f) < 3 or not f[0]:
            continue
        sec = f[2]
        if "WPA" not in sec or "802.1X" in sec:
            continue
        sig = int(f[1] or 0)
        if sig > best.get(f[0], -1):
            best[f[0]] = sig
    return [s for s, _ in sorted(best.items(), key=lambda kv: -kv[1])]


def switch_wifi(ssid, password):
    name = "mucstream-" + ssid
    run("nmcli", "connection", "delete", "id", name)
    rc, _, err = run("nmcli", "--wait", "45", "device", "wifi", "connect", ssid, "password", password,
                     "name", name, timeout=60)
    if rc != 0:
        log.warning("could not join %s: %s", ssid, err.strip())
        run("nmcli", "connection", "delete", "id", name)
    else:
        log.info("joined %s", ssid)


# ---------------------------------------------------------------- pairing

_pair_failures = 0
NET = None
_pair_lock = threading.Lock()


def take_pair_code(code: str):
    """Checks the one-time code; returns the role it pairs ("phone" or "assistant"), or None.
    Five wrong tries burn it."""
    global _pair_failures
    with _pair_lock:
        try:
            with open(PAIR_FILE) as f:
                fields = f.read().split()
            want, expiry = fields[0], fields[1]
            role = fields[2] if len(fields) > 2 else "phone"
        except (OSError, IndexError):
            return None
        if time.time() > float(expiry) or not hmac.compare_digest(want, code):
            _pair_failures += 1
            if _pair_failures >= 5:
                _pair_failures = 0
                try:
                    os.remove(PAIR_FILE)
                except OSError:
                    pass
            return None
        _pair_failures = 0
        os.remove(PAIR_FILE)  # one use only
        return role if role in ca.ROLES else None


# ------------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "mucstream"
    timeout = 15

    def log_message(self, fmt, *args):
        log.info("%s %s", self.client_address[0], fmt % args)

    def setup(self):
        self.request.settimeout(self.timeout)
        self.request.do_handshake()  # in this thread, not the accept loop
        super().setup()

    def reply(self, code, obj=None):
        body = json.dumps(obj if obj is not None else {}, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        # Whole library lists run to a megabyte or more; the phone's HTTP client asks for gzip itself.
        if len(body) > 16 * 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            body = gzip.compress(body, 6)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def phone_serial(self):
        """Serial (hex) of the presented phone certificate if it's still paired."""
        der = self.request.getpeercert(binary_form=True)
        if not der:
            return None
        serial = format(x509.load_der_x509_certificate(der).serial_number, "x")
        return serial if ca.check_phone(serial) else None

    def handle_any(self):
        try:
            body = self.read_json()
        except ValueError:
            return self.reply(400)
        path = self.path.split("?")[0]
        if self.command == "POST" and path == "/pair":
            return self.pair(body)
        me = self.phone_serial()
        if not me:
            return self.reply(401)
        route = (self.command, path)
        assistant = ca.role_of(me) == "assistant"
        if assistant and route not in ASSISTANT_ROUTES and not mucstream_music.ext.assistant_route(route):
            return self.reply(403, {"error": "not allowed for an assistant"})
        if route == ("GET", "/status"):
            return self.reply(200, {
                "name": socket.gethostname(), "ssid": current_ssid(), "addresses": addresses(),
                "uptime": uptime(), "temperature": temperature(), "power": power(),
                "disk": disk(), "services": services(), "version": bundle_version(), "build": build_info(),
                "output": mucstream_music.output_kind(),
                # Browser sign-in PINs are for the owner's phone only, and so is the PIN of a
                # factory reset asked for in the web settings.
                "signin": [] if assistant else browsers.pending(),
                "reset": [] if assistant else mucstream_reset.pending(),
                "identify": int(mucstream_identify.until()),
            })
        if path == "/player" or path.startswith("/player/"):
            return self.player(route, body)
        if path == "/favorites" or path.startswith("/favorites/"):
            return self.favorites(route, body)
        if route == ("GET", "/output"):
            out, paused = dict(mucstream_music.card_output()), mucstream_played.WATCHER.paused()
            if paused is not None:
                out["paused"] = paused
            return self.reply(200, out)
        if route == ("GET", "/volume"):
            return self.reply(200, volume.state())
        if route == ("POST", "/volume"):
            try:
                return self.reply(200, volume.change(body))
            except volume.VolumeError as e:
                return self.reply(e.status, {"error": str(e)})
        if route == ("GET", "/updates"):
            return self.reply(200, mucstream_update.status())
        if route == ("POST", "/updates"):
            try:
                mucstream_update.set_settings(body)
            except ValueError as e:
                return self.reply(400, {"error": str(e)})
            log.info("update settings changed by phone %s: %s", me, body)
            return self.reply(200, mucstream_update.status())
        if route == ("POST", "/updates/run"):
            log.info("update started by phone %s", me)
            try:
                mucstream_update.start_now()
            except ValueError as e:
                return self.reply(500, {"error": str(e)})
            return self.reply(202, mucstream_update.status())
        if route == ("GET", "/search"):
            q = dict(urllib.parse.parse_qsl(self.path.partition("?")[2]))
            idx = mucstream_music.INDEXER.get(q.get("udn", ""))
            if not idx:
                return self.reply(404)
            return self.reply(200, idx.search(q.get("q", "")))
        if route == ("GET", "/library"):
            q = dict(urllib.parse.parse_qsl(self.path.partition("?")[2]))
            idx = mucstream_music.INDEXER.get(q.get("udn", ""))
            if not idx:
                return self.reply(404)
            if not q.get("list"):
                return self.reply(200, idx.summary())
            out = idx.listing(q["list"], q.get("v", ""))
            return self.reply(404) if out is None else self.reply(200, out)
        if route == ("GET", "/music"):
            return self.reply(200, mucstream_music.music(fresh="fresh=1" in self.path))
        if route == ("GET", "/net"):
            q = dict(p.partition("=")[::2] for p in self.path.partition("?")[2].split("&") if p)
            try:
                after = int(q.get("after", "0"))
            except ValueError:
                after = 0
            return self.reply(200, NET.since(after, me))
        if route == ("POST", "/net/start"):
            NET.watch(me)
            return self.reply(200, {"ok": True})
        if route == ("POST", "/net/stop"):
            NET.unwatch(me)
            return self.reply(200, {"ok": True})
        if route == ("GET", "/phones"):
            return self.reply(200, mucstream_admin.device_list(me))
        if route == ("POST", "/pair/code"):
            role = str(body.get("role") or "phone")
            if role not in ca.ROLES:
                return self.reply(400)
            code, expires = new_pair_code(role)
            log.info("phone %s made a pairing code (%s)", me, role)
            return self.reply(200, {"code": code, "expires": int(expires)})
        if route == ("POST", "/unpair"):
            ca.remove_phone(me)
            log.info("phone %s unpaired itself", me)
            return self.reply(200, {"ok": True})
        if route == ("POST", "/phones/remove"):
            ok = mucstream_admin.remove_device(str(body.get("id", "")))
            return self.reply(200 if ok else 404)
        if route == ("GET", "/wifi"):
            return self.reply(200, {"current": current_ssid(), "networks": visible_networks()})
        if route == ("POST", "/wifi"):
            ssid, pw = str(body.get("ssid", "")), str(body.get("password", ""))
            if not 1 <= len(ssid.encode()) <= 32 or not 8 <= len(pw) <= 63:
                return self.reply(400)
            self.reply(202, {"ok": True})
            threading.Thread(target=switch_wifi, args=(ssid, pw), daemon=True).start()
            return
        if route == ("POST", "/service/restart"):
            name = str(body.get("name", ""))
            if name not in SERVICES:
                return self.reply(404)
            rc, _, err = run("systemctl", "restart", name, timeout=30)
            return self.reply(200 if rc == 0 else 500, {"ok": rc == 0, "error": err.strip()})
        if route == ("POST", "/identify"):
            seconds = body.get("seconds", mucstream_identify.SECONDS)
            return self.reply(200, {"until": mucstream_identify.start(seconds)})
        if route == ("POST", "/name"):
            try:
                mucstream_settings.set_name(str(body.get("name", "")))
            except ValueError as e:
                return self.reply(400, {"error": str(e)})
            try:
                mucstream_admin.webca.ensure()   # the web page's certificate for the new .local name
            except Exception:
                log.exception("web certificate")
            log.info("renamed to %s by phone %s", socket.gethostname(), me)
            return self.reply(200, {"name": socket.gethostname()})
        if path in ("/libraries", "/libraries/add", "/libraries/remove"):
            return self.libraries(route, body)
        if route == ("POST", "/factory-reset"):
            if str(body.get("name", "")).strip().lower() != socket.gethostname().lower():
                return self.reply(400, {"error": "type the streamer's name"})
            if mucstream_update.running():
                return self.reply(409, {"error": "an update is running; try again when it's done"})
            if not mucstream_reset.can_start():
                return self.reply(500, {"error": "systemd-run is missing"})
            log.info("factory reset started by phone %s", me)
            # Answer first: the reset stops this service at once, and the phone must hear 202 to forget the streamer.
            self.reply(202, {"ok": True})
            threading.Timer(1.5, mucstream_reset.start_logged).start()
            return
        if route == ("POST", "/factory-reset/deny"):
            mucstream_reset.cancel()
            return self.reply(200, {"ok": True})
        if self.command == "POST" and path in ("/shutdown", "/reboot"):
            action = "poweroff" if path == "/shutdown" else "reboot"
            log.info("%s requested by phone %s", action, me)
            self.reply(200, {"ok": True})
            threading.Timer(1.5, run, ("systemctl", action)).start()
            return
        out = mucstream_music.ext.control(self.command, path, body, self.connection.getsockname()[0])
        self.reply(*(out or (404,)))

    def libraries(self, route, body):
        """The web settings' Library page, for the app: mucstream_admin does the work."""
        ops = mucstream_admin.Ops(sys.modules[__name__])
        try:
            if route == ("GET", "/libraries"):
                return self.reply(200, ops.op_libraries({"fresh": "fresh=1" in self.path}))
            if route == ("POST", "/libraries/add"):
                return self.reply(200, ops.op_library_add({"host": body.get("host", "")}))
            if route == ("POST", "/libraries/remove"):
                return self.reply(200, ops.op_library_remove({"location": body.get("location", "")}))
        except mucstream_admin.Failure as e:
            return self.reply(400, {"error": str(e)})
        return self.reply(404)

    def favorites(self, route, body):
        """This streamer's favorite albums and tracks: mucstream_favorites.py."""
        try:
            if route == ("GET", "/favorites"):
                return self.reply(200, favorites.listing())
            if route == ("POST", "/favorites/add"):
                return self.reply(200, favorites.add(body.get("entry"), str(body.get("udn") or ""), body.get("tab")))
            if route == ("POST", "/favorites/remove"):
                return self.reply(200, favorites.remove(body.get("fav")))
            if route == ("POST", "/favorites/move"):
                return self.reply(200, favorites.move(body.get("fav"), body.get("before")))
            if route == ("POST", "/favorites/send"):
                return self.reply(200, favorites.send(body.get("fav"), body.get("tab"), body.get("copy") is True))
            if route == ("POST", "/favorites/tabs/add"):
                return self.reply(200, favorites.tab_add(body.get("name")))
            if route == ("POST", "/favorites/tabs/rename"):
                return self.reply(200, favorites.tab_rename(body.get("tab"), body.get("name")))
            if route == ("POST", "/favorites/tabs/remove"):
                return self.reply(200, favorites.tab_remove(body.get("tab")))
        except player.PlayerError as e:
            return self.reply(e.status, {"error": str(e)})
        except OSError as e:
            log.warning("favorites: %s", e)
            return self.reply(500, {"error": "couldn't save the Anthology"})
        return self.reply(404)

    def player(self, route, body):
        """GET/POST /player...: mucstream_player.py does the UPnP work."""
        try:
            if route == ("GET", "/player"):
                return self.reply(200, player.state())
            if route == ("GET", "/player/label"):
                return self.reply(200, mucstream_label.read(NET, "idle=1" in self.path.partition("?")[2]))
            if route == ("POST", "/player"):
                return self.reply(200, player.control(str(body.get("action", "")), body.get("seconds")))
            if route == ("POST", "/player/play"):
                return self.reply(200, player.play(body.get("query"), str(body.get("kind") or "auto"),
                                                   str(body.get("mode") or "replace")))
            if route == ("GET", "/player/streamers"):
                return self.reply(200, player.streamers())
            if route == ("POST", "/player/move"):
                return self.reply(200, player.move(body.get("to")))
        except player.PlayerError as e:
            return self.reply(e.status, {"error": str(e)})
        except (OSError, ValueError) as e:   # the player didn't answer, or answered nonsense
            log.info("player %s: %s", route[1], e)
            return self.reply(502, {"error": f"the player didn't answer: {e}"})
        return self.reply(404)

    def pair(self, body):
        try:
            spki = base64.b64decode(str(body["pubkey"]))
            code = str(body.get("code") or "")
            role = "phone"
            if ca.take_preauth(spki):
                via = "bluetooth setup"
            elif code:
                role = take_pair_code(code)
                if not role:
                    log.info("pairing refused from %s: wrong or expired code", self.client_address[0])
                    return self.reply(403, {"error": "wrong or expired code"})
                via = "code"
            elif first_pairing_open():
                via = "power-on"
            elif ca.phones() or browsers.browsers():
                log.info("pairing refused from %s: already paired, no code", self.client_address[0])
                return self.reply(403, {"error": "already paired: get a code from a paired phone or the web settings",
                                        "paired": True})
            else:
                log.info("pairing refused from %s: no code and the power-on window is closed", self.client_address[0])
                return self.reply(403, {"error": "restart the streamer, then pair within 3 minutes", "paired": False})
            cert = ca.issue_phone_cert(spki, str(body.get("name", "phone")), role)
        except (KeyError, ValueError, TypeError) as e:
            log.warning("bad pairing request: %s", e)
            return self.reply(400)
        log.info("paired a%s (%s) from %s", "n assistant" if role == "assistant" else " phone", via,
                 self.client_address[0])
        ca_der = ca.ca_cert().public_bytes(serialization.Encoding.DER)
        self.reply(200, {"cert": base64.b64encode(cert).decode(), "ca": base64.b64encode(ca_der).decode()})

    do_GET = handle_any
    do_POST = handle_any


class QuietErrors:
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Failed TLS handshakes (no or foreign certificate, port scans) are
        # routine; log one line instead of a traceback.
        log.info("connection from %s dropped: %s", client_address[0], sys.exc_info()[1])


class DualStackServer(QuietErrors, ThreadingHTTPServer):
    """Listens on IPv6 and IPv4; mDNS may hand the phone either address."""
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


class V4Server(QuietErrors, ThreadingHTTPServer):
    pass


def tls_context():
    cert, key, ca_pem = ca.server_files()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    ctx.load_verify_locations(ca_pem)
    ctx.verify_mode = ssl.CERT_OPTIONAL   # /pair comes without a certificate
    return ctx


def make_server(port=PORT, host6="::", host4="0.0.0.0"):
    try:
        server = DualStackServer((host6, port), Handler)
    except OSError:  # no IPv6 on this system
        server = V4Server((host4, port), Handler)
    server.socket = tls_context().wrap_socket(server.socket, server_side=True,
                                              do_handshake_on_connect=False)
    return server


# ------------------------------------------------------------------ CLI

def new_pair_code(role="phone"):
    """A fresh one-time pairing code (replaces any earlier one) that pairs a client with [role].
    Returns (code, expiry)."""
    import secrets
    global _pair_failures
    code = f"{secrets.randbelow(10**6):06d}"
    expires = time.time() + PAIR_CODE_SECONDS
    with _pair_lock:
        os.makedirs(os.path.dirname(PAIR_FILE), mode=0o700, exist_ok=True)
        fd = os.open(PAIR_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(f"{code} {expires:.0f} {role}\n")
        _pair_failures = 0
    return code, expires


def pair_main(role="phone"):
    """`mucstream-pair`: print a one-time code to pair the app over Wi-Fi;
    `mucstream-pair --assistant`: one for an assistant (see ASSISTANT_ROUTES)."""
    code, _ = new_pair_code(role)
    what = "an assistant (music and status only)" if role == "assistant" else "a phone"
    print(f"Pairing code for {what}: {code}  (valid for 5 minutes)")


def browser_main():
    """`mucstream-pair --browser`: the PIN for each browser waiting to sign in (the app shows
    them too), for a streamer with no phone at hand."""
    waiting = browsers.pending()
    if not waiting:
        print(f"No browser is waiting. Open https://{socket.gethostname()}.local, ask for access, then run this again.")
        return 1
    for w in waiting:
        left = max(0, w["expires"] - int(time.time()))
        print(f"PIN {w['pin']}  for {w['name']} at {w['address']}  ({left} s left)")
    return 0


def list_main():
    """`mucstream-pair --list`: show paired phones and signed-in browsers."""
    devices = mucstream_admin.device_list()
    if not devices:
        print("No paired phones or browsers.")
        return
    fmt = lambda t: time.strftime("%Y-%m-%d", time.localtime(t)) if t else "-"
    print(f"{'ID':<12} {'NAME':<24} {'ADDED':<11} LAST USED")
    for d in devices:
        label = d["name"] + (f" ({d['kind']})" if d["kind"] != "phone" else "")
        print(f"{d['id'][:12]:<12} {label[:24]:<24} "
              f"{fmt(d['added']):<11} {fmt(d['seen'])}")
    print(f"Phones unused for {ca.EXPIRE_SECONDS // 86400} days and browsers unused for "
          f"{browsers.EXPIRE_SECONDS // 86400} days are removed automatically.")


def revoke_main(which):
    """`mucstream-pair --revoke ID|all`: unpair phones or sign out browsers. ID may be a prefix."""
    if which == "all":
        print(f"Removed {ca.remove_all_phones()} phone(s) and {browsers.remove_all()} browser(s).")
        return 0
    hits = [d["id"] for d in mucstream_admin.device_list() if d["id"].startswith(which.lower())] if which else []
    if len(hits) != 1:
        print("No such phone or browser." if not hits else "That matches more than one; give more of the ID.")
        list_main()
        return 1
    mucstream_admin.remove_device(hits[0])
    print(f"Removed {hits[0][:12]}.")
    return 0


def reset_main(args=()):
    """`mucstream-reset`: new CA, forget all paired phones and signed-in browsers.
    `mucstream-reset --factory`: the factory reset (mucstream_reset)."""
    if list(args) == ["--factory"]:
        if mucstream_update.running():
            print("An update is running; try again when it's done.")
            return 1
        mucstream_reset.start()
        print(f"Factory reset started: the streamer restarts as {mucstream_reset.NAME} and waits for "
              "Bluetooth setup. Follow it with: journalctl -fu " + mucstream_reset.UNIT)
        return 0
    if args:
        print("usage: mucstream-reset [--factory]")
        return 2
    ca.reset()
    browsers.remove_all()
    browsers.cancel_all_requests()
    print("New certificate authority created; all phones must pair again and browsers sign in again.")
    run("systemctl", "restart", "mucstream-control")


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "pair":
        args = sys.argv[2:]
        if args[:1] == ["--list"]:
            return list_main()
        if args[:1] == ["--browser"]:
            return browser_main()
        if args[:1] == ["--revoke"]:
            return revoke_main(args[1] if len(args) > 1 else "")
        if args == ["--assistant"]:
            return pair_main("assistant")
        if args:
            print("usage: mucstream-pair [--assistant | --browser | --list | --revoke ID|all]")
            return 2
        return pair_main()
    if cmd == "reset":
        return reset_main(sys.argv[2:])
    if cmd == "addon":   # mucstream_ext
        return mucstream_music.ext.main(sys.argv[2:])
    if cmd == "library":
        return mucstream_music.library_main(sys.argv[2:])
    if cmd == "configure-audio":
        return mucstream_music.configure_audio()
    if cmd == "write-service-configs":
        mucstream_music.write_service_configs()
        return 0
    try:   # cloud-init's first-boot files hold the Wi-Fi password and the login: gone once it's done
        gone = mucstream_reset.scrub_after_first_boot()
        if gone:
            log.info("first boot is over: deleted cloud-init's files (%s)", ", ".join(gone))
    except Exception:
        log.exception("cloud-init files")
    ca.ensure_ca()
    try:   # locked out: a file on the SD card unpairs every phone and signs every browser out
        res = recover_from_card()
        if res is not None:
            log.info("%s found on the SD card: unpaired %d phone(s), signed out %d browser(s)",
                     browsers.RECOVER_FLAG, *res)
    except Exception:
        log.exception("recovery file")
    mucstream_admin.start(sys.modules[__name__])   # local socket for the web settings page
    global NET
    NET = mucstream_netmon.NetMonitor()
    try:
        mucstream_netmon.serve_local(NET)   # the HDMI screen's feed (mucstream-display)
    except OSError as e:
        log.warning("network feed for the screen: %s", e)
    mucstream_mdnsname.start()   # puts avahi back on the real hostname after a false name conflict
    mucstream_music.dac_levels(quiet=True)   # DAC boards: 0 dB, no de-emphasis, every start
    # Every start, too: on a first install the HiFiBerry often appears only after the reboot (an overlay line
    # configure-audio just added), so mpd's HiFiBerry output arrives here; an
    # upgraded distribution file becomes the new base. Restarts only the services whose file changed.
    try:
        for unit in mucstream_music.write_service_configs(wait=False):
            log.info("%s: its file in /etc/mucstream changed; restarting it", unit)
    except Exception as e:   # the services keep their last file; the control service still starts
        log.warning("service configs: %s", e)
    mucstream_music.INDEXER.start()
    mucstream_played.start()   # fills in Played Today
    server = make_server()
    log.info("version %s, listening on port %d (CA %s)", bundle_version() or "?", PORT, ca.ca_fingerprint()[:16])
    server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
