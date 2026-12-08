#!/usr/bin/env python3
"""MucStream HDMI screen: album art and a progress line while music plays, the streamer's own
screen when it doesn't, and a drifting screen saver after a few idle minutes.

Draws straight to the display through KMS/DRM (SDL's kmsdrm driver, via pygame): no X, Wayland or
browser. It never opens the sound card and adds nothing to the audio path; HDMI audio stays off
(vc4-kms-v3d,noaudio). It runs at idle CPU priority (mucstream-display.service).

With no screen plugged in it only reads /sys/class/drm/*HDMI*/status every few seconds: pygame isn't
started, nothing is drawn, and it holds no lease on the network sampler.

Stream health and the idle screen's figures come from the control service's network sampler
(mucstream_netmon, the one behind the app's Network page) over its local socket: one sampler,
whoever is watching, and no pings. The screen holds a lease on it while a screen is plugged in.

Screens:
- Now playing: the art (most of the screen) on black; along the bottom the
  progress line, time used and time left at the ends. The line ("wire", the default): brass bits that
  spell a phrase in ASCII come in at the right and stream left, crossing it in CRAWL_SECONDS, into the
  burst of "music" at the playhead, which turns them into sound that decays behind it to a faint
  noisy line. (progress = classic: bits behind the playhead, noise ahead.) The burst is green,
  yellow or red with the health of the stream (StreamHealth): is the music arriving and playing
  on time, with a cue beyond colour: it
  jitters when at risk and breaks into gaps when impacted. The art drifts across the screen and
  wraps round (half off one side, it comes in on the other), so nothing stays lit in one place.
- Nothing playing: black, the MUC logo, the bits-to-wave line, host and address, five network figures;
  the whole screen wanders slowly a few dozen pixels (burn-in).
- Screen saver (after SAVER_MINUTES with nothing playing): black, with the MUC logo, its wave and
  dimmed stats drifting slowly together (no progress line: nothing is playing).

Where the track comes from:
- mpd (`status`, `currentsong`): state, elapsed, duration, format. Art and titles for what upmpdcli
  plays (Qobuz, the NAS) come from upmpdcli's own metadata (AVTransport GetPositionInfo, OpenHome
  Info Track: upnp:albumArtURI), found by SSDP on this streamer's addresses.
- Spotify: librespot's event hook (mucstream-spotify-event) sends each event as a JSON datagram to
  127.0.0.1:SPOTIFY_PORT (track_changed: name, artists, cover URLs, duration; playing, paused,
  seeked: position).

Settings, all optional:
- /etc/mucstream/display.conf, `key = value` lines: title = on (an Artist · Title line under the
  art), saver_minutes = 5, progress = wire | classic, art_speed = 2.4 (px a second; 0 holds it still),
  render = native | scaled (scaled: draw at 1280 x 720 and let SDL smooth it up, less work).
- /etc/mucstream/phrases, one phrase per line (else the package's /usr/share/mucstream/phrases):
  the phrases the bits spell, one per track in turn.
"""
import collections
import io
import json
import logging
import math
import os
import random
import re
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import mucstream_buildinfo
import mucstream_music as music
import mucstream_netmon as netmon

log = logging.getLogger("mucstream-display")

SHARE = os.environ.get("MUCSTREAM_SHARE", "/usr/share/mucstream")
FONTS = os.path.join(SHARE, "www", "fonts")
LOGO = os.path.join(SHARE, "www", "logo-mark.svg")   # the red MUC alone
PHRASE_FILES = ["/etc/mucstream/phrases", os.path.join(SHARE, "phrases")]
SETTINGS_FILE = "/etc/mucstream/display.conf"
DRM = "/sys/class/drm"
SPOTIFY_PORT = 47121           # localhost only; the Spotify event hook sends here
SPOTIFY_COVERS = ("https://i.scdn.co/",)
SAVER_MINUTES = 5
CHECK_SCREEN = 5               # seconds between looks for a screen
# Burn-in: the art drifts to the right and wraps round: when it is half off the right edge it starts
# coming in from the left (a second copy, so for a while both halves show). Up and down it bounces
# slowly. No edge of it stays in one place.
ART_SPEED = 2.4                # px per second across (display.conf art_speed); a lap takes WRAP / speed
IDLE_DRIFT = (30, 24)          # px either way that the nothing-playing screen wanders
SAVER_LOGO = 0.6                # the saver's logo, as a share of the idle screen's
BOUNCE_Y = (8, 36)             # top edge (the art's bottom stays above the progress line)
BOUNCE_SPEED_Y = 0.12          # px per second, up and down
CRAWL_SECONDS = 8 / 0.9        # "wire" progress line: the bits cross the whole bar in this long
MAX_ART_BYTES = 8 * 2**20
FPS_MAX, FPS_MIN = 20, 8       # the progress strip's frame rate while playing ...
CPU_SHARE = 0.10               # ... lowered on a slow Pi to keep drawing under 10% of one core

# The design is laid out on a 1280 x 720 screen; SDL scales it to the display's own mode.
W, H = 1280, 720
GROUND = (14, 14, 15)
INK = (236, 232, 225)
MUTED = (163, 158, 149)
DIM = (110, 106, 99)
LINE = (44, 44, 48)
BRASS = (201, 164, 92)
LOGO_RED = (192, 24, 42)
HEALTH_COLOURS = {"good": (127, 191, 142), "at risk": (232, 197, 71), "impacted": LOGO_RED}

# The progress strip: bar from BAR_X0 to BAR_X1, centred on BAR_Y; times either side.
BAR_X0, BAR_X1, BAR_Y = 106, 1174, 682
STRIP_TOP = 640
BITS_AMP = 4.5
WIRE_BITS_AMP = 3.0            # the "wire" line's bits: a little lower than the classic line's
BURST_LEN, BURST_TAU, BURST_AMP = 110, 16, 30
ART = 600
ART_X, ART_Y = (W - ART) // 2, 22
WRAP = W + ART // 2            # the art's lap: its copy comes in on the left as it is half off the right

