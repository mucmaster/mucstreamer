#!/usr/bin/env python3
"""MucStream HDMI screen: album art and a progress line while music plays, the streamer's own
detailed screen whenever there is no art to show.

Draws straight to the display through KMS/DRM (SDL's kmsdrm driver, via pygame): no X, Wayland or
browser. It never opens the sound card and adds nothing to the audio path; HDMI audio stays off
(vc4-kms-v3d,noaudio). It runs at idle CPU priority (mucstream-display.service).

With no screen plugged in it only reads /sys/class/drm/*HDMI*/status every few seconds: pygame isn't
started, nothing is drawn, and it holds no lease on the network sampler.

Stream health and the idle screen's figures come from the control service's network sampler
(mucstream_netmon, the one behind the app's Network page) over its local socket: one sampler,
whoever is watching, and no pings. The screen holds a lease on it while a screen is plugged in.

Screens:
- Now playing: the art on black, and under it, as in the app's Now playing, the song, "Artist ·
  Album" and the format ("FLAC 96/24": the codec and what mpd sends the card); along the bottom the
  progress line, time used and time left at the ends. The line ("wire", the default): brass bits that
  spell a phrase in ASCII come in at the right and stream left, crossing it in CRAWL_SECONDS, into the
  burst of "music" at the playhead, which turns them into sound that decays behind it to a faint
  noisy line. (progress = classic: bits behind the playhead, noise ahead.) The burst is green,
  yellow or red with the health of the stream (StreamHealth): is the music arriving and playing
  on time, with a cue beyond colour: it
  jitters when at risk and breaks into gaps when impacted. The art drifts across the screen and
  wraps round (a sixth off one side, it comes in on the other), so nothing stays lit in one place.
  With no album art, or paused for SAVER_MINUTES, a 45 rpm record takes its place, its label printed with
  the live figures (label_lines).
- Nothing to play (stopped): the detailed screen (with idle = record in display.conf, the record instead,
  its label purple, as the web player and the app show it): black, the MUCstreamer logo (with this model's note) with its line transmitting:
  the phrase's bits stream in from the left and flow into the analogue part, whose ripple runs on
  under the logo's own envelope; a glint sweeps across it now and then. Then host and address, then live rows read once a second (LiveStats):
  system (CPU, temperature, memory, uptime, power), network (Wi-Fi signal, or on a cable how busy
  the link is; link rate, disconnects, traffic), music services, audio path, and friends: other
  MUCstreamers answering on the network (one mDNS question every FRIENDS_EVERY seconds). Burn-in:
  the logo (solid red letters and note, which a few dozen pixels of drift can't spread) sweeps slowly from
  one side of the screen to the other and back, its host line with it (logo_x); everything wanders a
  few dozen pixels as well (idle_offset), which is enough for thin text and lines.

Where the track comes from:
- mpd (`status`, `currentsong`): state, elapsed, duration, format. Art and titles for what upmpdcli
  plays (the NAS) come from upmpdcli's own metadata (AVTransport GetPositionInfo, OpenHome
  Info Track: upnp:albumArtURI), found by SSDP on this streamer's addresses.

Settings, all optional:
- /etc/mucstream/display.conf, `key = value` lines: idle = details | record (nothing to play), title = off (no song, artist and format
  lines under the art), saver_minutes = 1 (paused this long, the art gives way to the detailed screen), progress = wire | classic, art_speed = 5 (px a second; 0 holds it still),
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
import signal
import socket
import struct
import subprocess
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import mucstream_buildinfo
import mucstream_identify as identify
import mucstream_music as music
import mucstream_netmon as netmon
import mucstream_text as letters

log = logging.getLogger("mucstream-display")

SHARE = os.environ.get("MUCSTREAM_SHARE", "/usr/share/mucstream")
WWW = os.path.join(SHARE, "www")
FONTS = os.path.join(WWW, "fonts")
# The MUCstreamer logo (MUC, the bits-to-sound line and the model's note), flattened PNGs, by output_kind().
LOGOS = {"spdif": "logo-c-sharp.png", "analog": "logo-c-flat.png", "": "logo.png"}
LOGO_BOX = (380, 181)          # the logo's size on the nothing-playing screen (design px)
# The nothing-playing screen: the logo, the streamer's name and address, then rows of live figures.
IDLE_LOGO_Y, IDLE_HOST_Y = 118, 222
IDLE_ROWS_TOP, IDLE_ROW_H = 262, 70   # the last row ends above the progress line (STRIP_TOP), drift and all
IDLE_X0, IDLE_X1, IDLE_CELL_X, IDLE_CELL_W = 110, 1210, 230, 188
# On the nothing-playing screen the logo's wave transmits: the phrase's bits stream in from the left
# and flow into the analogue part, whose ripple runs on to the right under the logo's own envelope.
# The logo's line, measured from its PNG (1280 px wide): bits from LOGO_BITS[0] to LOGO_BITS[1],
# LOGO_BIT_W wide, LOGO_BIT_AMP either side of the baseline LOGO_MID; then the analogue part, its
# height every 20 px from LOGO_BITS[1] (LOGO_ENV) and where its crests and troughs fall (LOGO_HALVES);
# the stroke is LOGO_STROKE wide. The PNG's own (still) line is taken out and this one drawn instead.
LOGO_MID, LOGO_BITS, LOGO_BIT_W, LOGO_BIT_AMP, LOGO_STROKE = 470.5, (10, 286), 27.6, 41, 8
LOGO_ENV = (6, 25, 32, 38, 47, 61, 71, 90, 122, 128, 129, 129, 78, 77, 45, 30, 25, 19, 26, 48, 51, 91, 100,
            121, 121, 113, 96, 65, 56, 48, 40, 35, 25, 20, 14, 10, 6, 5, 3, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1)
LOGO_HALVES = (306, 326, 345, 366, 388, 412, 436, 463, 490, 520, 552, 586, 622, 658, 693, 726, 757, 786, 816,
               844, 871, 896, 920)
LOGO_END = 1268
# A track with no cover shows a 45 rpm record in the cover's place, its label (our own: the wordmark
# and a small bits-to-wave line) printed with the streamer's figures where a label has its credits.
RECORD_LABEL = 0.6             # the label's radius, of the record's
RECORD_VINYL, RECORD_GROOVE = (14, 14, 15), (24, 24, 25)
LABEL_PAPER, LABEL_INK, LABEL_FAINT = (122, 72, 52), (238, 228, 212), (214, 190, 168)
LABEL_RING = (110, 64, 46)     # the pressing ring
# With nothing to play the record is ours alone: a purple label, MUCstreamer in the logo's red, the rest gold.
IDLE_PAPER, IDLE_INK, IDLE_FAINT = (50, 16, 80), (214, 174, 96), (178, 144, 84)
IDLE_RING, IDLE_MARK = (64, 28, 98), (192, 24, 42)
RECORD_EVERY = 2.0             # seconds between looks at whether the label's figures changed
LABEL_WORDMARK_Y, LABEL_WAVE_Y, LABEL_WAVE_W = -74, -47, 124   # label units (its radius is 100)
# Where the bits meet the analogue part, the analogue line starts at the level of the bit going in
# and eases back to its own ripple over its first LOGO_JOIN px; when the bit going in changes level,
# that start swings to the new level in LOGO_SWING s.
LOGO_JOIN, LOGO_SWING = 30, 0.06
LOGO_WAVE_TOP, LOGO_WAVE_BOTTOM = 330, 610   # the PNG rows the line lives in
LOGO_BRASS = (202, 165, 93)
# The screens say MUCstreamer, not the PNG's large MUC: its letters (PNG rows above LOGO_LETTERING)
# are taken out and the word set in their place in Archivo Black (the MUC lettering's typeface),
# smaller so it stays quiet: capitals WORDMARK_CAP PNG px tall, spaced WORDMARK_TRACK of the size,
# sitting on WORDMARK_BASE (where MUC sat).
WORDMARK, WORDMARK_FONT = "MUCstreamer", "archivo_black.ttf"
WORDMARK_CAP, WORDMARK_TRACK, WORDMARK_BASE, LOGO_LETTERING = 64, 0.06, 167, 186
WORDMARK_CENTRE = 610          # PNG px: over the dip between the line's two big pulses (x ~450, ~760)
NOTE_X0, NOTE_SCALE = 1000, 0.65  # the model's note (and its sharp or flat): PNG px right of NOTE_X0, below
                                 # the lettering; drawn at NOTE_SCALE
NOTE_LEFT = 1150               # PNG px where the note's head starts: the head sits just right of the middle
                               # of the line's flat end (x 1046..1268, middle 1157), unless that would take
NOTE_INSET = 20                # the note past the line's end: it ends NOTE_INSET px before LOGO_END;
NOTE_SHIFT = 44                # then it moves left a little under its head's width (~52 px at NOTE_SCALE)
BIT_RATE = 2.0                 # bits a second into the analogue part
CARRIER_HZ = 1.2               # the analogue ripple, crests a second passing a point
# Now and then a glint sweeps across the logo.
SHIMMER_EVERY, SHIMMER_CROSS, SHIMMER_WIDTH, SHIMMER_ALPHA = 7.0, 2.2, 45, 110
GLINT_STRIP = 4                # design px
IDLE_FPS_MAX = 20
PHRASE_FILES = ["/etc/mucstream/phrases", os.path.join(SHARE, "phrases")]
SETTINGS_FILE = "/etc/mucstream/display.conf"
DRM = "/sys/class/drm"
SAVER_MINUTES = 1
CHECK_SCREEN = 5               # seconds between looks for a screen
# Burn-in: the art drifts to the right and wraps round: when it is a sixth off the right edge it starts
# coming in from the left (a second copy, so for a while both halves show). Up and down it bounces
# slowly. No edge of it stays in one place.
ART_SPEED = 5                  # px per second across (display.conf art_speed); a lap takes WRAP / speed
IDLE_DRIFT = (30, 24)          # px either way that the nothing-playing screen wanders
# Burn-in for the logo: its letters are solid red and wider than any drift, so it sweeps across the
# screen at LOGO_SWEEP_SPEED px a second, its centre from LOGO_SWEEP[0] to LOGO_SWEEP[1] and back.
LOGO_SWEEP, LOGO_SWEEP_SPEED = (240, 1040), 2.4
BOUNCE_Y = (8, 18)             # top edge (the art and its lines stay above the progress line)
BOUNCE_SPEED_Y = 0.12          # px per second, up and down
CRAWL_SECONDS = 6.0            # "wire" progress line: the bits cross the whole bar in this long
MAX_ART_BYTES = 8 * 2**20
# Drawing size: at most 1080 rows, scaled up by the graphics chip on a bigger screen. Measured off the
# Pi (SDL software renderer): a now-playing frame took 12.5 ms of CPU at 3840x2160 and
# 3.7 ms at 1920x1080; the process peaked at 281 MB vs 113 MB. a Pi 5 at 4K measured 34-35% of a core
# and 279 MB at about 33 frames a second.
MAX_DRAW_H = 1080
FPS_MAX, FPS_MIN = 20, 10      # the progress strip's frame rate while playing (20 looked right on a Pi 2) ...
CPU_SHARE = 0.85               # ... lowered on a slow Pi to keep drawing under 85% of one core. The
                               # service runs at the idle CPU priority, so this never takes time from mpd.
SNAP = 0.75                    # s: a position this far off what is shown is a seek, taken at once
FPS_HOLD = 5.0                 # seconds between frame rate changes: a steady rate moves evenly
BURST_SPEED = 14.0             # the burst's ripple, radians a second
BURST_STEP = 0.75              # design px between the burst's points
# The burst is a note: a quick crescendo, a slower diminuendo, a little sustain, then it lets go into
# the quavering line. Like the logo's wave: crests one BURST_PERIOD apart at these shares of
# BURST_AMP (the envelope runs straight between them), the first BURST_LEAD further out so the rise
# is not a jab; after the last crest it eases to BURST_SUSTAIN, holds it, and fades out by BURST_LEN.
BURST_PERIOD = 12.0            # design px
BURST_LEAD = 3.0
BURST_CRESTS = (0.6, 1.0, 0.82, 0.55, 0.34)
BURST_SUSTAIN = 0.16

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

# A light hint of colour on a figure: mostly green, rarely yellow, orange when nearly alarming, red when it
# needs attention. The share is how much of the colour is mixed into the ink (red stronger, as a call).
HINTS = [((127, 191, 142), 0.45), ((232, 197, 71), 0.50), ((236, 136, 64), 0.55), ((214, 52, 64), 0.70)]
# Where each figure turns yellow, orange and red (a higher value is worse). Thresholds are judgement
# calls, except temperature: Raspberry Pi firmware starts throttling at 80 °C.
HINT_STEPS = {"cpu": (60, 80, 95), "temp": (65, 75, 80), "mem": (70, 85, 95), "util": (50, 75, 90),
              "music": (25, 50, 75), "disconnects": (1, 3, 10)}
SIGNAL_STEPS = (-67, -75, -82)   # dBm; lower is worse (-75 is the stream health's "weak")


# On the purple label the ink is gold, so a light mix would not tell yellow from it: the colours are full there.
IDLE_HINTS = [((127, 191, 142), 1), ((255, 232, 64), 1), ((246, 140, 48), 1), ((240, 84, 84), 1)]


def hint(kind, x, ink=INK, hints=HINTS):
    """The ink for figure [x] of [kind], lightly coloured by how it stands; plain [ink] if unknown."""
    if x is None:
        return ink
    if kind == "signal":
        level = sum(x < t for t in SIGNAL_STEPS)
    else:
        level = sum(x >= t for t in HINT_STEPS[kind])
    colour, share = hints[level]
    return tuple(round(i + (c - i) * share) for i, c in zip(ink, colour))

# The progress strip: bar from BAR_X0 to BAR_X1, centred on BAR_Y; times either side.
BAR_X0, BAR_X1, BAR_Y = 106, 1174, 682
STRIP_TOP = 640
BITS_AMP = 4.5
WIRE_BITS_AMP = 3.0            # the "wire" line's bits: a little lower than the classic line's
BURST_LEN, BURST_AMP = 91, 30  # the burst ends BURST_LEN behind the playhead
ART = 540
# Under the art, as in the app's Now playing: the song (Inter 600), "Artist · Album" (muted), then the
# format (brass mono), left-aligned with the art and moving with it. CAPTION_H is the whole block.
# Small and quiet so the cover dominates ; the song a soft white, not INK.
CAPTION_GAP, TITLE_SIZE, SUB_SIZE, FORMAT_SIZE = 14, 17, 13, 10
CAPTION_LINES = (CAPTION_GAP, CAPTION_GAP + 25, CAPTION_GAP + 46)   # each line's top, below the art
CAPTION_H = CAPTION_LINES[2] + 16
TITLE_COLOUR = (196, 191, 183)
ART_X, ART_Y = 8, 14             # where each track's art starts: at the left, all of it showing
WRAP_OFF = 6                   # the art's copy comes in on the left as it is 1/WRAP_OFF off the right
WRAP = W + ART // WRAP_OFF     # the art's lap: its left edge is then at W - ART + ART // WRAP_OFF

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


def phrases_stamp(paths=PHRASE_FILES):
    """What changes when the phrases are edited (the web settings page writes /etc/mucstream/phrases)."""
    out = []
    for p in paths:
        try:
            st = os.stat(p)
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def read_settings(path=SETTINGS_FILE):
    out = {"title": True, "saver_minutes": SAVER_MINUTES, "progress": "wire", "art_speed": ART_SPEED,
           "render": "native", "idle": "details"}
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
        elif k == "idle" and v in ("record", "details"):
            out["idle"] = v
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
        info = (res.get("protocolInfo") or "").split(":")
        out["mime"] = info[2] if len(info) > 2 else ""
    return out


CODECS = (("flac", "FLAC"), ("mpeg", "MP3"), ("mp3", "MP3"), ("wav", "WAV"), ("aiff", "AIFF"), ("l16", "PCM"),
          ("l24", "PCM"), ("dsd", "DSD"), ("dsf", "DSD"), ("dff", "DSD"), ("alac", "ALAC"), ("mp4", "AAC"),
          ("m4a", "AAC"), ("aac", "AAC"), ("ogg", "OGG"), ("vorbis", "OGG"), ("opus", "OPUS"))
LOSSY = {"MP3", "AAC", "OGG", "OPUS"}


def codec_name(mime, uri=""):
    """The app's codec names (PlayerUi.kt quality()): from the media server's MIME type, else from the
    file's extension."""
    m = (mime or "").lower()
    for k, name in CODECS:
        if k in m:
            return name
    if m:
        return m.split("/")[-1].upper()
    ext = os.path.splitext(urllib.parse.urlsplit(uri or "").path)[1].lstrip(".").lower()
    return next((name for k, name in CODECS if k == ext), ext.upper())


