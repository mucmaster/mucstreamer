"""Browsers signed in to the web settings page.

A browser proves that the person at it holds a phone paired with this streamer:

  1. The browser asks for access (POST /api/signin/request on the web page).
     The streamer makes a request with a random 6-digit PIN, good for
     REQUEST_SECONDS.
  2. A paired phone shows the PIN on this streamer's page in the app (it comes
     in GET /status on the control channel, which only paired phones reach).
     `sudo mucstream-pair --browser` prints it too.
  3. The person types the PIN in the browser. The streamer gives the browser a
     random token in a cookie and keeps only its SHA-256.

Who leads (browser_led): by default the app does (as above). A card made for people with no
Android phone carries the file BROWSER_FLAG on its boot partition (the Prepare-a-card page
writes it; it can also be made by hand, and a factory reset keeps it). Then:
  - the first browser on a streamer nobody has claimed (no paired phone, no signed-in browser)
    gets in without a PIN, but only in the power-on window, the same window as the app's
    no-code pairing (mucstream_control.pair_window_open). Every later browser needs a PIN;
  - phones never pair without a code (mucstream_control.first_pairing_open);
  - signed-in browsers see factory reset PINs too, as paired phones do;
  - the last signed-in browser is never dropped for being unused (_live), so the owner isn't
    locked out by time alone.
Signed-in browsers see sign-in PINs either way.

Locked out (the cookie was lost: browser data cleared, another browser or phone): put the file
RECOVER_FLAG on the card's boot partition. At its next start the streamer signs out every browser
and deletes the file (recover_from_card), so on a browser-first streamer with no paired phone the
first browser in the power-on window gets in again. Only someone holding the card can do that.

A browser unused for EXPIRE_SECONDS is dropped, cookie and row both. Five
wrong PINs cancel a request. At most MAX_PENDING requests wait at once (the
oldest goes), and one per network address.

Files (root only):
    /var/lib/mucstream/browsers.json   {id: {name, hash, added, seen}}
    /run/mucstream/browser-requests.json   waiting requests (lost on reboot)
"""
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import time

STATE_DIR = os.environ.get("MUCSTREAM_STATE_DIR", "/var/lib/mucstream")
RUN_DIR = os.environ.get("MUCSTREAM_RUN_DIR", "/run/mucstream")
REQUEST_SECONDS = 120
MAX_TRIES = 5
MAX_PENDING = 3
EXPIRE_SECONDS = 30 * 86400   # a browser unused this long is dropped
SEEN_RESOLUTION = 3600        # write "seen" at most hourly (SD card wear)
COOKIE = "muc"
BOOT_DIRS = os.environ.get("MUCSTREAM_BOOT_DIRS", "/boot/firmware:/boot").split(":")
BROWSER_FLAG = "mucstreamer-browser"   # also read with .txt, as Windows may save it
RECOVER_FLAG = "mucstreamer-signin"     # the same


def _boot_files(name):
    return [os.path.join(d, name + ext) for d in BOOT_DIRS for ext in ("", ".txt")]


def browser_led():
    """True if this streamer is led from browsers (BROWSER_FLAG on the boot partition)."""
    return any(os.path.isfile(f) for f in _boot_files(BROWSER_FLAG))


def recover_from_card():
    """At the control service's start: if RECOVER_FLAG is on the boot partition, sign out every
    browser, cancel waiting requests and delete the file. Returns how many browsers went, or None."""
    found = [f for f in _boot_files(RECOVER_FLAG) if os.path.isfile(f)]
    if not found:
        return None
    n = remove_all()
    cancel_all_requests()
    for f in found:
        try:
            os.remove(f)
        except OSError:
            pass
    return n


def _sessions_path():
    return os.path.join(STATE_DIR, "browsers.json")


def _requests_path():
    return os.path.join(RUN_DIR, "browser-requests.json")


