"""Streamer settings for the web settings page: read from the live system, applied
straight to it. Runs as root (inside mucstream-control).

    name         hostname; also the UPnP renderer and Qobuz Connect names
    country      Wi-Fi regulatory country (cmdline.txt + `iw reg set`)
    timezone     system time zone
    qobuzConnect qobuz-proxy on/off (cast from the Qobuz app): stays as last set, reboots included

Audio output settings are not here on purpose: the format is passed through
unchanged, so there is nothing to choose. The HiFiBerry board is detected from
its ID chip (or set by hand in config.txt on boards without one).
"""
import os
import re
import socket
import subprocess

import mucstream_music as music

REBOOT_FLAG = "/run/mucstream/reboot-needed"
CMDLINE = next((p for p in ("/boot/firmware/cmdline.txt", "/boot/cmdline.txt") if os.path.exists(p)),
               "/boot/firmware/cmdline.txt")
# The qobuz-proxy package keeps its settings and sign-in here.
QOBUZ_PROXY_DIR = "/var/lib/qobuz-proxy"
QOBUZ_PROXY_CONF = QOBUZ_PROXY_DIR + "/config.yaml"
TOGGLES = {"qobuzConnect": "qobuz-proxy"}
# Qobuz Connect is on while this exists, reboots included: qobuz-proxy starts only while it exists (its
# drop-in, ConditionPathExists), and the control service starts it once per boot when it does.
QOBUZ_CONNECT_FLAG = "/var/lib/mucstream/qobuz-connect"
QOBUZ_CONNECT_BOOTED = "/run/mucstream/qobuz-connect-booted"
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def run(*args, timeout=30):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _write_inplace(path, text):
    with open(path, "r+") as f:   # keeps owner and mode
        f.seek(0)
        f.write(text)
        f.truncate()


# ------------------------------------------------------------------- name

def set_name(name):
    name = name.strip().lower()
    if not _HOST_RE.match(name):
        raise ValueError("use letters, digits and hyphens (1 to 63)")
    old = socket.gethostname()
    if name == old:
        return
    rc, _, err = run("hostnamectl", "set-hostname", name)
    if rc != 0:
        raise ValueError(err.strip() or "hostnamectl failed")
    hosts = _read("/etc/hosts")
    if re.search(r"^127\.0\.1\.1\s", hosts, re.M):
        hosts = re.sub(r"^127\.0\.1\.1\s.*$", f"127.0.1.1\t{name}", hosts, flags=re.M)
    else:
        hosts += f"127.0.1.1\t{name}\n"
    _write_inplace("/etc/hosts", hosts)
    restart = []
    # MUCstreamer's own upmpdcli file takes the new name (mucstream_svcconf)
    restart += music.svcconf.write_all(name, os.path.isdir(music.QOBUZ_PLUGIN),
                                       os.path.exists("/proc/asound/sndrpihifiberry"))
    conf = _read(QOBUZ_PROXY_CONF)
    if conf:
        new = re.sub(r"^(\s*-\s*name:\s*).*$", lambda m: m.group(1) + name, conf, count=1, flags=re.M)
        if new != conf:
            _write_inplace(QOBUZ_PROXY_CONF, new)
            restart.append("qobuz-proxy")
    restart.append("avahi-daemon")   # announce the new .local name
    for unit in restart:
        # try-restart: Qobuz Connect stays off if it was off (each start is a Qobuz sign-in)
        run("systemctl", "try-restart" if unit == "qobuz-proxy" else "restart", unit, timeout=60)


# ---------------------------------------------------------------- country

def countries():
    out = []
    for line in _read("/usr/share/zoneinfo/iso3166.tab").splitlines():
        if line and not line.startswith("#") and "\t" in line:
            code, name = line.split("\t", 1)
            out.append({"code": code, "name": name})
    return out


def country():
    m = re.search(r"cfg80211\.ieee80211_regdom=([A-Z]{2})", _read(CMDLINE))
    if m:
        return m.group(1)
    _, out, _ = run("iw", "reg", "get")
    m = re.search(r"country ([A-Z]{2})", out)
    return m.group(1) if m and m.group(1) != "00" else ""


def set_country(code):
    code = code.strip().upper()
    if code not in {c["code"] for c in countries()}:
        raise ValueError("unknown country")
    line = _read(CMDLINE).strip()
    if "cfg80211.ieee80211_regdom=" in line:
        new = re.sub(r"cfg80211\.ieee80211_regdom=\S*", f"cfg80211.ieee80211_regdom={code}", line)
    else:
        new = line + f" cfg80211.ieee80211_regdom={code}"
    if new != line:
        _write_inplace(CMDLINE, new + "\n")
    run("iw", "reg", "set", code)