def quality(codec, audio, kbps=0):
    """The app's format line: "FLAC 96/24", "MP3 320", from the codec and what mpd sends the sound
    card (its audio, "96000:24:2"), as the app shows while playing."""
    detail = ""
    if codec in LOSSY:
        detail = str(kbps) if kbps else ""
    else:
        parts = (audio or "").split(":")
        try:
            k = int(parts[0]) / 1000
            detail = f"{k:g}/{parts[1]}" if len(parts) > 1 and parts[1].isdigit() else f"{k:g}"
        except ValueError:
            detail = parts[0].upper() if parts[0] else ""   # dsd64 and the like
    return " ".join(x for x in (codec, detail) if x)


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


# ------------------------------------------------------------------ live figures (nothing playing)

LIVE_HISTORY = 300             # seconds of temperature and signal kept for the little trend lines
FRIENDS_EVERY = 30             # seconds between looks for other streamers nearby
FRIEND_TTL = 95                # a streamer counts as nearby this long after it last answered
MDNS = ("224.0.0.251", 5353)


def read_cpu(path="/proc/stat"):
    """(busy, total) jiffies of all CPUs since boot."""
    try:
        with open(path) as f:
            v = [int(x) for x in f.readline().split()[1:]]
    except (OSError, ValueError):
        return None
    idle = v[3] + (v[4] if len(v) > 4 else 0)
    return sum(v) - idle, sum(v)


def cpu_percent(a, b):
    """Share of the CPUs busy between two read_cpu() readings, 0..100 (None if unknown)."""
    if not a or not b or b[1] <= a[1]:
        return None
    return max(0.0, min(100.0, 100.0 * (b[0] - a[0]) / (b[1] - a[1])))


def mem_percent(path="/proc/meminfo"):
    """Share of memory in use (not counting what the kernel can give back), 0..100."""
    m = {}
    try:
        with open(path) as f:
            for line in f:
                k, _, v = line.partition(":")
                m[k] = int(v.split()[0])
        return 100.0 * (m["MemTotal"] - m["MemAvailable"]) / m["MemTotal"]
    except (OSError, ValueError, KeyError, IndexError, ZeroDivisionError):
        return None