def _read(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


class _Lock:
    def __init__(self, path):
        self.path = path + ".lock"

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        self.f = open(self.path, "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)

    def __exit__(self, *exc):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _clean_name(name):
    name = "".join(ch for ch in str(name or "") if ch.isprintable()).strip()[:64]
    return name or "Browser"


# ------------------------------------------------------------- requests

def _live_requests(now):
    return {k: v for k, v in _read(_requests_path()).items() if v.get("expires", 0) > now}


def request(name, address):
    """A browser asks for access. Returns (request id, expiry). The PIN stays here."""
    now = time.time()
    with _Lock(_requests_path()):
        reqs = {k: v for k, v in _live_requests(now).items() if v.get("address") != address}
        while len(reqs) >= MAX_PENDING:
            reqs.pop(min(reqs, key=lambda k: reqs[k]["added"]))
        rid = secrets.token_urlsafe(18)
        reqs[rid] = {"pin": f"{secrets.randbelow(10**6):06d}", "name": _clean_name(name),
                     "address": str(address)[:64], "added": now, "expires": now + REQUEST_SECONDS, "tries": 0}
        _write(_requests_path(), reqs)
    return rid, int(now + REQUEST_SECONDS)


def pending():
    """Waiting requests, newest first, for a paired phone: [{pin, name, address, expires}]."""
    now = time.time()
    reqs = _live_requests(now)
    return [{"pin": v["pin"], "name": v["name"], "address": v["address"], "expires": int(v["expires"])}
            for v in sorted(reqs.values(), key=lambda v: -v["added"])]


def confirm(rid, pin):
    """Checks the PIN. Returns (token, session id) for the cookie, or None.
    MAX_TRIES wrong PINs cancel the request."""
    now = time.time()
    with _Lock(_requests_path()):
        reqs = _live_requests(now)
        req = reqs.get(str(rid))
        if req is None:
            return None
        if not hmac.compare_digest(req["pin"], str(pin)):
            req["tries"] += 1
            if req["tries"] >= MAX_TRIES:
                del reqs[str(rid)]
            _write(_requests_path(), reqs)
            return None
        del reqs[str(rid)]
        _write(_requests_path(), reqs)
    with _Lock(_sessions_path()):
        return _new_session(_read(_sessions_path()), req["name"], now)


def _new_session(data, name, now):
    token = secrets.token_urlsafe(32)
    sid = secrets.token_hex(8)
    data[sid] = {"name": _clean_name(name), "hash": _hash(token), "added": int(now), "seen": int(now)}
    _write(_sessions_path(), data)
    return token, sid


def claim(name, phones_paired):
    """The first browser on an unclaimed streamer: (token, session id), or None once anyone is in.
    The caller checks the power-on window; the empty check is done under the lock, so two
    browsers racing in the window can't both get in."""
    if phones_paired:
        return None
    now = time.time()
    with _Lock(_sessions_path()):
        data = _live(_read(_sessions_path()), now)
        if data:
            return None
        return _new_session(data, name, now)


def cancel_all_requests():
    with _Lock(_requests_path()):
        _write(_requests_path(), {})


# ------------------------------------------------------------- sessions

def _expired(info, now):
    return now - max(info.get("seen", 0), info.get("added", 0)) > EXPIRE_SECONDS


def _live(data, now):
    """The browsers to keep: those used within EXPIRE_SECONDS. On a browser-first streamer the
    last one left (the most recently used) is kept however long it has gone unused."""
    live = {k: v for k, v in data.items() if not _expired(v, now)}
    if not live and data and browser_led():
        last = max(data, key=lambda k: max(data[k].get("seen", 0), data[k].get("added", 0)))
        live = {last: data[last]}
    return live


def check(token):
    """The signed-in browser for this cookie token: (session id, info), or (None, None).
    Records that it was seen; drops it once it has expired."""
    if not token or len(token) > 200:
        return None, None
    h = _hash(token)
    now = time.time()
    with _Lock(_sessions_path()):
        data = _read(_sessions_path())
        for sid, info in data.items():
            if hmac.compare_digest(info.get("hash", ""), h):
                if _expired(info, now) and sid not in _live(data, now):
                    del data[sid]
                    _write(_sessions_path(), data)
                    return None, None
                if now - info.get("seen", 0) > SEEN_RESOLUTION:
                    info["seen"] = int(now)
                    _write(_sessions_path(), data)
                return sid, info
    return None, None


def browsers():
    """Signed-in browsers, after dropping expired ones: {id: {name, added, seen}}."""
    now = time.time()
    with _Lock(_sessions_path()):
        data = _read(_sessions_path())
        live = _live(data, now)
        if len(live) != len(data):
            _write(_sessions_path(), live)
    return {k: {"name": v.get("name", ""), "added": v.get("added", 0), "seen": v.get("seen", 0)}
            for k, v in live.items()}


def remove(sid):
    with _Lock(_sessions_path()):
        data = _read(_sessions_path())
        if data.pop(str(sid), None) is None:
            return False
        _write(_sessions_path(), data)
        return True


def remove_all():
    with _Lock(_sessions_path()):
        n = len(_read(_sessions_path()))
        _write(_sessions_path(), {})
        return n