# --------------------------------------------------------------- timezone

def timezone():
    _, out, _ = run("timedatectl", "show", "-p", "Timezone", "--value")
    return out.strip()


def timezones():
    _, out, _ = run("timedatectl", "list-timezones")
    return out.split()


def set_timezone(tz):
    if tz not in timezones():
        raise ValueError("unknown time zone")
    rc, _, err = run("timedatectl", "set-timezone", tz)
    if rc != 0:
        raise ValueError(err.strip() or "timedatectl failed")


# ---------------------------------------------------------------- toggles

def _installed(unit):
    return run("systemctl", "cat", unit)[0] == 0


def _active(unit):
    return run("systemctl", "is-active", unit)[1].strip() == "active"


def _on(key):
    """Qobuz Connect: running now."""
    return _active(TOGGLES[key])


def set_toggle(key, on):
    unit = TOGGLES[key]
    if not _installed(unit):
        raise ValueError(f"{unit} is not installed")
    return set_qobuz_connect(on)


def set_qobuz_connect(on):
    """Starts or stops qobuz-proxy and keeps the choice across reboots (the flag). Never enables the unit:
    the control service starts it once per boot (start_qobuz_connect_at_boot), so nothing else signs in
    to Qobuz. reset-failed: the drop-in's start limit is for crash loops, not for someone switching it on."""
    if on:
        os.makedirs(os.path.dirname(QOBUZ_CONNECT_FLAG), mode=0o755, exist_ok=True)
        with open(QOBUZ_CONNECT_FLAG, "w"):
            pass
        run("systemctl", "reset-failed", "qobuz-proxy")
        rc, _, err = run("systemctl", "start", "qobuz-proxy", timeout=60)
    else:
        try:
            os.remove(QOBUZ_CONNECT_FLAG)
        except FileNotFoundError:
            pass
        rc, _, err = run("systemctl", "stop", "qobuz-proxy", timeout=60)
    if rc != 0:
        raise ValueError(err.strip() or "systemctl failed")
    if on and not _active("qobuz-proxy"):
        raise ValueError("qobuz-proxy did not start")


def start_qobuz_connect_at_boot():
    """Called when the control service starts: starts qobuz-proxy if Qobuz Connect was left on. Once per boot
    (the /run marker), so a restart of the control service (an upgrade) is never another Qobuz sign-in."""
    if os.path.exists(QOBUZ_CONNECT_BOOTED):
        return False
    os.makedirs(os.path.dirname(QOBUZ_CONNECT_BOOTED), mode=0o755, exist_ok=True)
    with open(QOBUZ_CONNECT_BOOTED, "w"):
        pass
    if not os.path.exists(QOBUZ_CONNECT_FLAG) or not _installed("qobuz-proxy"):
        return False
    run("systemctl", "start", "--no-block", "qobuz-proxy")   # waits for network-online (its unit)
    return True


def qobuz_proxy_port():
    """qobuz-proxy's web port (its sign-in page), or None."""
    m = re.search(r"^\s*http_port:\s*(\d+)", _read(QOBUZ_PROXY_CONF), re.M)
    return int(m.group(1)) if m else None


def qobuz_connect():
    """{installed, on, signedIn, port} for the app's QOBUZ CONNECT row; port serves qobuz-proxy's sign-in."""
    if not _installed("qobuz-proxy"):
        return {"installed": False, "on": False, "signedIn": False, "port": None}
    return {"installed": True, "on": _active("qobuz-proxy"),
            "signedIn": os.path.exists(QOBUZ_PROXY_DIR + "/credentials.json"), "port": qobuz_proxy_port()}


# ------------------------------------------------------------------- all

def get():
    out = {"name": socket.gethostname(), "country": country(), "timezone": timezone(),
           "rebootNeeded": os.path.exists(REBOOT_FLAG)}
    for key, unit in TOGGLES.items():
        out[key] = _on(key) if _installed(unit) else None
    out["qobuzConnectPort"] = qobuz_proxy_port()
    out["qobuzConnectSignedIn"] = os.path.exists(QOBUZ_PROXY_DIR + "/credentials.json")
    return out


def choices():
    return {"countries": countries(), "timezones": timezones()}


def apply(changes):
    """Apply the given settings (any subset). Returns the new settings."""
    if not isinstance(changes, dict):
        raise ValueError("bad request")
    for key, value in changes.items():
        if key == "name":
            set_name(str(value))
        elif key == "country":
            set_country(str(value))
        elif key == "timezone":
            set_timezone(str(value))
        elif key in TOGGLES:
            if not isinstance(value, bool):
                raise ValueError("on or off")
            set_toggle(key, value)
        else:
            raise ValueError(f"unknown setting {key}")
    return get()