def read_uptime(path="/proc/uptime"):
    try:
        with open(path) as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def fmt_uptime(s):
    """3 d 04 h, 5 h 07 m, 12 m."""
    if s is None:
        return "–"
    m = int(s // 60)
    d, h, m = m // 1440, m // 60 % 24, m % 60
    return f"{d} d {h:02d} h" if d else f"{h} h {m:02d} m" if h else f"{m} m"


def fmt_rate(bps):
    """Bytes a second, short: 0 B/s, 830 B/s, 12 kB/s, 1.2 MB/s."""
    if bps is None:
        return "–"
    for unit, size in (("MB/s", 1e6), ("kB/s", 1e3)):
        if bps >= size:
            v = bps / size
            return f"{v:.1f} {unit}" if v < 10 else f"{v:.0f} {unit}"
    return f"{bps:.0f} B/s"


def link_cell(v, hint=hint):
    """The Link cell: the negotiated rate alone tells little, so while music plays it is the music's
    rate over what the link can practically carry (as the app's Music row), and that as a percentage."""
    link, need = v.get("link"), v.get("need")
    if not link:
        return {"caption": "Link", "value": "–"}
    if not need:
        return {"caption": "Link", "value": f"{link} Mb/s"}
    usable = link * (USABLE["wl"] if (v.get("iface") or "").startswith("wl") else USABLE[""])
    use = 100 * need / (usable * 1e6)
    return {"caption": f"Music / link · {use:.1f} %" if use < 10 else f"Music / link · {use:.0f} %",
            "value": f"{need / 1e6:.1f}/{usable:.0f} Mb/s", "colour": hint("music", use)}


def link_use(rx, tx, link_mbps):
    """How busy the link is, 0..100 %: the busier direction against the link rate (a wired link is
    full duplex, so each way has the whole rate)."""
    if rx is None or tx is None or not link_mbps:
        return None
    return min(100.0, 100.0 * max(rx, tx) * 8 / (link_mbps * 1e6))


def link_pieces(link, ink=LABEL_INK):
    """The Link cell as label pieces: its words in the label's [ink], only the percentage coloured."""
    cap, value = link["caption"], link["value"]
    if " · " in cap and link.get("colour"):
        words, use = cap.rsplit(" · ", 1)
        return [(words + " · ", ink, None), (use, link["colour"], None), (" · " + value, ink, None)]
    return [(f"{cap} · {value}", ink, None)]


def label_lines(v, fmt, version, host, idle=False):
    """What the record's label says, laid out as a record label's credits: two blocks either side of
    the hole (the Pi and System; the audio path and the music services), then the name, address, network and link
    under it, and the rest in small print round the rim. A line is [(text, colour or None, dot colour or
    None)]: figures that stand somewhere (CPU, temperature, signal...) get their hint of colour as on the
    detailed screen; None is the label's own ink. [idle]: in the colours of the purple label."""
    ink, alert = (IDLE_INK, IDLE_HINTS[3][0]) if idle else (LABEL_INK, LOGO_RED)

    def tone(kind, x):
        return hint(kind, x, IDLE_INK, IDLE_HINTS) if idle else hint(kind, x)
    iface = v.get("iface") or ""
    temp, sig = v.get("temp"), v.get("signal")
    svc = v.get("services") or {}

    def pct(x):
        return f"{x:.0f} %" if x is not None else "–"

    def state(name):
        st = svc.get(name, "unknown")
        return [(name, None, HEALTH_COLOURS["good"] if st == "active" else alert if st == "failed" else DIM)]
    power = v.get("power")
    left = [[(short_pi(v.get("pi") or "–"), None, None)],
            [("CPU ", None, None), (pct(v.get("cpu")), tone("cpu", v.get("cpu")), None)],
            [(f"{temp:.0f} °C" if temp is not None else "– °C", tone("temp", temp), None)],
            [("Memory ", None, None), (pct(v.get("mem")), tone("mem", v.get("mem")), None)],
            [("Power ", None, None), (power or "–", alert if power == "Undervoltage" else
                                      tone("cpu", 0) if power == "OK" else None, None)]]
    right = [[(fmt or "–", None, None)],
             [({"spdif": "S/PDIF", "analog": "Analogue"}.get(v.get("output") or "", "–"), None, None)],
             [(v.get("card") or "–", None, None)], state("mpd"), state("upmpdcli")]
    if not iface:
        net = [("NOT CONNECTED", None, None)]
    elif iface.startswith("eth"):
        net = [("ETHERNET · ", None, None), (fmt_use(v.get("util")), tone("util", v.get("util")), None)]
    else:
        net = [(("WI-FI " + (v.get("band") or "").upper()).strip(), None, None)]
        if sig is not None:
            net.append((f" · −{abs(sig)} dBm", tone("signal", sig), None))
    link = link_cell(v, tone)
    rim = []
    if v.get("rx") is not None:
        rim.append((f"↓ {fmt_rate(v.get('rx'))}  ↑ {fmt_rate(v.get('tx'))}", None, None))
    d = v.get("disconnects", 0)
    rim.append((f"{d} disconnects", tone("disconnects", d), None))
    if version:
        rim.append((version, None, None))
    sep = ("   ·   ", None, None)
    return {"left": left, "right": right, "title": host.upper(),
            "sub": "(" + " · ".join(x for x in (f"{host}.local", v.get("address") or "") if x) + ")",
            "net": net, "link": link_pieces(link, ink),
            "rim": [x for i, r in enumerate(rim) for x in ((sep, r) if i else (r,))]}


def fmt_use(p):
    if p is None:
        return "–"
    return f"{p:.0f} %" if p >= 10 else f"{p:.1f} %" if p >= 0.1 else "< 0.1 %"


def net_bytes(iface, root="/sys/class/net"):
    """(received, sent) bytes on [iface] since it came up."""
    try:
        out = []
        for k in ("rx_bytes", "tx_bytes"):
            with open(os.path.join(root, iface, "statistics", k)) as f:
                out.append(int(f.read()))
        return tuple(out)
    except (OSError, ValueError, TypeError):
        return None


def sound_card(hat_dir="/proc/device-tree/hat", cards="/proc/asound/cards"):
    """The sound card's name: the board's ID chip ("HiFiBerry Digi2 Pro") if the firmware read one,
    else ALSA's first card ("snd_rpi_hifiberry_digi")."""
    try:
        with open(os.path.join(hat_dir, "vendor")) as f:
            vendor = f.read().strip("\0 \n")
        with open(os.path.join(hat_dir, "product")) as f:
            product = f.read().strip("\0 \n")
        if product:
            v = "HiFiBerry" if "hifiberry" in vendor.lower() else vendor
            return f"{v} {product}".strip()
    except OSError:
        pass
    try:
        with open(cards) as f:
            lines = f.read().splitlines()
        for i, line in enumerate(lines):
            if re.match(r"\s*\d+\s+\[", line) and i + 1 < len(lines):
                return lines[i + 1].strip() or line.split(":", 1)[-1].strip()
    except OSError:
        pass
    return ""


def pi_model(path="/proc/device-tree/model"):
    """The Pi, from the firmware: "Raspberry Pi 5 Model B Rev 1.0" -> "Raspberry Pi 5",
    "Raspberry Pi 3 Model B Plus Rev 1.3" -> "Raspberry Pi 3 B+"; "" if it can't be read."""
    try:
        with open(path) as f:
            name = f.read().strip("\0 \n")
    except OSError:
        return ""
    name = re.sub(r"\s+Rev\s.*$", "", name)
    # Only the 3 comes as both B and B+; the others are known by their number.
    plus = re.sub(r"^(Raspberry Pi \d) Model ([AB]) Plus$", r"\1 \2+", name)
    return plus if plus != name else re.sub(r"^(Raspberry Pi \d) Model B$", r"\1", name)


def short_pi(name):
    """The Pi's name for the record's label, where a line is short: "Raspberry Pi 5", "Pi 3 B+", "Pi Zero 2 W"."""
    return name if len(name) <= 14 else name.replace("Raspberry ", "", 1)


def services_state(names):
    """{name: "active" | "inactive" | "failed" | ...} from one systemctl call."""
    out = run("systemctl", "is-active", *names).split()
    return {n: (out[i] if i < len(out) else "unknown") for i, n in enumerate(names)}


def dns_name(data, i):
    """A (possibly compressed) DNS name at [i]: (labels, offset after it)."""
    labels, end, hops = [], None, 0
    while i < len(data):
        n = data[i]
        if n & 0xC0 == 0xC0:
            if end is None:
                end = i + 2
            i = ((n & 0x3F) << 8) | data[i + 1]
            hops += 1
            if hops > 20:
                raise ValueError("name loop")
            continue
        if n == 0:
            return labels, (end if end is not None else i + 1)
        labels.append(data[i + 1:i + 1 + n].decode("utf-8", "replace"))
        i += 1 + n
    raise ValueError("name runs off the end")


def mdns_query_packet(service="_mucstream._tcp.local"):
    q = b"".join(bytes([len(p)]) + p.encode() for p in service.split(".")) + b"\0"
    return struct.pack("!6H", 0, 0, 1, 0, 0, 0) + q + struct.pack("!2H", 12, 1)   # PTR, IN


def mdns_instances(packet, service="_mucstream._tcp.local"):
    """The instance names (first labels) in the PTR answers for [service] in an mDNS reply."""
    want = service.lower().split(".")
    try:
        _, flags, qd, an, ns, ar = struct.unpack("!6H", packet[:12])
        i = 12
        for _ in range(qd):
            _, i = dns_name(packet, i)
            i += 4
        found = []
        for _ in range(an + ns + ar):
            name, i = dns_name(packet, i)
            rtype, _, _, rdlen = struct.unpack("!HHIH", packet[i:i + 10])
            i += 10
            if rtype == 12 and [x.lower() for x in name] == want:
                target, _ = dns_name(packet, i)
                if target:
                    found.append(target[0])
            i += rdlen
        return found
    except (ValueError, struct.error, IndexError):
        return []


def find_friends(timeout=1.5, service="_mucstream._tcp.local"):
    """Other MUCstreamers answering on the local network: one mDNS question, sent from an ordinary
    port, so avahi on each streamer answers straight back to us ("legacy unicast")."""
    found = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            s.settimeout(0.3)
            s.sendto(mdns_query_packet(service), MDNS)
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                try:
                    data, _ = s.recvfrom(9000)
                except socket.timeout:
                    continue
                found.update(mdns_instances(data, service))
    except OSError as e:
        log.info("looking for other streamers: %s", e)
    return found


class LiveStats:
    """The nothing-playing screen's figures, read once a second while it shows. Slow or costly ones
    (processes, the network) are read less often; other streamers are looked for in the background
    ([friends] None: not at all)."""

    def __init__(self, clock=time.monotonic, friends=find_friends):
        self.clock = clock
        self.find = friends
        self.cpu_prev = read_cpu()
        self.net_prev = None   # (iface, bytes, at)
        self.temps = collections.deque(maxlen=LIVE_HISTORY)
        self.signals = collections.deque(maxlen=LIVE_HISTORY)
        self.utils = collections.deque(maxlen=LIVE_HISTORY)
        self.slow = {}         # name: (at, value)
        self.seen = {}         # friend: last answered (clock)
        self.wanted = 0.0
        self.lock = threading.Lock()
        self.thread = None
        self.v = {}
        self.sampler = None    # the background reader behind latest()
        self.asked = -1e9      # when latest() was last called (clock)
        self.fig = {}
        self.ready = None      # the newest figures from the background reader

    def every(self, name, seconds, fn):
        at, value = self.slow.get(name, (None, None))
        if at is None or self.clock() - at >= seconds:
            value = fn()
            self.slow[name] = (self.clock(), value)
        return value

    def friends(self):
        """Names of the other streamers heard from lately (starts looking on first call)."""
        self.wanted = self.clock()
        if self.thread is None:
            self.thread = threading.Thread(target=self.look, daemon=True, name="friends")
            self.thread.start()
        me = socket.gethostname().lower()
        with self.lock:
            return sorted(n for n, at in self.seen.items() if self.clock() - at < FRIEND_TTL and n.lower() != me)

    def latest(self, fig):
        """The newest figures, read in the background once a second while the screen keeps asking, so
        the slow reads (systemctl, vcgencmd, ip, iw start processes) never hold up a frame: a frame that
        waits on them shows as a jerk in the logo's moving line. The first call reads them here."""
        self.asked, self.fig = self.clock(), fig
        if self.ready is None:
            self.ready = self.sample(fig)
        if self.sampler is None or not self.sampler.is_alive():
            self.sampler = threading.Thread(target=self.keep_reading, daemon=True, name="figures")
            self.sampler.start()
        return self.ready

    def keep_reading(self):
        while self.clock() - self.asked < 3:   # stops once the screen stops asking (art, or unplugged)
            time.sleep(1)
            self.ready = self.sample(self.fig)
        self.ready = None   # stale by the time it is asked again: read afresh then

    def look(self):
        while True:
            if self.clock() - self.wanted < 2 * FRIENDS_EVERY:   # only while the screen shows them
                names = self.find()
                with self.lock:
                    for n in names:
                        self.seen[n] = self.clock()
            time.sleep(FRIENDS_EVERY)

    def sample(self, fig, friends=True):
        """Reads everything due; returns the figures as a dict. [friends]: look for other streamers too."""
        cpu = read_cpu()
        v = {"cpu": cpu_percent(self.cpu_prev, cpu)}
        self.cpu_prev = cpu
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                v["temp"] = int(f.read()) / 1000
        except (OSError, ValueError):
            v["temp"] = None
        if v["temp"] is not None:
            self.temps.append(v["temp"])
        v["mem"] = mem_percent()
        v["uptime"] = read_uptime()

        def power():
            out = run("vcgencmd", "get_throttled")
            if "=" not in out:
                return None
            return "Undervoltage" if int(out.split("=")[1], 16) & 0x10001 else "OK"
        v["power"] = self.every("power", 10, power)

        iface = fig.get("iface") or ""
        v["iface"] = iface
        v["signal"] = fig.get("signal")
        if v["signal"] is not None:
            self.signals.append(v["signal"])
        v["link"] = fig.get("link")
        v["need"] = fig.get("need")   # b/s the music is taking while it plays
        v["disconnects"] = fig.get("disconnects", 0)
        v["address"] = self.every("address:" + iface, 10, lambda: address(iface) if iface else "")
        v["band"] = self.every("band:" + iface, 30, lambda: wifi_band(iface) if iface.startswith("wl") else "")
        now, b = self.clock(), net_bytes(iface) if iface else None
        v["rx"] = v["tx"] = None
        if b and self.net_prev and self.net_prev[0] == iface and now > self.net_prev[2]:
            dt = now - self.net_prev[2]
            v["rx"], v["tx"] = (max(0, b[0] - self.net_prev[1][0]) / dt, max(0, b[1] - self.net_prev[1][1]) / dt)
        self.net_prev = (iface, b, now) if b else None
        v["util"] = link_use(v["rx"], v["tx"], v["link"])
        if v["util"] is not None:
            self.utils.append(v["util"])

        v["services"] = self.every("services", 5, lambda: services_state(["mpd", "upmpdcli"]))
        v["output"] = self.every("output", 300, music.output_kind)
        v["card"] = self.every("card", 300, sound_card)
        v["pi"] = self.every("pi", 300, pi_model)
        v["friends"] = self.friends() if friends and self.find else []
        v["temps"], v["signals"], v["utils"] = list(self.temps), list(self.signals), list(self.utils)
        self.v = v
        return v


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


FLAC_HEAD = 256 * 1024         # first read of a FLAC file when looking for its embedded cover
PICTURE_TYPES = {3: 0, 0: 2}   # front cover first, then any other kind, "other" (0) last


def flac_picture(head):
    """The cover embedded in a FLAC file, from the first bytes of the file [head].
    Returns (mime, image bytes), or None when there is no picture, or an int: how many bytes from the
    start of the file are needed to read on (the metadata runs past [head])."""
    if head[:4] != b"fLaC":
        return None
    best, i = None, 4
    while True:
        if i + 4 > len(head):
            return i + 4
        kind, size = head[i] & 0x7F, int.from_bytes(head[i + 1:i + 4], "big")
        start, end = i + 4, i + 4 + size
        if kind == 6:
            if end > len(head):
                return end
            pic = _picture_block(head[start:end])
            if pic and (best is None or pic[0] < best[0]):
                best = pic
                if pic[0] == 0:   # the front cover: no need to read further
                    return best[1:]
        if head[i] & 0x80 or kind == 127:
            return best[1:] if best else None
        i = end


def _picture_block(b):
    """(rank, mime, data) from a FLAC PICTURE block's body; None if malformed."""
    try:
        u32 = lambda o: int.from_bytes(b[o:o + 4], "big")
        ptype, mlen = u32(0), u32(4)
        mime = b[8:8 + mlen].decode("ascii", "replace").lower()
        o = 8 + mlen
        o += 4 + u32(o)          # description
        o += 16                  # width, height, depth, colours
        dlen = u32(o)
        data = b[o + 4:o + 4 + dlen]
    except (IndexError, ValueError):
        return None
    if len(data) != dlen or not dlen or mime == "-->":   # "-->" is a link, not an image
        return None
    return PICTURE_TYPES.get(ptype, 1), mime, data


def embedded_art_source(uri, mine=()):
    """[uri] if it is a FLAC file another machine serves over HTTP (a NAS: MiniDLNA serves
    /MediaItems/123.flac), else "". The streamer's own URLs (through upmpdcli) are left
    alone: reading them would start another stream."""
    u = urllib.parse.urlsplit(uri or "")
    if u.scheme != "http" or not u.path.lower().endswith(".flac"):
        return ""
    host = (u.hostname or "").lower()
    if host in ("localhost", "") or host.startswith("127.") or host in mine:
        return ""
    return uri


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


class Player:
    """The current track, from mpd/upmpdcli: {state, key, title, artist, art, elapsed,
    duration, format, source}. state is play, pause or stop."""

    def __init__(self):
        self.upnp = Upnp()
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
                    "album": self.meta.get("album") or song.get("Album", ""),
                    "codec": codec_name(self.meta.get("mime", ""), song.get("file", "")),
                    "art": self.meta.get("art", ""), "uri": song.get("file", ""),
                    "kbps": int(st.get("bitrate", "0") or 0)}
        return {"source": "", "state": "stop", "key": "", "elapsed": 0.0, "duration": None, "format": "",
                "title": "", "artist": "", "album": "", "codec": "", "art": "", "uri": "", "kbps": 0}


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
                        "need": s["need_bps"], "disconnects": self.disconnects}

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