# The launcher icon's bits-to-wave line (ic_launcher_foreground.xml), relative to its start.
ICON_WAVE = (
    "0.00,0.00 0.00,-2.20 1.45,-2.20 1.45,2.20 2.90,2.20 2.90,-2.20 4.35,-2.20 5.80,-2.20 5.80,2.20 "
    "7.25,2.20 7.25,-2.20 8.70,-2.20 8.70,2.20 10.15,2.20 11.60,2.20 11.60,-2.20 13.05,-2.20 14.50,-2.20 "
    "14.50,0.00 14.57,-0.16 14.65,-0.63 14.72,-1.34 14.79,-2.21 14.87,-3.12 14.94,-3.95 15.02,-4.60 "
    "15.09,-5.06 15.16,-5.43 15.24,-5.73 15.31,-5.95 15.38,-6.10 15.46,-6.16 15.53,-6.13 15.60,-6.03 "
    "15.68,-5.86 15.75,-5.61 15.83,-5.29 15.90,-4.91 15.97,-4.48 16.05,-3.99 16.12,-3.47 16.19,-2.90 "
    "16.27,-2.31 16.34,-1.70 16.41,-1.07 16.49,-0.44 16.56,0.19 16.63,0.82 16.71,1.42 16.78,2.00 "
    "16.86,2.56 16.93,3.08 17.00,3.56 17.08,3.99 17.15,4.37 17.22,4.70 17.30,4.97 17.37,5.18 17.44,5.32 "
    "17.52,5.40 17.59,5.41 17.67,5.36 17.74,5.23 17.81,5.04 17.89,4.79 17.96,4.47 18.03,4.10 18.11,3.67 "
    "18.18,3.19 18.25,2.67 18.33,2.10 18.40,1.51 18.48,0.89 18.55,0.25 18.62,-0.40 18.70,-1.05 "
    "18.77,-1.68 18.84,-2.31 18.92,-2.90 18.99,-3.47 19.06,-3.99 19.14,-4.46 19.21,-4.88 19.28,-5.23 "
    "19.36,-5.51 19.43,-5.73 19.51,-5.87 19.58,-5.93 19.65,-5.91 19.73,-5.81 19.80,-5.64 19.87,-5.39 "
    "19.95,-5.07 20.02,-4.68 20.09,-4.24 20.17,-3.74 20.24,-3.19 20.32,-2.60 20.39,-1.99 20.46,-1.35 "
    "20.54,-0.70 20.61,-0.05 20.68,0.59 20.76,1.22 20.83,1.83 20.90,2.40 20.98,2.93 21.05,3.41 21.13,3.84 "
    "21.20,4.22 21.27,4.53 21.35,4.78 21.42,4.96 21.49,5.07 21.57,5.12 21.64,5.10 21.71,5.01 21.79,4.86 "
    "21.86,4.65 21.93,4.39 22.01,4.07 22.08,3.71 22.16,3.31 22.23,2.88 22.30,2.41 22.38,1.93 22.45,1.42 "
    "22.52,0.91 22.60,0.40 22.67,-0.12 22.74,-0.62 22.82,-1.12 22.89,-1.59 22.97,-2.04 23.04,-2.46 "
    "23.11,-2.85 23.19,-3.20 23.26,-3.51 23.33,-3.78 23.41,-3.99 23.48,-4.16 23.55,-4.28 23.63,-4.34 "
    "23.70,-4.35 23.78,-4.31 23.85,-4.21 23.92,-4.05 24.00,-3.85 24.07,-3.59 24.14,-3.29 24.22,-2.94 "
    "24.29,-2.56 24.36,-2.14 24.44,-1.69 24.51,-1.22 24.58,-0.73 24.66,-0.23 24.73,0.27 24.81,0.77 "
    "24.88,1.27 24.95,1.75 25.03,2.20 25.10,2.63 25.17,3.02 25.25,3.37 25.32,3.68 25.39,3.94 25.47,4.14 "
    "25.54,4.29 25.62,4.38 25.69,4.42 25.76,4.39 25.84,4.30 25.91,4.16 25.98,3.97 26.06,3.72 26.13,3.42 "
    "26.20,3.09 26.28,2.72 26.35,2.31 26.43,1.89 26.50,1.44 26.57,0.99 26.65,0.53 26.72,0.07 26.79,-0.38 "
    "26.87,-0.81 26.94,-1.22 27.01,-1.61 27.09,-1.97 27.16,-2.29 27.23,-2.57 27.31,-2.81 27.38,-3.01 "
    "27.46,-3.16 27.53,-3.27 27.60,-3.33 27.68,-3.35 27.75,-3.32 27.82,-3.25 27.90,-3.14 27.97,-3.00 "
    "28.04,-2.82 28.12,-2.61 28.19,-2.37 28.27,-2.11 28.34,-1.83 28.41,-1.54 28.49,-1.23 28.56,-0.91 "
    "28.63,-0.59 28.71,-0.27 28.78,0.05 28.85,0.36 28.93,0.66 29.00,0.95 29.08,1.21 29.15,1.46 29.22,1.69 "
    "29.30,1.89 29.37,2.06 29.44,2.20 29.52,2.31 29.59,2.39 29.66,2.44 29.74,2.46 29.81,2.44 29.88,2.39 "
    "29.96,2.32 30.03,2.22 30.11,2.09 30.18,1.93 30.25,1.76 30.33,1.56 30.40,1.35 30.47,1.12 30.55,0.88 "
    "30.62,0.64 30.69,0.39 30.77,0.14 30.84,-0.12 30.92,-0.36 30.99,-0.60 31.06,-0.83 31.14,-1.04 "
    "31.21,-1.24 31.28,-1.43 31.36,-1.59 31.43,-1.73 31.50,-1.84 31.58,-1.94 31.65,-2.00 31.73,-2.05 "
    "31.80,-2.06 31.87,-2.05 31.95,-2.02 32.02,-1.96 32.09,-1.87 32.17,-1.76 32.24,-1.64 32.31,-1.49 "
    "32.39,-1.32 32.46,-1.14 32.53,-0.94 32.61,-0.73 32.68,-0.51 32.76,-0.28 32.83,-0.05 32.90,0.18 "
    "32.98,0.41 33.05,0.63 33.12,0.84 33.20,1.05 33.27,1.23 33.34,1.40 33.42,1.55 33.49,1.68 33.57,1.78 "
    "33.64,1.86 33.71,1.92 33.79,1.95 33.86,1.95 33.93,1.93 34.01,1.88 34.08,1.81 34.15,1.72 34.23,1.60 "
    "34.30,1.47 34.38,1.32 34.45,1.15 34.52,0.97 34.60,0.78 34.67,0.59 34.74,0.39 34.82,0.19 34.89,-0.02 "
    "34.96,-0.21 35.04,-0.41 35.11,-0.59 35.18,-0.77 35.26,-0.93 35.33,-1.09 35.41,-1.22 35.48,-1.34 "
    "35.55,-1.45 35.63,-1.53 35.70,-1.60 35.77,-1.64 35.85,-1.67 35.92,-1.67 35.99,-1.66 36.07,-1.62 "
    "36.14,-1.57 36.22,-1.49 36.29,-1.40 36.36,-1.28 36.44,-1.16 36.51,-1.01 36.58,-0.85 36.66,-0.69 "
    "36.73,-0.50 36.80,-0.32 36.88,-0.12 36.95,0.08 37.03,0.28 37.10,0.48 37.17,0.67 37.25,0.86 "
    "37.32,1.04 37.39,1.22 37.47,1.37 37.54,1.52 37.61,1.64 37.69,1.75 37.76,1.83 37.83,1.89 37.91,1.93 "
    "37.98,1.94 38.06,1.92 38.13,1.88 38.20,1.82 38.28,1.73 38.35,1.61 38.42,1.48 38.50,1.32 38.57,1.14 "
    "38.64,0.95 38.72,0.74 38.79,0.53 38.87,0.30 38.94,0.07 39.01,-0.16 39.09,-0.39 39.16,-0.62 "
    "39.23,-0.83 39.31,-1.03 39.38,-1.20 39.45,-1.35 39.53,-1.47 39.60,-1.56 39.68,-1.62 39.75,-1.64 "
    "39.82,-1.63 39.90,-1.59 39.97,-1.52 40.04,-1.42 40.12,-1.30 40.19,-1.17 40.26,-1.02 40.34,-0.87 "
    "40.41,-0.72 40.48,-0.57 40.56,-0.43 40.63,-0.31 40.71,-0.20 40.78,-0.11 40.85,-0.05 40.93,-0.01 "
    "41.00,0.00 "
)


# ------------------------------------------------------------------ pure helpers (tested)

def phrase_bits(phrase):
    """The phrase as bits: 8 per character (Latin-1, ASCII for plain text), most significant first."""
    out = []
    for ch in phrase:
        c = ord(ch) if ord(ch) < 256 else ord("?")
        out.extend((c >> (7 - i)) & 1 for i in range(8))
    return out


