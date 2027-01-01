"""The record label for the web player's page and the app: the same figures, laid out and coloured the same way, as on
the HDMI screen's record (mucstream_display.label_lines), read here in the control service because the
screen's own process reads nothing while no screen is plugged in.

Nothing is read unless a page or a phone shows the record: each read() renews a lease on the network sampler
(mucstream_netmon, 15 seconds), and the background reader of the other figures stops 3 seconds after the
last one (mucstream_display.LiveStats).
"""
import socket
import threading

import mucstream_buildinfo
import mucstream_display as display
import mucstream_netmon as netmon
import mucstream_settings as settings

WATCHER = "label"


def css(colour):
    return "#%02x%02x%02x" % tuple(colour) if colour else None


def pieces(line):
    """A label line as sent: [[text, colour or null, dot colour or null]]; null: the label's own ink."""
    return [[text, css(colour), css(dot)] for text, colour, dot in line]


def as_json(lines):
    return {k: v if isinstance(v, str) else [pieces(x) for x in v] if k in ("left", "right") else pieces(v)
            for k, v in lines.items()}


_label = None
_label_lock = threading.Lock()


def read(net, idle=False):
    """What GET /player/label (the app) and /api/player/label (the web page) return: one reader for all of
    them. [net]: the control service's sampler; [idle]: there is nothing to play, so
    in the purple label's colours."""
    global _label
    with _label_lock:
        if _label is None:
            _label = Label(net)
    return _label.read(idle)


class Label:
    def __init__(self, net, live=None):
        self.net = net
        self.live = live or display.LiveStats(friends=None)
        self.health = display.StreamHealth()   # not started: fed here, straight from the sampler
        self.after = 0
        self.format = ""
        self.version = mucstream_buildinfo.read()["version"]
        self.lock = threading.Lock()

    def read(self, idle=False):
        """{"lines": label_lines, "phrases": what the bits of the label's wave spell}; [idle]: and "song", its credit."""
        with self.lock:
            st = netmon.mpd_status()
            if st.get("state") == "play":
                self.health.running.set()
            else:
                self.health.running.clear()
            if st.get("audio"):
                self.format = display.pretty_format(st["audio"])   # kept while paused, as on the screen
            self.net.watch(WATCHER)
            got = self.net.since(self.after, WATCHER)
            self.after = got["seq"]
            for sample in got["samples"]:
                self.health.feed({"sample": sample})
            # The sampler's first sample comes a second after it starts; until then, at least which link.
            figures = self.health.figures or {"iface": display.default_iface()[0] or ""}
            lines = display.label_lines(self.live.latest(figures), self.format, self.version, socket.gethostname(),
                                        idle=idle)
            out = {"lines": as_json(lines), "phrases": display.load_phrases()}
            if idle:
                out["song"] = settings.song()
            return out