def mix(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


_NOISE = [(r.random() - 0.5) * 1.6 for r in [random.Random(7)] for _ in range(1024)]


def burst_envelope(d):
    """The burst's loudness [d] design px behind the playhead, 0..1 (see BURST_CRESTS)."""
    rise = BURST_PERIOD / 4 + BURST_LEAD
    at = [rise + k * BURST_PERIOD for k in range(len(BURST_CRESTS))]
    fade = BURST_PERIOD   # the last stretch, where the sustain lets go
    if d <= 0:
        return 0.0
    if d < at[0]:   # crescendo: up to the first crest along a quarter sine, no corner at the start
        return BURST_CRESTS[0] * math.sin(math.pi / 2 * d / at[0])
    if d < at[-1]:
        k = int((d - at[0]) // BURST_PERIOD)
        f = (d - at[k]) / BURST_PERIOD
        return BURST_CRESTS[k] + (BURST_CRESTS[k + 1] - BURST_CRESTS[k]) * f
    env = BURST_SUSTAIN + (BURST_CRESTS[-1] - BURST_SUSTAIN) * math.exp(-(d - at[-1]) / 4)
    if d > BURST_LEN - fade:
        env *= max(0.0, (BURST_LEN - d) / fade)
    return env


def burst_phase(d):
    """The ripple's phase [d] design px behind the playhead: a quarter turn over the stretched rise
    to the first crest, then a full turn every BURST_PERIOD."""
    rise = BURST_PERIOD / 4 + BURST_LEAD
    if d < rise:
        return math.pi / 2 * d / rise
    return math.pi / 2 + 2 * math.pi * (d - rise) / BURST_PERIOD


# The burst's shape along its length, worked out once: (distance, envelope, sin and cos of its phase).
_BURST = [(d, burst_envelope(d), math.sin(burst_phase(d)), math.cos(burst_phase(d)))
          for d in [BURST_STEP * (i + 1) for i in range(int(BURST_LEN / BURST_STEP))]]


def faint_noise(x, t):
    """The faint line's wiggle at [x]: fixed along the line and renewed 4 times a second, so it lives
    without shimmering."""
    return _NOISE[(int(x) // 3 + 131 * int(t * 4)) % len(_NOISE)]


def burst_line(p, way, t, end, mid, amp=1.0, health="good", noise_seed=0, inward=False):
    """The burst of "music" at the playhead [p], running [way] (1 right, -1 left) as far as [end]:
    a ripple that travels under a fixed envelope (burst_envelope), away from the playhead, or towards
    it when [inward], plus a little jitter on its quiet end (more, and all along, when the stream is
    at risk), broken into dashes when it is impacted. Returns its polylines. The shape is worked out
    once (_BURST); a frame only turns the phase."""
    ph = (1 if inward else -1) * way * t * BURST_SPEED
    s1, c1 = math.sin(ph), math.cos(ph)
    jit = 0.6 if health == "good" else 3.2
    k = int(t * 30) * 97 + noise_seed * 131      # the jitter changes every frame at 30 frames a second
    gappy = health == "impacted"
    burst, segments = [(p, mid)], []
    for i, (d, env, sa, ca) in enumerate(_BURST):
        x = p + way * d
        if (x - end) * way > 0:
            break
        s = sa * c1 - ca * s1   # sin(phase - ph), from the sum of angles
        # Good: the jitter lives on the quiet end only, so the crests stay round.
        nz = _NOISE[(i + k) % len(_NOISE)] / 1.6 * jit * ((1 - env) ** 2 if health == "good" else env + 0.3)
        if gappy and int((d + t * 40) / 9) % 3 == 0:
            if len(burst) > 1:
                segments.append(burst)
            burst = []
        else:
            burst.append((x, mid - BURST_AMP * amp * env * s + nz))
    if len(burst) > 1:
        segments.append(burst)
    return segments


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
    segments = burst_line(p, 1, t, x1, mid, amp, health, noise_seed)
    tail = []
    x = p + BURST_LEN
    while x < x1:
        tail.append((x, mid + faint_noise(x, t)))
        x += 3
    return played, segments, tail


def wire_points(bits, el, dur, t, x0, x1, mid, amp=1.0, health="good", noise_seed=0, crawl=None):
    """The "wire" progress line: the phrase's bits come in at the right end of the bar and stream left,
    crossing it in CRAWL_SECONDS, into the music (the burst) at the playhead, which turns them into
    sound that decays behind it into a faint noisy line. Returns three polylines in screen units:
    bits (between the playhead and the right end), burst, noise (behind the playhead).

    The bits read left to right in phrase order: the train's front carries the phrase's first bit, so
    the whole phrase lies on the bar exactly once when the front reaches the left end.

    [crawl]: the seconds the bits have streamed (the track position unless paused: while paused they
    keep streaming into the playhead, and the burst keeps sounding there, while the playhead stays)."""
    width = x1 - x0
    n = max(1, len(bits))
    bw = width / n
    frac = el / dur if dur else 0.0
    p = x0 + width * max(0.0, min(1.0, frac))
    front = x1 - width * max(0.0, el if crawl is None else crawl) / CRAWL_SECONDS   # below x0 once crawled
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
    # The sound runs left to right, headlong into the bits coming the other way.
    segments = burst_line(p, -1, t, x0, mid, amp, health, noise_seed, inward=True)
    noise = []
    x = x0
    while x < p - BURST_LEN:
        noise.append((x, mid + faint_noise(x, t)))
        x += 3
    if noise:
        noise.append((p - BURST_LEN, mid))
    return ahead, segments, noise


def logo_phase(x):
    """The logo's analogue ripple's phase at PNG x: half a turn between each of its crests and
    troughs (LOGO_HALVES), so the ripple keeps the logo's own spacing as it runs."""
    h = LOGO_HALVES
    if x <= h[0]:
        return math.pi * (x - h[0]) / (h[1] - h[0])
    for i in range(len(h) - 1):
        if x <= h[i + 1]:
            return math.pi * (i + (x - h[i]) / (h[i + 1] - h[i]))
    return math.pi * (len(h) - 1 + (x - h[-1]) / (h[-1] - h[-2]))


def frame_rate(work):
    """Frames a second for a strip frame that takes [work] seconds: within CPU_SHARE of one core, and
    a whole fraction of a 60 Hz refresh (30, 20, 15, 12, 10) so every frame stays up equally long."""
    for fps in (30, 20, 15, 12, 10):
        if fps <= FPS_MAX and (not work or fps * work <= CPU_SHARE):
            return fps
    return FPS_MIN


def art_position(t, speed=ART_SPEED):
    """Where the art's top-left corner is at [t] seconds, whole pixels (the screen is redrawn only when
    it moves). x runs from W - ART + ART/WRAP_OFF - WRAP (= -ART) up to W - ART + ART/WRAP_OFF (the art
    1/WRAP_OFF off the right) and wraps; draw the art at x and x + WRAP."""
    x_lo = W - ART + ART // WRAP_OFF - WRAP
    x = x_lo + (ART_X - x_lo + speed * t) % WRAP
    lo, hi = BOUNCE_Y
    span = hi - lo
    pos = (ART_Y - lo + BOUNCE_SPEED_Y * t) % (2 * span)
    return math.floor(x), int(lo + (pos if pos <= span else 2 * span - pos))


def set_wordmark(pg, img, cap=WORDMARK_CAP, fonts=None):
    """Replaces the logo PNG's lettering with MUCstreamer (see WORDMARK), centred over the dip between the
    line's two pulses (WORDMARK_CENTRE), in the PNG's own
    pixels: [img] is the 1280-px-wide logo, [cap] the capitals' height. Also used by
    tools/logo-wordmark.py, which bakes it (larger, for the web pages) into www/logo*.png."""
    iw = img.get_width()
    img.fill((0, 0, 0, 0), pg.Rect(0, 0, iw, LOGO_LETTERING))
    path = os.path.join(fonts or FONTS, WORDMARK_FONT)
    probe = pg.font.Font(path, 100)
    size = max(8, round(100 * cap / probe.metrics("M")[0][3]))
    font = pg.font.Font(path, size)
    glyphs = [font.render(c, True, LOGO_RED) for c in WORDMARK]
    gap = WORDMARK_TRACK * size
    x = WORDMARK_CENTRE - (sum(g.get_width() for g in glyphs) + gap * (len(glyphs) - 1)) / 2
    for g in glyphs:
        img.blit(g, (round(x), WORDMARK_BASE - font.get_ascent()))
        x += g.get_width() + gap


def shrink_note(pg, img, scale=NOTE_SCALE):
    """Draws the logo PNG's note (and its sharp or flat) at [scale], in proportion with the smaller
    wordmark, its head just right of the middle of the line's flat end (NOTE_LEFT), at the same height.
    Call after the brass line is taken out, so only the red note is left there."""
    iw, ih = img.get_size()
    area = pg.Rect(NOTE_X0, LOGO_LETTERING, iw - NOTE_X0, ih - LOGO_LETTERING)
    box = pg.mask.from_surface(img.subsurface(area), 8).get_bounding_rects()
    if not box or scale == 1:
        return
    box = box[0].unionall(box[1:]).move(area.topleft)
    note = img.subsurface(box).copy()
    img.fill((0, 0, 0, 0), box)
    small = pg.transform.smoothscale(note, (max(1, round(box.w * scale)), max(1, round(box.h * scale))))
    left = min(NOTE_LEFT, LOGO_END - NOTE_INSET - small.get_width()) - NOTE_SHIFT   # never past the line's end
    img.blit(small, small.get_rect(bottomleft=(left, box.bottom)))


def logo_x(t, speed=LOGO_SWEEP_SPEED):
    """Where the logo's centre is across the screen at [t] seconds (design px): it starts in the middle
    and sweeps evenly between LOGO_SWEEP's ends (a lap of 2 x 800 px takes about 11 minutes), so each
    red pixel is lit for only part of the time (burn-in)."""
    lo, hi = LOGO_SWEEP
    span = hi - lo
    pos = (W / 2 - lo + speed * t) % (2 * span)
    return lo + (pos if pos <= span else 2 * span - pos)


def idle_offset(t):
    """How far the nothing-playing screen has drifted at [t] seconds, whole pixels: the whole screen
    wanders slowly within +-IDLE_DRIFT, so nothing stays lit in one place (burn-in)."""
    dx, dy = IDLE_DRIFT
    return (int(round(dx * math.sin(2 * math.pi * t / 600))),
            int(round(dy * math.sin(2 * math.pi * t / 860 + 1.0))))


class Screen:
    """Owns pygame and the display while a screen is connected."""

    def __init__(self, health, render="native", size=None, gpu=None):
        """render = native: draw at the display's own size, everything multiplied by k, so the logo,
        lines and text are sharp (the 1280 x 720 picture scaled up looked blocky). render = scaled:
        draw at 1280 x 720 and let SDL scale it, smoothed (less work on a slow Pi). [size] is for tests.

        Native drawing goes through the graphics chip (gpu, the default on a real screen): the album
        art is handed to it once a track and moved there, and each frame sends it only the progress
        strip. Sending the whole 1080p picture every frame (SDL's window surface does, even for
        display.update(rect)) held a Pi 2 to about 7 frames a second. If the chip's renderer can't be
        opened, whole frames are sent as before."""
        import pygame
        import pygame.gfxdraw
        self.pg = pygame
        self.health = health
        os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")
        # SDL would turn systemd's SIGTERM into a Quit event; main()'s handler deals with it instead.
        os.environ.setdefault("SDL_NO_SIGNAL_HANDLERS", "1")
        os.environ.setdefault("SDL_RENDER_SCALE_QUALITY", "linear")   # scaled mode: smooth, not blocks
        pygame.display.init()
        pygame.font.init()
        self.win = None
        self.gpu = None
        self.fmt = pygame.Surface((1, 1), 0, 32)   # the pixel format of everything drawn off screen
        if gpu is None:
            gpu = render == "native" and size is None
        if gpu and render == "native":
            try:
                self.open_gpu(size)
            except Exception as e:   # noqa: BLE001 - whole frames will do
                log.info("drawing through the graphics chip unavailable (%s); sending whole frames", e)
                self.gpu, self.win = None, None
        if self.win is None and render == "native":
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
        self.logo_red, self.logo_png_w = self.load_logo_red()
        self.logo_wave_surf = None
        self.art_for, self.art = None, None
        self.record_for, self.record_base = None, {}   # the no-cover record: its label's lines; the discs
        self.record_idle = False   # the purple one (nothing to play)
        self.label_wave_surf = self.label_ink_surf = self.label_wave_tex = None
        self.cover = None   # (art, art_for): a track's cover, kept while the record stands in for it
        self.static_key = None
        self.full_tex = self.bg_tex = self.strip_tex = None
        self.logo_tex = self.wave_tex = None
        self.idle_cache = {}   # part name: (what it shows, position, surface, texture)
        self.art_tex, self.art_tex_for = None, False
        self.caption, self.card, self.card_for = ("", "", ""), None, None   # see art_card()
        self.black = None   # the detailed screen's background, for draw_strip
        self.colour = HEALTH_COLOURS["good"]
        self.text_cache = {}

    def open_gpu(self, size):
        from pygame._sdl2.video import Renderer, Texture, Window
        if size:
            win = Window("MUCstreamer", size=size, hidden=True)
        else:
            win = Window("MUCstreamer", fullscreen_desktop=True)
        try:
            # vsync: present() waits for the screen's refresh, so each frame is shown whole and frames
            # come at an even pace.
            self.gpu = Renderer(win, vsync=True)
        except Exception:
            win.destroy()
            raise
        self.window, self.Texture = win, Texture
        w, h = win.size
        if h > MAX_DRAW_H:
            # A 4K screen: draw at 1080p and let the chip scale it up. Drawing and sending 4K cost
            # about 3x the CPU and 2.5x the memory (see MAX_DRAW_H) for no detail you can see at a
            # couch's distance on text this size.
            w, h = round(w * MAX_DRAW_H / h), MAX_DRAW_H
            self.gpu.logical_size = (w, h)
        self.win = self.pg.Surface((w, h), 0, 32)   # everything is drawn here, off screen
        self.k = h / H

    def open(self, dims, flags):
        try:   # vsync: each frame is shown whole, never half old and half new
            return self.pg.display.set_mode(dims, flags, vsync=1)
        except self.pg.error:
            return self.pg.display.set_mode(dims, flags)

    def close(self):
        if self.gpu:
            self.full_tex = self.bg_tex = self.strip_tex = self.art_tex = self.label_wave_tex = None
            self.logo_tex = self.wave_tex = None
            self.idle_cache = {}
            self.gpu = None
            self.window.destroy()
        self.pg.display.quit()
        self.pg.font.quit()

    # --- basics
    def s(self, v):
        return v * self.k

    def opaque(self, img):
        """[img] in the drawing's pixel format (fast to blit)."""
        return img.convert(self.fmt) if self.gpu else img.convert()

    def canvas(self):
        return self.pg.Surface(self.size, 0, 32) if self.gpu else self.pg.Surface(self.size).convert()

    def present(self):
        """Shows the whole of [win] (the slow screens: nothing playing, the saver)."""
        if not self.gpu:
            self.pg.display.flip()
            return
        if self.full_tex is None:
            self.full_tex = self.Texture(self.gpu, self.size, streaming=True)
        self.full_tex.update(self.win)
        self.gpu.draw_color = (0, 0, 0, 255)
        self.gpu.clear()
        self.full_tex.draw()
        self.gpu.present()

    def show_now_playing(self, bg, whole, pos, now, phrase, t, health, playing, style):
        """One now-playing frame: the strip drawn fresh on [bg] (and all of [bg] when [whole]: it
        changed). Returns the seconds the frame took, not counting the wait for the screen's refresh.

        Without the graphics chip [bg] holds the art at [pos] and the strip's rect alone is sent, but
        SDL sends the whole picture anyway. With it, [bg] is black, the art and its lines are one
        texture (art_card) moved to [pos] by the chip, and only the strip's pixels are sent."""
        # [now] None: nothing to play, so no strip.
        t0 = time.monotonic()
        wave = self.label_wave(t, self.bits(phrase)) if self.record_for is not None else None
        spots = [x for x in (pos[0], pos[0] + WRAP) if not (x >= W or x + ART <= 0)]
        if not self.gpu:
            if whole:   # bg and strip go up together in one flip: the strip never blinks
                self.win.blit(bg, (0, 0))
            rects = [self.draw_strip(self.win, bg, now, phrase, t, health, playing, style)] if now else []
            if wave:   # the record's label wave, drawn fresh over the label each frame
                for x in spots:
                    rects.append(self.win.blit(wave[0], (int(self.s(x)) + wave[1][0],
                                                         int(self.s(pos[1])) + wave[1][1])))
            self.pg.display.flip() if whole else self.pg.display.update(rects)
            return time.monotonic() - t0
        card = self.art_card()
        if self.art_tex_for != self.card_for or self.art_tex is None:
            self.art_tex_for, self.art_tex = self.card_for, self.Texture.from_surface(self.gpu, card)
        if now:
            rect = self.draw_strip(self.win, bg, now, phrase, t, health, playing, style)
            if self.strip_tex is None or self.strip_tex.get_rect().size != rect.size:
                self.strip_tex = self.Texture(self.gpu, rect.size, streaming=True)
            self.strip_tex.update(self.win.subsurface(rect))
        g = self.gpu
        g.draw_color = (0, 0, 0, 255)
        g.clear()   # the background is plain black: nothing to send for it
        cw, ch = self.art_tex.get_rect().size
        if wave:
            ww, wh = wave[0].get_size()
            if self.label_wave_tex is None or self.label_wave_tex.get_rect().size != (ww, wh):
                self.label_wave_tex = self.Texture(self.gpu, (ww, wh), streaming=True)
            self.label_wave_tex.update(wave[0])
        for x in spots:   # the art, and its copy coming in on the left as it leaves
            self.art_tex.draw(dstrect=(int(self.s(x)), int(self.s(pos[1])), cw, ch))
            if wave:
                self.label_wave_tex.draw(dstrect=(int(self.s(x)) + wave[1][0], int(self.s(pos[1])) + wave[1][1],
                                                  ww, wh))
        if now:
            self.strip_tex.draw(dstrect=rect)
        spent = time.monotonic() - t0
        g.present()
        return spent

    def font(self, name, size):
        key = (name, size)
        if key not in self.fonts:
            path = os.path.join(FONTS, name)
            try:
                self.fonts[key] = self.pg.font.Font(path, max(6, int(round(self.s(size)))))
            except (OSError, self.pg.error):
                self.fonts[key] = self.pg.font.Font(None, max(6, int(round(self.s(size * 1.3)))))
        return self.fonts[key]

    def write(self, font, name, px, s, colour):
        """[s] drawn in [font] (www/fonts/[name], [px] high), letters it lacks in a font that has them and
        Hebrew from right to left; as tall as [font], on its baseline."""
        own = os.path.join(FONTS, name)
        if all(ord(c) in letters.letters(own) for c in s):
            return font.render(s, True, colour)
        runs = []   # [font file, letters], left to right
        for c in letters.visual(s):
            path = letters.font_for(c, own, FONTS)
            # Right-to-left letters go one by one: whether SDL turns a word round depends on its version.
            alone = unicodedata.bidirectional(c[0]) in ("R", "AL")
            if runs and runs[-1][0] == path and not alone and not runs[-1][2]:
                runs[-1][1] += c
            else:
                runs.append([path, c, alone])
        imgs = []
        for path, part, _ in runs:
            f = font
            if path != own:
                key = ("more", path, px)
                if key not in self.fonts:
                    self.fonts[key] = self.pg.font.Font(path, px)
                f = self.fonts[key]
            imgs.append((f.render(part, True, colour), font.get_ascent() - f.get_ascent()))
        out = self.pg.Surface((max(1, sum(i.get_width() for i, _ in imgs)), font.get_height()), self.pg.SRCALPHA)
        x = 0
        for img, y in imgs:
            out.blit(img, (x, y))
            x += img.get_width()
        return out

    def text(self, surf, s, pos, name="inter_500.ttf", size=13, colour=MUTED, anchor="topleft"):
        key = (s, name, size, colour)
        img = self.text_cache.get(key)
        if img is None:
            if len(self.text_cache) > 200:
                self.text_cache.clear()
            img = self.text_cache[key] = self.write(
                self.font(name, size), name, max(6, int(round(self.s(size)))), s, colour)
        r = img.get_rect(**{anchor: (self.s(pos[0]), self.s(pos[1]))})
        surf.blit(img, r)
        return r

    def load_logo_red(self):
        """The nothing-playing screen's logo without its brass line (drawn live instead), and the
        PNG's width, so the line can be laid on it to scale."""
        try:
            kind = music.output_kind()
        except Exception:   # noqa: BLE001 - the plain logo will do
            kind = ""
        try:
            img = self.pg.image.load(os.path.join(WWW, LOGOS.get(kind, LOGOS[""])))
            if not self.gpu:
                img = img.convert_alpha()
            brass = self.pg.mask.from_threshold(img, LOGO_BRASS + (128,), (60, 60, 60, 255))
            brass.to_surface(surface=img, setcolor=(0, 0, 0, 0), unsetcolor=None)
            set_wordmark(self.pg, img)
            shrink_note(self.pg, img)
            w, h = int(self.s(LOGO_BOX[0])), int(self.s(LOGO_BOX[1]))
            iw, ih = img.get_size()
            f = min(w / iw, h / ih)
            return self.pg.transform.smoothscale(img, (max(1, round(iw * f)), max(1, round(ih * f)))), iw
        except (OSError, self.pg.error, ValueError) as e:
            log.info("logo: %s; using text", e)
            return None, 1

    def lines(self, surf, colour, pts, width=1.0):
        """A smooth (antialiased) line [width] design px thick: antialiased 1 px lines side by side,
        offset across both axes so level and upright runs thicken alike."""
        if len(pts) < 2:
            return
        n = max(1, int(round(self.s(width))))
        k = self.k
        for i in range(n):
            o = (i - (n - 1) / 2) * 0.7
            self.pg.draw.aalines(surf, colour, False, [(x * k + o, y * k + o) for x, y in pts])

    def square_lines(self, surf, colour, pts, width):
        """A line of level and upright runs through [pts] (screen px), [width] px thick, its square ends
        and sides antialiased by area: a pixel the stroke half covers gets half the colour, wherever it
        falls, so the line looks the same at every fractional position (on black; overlaps keep the
        brighter)."""
        h = width / 2
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            self.fill_area(surf, colour, min(ax, bx) - h, min(ay, by) - h, max(ax, bx) + h, max(ay, by) + h)

    def fill_area(self, surf, colour, x0, y0, x1, y1):
        """Fills the rectangle (x0, y0)-(x1, y1) in fractional screen px: whole pixels with [colour],
        edge pixels with it scaled by how much of them the rectangle covers."""
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            return

        def spans(a, b):   # [(start px, length px, coverage)]: the edge pixels and the whole ones between
            i0, i1 = math.floor(a), math.ceil(b) - 1
            if i0 == i1:
                return [(i0, 1, b - a)]
            out = [(i0, 1, i0 + 1 - a), (i1, 1, b - i1)]
            if i1 - i0 > 1:
                out.append((i0 + 1, i1 - i0 - 1, 1.0))
            return out

        for x, w, cx in spans(x0, x1):
            for y, hgt, cy in spans(y0, y1):
                c = cx * cy
                if c > 0.004:
                    surf.fill(tuple(round(v * c) for v in colour), (x, y, w, hgt),
                              special_flags=self.pg.BLEND_RGB_MAX)

    def dot(self, surf, colour, centre, r):
        x, y, r = int(round(self.s(centre[0]))), int(round(self.s(centre[1]))), max(2, int(round(self.s(r))))
        self.pg.gfxdraw.filled_circle(surf, x, y, r, colour)
        self.pg.gfxdraw.aacircle(surf, x, y, r, colour)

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
            return self.opaque(self.pg.image.load(io.BytesIO(data), name))
        except (OSError, ValueError, self.pg.error) as e:
            log.info("art %s: %s", url[:120], e)
            return None

    def fetch_embedded_art(self, uri):
        """The cover embedded in the FLAC file at [uri], full size. A media server's albumArtURI can be
        a thumbnail (MiniDLNA shrinks art to 160 px), too small for this screen."""
        try:
            mine = music.local_addresses()
        except OSError:
            mine = set()
        if not embedded_art_source(uri, mine):
            return None
        want = FLAC_HEAD
        try:
            for _ in range(3):
                req = urllib.request.Request(uri, headers={"User-Agent": "mucstream", "Range": "bytes=0-%d" % (want - 1)})
                with urllib.request.urlopen(req, timeout=5) as r:
                    head = r.read(want)   # a server that ignores Range: read the start, then hang up
                found = flac_picture(head)
                if not isinstance(found, int):
                    break
                if found > MAX_ART_BYTES + FLAC_HEAD or len(head) < want:
                    return None
                want = found + 4
            else:
                return None
            if not found:
                return None
            mime, data = found
            name = "art.png" if "png" in mime else "art.gif" if "gif" in mime else "art.jpg"
            return self.opaque(self.pg.image.load(io.BytesIO(data), name))
        except (OSError, ValueError, self.pg.error) as e:
            log.info("embedded art %s: %s", uri[:120], e)
            return None

    def set_art(self, url, uri=""):
        if (url, uri) == self.art_for:
            return
        if self.cover and self.cover[1] == (url, uri):
            self.restore_cover()
            return
        self.art_for = (url, uri)
        self.record_for, self.cover = None, None
        img = self.fetch_embedded_art(uri) if uri else None
        if img is None and url:
            img = self.fetch_art(url)
        self.art = None
        if img is None:
            return
        side = int(self.s(ART))
        w, h = img.get_size()
        scale = side / max(w, h)
        self.art = self.pg.transform.smoothscale(img, (max(1, int(w * scale)), max(1, int(h * scale))))

    def set_record(self, lines, idle=False):
        """The art is the record (record_art) with [lines] on its label: for a track with no cover, and
        for any track paused a long while (its cover is kept for when it plays on), and, purple
        ([idle]), for when there is nothing to play. Drawn again only when the lines change."""
        if self.record_for == lines and self.record_idle == idle and self.art is not None:
            return
        if self.record_for is None and self.art is not None:
            self.cover = (self.art, self.art_for)
        self.record_for, self.record_idle = lines, idle
        self.art = self.record_art(lines)
        self.art_for = ("record", repr(lines))

    def restore_cover(self):
        """The track's cover back in the record's place (it plays on after a long pause)."""
        if self.record_for is not None and self.cover:
            (self.art, self.art_for), self.cover, self.record_for = self.cover, None, None

    def record_disc(self, side):
        """The record without its printing, [side] screen px across: the vinyl, its grooves and a soft
        sheen, the label's paper and the spindle hole. Drawn once for each paper (at twice the size, then scaled down,
        for smooth circles)."""
        have = self.record_base.get(self.record_idle)
        if have is not None and have.get_width() == side:
            return have
        pg = self.pg
        n = side * 2
        r0 = n / 2
        disc = pg.Surface((n, n), 0, 32)
        disc.fill((0, 0, 0))
        pg.draw.circle(disc, RECORD_VINYL, (r0, r0), r0)
        rnd = random.Random(4)
        r, step = r0 * 0.98, max(2, n // 360)
        while r > r0 * (RECORD_LABEL + 0.02):   # the grooves: fine rings, a little uneven
            g = RECORD_GROOVE[0] + rnd.randint(-5, 6)
            pg.draw.circle(disc, (g, g, g + 1), (r0, r0), r, 1)
            r -= step * rnd.choice((1, 1, 1.5))
        for f in (0.99, 0.9, RECORD_LABEL + 0.015):   # rim, lead-in band, run-out
            pg.draw.circle(disc, (34, 34, 36), (r0, r0), r0 * f, max(1, n // 400))
        sheen = pg.Surface((n, n), pg.SRCALPHA, 32)
        for centre, peak in ((217, 30), (37, 20)):   # light catching the grooves on two sides
            for a in range(-40, 41, 2):
                alpha = int(peak * math.exp(-(a / 16) ** 2))
                a0, a1 = math.radians(centre + a), math.radians(centre + a + 2)
                pts = [(r0, r0), (r0 + r0 * math.cos(a0), r0 + r0 * math.sin(a0)),
                       (r0 + r0 * math.cos(a1), r0 + r0 * math.sin(a1))]
                pg.draw.polygon(sheen, (255, 255, 255, alpha), pts)
        pg.draw.circle(sheen, (0, 0, 0, 0), (r0, r0), r0 * RECORD_LABEL)
        mask = pg.Surface((n, n), pg.SRCALPHA, 32)
        pg.draw.circle(mask, (255, 255, 255, 255), (r0, r0), r0)
        sheen.blit(mask, (0, 0), special_flags=pg.BLEND_RGBA_MIN)
        disc.blit(sheen, (0, 0))
        lr = r0 * RECORD_LABEL
        pg.draw.circle(disc, IDLE_PAPER if self.record_idle else LABEL_PAPER, (r0, r0), lr)
        pg.draw.circle(disc, IDLE_RING if self.record_idle else LABEL_RING, (r0, r0), lr * 0.64, max(1, n // 500))
        pg.draw.circle(disc, (0, 0, 0), (r0, r0), lr * 0.075)   # the hole
        out = self.record_base[self.record_idle] = pg.transform.smoothscale(disc, (side, side))
        return out

    def label_font(self, name, size, u):
        """A font for the record's label: [size] label units, [u] screen px a unit."""
        key = ("label", name, round(size * u))
        if key not in self.fonts:
            try:
                self.fonts[key] = self.pg.font.Font(os.path.join(FONTS, name), max(6, round(size * u)))
            except (OSError, self.pg.error):
                self.fonts[key] = self.pg.font.Font(None, max(6, round(size * u * 1.3)))
        return self.fonts[key]

    def record_art(self, lines):
        """The record, ART design px across, its label printed with [lines] (label_lines). The label's
        wave is left out: it moves, so it is drawn over the label each frame (label_wave)."""
        pg = self.pg
        side = int(self.s(ART))
        img = self.record_disc(side).copy()
        c = side / 2
        u = side / 2 * RECORD_LABEL / 100   # screen px per label unit (the label's radius is 100)

        ink, faint, mark = (IDLE_INK, IDLE_FAINT, IDLE_MARK) if self.record_idle else (LABEL_INK, LABEL_FAINT, LABEL_INK)

        def put(segs, x, y, name, size, colour=ink):
            """One line of (text, colour, dot) pieces centred on (x, y) label units; a dot goes before
            its piece."""
            f = self.label_font(name, size, u)
            gap = 7 * u
            parts = [(self.write(f, name, max(6, round(size * u)), text, col or colour), dot) for text, col, dot in segs if text]
            width = sum(img_.get_width() + (gap if dot else 0) for img_, dot in parts)
            px = c + x * u - width / 2
            for img_, dot in parts:
                if dot:
                    self.dot(img, dot, ((px + 2.6 * u) / self.k, (c + y * u) / self.k), 2.6 * u / self.k)
                    px += gap
                img.blit(img_, img_.get_rect(midleft=(px, c + y * u)))
                px += img_.get_width()

        # our mark where a label has its logo: the wordmark, the moving wave under it (label_wave)
        put([(WORDMARK, mark, None)], 0, LABEL_WORDMARK_Y, WORDMARK_FONT, 11)
        for col, x0 in ((lines["left"], -60), (lines["right"], 60)):
            for i, segs in enumerate(col):
                put(segs, x0, 24 - (len(col) - 1 - i) * 10.5, "inter_500.ttf", 8)   # both end level
        put([(lines["title"], None, None)], 0, 34, "inter_600.ttf", 12)
        put([(lines["sub"], None, None)], 0, 46, "inter_400.ttf", 7.4, faint)
        put(lines["net"], 0, 57, "inter_600.ttf", 8.6)
        put(lines["link"], 0, 67, "inter_400.ttf", 6.6, faint)
        # the small print round the bottom of the rim, reading left to right
        f = self.label_font("inter_400.ttf", 5.2, u)
        rr = (100 - 6.5) * u
        glyphs = [f.render(ch, True, col or faint) for text, col, _ in lines["rim"] for ch in text]
        total = sum(g.get_width() for g in glyphs)
        a = math.pi / 2 + total / rr / 2
        for g in glyphs:
            w = g.get_width()
            mid = a - w / 2 / rr
            rot = pg.transform.rotozoom(g, 90 - math.degrees(mid), 1)
            img.blit(rot, rot.get_rect(center=(c + rr * math.cos(mid), c + rr * math.sin(mid))))
            a -= w / rr
        return img

    def label_wave(self, t, bits):
        """The logo's line, moving as on the detailed screen (logo_line: the phrase's bits streaming
        into the analogue part), small, in the label's ink on its paper: (surface, its top-left in the
        art's screen px). Drawn every frame over the record's label."""
        side = int(self.s(ART))
        u = side / 2 * RECORD_LABEL / 100
        f = LABEL_WAVE_W * u / (LOGO_END - LOGO_BITS[0])      # screen px per logo PNG px
        w = int(LABEL_WAVE_W * u) + 4
        top, bottom = LOGO_MID - max(LOGO_ENV) - 6, LOGO_MID + max(LOGO_ENV) + 6
        h = int((bottom - top) * f) + 4
        surf = self.label_wave_surf
        if surf is None or surf.get_size() != (w, h):
            surf = self.label_wave_surf = self.pg.Surface((w, h), 0, 32)
            self.label_ink_surf = self.pg.Surface((w, h), 0, 32)
        ink = self.label_ink_surf
        ink.fill((0, 0, 0))
        # Drawn on black in (ink - paper), then added to the paper: the antialiased edges blend true.
        line, paper = (IDLE_INK, IDLE_PAPER) if self.record_idle else (LABEL_INK, LABEL_PAPER)
        lift = tuple(max(0, a - b) for a, b in zip(line, paper))
        digital, analog = self.logo_line(bits, t)
        stroke = max(1.5, LOGO_STROKE * f)
        tf = lambda x, y: ((x - LOGO_BITS[0]) * f + 2, (y - top) * f + 2)
        self.square_lines(ink, lift, [tf(x, y) for x, y in digital], stroke)
        self.lines(ink, lift, [(a / self.k, b / self.k) for a, b in (tf(x, y) for x, y in analog)], stroke / self.k)
        surf.fill(paper)
        surf.blit(ink, (0, 0), special_flags=self.pg.BLEND_RGB_ADD)
        c = side / 2
        return surf, (int(c - w / 2), int(c + LABEL_WAVE_Y * u - h / 2))

    # --- screens
    def now_playing_background(self, pos):
        """Black, and (unless the graphics chip draws it) the art and its lines (art_card) at [pos]."""
        surf = self.canvas()
        surf.fill((0, 0, 0))   # black around the art
        y = pos[1]
        for x in () if self.gpu else (pos[0], pos[0] + WRAP):   # the art, and its copy coming in on the left as it leaves
            if x >= W or x + ART <= 0:
                continue
            if self.art:
                surf.blit(self.art_card(), (self.s(x), self.s(y)))
        return surf

    def set_caption(self, title, sub, fmt):
        """The lines under the art: the song, "Artist · Album" and the format."""
        self.caption = (title or "", sub or "", fmt or "")

    def art_card(self):
        """The art centred in its ART square, with the caption lines under it, left-aligned with the
        art and cut to its width: one picture, so the lines move with the art (burn-in)."""
        key = (self.art_for, self.caption)
        if self.card is not None and self.card_for == key:
            return self.card
        side = int(self.s(ART))
        card = self.pg.Surface((side, int(self.s(ART + CAPTION_H))), 0, 32)
        card.fill((0, 0, 0))
        aw, ah = self.art.get_size() if self.art else (side, side)
        ax = (side - aw) // 2
        if self.art:
            card.blit(self.art, (ax, (side - ah) // 2))
        left, width = ax / self.k, aw
        title, sub, fmt = self.caption
        lines = ((title, "inter_600.ttf", TITLE_SIZE, TITLE_COLOUR, 0), (sub, "inter_400.ttf", SUB_SIZE, MUTED, 0),
                 (fmt, "jetbrains_mono_500.ttf", FORMAT_SIZE, BRASS, 1))
        for (text, name, size, colour, spacing), top in zip(lines, CAPTION_LINES):
            if text:
                img = self.render_line(text, name, size, colour, width, spacing)
                card.blit(img, (int(self.s(left)), int(self.s(ART + top))))
        self.card, self.card_for = self.opaque(card) if not self.gpu else card, key
        return self.card

    def song_lines(self, caption, width):
        """The song, "Artist · Album" and format lines (as under album art) on black, [width] screen
        px wide."""
        surf = self.pg.Surface((width, int(self.s(CAPTION_H - CAPTION_GAP))), 0, 32)
        surf.fill((0, 0, 0))
        title, sub, fmt = caption
        lines = ((title, "inter_600.ttf", TITLE_SIZE, TITLE_COLOUR, 0), (sub, "inter_400.ttf", SUB_SIZE, MUTED, 0),
                 (fmt, "jetbrains_mono_500.ttf", FORMAT_SIZE, BRASS, 1))
        for (text, name, size, colour, spacing), top in zip(lines, CAPTION_LINES):
            if text:
                surf.blit(self.render_line(text, name, size, colour, width, spacing),
                          (0, int(self.s(top - CAPTION_GAP))))
        return surf

    def render_line(self, text, name, size, colour, width, spacing=0):
        """[text] in one line no wider than [width] screen px, ending in … if cut; [spacing] design px
        between letters (the app's format line has 1)."""
        font = self.font(name, size)
        gap = self.s(spacing)

        def draw(s):
            if not gap:
                return self.write(font, name, max(6, int(round(self.s(size)))), s, colour)
            glyphs = [font.render(c, True, colour) for c in s]
            w = sum(g.get_width() for g in glyphs) + gap * max(0, len(glyphs) - 1)
            out = self.pg.Surface((max(1, int(w)), font.get_height()), self.pg.SRCALPHA)
            x = 0.0
            for g in glyphs:
                out.blit(g, (int(x), 0))
                x += g.get_width() + gap
            return out
        img = draw(text)
        while img.get_width() > width and len(text) > 1:
            text = text[:-1].rstrip()
            img = draw(text + "…")
        return img

    # --- nothing playing
    def glint(self, width, t):
        """The glint's strips across something [width] screen px wide: [(x, w, strength 0..1)],
        only where it shows; [] between sweeps."""
        cycle = t % SHIMMER_EVERY
        if cycle >= SHIMMER_CROSS:
            return []
        gw = self.s(SHIMMER_WIDTH)
        gx = -gw + cycle / SHIMMER_CROSS * (width + 2 * gw)
        sw = max(2, int(round(self.s(GLINT_STRIP))))
        out = []
        for x in range(max(0, int(gx - 2 * gw) // sw * sw), min(width, int(gx + 2 * gw)), sw):
            g = math.exp(-((x + sw / 2 - gx) / gw) ** 2)
            if g > 0.03:
                out.append((x, min(sw, width - x), g))
        return out

    def logo_line(self, bits, t):
        """The logo's line at [t], in the logo PNG's own pixels: the bits polyline (the phrase streaming
        right at BIT_RATE) and the analogue polyline (a ripple running right under LOGO_ENV)."""
        b0, b1 = LOGO_BITS
        n = max(1, len(bits))
        sent = t * BIT_RATE   # bits that have gone into the analogue part
        pts = []
        j = int(math.floor(sent))
        while True:   # bit j's right edge is at b1 - (j - sent) * LOGO_BIT_W, right to left
            xr = b1 - (j - sent) * LOGO_BIT_W
            if xr <= b0:
                break
            xl = max(b0, xr - LOGO_BIT_W)
            y = LOGO_MID - LOGO_BIT_AMP if bits[j % n] else LOGO_MID + LOGO_BIT_AMP
            pts += [(min(xr, b1), y), (xl, y)]
            j += 1
        pts.reverse()
        j0 = int(math.floor(sent))                  # the bit going in now, and the one before it
        level = lambda b: -LOGO_BIT_AMP if b else LOGO_BIT_AMP
        now, before = level(bits[j0 % n]), level(bits[(j0 - 1) % n])
        u = min(1.0, (sent - j0) / BIT_RATE / LOGO_SWING)
        start = before + (now - before) * u * u * (3 - 2 * u)    # eased swing to the new level
        ph = 2 * math.pi * CARRIER_HZ * t
        digital = pts + [(b1, LOGO_MID + start)]
        analog = [(b1, LOGO_MID + start)]
        for x in range(b1 + 2, LOGO_END + 1, 3):
            k = (x - b1) / 20
            i = min(int(k), len(LOGO_ENV) - 2)
            env = LOGO_ENV[i] + (LOGO_ENV[i + 1] - LOGO_ENV[i]) * min(1.0, k - i)
            join = max(0.0, 1 - (x - b1) / LOGO_JOIN) ** 2
            analog.append((x, LOGO_MID + start * join - env * math.sin(logo_phase(x) - ph)))
        return digital, analog

    def draw_logo_wave(self, centre, t, bits):
        """The logo centred on [centre] (design px): its red parts as they are, its line transmitting
        [bits] (see logo_line), and the glint sweeping across now and then (graphics chip only)."""
        if not self.logo_red:
            self.text(self.win, WORDMARK, centre, name="inter_600.ttf", size=40, colour=LOGO_RED, anchor="center")
            return
        lw, lh = self.logo_red.get_size()
        f = lw / self.logo_png_w                   # screen px per PNG px
        x0, y0 = self.s(centre[0]) - lw / 2, self.s(centre[1]) - lh / 2
        top = int(LOGO_WAVE_TOP * f)
        wave = self.logo_wave_surf
        if wave is None or wave.get_size() != (lw, int(LOGO_WAVE_BOTTOM * f) - top):
            wave = self.logo_wave_surf = self.pg.Surface((lw, int(LOGO_WAVE_BOTTOM * f) - top), 0, 32)
        wave.fill((0, 0, 0))
        width = LOGO_STROKE * f / self.k            # design px, for lines()
        digital, analog = self.logo_line(bits, t)
        # The bits move sideways a fraction of a pixel each frame. Drawn as antialiased lines their ink
        # came and went with that fraction (it flashed as it moved), so their level and upright runs are
        # drawn as rectangles whose edge pixels get exactly their share of the colour.
        self.square_lines(wave, LOGO_BRASS, [(x * f, y * f - top) for x, y in digital], LOGO_STROKE * f)
        self.lines(wave, LOGO_BRASS, [(x * f / self.k, (y * f - top) / self.k) for x, y in analog], width)
        if self.gpu:
            if self.logo_tex is None:
                self.logo_tex = self.Texture.from_surface(self.gpu, self.logo_red)
                self.wave_tex = self.Texture(self.gpu, wave.get_size(), streaming=True)
            self.wave_tex.update(wave)
            ww, wh = wave.get_size()
            self.wave_tex.blend_mode = 0
            self.wave_tex.draw(dstrect=(int(x0), int(y0) + top, ww, wh))
            self.logo_tex.blend_mode = 1
            self.logo_tex.alpha = 255
            self.logo_tex.draw(dstrect=(int(x0), int(y0), lw, lh))
            strips = self.glint(lw, t)
            if strips:   # SDL_BLENDMODE_ADD: the glint brightens what is there
                for tex, h, dy in ((self.logo_tex, lh, 0), (self.wave_tex, wh, top)):
                    tex.blend_mode = 2
                    for x, w, g in strips:
                        tex.alpha = int(SHIMMER_ALPHA * g)
                        tex.draw(srcrect=(x, 0, w, h), dstrect=(int(x0) + x, int(y0) + dy, w, h))
                    tex.alpha, tex.blend_mode = 255, (1 if tex is self.logo_tex else 0)
        else:
            self.win.blit(wave, (int(x0), int(y0) + top))
            self.win.blit(self.logo_red, (int(x0), int(y0)))

    def spark(self, surf, values, x, y, w, h, span):
        """A thin trend line of [values] in a w x h box at (x, y), at least [span] tall in units."""
        if len(values) < 2:
            return
        lo, hi = min(values), max(values)
        if hi - lo < span:
            mid = (hi + lo) / 2
            lo, hi = mid - span / 2, mid + span / 2
        n = len(values)
        pts = [(x + w * i / (LIVE_HISTORY - 1) + w * (1 - (n - 1) / (LIVE_HISTORY - 1)),
                y + h - h * (v - lo) / (hi - lo)) for i, v in enumerate(values)]
        self.lines(surf, mix(GROUND, BRASS, 0.7), pts, 1.0)

    def idle_row(self, label, cells):
        """One row of the nothing-playing screen: its label, then up to five cells, each a small
        caption over a value, maybe a coloured dot before it and a trend line under it."""
        w, h = IDLE_X1 - IDLE_X0, IDLE_ROW_H
        surf = self.pg.Surface((int(self.s(w)), int(self.s(h))), 0, 32)
        surf.fill((0, 0, 0))
        self.pg.draw.line(surf, LINE, (0, 0), (self.s(w), 0))
        self.text(surf, label.upper(), (0, 30), name="inter_600.ttf", size=11, colour=MUTED)
        for i, c in enumerate(cells):
            x = IDLE_CELL_X - IDLE_X0 + i * IDLE_CELL_W
            if c.get("caption"):
                self.text(surf, c["caption"].upper(), (x, 13), name="inter_600.ttf", size=9, colour=DIM)
            vx = x
            if c.get("dot"):
                self.dot(surf, c["dot"], (x + 4, 41), 3.5)
                vx += 14
            self.text(surf, c.get("value", ""), (vx, 30), name=c.get("font", "jetbrains_mono_500.ttf"),
                      size=17, colour=c.get("colour", INK))
            if c.get("spark"):
                self.spark(surf, c["spark"], x, 56, IDLE_CELL_W - 44, 9, c.get("span", 1))
        return surf

    def live_rows(self, v, fmt):
        """The live figures as rows: [(label, [cell])], a cell being a dict with caption, value and maybe
        font, colour, a dot before it, and a trend line (spark, span) under it."""
        iface = v.get("iface") or ""
        net = "Not connected" if not iface else "Ethernet" if iface.startswith("eth") else \
            ("Wi-Fi " + (v.get("band") or "")).strip()
        sig = v.get("signal")
        temp = v.get("temp")
        good, off, bad = HEALTH_COLOURS["good"], DIM, LOGO_RED
        svc = v.get("services") or {}

        def state(name, on="Running", stopped="Stopped"):
            st = svc.get(name, "unknown")
            if st == "active":
                return {"value": on, "dot": good}
            if st == "failed":
                return {"value": "Failed", "dot": bad}
            return {"value": stopped, "dot": off, "colour": MUTED}

        def pct(x):
            return f"{x:.0f} %" if x is not None else "–"
        inter = "inter_500.ttf"
        rows = [
            ("System", [{"caption": "CPU", "value": pct(v.get("cpu")), "colour": hint("cpu", v.get("cpu"))},
                        {"caption": "Temperature", "value": f"{temp:.0f} °C" if temp is not None else "–",
                         "spark": v.get("temps"), "span": 4, "colour": hint("temp", temp)},
                        {"caption": "Memory", "value": pct(v.get("mem")), "colour": hint("mem", v.get("mem"))},
                        {"caption": "Uptime", "value": fmt_uptime(v.get("uptime"))},
                        {"caption": "Power", "value": v.get("power") or "–", "font": inter,
                         "colour": bad if v.get("power") == "Undervoltage" else
                         hint("cpu", 0) if v.get("power") == "OK" else INK}]),
            ("Network", [{"caption": "Network", "value": net, "font": inter},
                         # Wi-Fi: the signal; on a cable (no signal): how busy the link is.
                         {"caption": "Signal", "value": f"−{abs(sig)} dBm", "colour": hint("signal", sig),
                          "spark": v.get("signals"), "span": 6} if sig is not None else
                         {"caption": "Utilization", "value": fmt_use(v.get("util")),
                          "colour": hint("util", v.get("util")), "spark": v.get("utils"), "span": 1},
                         link_cell(v),
                         {"caption": "Disconnects", "value": str(v.get("disconnects", 0)),
                          "colour": hint("disconnects", v.get("disconnects", 0))},
                         # last, as it runs wider than a cell
                         {"caption": "Traffic", "value": f"↓ {fmt_rate(v.get('rx'))}   ↑ {fmt_rate(v.get('tx'))}"
                          if v.get("rx") is not None else "–", "font": inter}]),
            ("Music", [dict(state("mpd"), caption="mpd"),
                       dict(state("upmpdcli"), caption="upmpdcli")]),
            ("Audio", [{"caption": "Output", "font": inter,
                        "value": {"spdif": "S/PDIF", "analog": "Analogue"}.get(v.get("output") or "", "–")},
                       {"caption": "Sound card", "value": v.get("card") or "–", "font": inter},
                       {"caption": "", "value": ""},
                       {"caption": "Processor", "value": short_pi(v.get("pi") or "–"), "font": inter},
                       {"caption": "Last format", "value": fmt or "–"}]),
            ("Friends", [{"caption": "", "value": n, "dot": good, "font": inter} for n in v.get("friends", [])[:5]]
             or [{"caption": "", "value": "None nearby", "font": inter, "colour": MUTED}]),
        ]
        return rows

    def idle_parts(self, v, version, fmt, song=None, redraw=None):
        """The detailed screen apart from the logo: [(name, (x, y) design px, surface)]. A part is drawn
        again only when what it shows changed. The host line (name, address, software) goes with the
        logo: its x is where its centre sits when the logo is in the middle. While a track with no
        cover is on, [song] = (song, "Artist · Album", format): those lines, as under album art, take
        the first row's place and the Friends row makes room for them. [redraw]: draw at most this many
        changed parts now (the others keep showing what they showed until a later call), so no one frame
        carries all the work and the logo's line keeps moving evenly."""
        host = socket.gethostname()
        addr = v.get("address") or ""
        rows = self.live_rows(v, fmt)
        top = IDLE_ROWS_TOP
        wanted = [("host", (W / 2, IDLE_HOST_Y), ("host", host, addr, version))]
        if song and any(song):
            wanted.append(("song", (IDLE_X0, top + 2), ("song",) + tuple(song)))
            rows, top = rows[:-1], top + IDLE_ROW_H   # Friends (last) gives way
        wanted += [(f"row{i}", (IDLE_X0, top + i * IDLE_ROW_H), r) for i, r in enumerate(rows)]
        parts = []
        for name, pos, content in wanted:
            key = repr((content, pos))
            have = self.idle_cache.get(name)
            if have is None or have[0] != key:
                if have is not None and have[1] == pos and redraw is not None and redraw <= 0:
                    parts.append((name, have[1], have[2]))   # next time
                    continue
                if redraw is not None:
                    redraw -= 1
                if name == "host":
                    img = self.font("inter_500.ttf", 15).render(
                        " · ".join(x for x in (f"{host}.local", addr, version) if x), True, MUTED)
                elif name == "song":
                    img = self.song_lines(content[1:], int(self.s(IDLE_X1 - IDLE_X0)))
                else:
                    img = self.idle_row(*content)
                have = self.idle_cache[name] = (key, pos, img, None)
            parts.append((name, have[1], have[2]))
        return parts

    def show_idle(self, parts, t, off, bits=(0, 1), lx=W / 2, strip=None):
        """One frame of the detailed screen, moved by [off] (design px), with the logo and its host line
        at [lx] across (both burn-in); and, while a track with no art is on, [strip]: (now, phrase,
        health, playing, style), the progress line along the bottom as on the now-playing screen.
        Returns the seconds it took, not counting the wait for the screen's refresh."""
        t0 = time.monotonic()
        ox, oy = off

        def where(name, x, y, img):
            if name == "host":   # centred under the logo, kept on the screen
                w = img.get_width() / self.k
                x = min(max(lx - w / 2, 36), W - 36 - w)
            return int(self.s(x + ox)), int(self.s(y + oy))

        if self.gpu:
            g = self.gpu
            g.draw_color = (0, 0, 0, 255)
            g.clear()
            for name, (x, y), surf in parts:
                key, pos, img, tex = self.idle_cache[name]
                if tex is None:
                    tex = self.Texture.from_surface(g, img)
                    self.idle_cache[name] = (key, pos, img, tex)
                tex.draw(dstrect=where(name, x, y, img) + (img.get_width(), img.get_height()))
            self.draw_logo_wave((lx + ox, IDLE_LOGO_Y + oy), t, bits)
            if strip:
                rect = self.draw_strip(self.win, self.black_canvas(), strip[0], strip[1], t, *strip[2:])
                if self.strip_tex is None or self.strip_tex.get_rect().size != rect.size:
                    self.strip_tex = self.Texture(g, rect.size, streaming=True)
                self.strip_tex.update(self.win.subsurface(rect))
                self.strip_tex.draw(dstrect=rect)
            spent = time.monotonic() - t0
            g.present()
            return spent
        self.win.fill((0, 0, 0))
        for name, (x, y), surf in parts:
            self.win.blit(surf, where(name, x, y, surf))
        self.draw_logo_wave((lx + ox, IDLE_LOGO_Y + oy), t, bits)
        if strip:
            self.draw_strip(self.win, self.black_canvas(), strip[0], strip[1], t, *strip[2:])
        self.pg.display.flip()
        return time.monotonic() - t0

    def black_canvas(self):
        if self.black is None or self.black.get_size() != self.size:
            self.black = self.canvas()
            self.black.fill((0, 0, 0))
        return self.black

    def show_identify(self, name, t):
        """The app's Identify: the streamer's name, large, flashing with the green light."""
        self.win.fill((0, 0, 0))
        lit = int(t / 0.5) % 2 == 0
        self.text(self.win, name, (W / 2, H / 2), name="inter_600.ttf", size=120, colour=BRASS if lit else INK,
                  anchor="center")
        self.present()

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
            bits, burst, faint = progress_points(self.bits(phrase), frac, t, BAR_X0, BAR_X1,
                                                 BAR_Y, health=health)
        else:
            # Paused, the line keeps moving in place: the burst sounds on at the playhead and the bits keep
            # streaming into it; only the playhead stays.
            bits, burst, faint = wire_points(self.bits(phrase), el, dur, t, BAR_X0, BAR_X1,
                                             BAR_Y, health=health, crawl=now.get("crawl"))
        self.lines(surf, mix(GROUND, BRASS, 0.85), bits, 1.4)
        for seg in burst:
            self.lines(surf, self.colour, seg, 1.6)
        self.lines(surf, mix(GROUND, BRASS, 0.32), faint, 1.0)
        if playing:   # paused, the times go (the line keeps moving, the times would only sit there)
            self.text(surf, fmt_time(el), (36, BAR_Y), name="jetbrains_mono_500.ttf", anchor="midleft")
            self.text(surf, "−" + fmt_time(dur - el) if dur else "", (W - 36, BAR_Y),
                      name="jetbrains_mono_500.ttf", anchor="midright")
        final.blit(surf, rect, rect)
        return rect


class App:
    def __init__(self):
        self.settings = read_settings()
        self.phrases = load_phrases()
        self.phrases_seen = phrases_stamp()
        self.phrase_i = -1
        self.player = Player()
        self.health = None
        self.version = mucstream_buildinfo.read()["version"]
        self.last_format = ""
        self.polled_at = time.monotonic()
        self.shown_el = 0.0
        self.shown_at = None
        self.live = LiveStats()

    def elapsed(self, now, playing, clock=time.monotonic):
        """The track position to draw. The player is read every half second, and each reading lands a
        little early or late (the time the request takes varies), so the position is not snapped to
        each reading: it runs on the clock and is steered gently towards the readings (half a second
        time constant), and it never steps back. A real jump (seek, new track, more than SNAP off) is
        taken at once."""
        at = clock()
        target = now.get("elapsed", 0.0) or 0.0
        if playing:
            target += max(0.0, at - self.polled_at)
        el = target
        if playing and self.shown_at is not None:
            dt = max(0.0, at - self.shown_at)
            guess = self.shown_el + dt
            if abs(target - guess) < SNAP:
                el = max(self.shown_el, guess + (target - guess) * min(1.0, dt * 2))
        dur = now.get("duration")
        if dur:
            el = min(el, dur)
        self.shown_el, self.shown_at = el, (at if playing else None)
        return el

    def run(self):
        while True:
            if not hdmi_connected():
                time.sleep(CHECK_SCREEN)
                continue
            self.settings = read_settings()
            self.phrases, self.phrases_seen = load_phrases(), phrases_stamp()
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
        idle_since = time.monotonic()
        key, phrase = None, self.phrases[0]
        kbps = 0
        track_t0 = 0.0
        stopped = True   # nothing on since the last track
        paused_for, last_t = 0.0, 0.0   # seconds paused this track (the bits keep streaming)
        record_at = -1e9   # when the no-cover record's label was last brought up to date
        bg, bg_key = None, None
        now = {"state": "stop"}
        polled = 0.0
        checked = time.monotonic()
        clock = pg.time.Clock()
        work = 0.0   # seconds a strip frame takes to draw (moving average)
        fps_at, frames = time.monotonic(), 0
        fps, fps_set = FPS_MAX, -1e9
        parts, idle_work = [], 0.0
        idle_at = frame_at = time.monotonic()
        idle_frames, idle_gap, idle_time = 0, 0.0, 0.0
        idle_fps = IDLE_FPS_MAX if screen.gpu else 2
        identifying = False
        while True:
            t = time.monotonic() - started
            for ev in pg.event.get():
                if ev.type == pg.QUIT:   # asked to stop, not a screen unplugged: stop for good
                    raise SystemExit(0)
            if time.monotonic() - checked > CHECK_SCREEN:
                checked = time.monotonic()
                if not hdmi_connected():
                    log.info("screen unplugged")
                    return
            if time.monotonic() - polled >= 0.5:
                polled = time.monotonic()
                stamp = phrases_stamp()
                if stamp != self.phrases_seen:   # edited on the web settings page: use them at once
                    self.phrases_seen, self.phrases = stamp, load_phrases()
                    self.phrase_i = max(0, self.phrase_i) % len(self.phrases)
                    phrase = self.phrases[self.phrase_i]
                now = self.player.poll()
                self.polled_at = polled
                identifying = identify.until() > 0
                if now.get("format"):
                    self.last_format = pretty_format(now["format"])
            if identifying:   # over everything else while it lasts (two minutes at most)
                screen.show_identify(socket.gethostname(), t)
                bg_key = None
                clock.tick(4)
                continue
            playing = now["state"] == "play"
            self.health.running.set() if playing else self.health.running.clear()
            if now["state"] in ("play", "pause"):
                if playing:
                    idle_since = time.monotonic()
                if now["key"] != key or stopped:
                    track_t0 = t   # each track's art starts at the left (the same one played again, too)
                stopped = False
                if now["key"] != key:
                    key = now["key"]
                    paused_for = 0.0
                    kbps = 0
                    self.phrase_i = (self.phrase_i + 1) % len(self.phrases)
                    phrase = self.phrases[self.phrase_i]
                    screen.set_art(now.get("art", ""), now.get("uri", ""))
            else:
                stopped = True
            if now["state"] == "pause":   # the bits keep streaming while paused (see wire_points)
                paused_for += max(0.0, min(1.0, t - last_t))
            last_t = t
            idle = time.monotonic() - idle_since
            # A track is on: playing, or paused for less than saver_minutes.
            on = playing or (now["state"] == "pause" and idle < self.settings["saver_minutes"] * 60)
            # Paused a long while: the track is still loaded, but the record (its label printed with the
            # live figures) stands in for its cover.
            long_pause = now["state"] == "pause" and not on
            # Nothing to play: the detailed screen (or the purple record, if display.conf says so).
            nothing = not on and not long_pause and self.settings["idle"] == "record"
            song = None
            if (on or long_pause) and self.settings["title"]:   # the app's Now playing lines: song, Artist · Album, format
                if now.get("kbps") and not kbps:
                    kbps = now["kbps"]   # a lossy track's rate, read once (it varies as it plays)
                song = (now.get("title") or "", " · ".join(x for x in (now.get("artist"), now.get("album")) if x),
                        quality(now.get("codec", ""), now.get("format", ""), kbps))
            if on and screen.cover is not None:
                screen.restore_cover()   # playing on after a long pause: its cover back
            if (long_pause or nothing or (on and (screen.art is None or screen.record_for is not None))) and \
                    (screen.record_for is None or screen.record_idle != nothing or t - record_at >= RECORD_EVERY):
                # No cover, paused a long while, or nothing to play: the record in the cover's place.
                record_at = t
                screen.set_record(label_lines(self.live.latest(self.health.figures), self.last_format,
                                              self.version, socket.gethostname(), idle=nothing), idle=nothing)
            if (on or long_pause or nothing) and screen.art is not None:
                pos = art_position(t - track_t0, self.settings["art_speed"])
                if song or nothing:
                    screen.set_caption(*(song or ("", "", "")))
                # The graphics chip moves the art (and its lines) itself: the background is then plain black.
                want = ("np", screen.art_for, None if screen.gpu else (pos, screen.caption))
                el = self.elapsed(now, playing)
                shown = None if nothing else dict(now, elapsed=el, crawl=el + paused_for)
                whole = want != bg_key
                if whole:
                    bg_key, bg = want, screen.now_playing_background(pos)
                spent = screen.show_now_playing(bg, whole, pos, shown, phrase, t, self.health.state, playing,
                                                self.settings["progress"])
                frames += 1
                work = 0.9 * work + 0.1 * spent
                if time.monotonic() - fps_set >= FPS_HOLD:   # a steady rate, not one that wobbles each frame
                    fps_set = time.monotonic()
                    fps = frame_rate(work)
                # With vsync, present() lines each frame up with the screen's refresh; ticking a little
                # early leaves that wait to do the last bit, so frames come every 2 refreshes, not 2 or 3.
                clock.tick(fps * (1.1 if screen.gpu else 1))   # paused too: the line keeps moving
                if time.monotonic() - fps_at >= 300:   # what the Pi manages, for tuning
                    log.info("strip: %.1f frames/s, %.1f ms a frame", frames / (time.monotonic() - fps_at),
                             work * 1000)
                    fps_at, frames = time.monotonic(), 0
            else:
                # The detailed screen: stopped. (A track with no cover, or paused a long
                # while, gets the record above; the progress line here is for when even that could not be drawn.)
                bg_key = None
                # (The track key is kept: forgetting it here, as this screen once did, made a long-paused
                # track look new every frame, so the logo's bits switched phrase each frame and flashed.)
                # The figures are read in the background; a changed row is drawn again one a frame.
                parts = screen.idle_parts(self.live.latest(self.health.figures), self.version,
                                          self.last_format, song, redraw=1)
                strip = None
                if on:
                    el = self.elapsed(now, playing)
                    strip = (dict(now, elapsed=el, crawl=el + paused_for), phrase, self.health.state, playing,
                             self.settings["progress"])
                # The logo's line moves every frame (it transmits the phrase); the logo sweeps across the
                # screen and everything drifts a little (burn-in).
                spent = screen.show_idle(parts, t, idle_offset(t), screen.bits(phrase), logo_x(t), strip)
                idle_work = 0.9 * idle_work + 0.1 * spent
                if time.monotonic() - fps_set >= FPS_HOLD:
                    fps_set = time.monotonic()
                    if strip:   # the progress line wants the playing rate (paused too), as with art
                        idle_fps = frame_rate(idle_work)
                    else:
                        idle_fps = min(IDLE_FPS_MAX, frame_rate(idle_work)) if screen.gpu else 2
                clock.tick(idle_fps * (1.1 if screen.gpu else 1))
                frame_at, gap = time.monotonic(), time.monotonic() - frame_at
                if gap < 5:   # not the first frame back from another screen
                    idle_frames, idle_gap, idle_time = idle_frames + 1, max(idle_gap, gap), idle_time + gap
                if frame_at - idle_at >= 300:   # how evenly the logo's line moves, for tuning
                    if idle_time:   # counted only while this screen showed
                        log.info("detailed screen: %.1f frames/s (aiming at %d), %.0f ms a frame, longest gap "
                                 "%.0f ms, %s", idle_frames / idle_time, idle_fps, idle_work * 1000, idle_gap * 1000,
                                 "graphics chip" if screen.gpu else "software")
                    idle_at, idle_frames, idle_gap, idle_time = frame_at, 0, 0.0, 0.0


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


def stop_on_sigterm():
    """systemctl stop (SIGTERM) ends the service at once: the screen and the sampler's lease are let go
    on the way out (run()'s finally). Before this, SDL caught SIGTERM as a Quit event, the screen was
    opened again, and systemd waited its 90 s before killing it."""
    def stop(signum, frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    stop_on_sigterm()
    App().run()


if __name__ == "__main__":
    main()
