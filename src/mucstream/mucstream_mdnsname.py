"""Keeps avahi announcing the streamer under its real hostname.

avahi 0.8 sometimes sees its own records as a rival while an interface's addresses change (seen when
wlan0 got its global IPv6 address: avahi logged "Host name conflict, retrying with
myhost-2"). It then stays myhost-2.local for good, and the app, which knows the streamer by that name,
no longer finds its pairing. This asks avahi over D-Bus for its name every minute and, when it differs
from the hostname, sets it back. If another device really holds the name, avahi falls back to -2 again;
the wait between tries then doubles, up to an hour, so we don't keep both devices re-probing.

Uses busctl (systemd), so avahi-utils isn't needed. The control service runs as root, which avahi's
D-Bus policy requires for SetHostName.
"""
import json
import logging
import socket
import subprocess
import threading
import time

CHECK = 60          # seconds between checks
FIRST = 30          # let the network settle after boot before the first check
MAX_GAP = 3600      # longest wait between tries when the name keeps getting taken
log = logging.getLogger("mucstream-mdnsname")

BUS = ("busctl", "--system", "--json=short", "call", "org.freedesktop.Avahi", "/", "org.freedesktop.Avahi.Server")


def _busctl(*args):
    try:
        r = subprocess.run(BUS + args, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r if r.returncode == 0 else None


def avahi_name():
    """avahi's current host name (without .local), or None when avahi isn't answering."""
    r = _busctl("GetHostName")
    if not r:
        return None
    try:
        return json.loads(r.stdout)["data"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        return None


def wanted_name():
    return socket.gethostname().split(".")[0]


def set_avahi_name(name):
    return _busctl("SetHostName", "s", name) is not None


def check_once(state):
    """One check. state["gap"] is the wait before the next fix attempt; returns seconds to sleep."""
    want, have = wanted_name(), avahi_name()
    if not have or have == want:
        state["gap"] = CHECK
        return CHECK
    now = time.monotonic()
    if now < state.get("next_try", 0):
        return CHECK
    log.warning("avahi announces %s.local, not %s.local; setting it back", have, want)
    if not set_avahi_name(want):
        log.warning("avahi refused SetHostName(%s)", want)
    state["next_try"] = now + state.get("gap", CHECK)
    state["gap"] = min(state.get("gap", CHECK) * 2, MAX_GAP)
    return CHECK


def _loop():
    time.sleep(FIRST)
    state = {"gap": CHECK}
    while True:
        try:
            delay = check_once(state)
        except Exception as e:   # never take the control service down
            log.warning("mDNS name check: %s", e)
            delay = CHECK
        time.sleep(delay)


def start():
    threading.Thread(target=_loop, name="mdns-name", daemon=True).start()
