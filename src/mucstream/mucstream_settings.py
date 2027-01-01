"""Streamer settings for the web settings page: read from the live system, applied
straight to it. Runs as root (inside mucstream-control).

    name         hostname; also the UPnP renderer name
    country      Wi-Fi regulatory country (cmdline.txt + `iw reg set`)
    timezone     system time zone
    phrases      what the HDMI screen's lines spell in bits (/etc/mucstream/phrases; [] = the package's)
    song         the title, artist and album credited when there is nothing to play (/etc/mucstream/song;
                 all empty = ours)

Audio output settings are not here on purpose: the format is passed through
unchanged, so there is nothing to choose. The HiFiBerry board is detected from
its ID chip (or set by hand in config.txt on boards without one).
"""
import json
import os
import re
import socket
import subprocess

import mucstream_music as music

REBOOT_FLAG = "/run/mucstream/reboot-needed"
CMDLINE = next((p for p in ("/boot/firmware/cmdline.txt", "/boot/cmdline.txt") if os.path.exists(p)),
               "/boot/firmware/cmdline.txt")
PHRASES_FILE = "/etc/mucstream/phrases"
PHRASES_DEFAULT = "/usr/share/mucstream/phrases"
MAX_PHRASES, MAX_PHRASE_LEN = 20, 100
SONG_FILE = "/etc/mucstream/song"
SONG = {"title": "The Pathway to Joy", "artist": "MUCstreamer", "album": "Between Songs"}
MAX_SONG_LEN = 100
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
    restart += music.svcconf.write_all(name, os.path.exists("/proc/asound/sndrpihifiberry"))
    restart.append("avahi-daemon")   # announce the new .local name
    for unit in restart:
        run("systemctl", "restart", unit, timeout=60)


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

# ------------------------------------------------------------------- phrases

def _phrase_lines(text):
    return [l.strip() for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]


def phrases():
    """The phrases the screen uses: the streamer's own, else the package's."""
    return _phrase_lines(_read(PHRASES_FILE)) or _phrase_lines(_read(PHRASES_DEFAULT))


def set_phrases(value, path=None):
    """Saves the streamer's own phrases; an empty list goes back to the package's. Printable ASCII only:
    the screen spells each character as 8 bits."""
    path = path or PHRASES_FILE
    if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
        raise ValueError("phrases: a list of text")
    lines = [" ".join(p.split()) for p in value]
    lines = [p for p in lines if p]
    if len(lines) > MAX_PHRASES:
        raise ValueError(f"at most {MAX_PHRASES} phrases")
    for p in lines:
        if len(p) > MAX_PHRASE_LEN:
            raise ValueError(f"a phrase is at most {MAX_PHRASE_LEN} characters")
        if not all(32 <= ord(c) < 127 for c in p):
            raise ValueError("phrases: letters, digits, spaces and punctuation only (no accents)")
    if not lines:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    _replace(path, "# Set from the web settings page. One phrase per line.\n" + "\n".join(lines) + "\n")


def _replace(path, text):
    tmp = path + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def song():
    """What the web player and the app credit when there is nothing to play: the streamer's own, else ours."""
    try:
        own = json.loads(_read(SONG_FILE))
        return {k: str(own.get(k) or "") for k in SONG} if own["title"] else dict(SONG)
    except (ValueError, TypeError, KeyError, AttributeError):
        return dict(SONG)


def set_song(value):
    """Saves the streamer's own; all empty goes back to ours. The artist and the album may be left out."""
    if not isinstance(value, dict) or not all(isinstance(value.get(k, ""), str) for k in SONG):
        raise ValueError("song: a title, an artist and an album")
    new = {k: " ".join(value.get(k, "").split()) for k in SONG}
    if any(len(v) > MAX_SONG_LEN or not v.isprintable() for v in new.values()):
        raise ValueError(f"title, artist and album: at most {MAX_SONG_LEN} characters each")
    if new == SONG or not any(new.values()):
        try:
            os.remove(SONG_FILE)
        except FileNotFoundError:
            pass
        return
    if not new["title"]:
        raise ValueError("the song needs a title")
    _replace(SONG_FILE, json.dumps(new) + "\n")


# ------------------------------------------------------------------- all

def get():
    out = {"name": socket.gethostname(), "country": country(), "timezone": timezone(),
           "rebootNeeded": os.path.exists(REBOOT_FLAG)}
    out["phrases"] = phrases()
    out["song"] = song()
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
        elif key == "phrases":
            set_phrases(value)
        elif key == "song":
            set_song(value)
        else:
            raise ValueError(f"unknown setting {key}")
    return get()