def load_phrases(paths=PHRASE_FILES):
    """Phrases from the first of [paths] that has any: one per line, blank lines and # comments skipped."""
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                lines = [l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")]
        except OSError:
            continue
        if lines:
            return lines
    return ["music"]


def read_settings(path=SETTINGS_FILE):
    out = {"title": False, "saver_minutes": SAVER_MINUTES, "progress": "wire", "art_speed": ART_SPEED,
           "render": "native"}
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return out
    for line in text.splitlines():
        k, sep, v = line.partition("=")
        if not sep or line.lstrip().startswith("#"):
            continue
        k, v = k.strip().lower(), v.strip().lower()
        if k == "title":
            out["title"] = v in ("on", "yes", "true", "1")
        elif k == "art_speed":
            try:
                out["art_speed"] = max(0.0, min(60.0, float(v)))
            except ValueError:
                pass
        elif k == "progress" and v in ("wire", "classic"):
            out["progress"] = v
        elif k == "render" and v in ("native", "scaled"):
            out["render"] = v
        elif k == "saver_minutes":
            try:
                out["saver_minutes"] = max(1, min(240, int(v)))
            except ValueError:
                pass
    return out


def fmt_time(seconds):
    seconds = max(0, int(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_hms(text):
    """'0:05:21.000' or '5:21' -> seconds, or None."""
    try:
        parts = [float(p) for p in (text or "").strip().split(":")]
    except ValueError:
        return None
    if not parts or len(parts) > 3:
        return None
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total if total > 0 else None


def hdmi_connected(drm=DRM):
    """True if any HDMI connector reports a screen (the kernel's hot-plug state)."""
    try:
        names = os.listdir(drm)
    except OSError:
        return False
    for n in names:
        if "HDMI" not in n:
            continue
        try:
            with open(os.path.join(drm, n, "status")) as f:
                if f.read().strip() == "connected":
                    return True
        except OSError:
            continue
    return False


DIDL = {"dc": "http://purl.org/dc/elements/1.1/", "upnp": "urn:schemas-upnp-org:metadata-1-0/upnp/",
        "d": "urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"}


def didl_track(xml):
    """The first item of a DIDL-Lite document: {title, artist, album, art, duration, uri}."""
    if not xml or "<" not in xml:
        return {}
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return {}
    item = next((e for e in root if e.tag.split("}")[-1] in ("item", "container")), None)
    if item is None:
        return {}
    t = lambda path: (item.findtext(path, "", DIDL) or "").strip()
    out = {"title": t("dc:title"), "artist": t("upnp:artist") or t("dc:creator"), "album": t("upnp:album"),
           "art": t("upnp:albumArtURI")}
    res = item.find("d:res", DIDL)
    if res is not None:
        out["uri"] = (res.text or "").strip()
        out["duration"] = parse_hms(res.get("duration"))
    return out


# Stream health, from one sample a second: is this stream arriving and playing on time? It is not a
# test of the network as such (no speed test, no pings). Thresholds are first guesses, to tune
# on the Pi 3.
WEAK_DBM = -75           # Wi-Fi signal below this is at risk
OOO_PER_10S = 3          # out-of-order packets on the music connection (the server resending)
AT_RISK_HOLD = 30        # seconds a warning sign keeps the colour yellow
USABLE = {"wl": 0.5, "": 0.94}   # practical share of the link rate (as the app's Headroom band)


def at_risk(s):
    if s.get("playing") and not s.get("smooth", True):
        return True
    sig = s.get("signal")
    if sig is not None and sig < WEAK_DBM:
        return True
    need, link = s.get("need_bps"), s.get("link_mbps")
    if need and link:
        usable = USABLE["wl"] if s.get("iface", "").startswith("wl") else USABLE[""]
        if link * 1e6 * usable < 2 * need:
            return True
    return False


def classify(samples):
    """'good', 'at risk' or 'impacted' from the newest samples (oldest first)."""
    s = list(samples)
    if not s:
        return "good"
    if any(not x.get("link_up", True) for x in s[-3:]):
        return "impacted"
    if sum(1 for x in s[-5:] if x.get("playing") and not x.get("smooth", True)) >= 3:
        return "impacted"
    if sum(x.get("ooo", 0) for x in s[-10:]) >= OOO_PER_10S:
        return "at risk"
    if any(at_risk(x) for x in s[-AT_RISK_HOLD:]):
        return "at risk"
    return "good"


def spotify_event(env):
    """The hook's datagram (from librespot's environment) -> a dict, or None if it carries nothing."""
    ev = env.get("PLAYER_EVENT", "")
    if not ev:
        return None
    out = {"event": ev, "track": env.get("TRACK_ID", "")}
    if ev == "track_changed":
        covers = [c for c in env.get("COVERS", "").split("\n") if c.strip()]
        out.update(name=env.get("NAME", ""), artist=env.get("ARTISTS", "").replace("\n", ", "),
                   album=env.get("ALBUM", ""), cover=covers[0].strip() if covers else "")
        if env.get("DURATION_MS", "").isdigit():
            out["duration"] = int(env["DURATION_MS"]) / 1000
    if env.get("POSITION_MS", "").isdigit():
        out["position"] = int(env["POSITION_MS"]) / 1000
    return out


# ------------------------------------------------------------------ system info (as mucstream_control)

def run(*args, timeout=5):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def default_iface():
    gw = netmon.gateways()
    for iface in ("eth0", "wlan0"):
        if iface in gw:
            return iface, gw[iface]
    return None, None


def address(iface):
    for line in run("ip", "-br", "-4", "addr", "show", "dev", iface or "lo").splitlines():
        parts = line.split()
        if len(parts) >= 3:
            return parts[2].split("/")[0]
    return ""


def wifi_band(iface="wlan0"):
    m = re.search(r"freq:\s*(\d+)", run("iw", "dev", iface, "link"))
    if not m:
        return ""
    f = int(m.group(1))
    return "6 GHz" if f > 5925 else "5 GHz" if f > 4900 else "2.4 GHz"


def system_stats():
    """What the screen saver shows: the app's status page, briefly."""
    st = {"name": socket.gethostname()}
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            st["temperature"] = f"{int(f.read()) / 1000:.0f} °C"
    except (OSError, ValueError):
        pass
    out = run("vcgencmd", "get_throttled")
    if "=" in out:
        bits = int(out.split("=")[1], 16)
        st["power"] = "Undervoltage" if bits & 0x10001 else "OK"
    v = os.statvfs("/")
    st["disk"] = f"{v.f_bavail * v.f_frsize / 2**30:.1f} GB"
    st["software"] = mucstream_buildinfo.read()["version"] or "unknown"
    services = {}
    for name in ("mpd", "upmpdcli", "qobuz-proxy", "raspotify"):
        if run("systemctl", "cat", name):   # installed
            services[name] = run("systemctl", "is-active", name).strip() == "active"
    st["services"] = services
    return st


# ------------------------------------------------------------------ what is playing

def mpd_query(*commands, timeout=1.0):
    """One connection, several commands: [dict per command] ([] if mpd isn't answering)."""
    try:
        with socket.create_connection(("127.0.0.1", 6600), timeout=timeout) as s:
            f = s.makefile("rwb")
            if not f.readline().startswith(b"OK MPD"):
                return []
            f.write("".join(c + "\n" for c in commands).encode())
            f.flush()
            out = []
            for _ in commands:
                d = {}
                for _ in range(200):
                    line = f.readline().decode("utf-8", "replace").rstrip("\n")
                    if not line or line == "OK" or line.startswith("ACK"):
                        break
                    k, _, v = line.partition(": ")
                    d.setdefault(k, v)
                out.append(d)
            return out
    except (OSError, ValueError):
        return []


AVT = "urn:schemas-upnp-org:service:AVTransport:"
OH_INFO = "urn:av-openhome-org:service:Info:"


class Upnp:
    """This streamer's upmpdcli: what it knows about the current track (title, art)."""

    def __init__(self):
        self.urls = {}       # service type prefix -> (control URL, full type)
        self.looked = -1e9

    def find(self):
        if self.urls or time.monotonic() - self.looked < 60:
            return
        self.looked = time.monotonic()
        mine = music.local_addresses()
        for loc, sts in music.ssdp_search("ssdp:all", 2).items():
            if not music.is_local(loc, mine) or loc.startswith("http://127."):
                continue
            if not any(st.startswith((AVT, OH_INFO)) for st in sts):
                continue
            try:
                final, body = music.fetch(loc)
                root = ET.fromstring(body)
            except (OSError, ET.ParseError, ValueError):
                continue
            for svc in root.iter(music.DEV_NS + "service"):
                stype = svc.findtext(music.DEV_NS + "serviceType", "")
                ctl = svc.findtext(music.DEV_NS + "controlURL", "")
                for prefix in (AVT, OH_INFO):
                    if stype.startswith(prefix) and ctl and prefix not in self.urls:
                        self.urls[prefix] = (urllib.parse.urljoin(final, ctl), stype)
        log.info("upmpdcli services: %s", ", ".join(u for u, _ in self.urls.values()) or "none found")

    def track(self, mpd_file):
        """What upmpdcli says about the track mpd plays: prefer the answer whose URI is mpd's."""
        self.find()
        answers = []
        for prefix, action, args, uri_key, meta_key in (
                (AVT, "GetPositionInfo", [("InstanceID", 0)], "TrackURI", "TrackMetaData"),
                (OH_INFO, "Track", [], "Uri", "Metadata")):
            if prefix not in self.urls:
                continue
            url, stype = self.urls[prefix]
            try:
                r = music.soap(url, action, args, timeout=3, service=stype)
            except (OSError, ET.ParseError, ValueError) as e:
                log.info("%s %s: %s", stype, action, e)
                self.urls.pop(prefix, None)   # look again later (upmpdcli restarted, address changed)
                continue
            t = didl_track(r.get(meta_key, ""))
            if t:
                t["uri"] = r.get(uri_key) or t.get("uri", "")
                answers.append(t)
        same = [a for a in answers if a.get("uri") == mpd_file]
        for a in same + answers:
            if a.get("art") or a.get("title"):
                return a
        return {}


class Spotify(threading.Thread):
    """Listens for the Spotify event hook's datagrams on 127.0.0.1:SPOTIFY_PORT."""

    def __init__(self):
        super().__init__(daemon=True, name="spotify")
        self.lock = threading.Lock()
        self.now = {}

    def run(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind(("127.0.0.1", SPOTIFY_PORT))
        except OSError as e:
            log.warning("Spotify events: can't listen on %s: %s", SPOTIFY_PORT, e)
            return
        while True:
            try:
                data, _ = s.recvfrom(16384)
                ev = spotify_event(json.loads(data))
            except (OSError, ValueError, AttributeError):
                continue
            if ev:
                self.apply(ev, time.monotonic())

    def apply(self, ev, at):
        with self.lock:
            n = self.now
            if ev["event"] == "track_changed":
                n.clear()
                n.update({k: v for k, v in ev.items() if k != "event"})
                n.setdefault("state", "play")
            if ev["event"] in ("playing", "started"):
                n["state"] = "play"
            elif ev["event"] == "paused":
                n["state"] = "pause"
            elif ev["event"] in ("stopped", "session_disconnected", "unavailable"):
                n["state"] = "stop"
            if "position" in ev:
                n["position"], n["at"] = ev["position"], at

    def snapshot(self):
        with self.lock:
            n = dict(self.now)
        if n.get("state") == "play" and "at" in n:
            n["position"] = n["position"] + time.monotonic() - n["at"]
        return n


class Player:
    """The current track, from mpd/upmpdcli or Spotify: {state, key, title, artist, art, elapsed,
    duration, format, source}. state is play, pause or stop."""

    def __init__(self):
        self.upnp = Upnp()
        self.spotify = Spotify()
        self.spotify.start()
        self.meta_for = None
        self.meta = {}

    def poll(self):
        r = mpd_query("status", "currentsong")
        st, song = (r + [{}, {}])[:2]
        if st.get("state") in ("play", "pause"):
            key = st.get("songid") or song.get("file", "")
            if key != self.meta_for:
                self.meta_for = key
                self.meta = self.upnp.track(song.get("file", ""))
            try:
                elapsed = float(st.get("elapsed", "0"))
            except ValueError:
                elapsed = 0.0
            try:
                duration = float(st.get("duration", "")) or None
            except ValueError:
                duration = None
            return {"source": "mpd", "state": st["state"], "key": "mpd:" + key, "elapsed": elapsed,
                    "duration": duration or self.meta.get("duration"), "format": st.get("audio", ""),
                    "title": self.meta.get("title") or song.get("Title", ""),
                    "artist": self.meta.get("artist") or song.get("Artist", ""),
                    "art": self.meta.get("art", ""), "kbps": int(st.get("bitrate", "0") or 0)}
        sp = self.spotify.snapshot()
        if sp.get("state") in ("play", "pause"):
            cover = sp.get("cover", "")
            return {"source": "spotify", "state": sp["state"], "key": "spotify:" + sp.get("track", ""),
                    "elapsed": sp.get("position", 0.0), "duration": sp.get("duration"), "format": "",
                    "title": sp.get("name", ""), "artist": sp.get("artist", ""),
                    "art": cover if cover.startswith(SPOTIFY_COVERS) else "", "kbps": 0}
        return {"source": "", "state": "stop", "key": "", "elapsed": 0.0, "duration": None, "format": "",
                "title": "", "artist": "", "art": "", "kbps": 0}


# ------------------------------------------------------------------ stream health

class StreamHealth(threading.Thread):
    """Stream health for the screen, from the control service's sampler (mucstream_netmon), the same
    one the app's Network page uses, so nothing is measured twice. While it runs it holds the
    sampler's local socket open: that connection is its lease. stop() closes it, and the sampler
    stops when no phone or screen is left. The colour comes from the stream itself: playback keeping
    time (mpd), out-of-order packets on the music's connection, and whether the link is up and has
    room for this stream's rate (link rate, Wi-Fi signal)."""

    RETRY = 5

    def __init__(self, path=None):
        super().__init__(daemon=True, name="health")
        self.path = path or netmon.LOCAL_SOCKET
        self.samples = collections.deque(maxlen=60)
        self.state = "good"
        self.figures = {}
        self.running = threading.Event()
        self.stop_flag = False
        self.sock = None
        self.disconnects, self.was_up = 0, None

    def stop(self):
        self.stop_flag = True
        sock, self.sock = self.sock, None
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def feed(self, msg, iface=None):
        """One line from the sampler: {"seq", "audio", "other", "sample"}."""
        entry = msg.get("sample") or {}
        if iface is None:
            iface = default_iface()[0]
        a = entry.get(iface) if iface else None
        mpd = entry.get("_mpd") or [0, 0, 1]
        music = entry.get("_music") or [0, 0]
        playing = self.running.is_set()
        up = bool(a[5]) if a else not iface
        if self.was_up and not up:
            self.disconnects += 1
        self.was_up = up
        kbps = mpd[1] if mpd[0] else 0
        need = kbps * 1000 if kbps else (music[0] * 8 if music[0] else None)
        s = {"playing": playing, "smooth": bool(mpd[2]) if mpd[0] else True, "link_up": up,
             "signal": a[6] if a else None, "iface": iface or "",
             "link_mbps": a[7] if a else None, "need_bps": need if playing else None,
             "ooo": music[1] if playing else 0}
        self.samples.append(s)
        self.state = classify(self.samples)
        self.figures = {"iface": iface or "", "signal": s["signal"], "link": s["link_mbps"],
                        "disconnects": self.disconnects}

    def run(self):
        while not self.stop_flag:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.connect(self.path)
            except OSError:
                sock.close()
                time.sleep(self.RETRY)   # the control service isn't up yet
                continue
            self.sock = sock
            if self.stop_flag:
                self.stop()
                break
            try:
                for line in sock.makefile("r", encoding="utf-8"):
                    try:
                        self.feed(json.loads(line))
                    except (ValueError, TypeError, IndexError, AttributeError):
                        log.warning("bad line from the network sampler")
            except (OSError, ValueError):
                pass
            if not self.stop_flag:
                self.samples.clear()
                time.sleep(self.RETRY)   # the control service restarted


# ------------------------------------------------------------------ drawing

WAVE_DROP = 66                 # the screen logo's wave: its baseline this far below the logo


# The screen logo's burst: the heights of its upward crests.
WAVE_CRESTS = (6.30, 7.37, 6.87, 4.46, 2.68)


WAVE_LEAD = 0.75   # the first crest sits this much further right (icon units), so its rise is gentler


def screen_wave():
    """The screen logo's bits-to-wave line, [(x, y)] in the launcher icon's units (x 0 to 41): the
    icon's bits, then a burst whose upward crests stand at WAVE_CRESTS (the envelope runs straight
    between them), then a fall to a low sustain that runs to the end and fades out there. The rise
    to the first crest is stretched by WAVE_LEAD."""
    pts = [p for p in icon_wave() if p[0] <= 14.5]
    x0, x1, period, sustain = 14.5, 41.0, 3.0, 1.1
    rise = period / 4 + WAVE_LEAD
    at = [rise + k * period for k in range(len(WAVE_CRESTS))]   # where the crests fall
    n = 700
    for i in range(1, n + 1):
        x = x0 + (x1 - x0) * i / n
        u = x - x0
        if u <= at[0]:
            env = WAVE_CRESTS[0]
            phase = math.pi / 2 * u / rise
        else:
            phase = math.pi / 2 + 2 * math.pi * (u - rise) / period
            if u >= at[-1]:
                env = sustain + (WAVE_CRESTS[-1] - sustain) * math.exp(-(u - at[-1]) / 1.5)
            else:
                k = int((u - at[0]) // period)
                f = (u - at[k]) / period
                env = WAVE_CRESTS[k] + (WAVE_CRESTS[k + 1] - WAVE_CRESTS[k]) * f
        env *= min(1.0, (x1 - x) / 2.5)
        pts.append((round(x, 3), round(-env * math.sin(phase), 3)))
    return pts


def icon_wave():
    """The launcher icon's bits-to-wave line as [(x, y)], x from 0 to about 41, y about 0."""
    pts = []
    for p in ICON_WAVE.split():
        x, _, y = p.partition(",")
        try:
            pts.append((float(x), float(y)))
        except ValueError:
            continue
    return pts


def mix(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


_NOISE = [(r.random() - 0.5) * 1.6 for r in [random.Random(7)] for _ in range(1024)]


def faint_noise(x, t):
    """The faint line's wiggle at [x]: fixed along the line and renewed 4 times a second, so it lives
    without shimmering."""
    return _NOISE[(int(x) // 3 + 131 * int(t * 4)) % len(_NOISE)]


def progress_points(bits, frac, t, x0, x1, mid, amp=1.0, health="good", noise_seed=0):
    """The progress line as three polylines in screen units: bits (played), burst, tail.
    [frac] is 0..1; [t] the animation clock in seconds."""
    width = x1 - x0
    p = x0 + width * max(0.0, min(1.0, frac))
    bw = width / max(1, len(bits))
    played = [(x0, mid)]
    i = 0
    x = x0
    while x < p - 1e-6:
        y = mid - BITS_AMP * amp if bits[i % len(bits)] else mid + BITS_AMP * amp
        played += [(x, y), (min(x + bw, p), y)]
        x += bw
        i += 1
    played.append((p, mid))
    rnd = random.Random(int(t * 20) + noise_seed)
    jit = 0.9 if health == "good" else 3.2
    burst, segments = [(p, mid)], []
    ph = t * 9
    d = 0.5
    while d <= BURST_LEN and p + d <= x1:
        env = math.exp(-d / BURST_TAU) * (1 - math.exp(-d / 1.5))
        s = math.sin(d * 0.62 + ph) * 0.75 + math.sin(d * 1.37 - ph * 1.3) * 0.25
        n = (rnd.random() - 0.5) * jit * (1 if health == "good" else env + 0.3)
        pt = (p + d, mid - BURST_AMP * amp * env * s + n)
        if health == "impacted" and int((d + t * 40) / 9) % 3 == 0:
            if len(burst) > 1:
                segments.append(burst)
            burst = []
        else:
            burst.append(pt)
        d += 0.5
    if len(burst) > 1:
        segments.append(burst)
    tail = []
    x = p + BURST_LEN
    while x < x1:
        tail.append((x, mid + faint_noise(x, t)))
        x += 3
    return played, segments, tail


def wire_points(bits, el, dur, t, x0, x1, mid, amp=1.0, health="good", noise_seed=0):
    """The "wire" progress line: the phrase's bits come in at the right end of the bar and stream left,
    crossing it in CRAWL_SECONDS, into the music (the burst) at the playhead, which turns them into
    sound that decays behind it into a faint noisy line. Returns three polylines in screen units:
    bits (between the playhead and the right end), burst, noise (behind the playhead).

    The bits read left to right in phrase order: the train's front carries the phrase's first bit, so
    the whole phrase lies on the bar exactly once when the front reaches the left end."""
    width = x1 - x0
    n = max(1, len(bits))
    bw = width / n
    frac = el / dur if dur else 0.0
    p = x0 + width * max(0.0, min(1.0, frac))
    front = x1 - width * max(0.0, el) / CRAWL_SECONDS     # below x0 once the crawl is done
    ahead = []
    start = max(p, front)
    if start < x1 - 1e-6:
        # Bit j covers front + j*bw .. front + (j+1)*bw.
        x = start
        ahead.append((x, mid))
        while x < x1 - 1e-6:
            nxt = min(x1, front + (math.floor((x - front) / bw + 1e-9) + 1) * bw)
            if nxt <= x + 1e-6:
                nxt = min(x1, x + bw)
            k = int(((x + nxt) / 2 - front) // bw) % n
            y = mid - WIRE_BITS_AMP * amp if bits[k] else mid + WIRE_BITS_AMP * amp
            ahead += [(x, y), (nxt, y)]
            x = nxt
    rnd = random.Random(int(t * 20) + noise_seed)
    jit = 0.9 if health == "good" else 3.2
    burst, segments = [(p, mid)], []
    ph = t * 9
    d = 0.5
    while d <= BURST_LEN and p - d >= x0:
        env = math.exp(-d / BURST_TAU) * (1 - math.exp(-d / 1.5))
        s = math.sin(d * 0.62 - ph) * 0.75 + math.sin(d * 1.37 + ph * 1.3) * 0.25
        nz = (rnd.random() - 0.5) * jit * (1 if health == "good" else env + 0.3)
        pt = (p - d, mid - BURST_AMP * amp * env * s + nz)
        if health == "impacted" and int((d + t * 40) / 9) % 3 == 0:
            if len(burst) > 1:
                segments.append(burst)
            burst = []
        else:
            burst.append(pt)
        d += 0.5
    if len(burst) > 1:
        segments.append(burst)
    noise = []
    x = x0
    while x < p - BURST_LEN:
        noise.append((x, mid + faint_noise(x, t)))
        x += 3
    if noise:
        noise.append((p - BURST_LEN, mid))
    return ahead, segments, noise


def art_position(t, speed=ART_SPEED):
    """Where the art's top-left corner is at [t] seconds, whole pixels (the screen is redrawn only when
    it moves). x runs from W - ART/2 - WRAP up to W - ART/2 and wraps; draw the art at x and x + WRAP."""
    x_lo = W - ART // 2 - WRAP
    x = x_lo + (ART_X - x_lo + speed * t) % WRAP
    lo, hi = BOUNCE_Y
    span = hi - lo
    pos = (ART_Y - lo + BOUNCE_SPEED_Y * t) % (2 * span)
    return math.floor(x), int(lo + (pos if pos <= span else 2 * span - pos))


def idle_offset(t):
    """How far the nothing-playing screen has drifted at [t] seconds, whole pixels: the whole screen
    wanders slowly within +-IDLE_DRIFT, so nothing stays lit in one place (burn-in)."""
    dx, dy = IDLE_DRIFT
    return (int(round(dx * math.sin(2 * math.pi * t / 600))),
            int(round(dy * math.sin(2 * math.pi * t / 860 + 1.0))))


class Screen:
    """Owns pygame and the display while a screen is connected."""

    def __init__(self, health, render="native", size=None):
        """render = native: draw at the display's own size, everything multiplied by k, so the logo,
        lines and text are sharp (the 1280 x 720 picture scaled up looked blocky). render = scaled:
        draw at 1280 x 720 and let SDL scale it, smoothed (less work on a slow Pi). [size] is for tests."""
        import pygame
        import pygame.gfxdraw
        self.pg = pygame
        self.health = health
        os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")
        os.environ.setdefault("SDL_RENDER_SCALE_QUALITY", "linear")   # scaled mode: smooth, not blocks
        pygame.display.init()
        pygame.font.init()
        self.win = None
        if render == "native":
            info = pygame.display.Info()
            dims = size or (info.current_w, info.current_h)
            if dims[0] > 0 and dims[1] > 0:
                self.win = self.open(dims, 0 if size else pygame.FULLSCREEN)
                self.k = dims[1] / H
        if self.win is None:
            try:
                self.win = self.open((W, H), pygame.FULLSCREEN | pygame.SCALED)
                self.k = 1.0
            except pygame.error as e:
                # No GPU scaling: draw at the display's own size, everything multiplied by k.
                log.info("scaled mode unavailable (%s); drawing at the native size", e)
                info = pygame.display.Info()
                self.win = pygame.display.set_mode((info.current_w, info.current_h), pygame.FULLSCREEN)
                self.k = info.current_h / H
        pygame.mouse.set_visible(False)
        self.size = self.win.get_size()
        log.info("screen %dx%d (drawing scale %.2f)", self.size[0], self.size[1], self.k)
        self.fonts = {}
        self.frame = None   # draw_strip's off-screen surface
        self.bits_cache = {}
        self.logo = self.load_logo()
        self.saver_logo = self.load_logo(SAVER_LOGO)
        self.art_logo = self.load_logo(0.6)   # stands in for missing album art
        if self.saver_logo:
            self.saver_logo.set_alpha(205)   # dimmed like the saver's text
        self.wave = screen_wave()
        self.wave_cache = {}
        self.art_for, self.art = None, None
        self.static_key = None
        self.colour = HEALTH_COLOURS["good"]
        self.text_cache = {}

    def open(self, dims, flags):
        try:   # vsync: each frame is shown whole, never half old and half new
            return self.pg.display.set_mode(dims, flags, vsync=1)
        except self.pg.error:
            return self.pg.display.set_mode(dims, flags)

    def close(self):
        self.pg.display.quit()
        self.pg.font.quit()

    # --- basics
    def s(self, v):
        return v * self.k

    def font(self, name, size):
        key = (name, size)
        if key not in self.fonts:
            path = os.path.join(FONTS, name)
            try:
                self.fonts[key] = self.pg.font.Font(path, max(6, int(round(self.s(size)))))
            except (OSError, self.pg.error):
                self.fonts[key] = self.pg.font.Font(None, max(6, int(round(self.s(size * 1.3)))))
        return self.fonts[key]

    def text(self, surf, s, pos, name="inter_500.ttf", size=13, colour=MUTED, anchor="topleft"):
        key = (s, name, size, colour)
        img = self.text_cache.get(key)
        if img is None:
            if len(self.text_cache) > 200:
                self.text_cache.clear()
            img = self.text_cache[key] = self.font(name, size).render(s, True, colour)
        r = img.get_rect(**{anchor: (self.s(pos[0]), self.s(pos[1]))})
        surf.blit(img, r)
        return r

    def load_logo(self, scale=1.0):
        try:
            with open(LOGO, encoding="utf-8") as f:
                svg = f.read()
            w, h = int(self.s(300 * scale)), int(self.s(95 * scale))
            svg = svg.replace("<svg ", f'<svg width="{w}" height="{h}" ', 1)
            return self.pg.image.load(io.BytesIO(svg.encode()), "logo.svg").convert_alpha()
        except (OSError, self.pg.error, ValueError) as e:
            log.info("logo: %s; using text", e)
            return None

    def lines(self, surf, colour, pts, width=1.0):
        """A smooth (antialiased) line [width] design px thick: antialiased 1 px lines side by side,
        offset across both axes so level and upright runs thicken alike."""
        if len(pts) < 2:
            return
        n = max(1, int(round(self.s(width))))
        sp = [(self.s(x), self.s(y)) for x, y in pts]
        for i in range(n):
            o = (i - (n - 1) / 2) * 0.7
            self.pg.draw.aalines(surf, colour, False, [(x + o, y + o) for x, y in sp])

    def dot(self, surf, colour, centre, r):
        x, y, r = int(round(self.s(centre[0]))), int(round(self.s(centre[1]))), max(2, int(round(self.s(r))))
        self.pg.gfxdraw.filled_circle(surf, x, y, r, colour)
        self.pg.gfxdraw.aacircle(surf, x, y, r, colour)

    def smooth_wave(self, colour, scale):
        """The logo's wave, drawn once 4x larger and shrunk smoothly: a clean curve for a still screen."""
        key = (colour, scale, self.k)
        if key not in self.wave_cache:
            ss = 4
            w, h = self.s(300 * scale), self.s(150 * scale)
            surf = self.pg.Surface((int(w * ss) + 8, int(h * ss) + 8), self.pg.SRCALPHA)
            span = 300 * scale / (self.wave[-1][0] or 1)
            pts = [((x * span) * self.k * ss + 4, (75 * scale + y * span) * self.k * ss + 4) for x, y in self.wave]
            self.pg.draw.lines(surf, colour, False, pts, max(1, int(round(1.6 * self.k * ss))))
            self.wave_cache[key] = self.pg.transform.smoothscale(surf, (surf.get_width() // ss,
                                                                        surf.get_height() // ss))
        return self.wave_cache[key]

    # --- art
    def fetch_art(self, url):
        if not url.startswith(("http://", "https://")):
            return None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "mucstream"})
            with urllib.request.urlopen(req, timeout=5) as r:
                data = r.read(MAX_ART_BYTES + 1)
            if len(data) > MAX_ART_BYTES:
                return None
            name = os.path.basename(urllib.parse.urlsplit(url).path) or "art.jpg"
            return self.pg.image.load(io.BytesIO(data), name).convert()
        except (OSError, ValueError, self.pg.error) as e:
            log.info("art %s: %s", url[:120], e)
            return None

    def set_art(self, url):
        if url == self.art_for:
            return
        self.art_for = url
        img = self.fetch_art(url) if url else None
        self.art = None
        if img is None:
            return
        side = int(self.s(ART))
        w, h = img.get_size()
        scale = side / max(w, h)
        self.art = self.pg.transform.smoothscale(img, (max(1, int(w * scale)), max(1, int(h * scale))))

    # --- screens
    def now_playing_background(self, title, pos):
        surf = self.pg.Surface(self.size).convert()
        surf.fill((0, 0, 0))   # black around the art
        y = pos[1]
        for x in (pos[0], pos[0] + WRAP):   # the art, and its copy coming in on the left as it leaves
            if x >= W or x + ART <= 0:
                continue
            if self.art:
                aw, ah = self.art.get_size()
                side = self.s(ART)
                surf.blit(self.art, (self.s(x) + (side - aw) / 2, self.s(y) + (side - ah) / 2))
            else:
                self.pg.draw.rect(surf, (42, 33, 27), (self.s(x), self.s(y), self.s(ART), self.s(ART)))
                # The logo moves with the art.
                self.logo_and_wave(surf, (x + ART / 2, y + ART / 2 - 30), 0.6, logo=self.art_logo)
        if title:
            self.text(surf, title, (W / 2, 630), size=13, colour=MUTED, anchor="midtop")
        return surf

    def logo_and_wave(self, surf, centre, scale=1.0, logo=None, wave=None):
        cx, cy = centre
        logo = logo or (self.logo if scale == 1.0 else None)
        if logo:
            surf.blit(logo, logo.get_rect(midbottom=(self.s(cx), self.s(cy))))
        else:
            self.text(surf, "MUC", (cx, cy), name="inter_600.ttf", size=int(64 * scale), colour=LOGO_RED,
                      anchor="midbottom")
        if self.wave:   # its baseline WAVE_DROP below the logo, the curve's room above and below it
            img = self.smooth_wave(wave or BRASS, scale)
            surf.blit(img, (self.s(cx - 150 * scale) - 1, self.s(cy + (WAVE_DROP - 75) * scale) - 1))

    def idle_background(self, fig, version, fmt):
        surf = self.pg.Surface(self.size).convert()
        surf.fill((0, 0, 0))   # black, like the other screens
        self.logo_and_wave(surf, (W / 2, 230))
        host = socket.gethostname()
        iface = fig.get("iface", "")
        addr = address(iface) if iface else ""
        self.text(surf, f"{host}.local · {addr}" if addr else f"{host}.local", (W / 2, 368), size=15,
                  anchor="midtop")
        sig, link = fig.get("signal"), fig.get("link")
        net = "Not connected" if not iface else "Ethernet" if iface.startswith("eth") else \
            ("Wi-Fi " + wifi_band(iface)).strip()
        cells = [("Network", net, "inter_500.ttf"),
                 ("Signal", f"−{abs(sig)} dBm" if sig is not None else "–", "jetbrains_mono_500.ttf"),
                 ("Link", f"{link} Mb/s" if link else "–", "jetbrains_mono_500.ttf"),
                 ("Disconnects", str(fig.get("disconnects", 0)), "jetbrains_mono_500.ttf"),
                 ("Last format", fmt or "–", "jetbrains_mono_500.ttf")]
        x0, cw, top = 120, 208, 410
        self.pg.draw.line(surf, LINE, (self.s(x0), self.s(top)), (self.s(x0 + 5 * cw), self.s(top)))
        self.pg.draw.line(surf, LINE, (self.s(x0), self.s(top + 92)), (self.s(x0 + 5 * cw), self.s(top + 92)))
        for i, (label, value, font) in enumerate(cells):
            x = x0 + i * cw
            if i:
                self.pg.draw.line(surf, LINE, (self.s(x), self.s(top)), (self.s(x), self.s(top + 92)))
            self.text(surf, label.upper(), (x + 24, top + 22), name="inter_600.ttf", size=11)
            self.text(surf, value, (x + 24, top + 44), name=font, size=22, colour=INK)
        self.text(surf, version, (W - 36, 28), name="jetbrains_mono_500.ttf", size=12, colour=DIM,
                  anchor="topright")
        return surf

    def bits(self, phrase):
        if phrase not in self.bits_cache:
            self.bits_cache[phrase] = phrase_bits(phrase) or [0, 1]
        return self.bits_cache[phrase]

    def draw_strip(self, surf, bg, now, phrase, t, health, playing, style="wire"):
        """Draws the strip off screen, then puts it on [surf] in one blit, so the screen never shows it
        erased or half drawn (that showed as flicker of the line and the times)."""
        top = self.s(STRIP_TOP)
        rect = self.pg.Rect(0, int(top), self.size[0], self.size[1] - int(top))
        if self.frame is None or self.frame.get_size() != bg.get_size():
            self.frame = bg.copy()
        final, surf = surf, self.frame
        surf.blit(bg, rect, rect)
        dur = now.get("duration") or 0
        el = now.get("elapsed", 0.0)
        frac = el / dur if dur else 0.0
        self.colour = mix(self.colour, HEALTH_COLOURS[health], 0.15)
        if style == "classic":
            bits, burst, faint = progress_points(self.bits(phrase), frac, t if playing else 0.0, BAR_X0, BAR_X1,
                                                 BAR_Y, health=health)
        else:
            bits, burst, faint = wire_points(self.bits(phrase), el, dur, t if playing else 0.0, BAR_X0, BAR_X1,
                                             BAR_Y, health=health)
        self.lines(surf, mix(GROUND, BRASS, 0.85), bits, 1.4)
        for seg in burst:
            self.lines(surf, self.colour, seg, 1.6)
        self.lines(surf, mix(GROUND, BRASS, 0.32), faint, 1.0)
        self.text(surf, fmt_time(el), (36, BAR_Y), name="jetbrains_mono_500.ttf", anchor="midleft")
        self.text(surf, "−" + fmt_time(dur - el) if dur else "", (W - 36, BAR_Y), name="jetbrains_mono_500.ttf",
                  anchor="midright")
        final.blit(surf, rect, rect)
        return rect

    def saver(self, stats, t, fmt):
        surf = self.win
        surf.fill((0, 0, 0))
        period = 3600.0
        sx = 120 + 700 * (0.5 + 0.5 * math.sin(2 * math.pi * t / period * 0.9))
        sy = 50 + 200 * (0.5 + 0.5 * math.sin(2 * math.pi * t / period * 1.37 + 1.1))
        soft, label = (184, 178, 167), (142, 137, 127)
        # The MUC logo and its wave drift with the stats, dimmed like them.
        self.logo_and_wave(surf, (sx + 150 * SAVER_LOGO, sy + 64 * SAVER_LOGO), SAVER_LOGO,
                           logo=self.saver_logo, wave=mix((0, 0, 0), BRASS, 0.8))
        sy += 110
        self.text(surf, stats.get("name", ""), (sx + 17, sy), size=20, colour=soft)
        self.dot(surf, (94, 138, 103), (sx + 3, sy + 13), 3.5)
        rows = [("Music", "Not playing"), ("Address", stats.get("address", "")),
                ("Wi-Fi", stats.get("wifi", "")), ("Temperature", stats.get("temperature", "")),
                ("Power", stats.get("power", "")), ("Disk free", stats.get("disk", "")),
                ("Software", stats.get("software", ""))]
        y = sy + 40
        for k, v in rows:
            if not v:
                continue
            self.text(surf, k.upper(), (sx, y + 2), name="inter_600.ttf", size=10, colour=label)
            self.text(surf, v, (sx + 132, y), size=13, colour=soft)
            y += 22
        x = sx
        for name, ok in stats.get("services", {}).items():
            self.dot(surf, (94, 138, 103) if ok else LOGO_RED, (x + 3, y + 16), 3)
            r = self.text(surf, name, (x + 12, y + 9), size=12, colour=label)
            x += (r.width / self.k) + 28


class App:
    def __init__(self):
        self.settings = read_settings()
        self.phrases = load_phrases()
        self.phrase_i = -1
        self.player = Player()
        self.health = None
        self.version = mucstream_buildinfo.read()["version"]
        self.last_format = ""
        self.polled_at = time.monotonic()
        self.shown_el = 0.0

    def elapsed(self, now, playing, clock=time.monotonic):
        """The track position to draw: the player's, read every half second, carried forward by the
        clock in between so the line moves smoothly instead of in half-second jumps. It never steps
        back by a hair when a fresh reading lands a little behind; a real jump (seek, new track) is
        taken at once."""
        el = now.get("elapsed", 0.0) or 0.0
        if playing:
            el += max(0.0, clock() - self.polled_at)
        dur = now.get("duration")
        if dur:
            el = min(el, dur)
        if playing and self.shown_el - 0.5 < el < self.shown_el:
            el = self.shown_el
        self.shown_el = el
        return el

    def run(self):
        while True:
            if not hdmi_connected():
                time.sleep(CHECK_SCREEN)
                continue
            self.settings = read_settings()
            self.phrases = load_phrases()
            self.health = StreamHealth()
            self.health.start()
            screen = None
            try:
                screen = Screen(self.health, self.settings["render"])
                self.loop(screen)
            except Exception:
                log.exception("display stopped")
                time.sleep(CHECK_SCREEN)
            finally:
                self.health.stop()
                if screen:
                    screen.close()

    def loop(self, screen):
        pg = screen.pg
        started = time.monotonic()
        shown_off = None
        idle_since = time.monotonic()
        key, phrase = None, self.phrases[0]
        track_t0 = 0.0
        bg, bg_key = None, None
        now = {"state": "stop"}
        polled = 0.0
        stats, stats_at = {}, -1e9
        checked = time.monotonic()
        clock = pg.time.Clock()
        built = -1e9
        work = 0.0   # seconds a strip frame takes to draw (moving average)
        fps_at, frames = time.monotonic(), 0
        while True:
            t = time.monotonic() - started
            for ev in pg.event.get():
                if ev.type == pg.QUIT:
                    return
            if time.monotonic() - checked > CHECK_SCREEN:
                checked = time.monotonic()
                if not hdmi_connected():
                    log.info("screen unplugged")
                    return
            if time.monotonic() - polled >= 0.5:
                polled = time.monotonic()
                now = self.player.poll()
                self.polled_at = polled
                if now.get("format"):
                    self.last_format = pretty_format(now["format"])
            playing = now["state"] == "play"
            self.health.running.set() if playing else self.health.running.clear()
            if now["state"] in ("play", "pause"):
                if playing:
                    idle_since = time.monotonic()
                if now["key"] != key:
                    key = now["key"]
                    track_t0 = t   # each track's art starts in the middle
                    self.phrase_i = (self.phrase_i + 1) % len(self.phrases)
                    phrase = self.phrases[self.phrase_i]
                    screen.set_art(now.get("art", ""))
            idle = time.monotonic() - idle_since
            if now["state"] == "play" or (now["state"] == "pause" and idle < self.settings["saver_minutes"] * 60):
                pos = art_position(t - track_t0, self.settings["art_speed"])
                title = " · ".join(x for x in (now.get("artist"), now.get("title")) if x) \
                    if self.settings["title"] else ""
                want = ("np", screen.art_for, pos, title)
                el = self.elapsed(now, playing)
                shown = dict(now, elapsed=el)
                t0 = time.monotonic()
                if want != bg_key:
                    # The new background and the strip go up together in one flip: the strip is never
                    # shown erased, so it doesn't blink while the art moves.
                    bg_key, bg = want, screen.now_playing_background(title, pos)
                    screen.win.blit(bg, (0, 0))
                    screen.draw_strip(screen.win, bg, shown, phrase, t, self.health.state, playing,
                                      self.settings["progress"])
                    pg.display.flip()
                else:
                    rect = screen.draw_strip(screen.win, bg, shown, phrase, t, self.health.state, playing,
                                             self.settings["progress"])
                    pg.display.update(rect)
                frames += 1
                work = 0.9 * work + 0.1 * (time.monotonic() - t0)
                fps = max(FPS_MIN, min(FPS_MAX, int(CPU_SHARE / work))) if work else FPS_MAX
                clock.tick(fps if playing else 2)
                if time.monotonic() - fps_at >= 300:   # what the Pi manages, for tuning
                    log.info("strip: %.1f frames/s, %.1f ms a frame", frames / (time.monotonic() - fps_at),
                             work * 1000)
                    fps_at, frames = time.monotonic(), 0
            elif idle < self.settings["saver_minutes"] * 60:
                key = None
                fig = self.health.figures
                want = ("idle", fig.get("iface"), fig.get("signal"), fig.get("link"),
                        fig.get("disconnects"), self.last_format)
                fresh = want != bg_key and (bg_key is None or bg_key[0] != "idle" or time.monotonic() - built > 10)
                if fresh:
                    built = time.monotonic()
                    bg_key, bg = want, screen.idle_background(fig, self.version, self.last_format)
                off = idle_offset(t)
                if fresh or off != shown_off:   # the whole screen drifts a little (burn-in)
                    shown_off = off
                    screen.win.fill((0, 0, 0))
                    screen.win.blit(bg, (screen.s(off[0]), screen.s(off[1])))
                    pg.display.flip()
                clock.tick(1)
            else:
                key, bg_key = None, None
                if time.monotonic() - stats_at > 30:
                    stats_at = time.monotonic()
                    stats = system_stats()
                    fig = self.health.figures
                    stats["address"] = address(fig.get("iface")) if fig.get("iface") else ""
                    if fig.get("signal") is not None:
                        stats["wifi"] = f"−{abs(fig['signal'])} dBm · {fig.get('disconnects', 0)} disconnects"
                screen.saver(stats, t, self.last_format)
                pg.display.flip()
                clock.tick(1)   # the stats drift about a pixel a second: once a second is enough


def pretty_format(audio):
    """mpd's '44100:16:2' -> '16 / 44.1'."""
    parts = audio.split(":")
    if len(parts) < 2:
        return ""
    try:
        k = int(parts[0]) / 1000
    except ValueError:
        return ""
    return f"{parts[1]} / {k:g}"


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    App().run()


if __name__ == "__main__":
    main()
