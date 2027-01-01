"""The HDMI screen (mucstream_display.py): its pure parts without a screen, its packaging, and, where
pygame is installed, a render of each screen with SDL's off-screen driver."""
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
MODS = os.path.join(SRC, "src", "mucstream")
sys.path.insert(0, MODS)
import mucstream_display as d  # noqa: E402
import mucstream_netmon as netmon  # noqa: E402


def read(*path):
    with open(os.path.join(SRC, *path), encoding="utf-8") as f:
        return f.read()


class Phrases(unittest.TestCase):
    def test_bits_are_ascii_msb_first(self):
        self.assertEqual(d.phrase_bits("A"), [0, 1, 0, 0, 0, 0, 0, 1])
        self.assertEqual(d.phrase_bits("lo"), [0, 1, 1, 0, 1, 1, 0, 0, 0, 1, 1, 0, 1, 1, 1, 1])
        self.assertEqual(len(d.phrase_bits("love is on the pathway to joy")), 29 * 8)
        self.assertEqual(d.phrase_bits("€"), d.phrase_bits("?"))   # outside Latin-1: one byte, never more

    def test_packaged_phrases(self):
        self.assertEqual(d.load_phrases([os.path.join(SRC, "data", "phrases")]),
                         ["love is on the pathway to joy", "the spirit of our creator speaks music"])

    def test_own_phrases_win(self):
        with tempfile.TemporaryDirectory() as t:
            mine = os.path.join(t, "mine")
            with open(mine, "w") as f:
                f.write("# comment\n\nmusic is love\n")
            self.assertEqual(d.load_phrases([mine, os.path.join(SRC, "data", "phrases")]), ["music is love"])
            self.assertEqual(d.load_phrases([os.path.join(t, "missing")]), ["music"])

    def test_bits_fill_the_bar_at_the_end(self):
        bits = d.phrase_bits("joy")
        played, _, _ = d.progress_points(bits, 1.0, 0.0, 100, 1100, 50)
        xs = sorted({round(x, 6) for x, _ in played})
        self.assertAlmostEqual(xs[-1], 1100)
        self.assertEqual(len(played), 2 * len(bits) + 2)   # every bit drawn exactly once



class Wire(unittest.TestCase):
    """The "wire" progress line: bits travel ahead of the playhead, sound and noise behind it."""

    @staticmethod
    def levels(line):
        """The bit values a bits polyline shows, left to right (one per horizontal step)."""
        out = []
        for (xa, ya), (xb, yb) in zip(line, line[1:]):
            if ya == yb and xb > xa and ya != 50:
                out.append(1 if ya < 50 else 0)
        return out

    def test_crawl_then_the_whole_phrase(self):
        bits = d.phrase_bits("joy")
        ahead, _, _ = d.wire_points(bits, 0.0, 300, 0.0, 100, 1100, 50)
        self.assertEqual(ahead, [])   # nothing sent yet
        ahead, _, _ = d.wire_points(bits, d.CRAWL_SECONDS / 2, 1e9, 0.0, 100, 1100, 50)
        self.assertAlmostEqual(min(x for x, _ in ahead), 600)   # in from the right, halfway across
        self.assertEqual(max(x for x, _ in ahead), 1100)
        self.assertEqual(self.levels(ahead), bits[:len(bits) // 2])   # the front carries the first bits
        ahead, _, _ = d.wire_points(bits, d.CRAWL_SECONDS, 1e9, 0.0, 100, 1100, 50)
        self.assertEqual(self.levels(ahead), bits)   # the phrase, once, in order

    def test_bits_keep_moving_until_the_music_reaches_them(self):
        bits = d.phrase_bits("joy")
        bw = 1000 / len(bits)
        step = bw / (1000 / d.CRAWL_SECONDS)   # seconds the train takes to move one bit
        a, _, _ = d.wire_points(bits, 100.0, 1e9, 0.0, 100, 1100, 50)
        b, _, _ = d.wire_points(bits, 100.0 + step, 1e9, 0.0, 100, 1100, 50)
        la, lb = self.levels(a), self.levels(b)
        self.assertEqual(lb[:len(la) - 1], la[1:])   # shifted left by one bit, into the playhead
        c, _, _ = d.wire_points(bits, 100.0, 1000, 0.0, 100, 1100, 50)
        self.assertGreaterEqual(min(x for x, _ in c), 100 + 1000 * 0.1 - 1e-6)   # none behind the playhead

    def test_sound_behind_the_playhead_then_noise(self):
        bits = d.phrase_bits("joy")
        ahead, burst, noise = d.wire_points(bits, 150.0, 300, 1.0, 100, 1100, 50)
        p = 600
        self.assertTrue(all(p - d.BURST_LEN - 1 <= x <= p for seg in burst for x, _ in seg))
        self.assertTrue(all(x <= p - d.BURST_LEN + 1e-6 for x, _ in noise))
        self.assertGreater(max(abs(y - 50) for seg in burst for _, y in seg), 10)
        ahead, burst, noise = d.wire_points(bits, 300.0, 300, 1.0, 100, 1100, 50)
        self.assertEqual(ahead, [])   # the end: the music has taken every bit

    def test_art_drifts_and_wraps(self):
        self.assertEqual(d.art_position(0), (d.ART_X, d.ART_Y))
        last = d.art_position(0)
        wraps = 0
        for t in range(1, 4000):
            x, y = d.art_position(t)
            self.assertTrue(-d.ART <= x < d.W - d.ART + d.ART // d.WRAP_OFF)
            self.assertLessEqual(x + d.ART - d.W, d.ART // 6 + 3)   # at most a sixth off the right before it wraps
            self.assertTrue(d.BOUNCE_Y[0] <= y <= d.BOUNCE_Y[1] and y + d.ART + d.CAPTION_H <= d.STRIP_TOP)
            if x < last[0]:
                wraps += 1
                self.assertIn(last[0] - d.WRAP - x, (-5,))   # its copy comes in on the left as it is a sixth off the right
            else:
                self.assertIn(x - last[0], (5,))   # px a second
            last = (x, y)
        self.assertEqual(wraps, 14)   # a lap of 1370 px takes about 5 minutes; the first starts part way
        self.assertEqual(d.art_position(100, 0)[0], d.ART_X)   # art_speed = 0 holds it still


class IdleDrift(unittest.TestCase):
    def test_the_logo_sweeps_end_to_end(self):
        xs = [d.logo_x(t) for t in range(0, 1400)]
        self.assertEqual(xs[0], d.W / 2)   # it starts in the middle
        self.assertAlmostEqual(min(xs), d.LOGO_SWEEP[0], delta=d.LOGO_SWEEP_SPEED)
        self.assertAlmostEqual(max(xs), d.LOGO_SWEEP[1], delta=d.LOGO_SWEEP_SPEED)
        for a, b in zip(xs, xs[1:]):   # evenly, a couple of pixels a second
            self.assertLessEqual(abs(b - a), d.LOGO_SWEEP_SPEED + 1e-6)

    def test_the_nothing_playing_screen_wanders(self):
        offs = [d.idle_offset(t) for t in range(0, 3600)]
        xs, ys = {o[0] for o in offs}, {o[1] for o in offs}
        self.assertEqual((min(xs), max(xs)), (-d.IDLE_DRIFT[0], d.IDLE_DRIFT[0]))
        self.assertEqual((min(ys), max(ys)), (-d.IDLE_DRIFT[1], d.IDLE_DRIFT[1]))
        for a, b in zip(offs, offs[1:]):   # slowly: at most a pixel a second each way
            self.assertLessEqual(max(abs(a[0] - b[0]), abs(a[1] - b[1])), 1)
        self.assertGreater(len(set(offs)), 500)   # never still for long


class Live(unittest.TestCase):
    """The nothing-playing screen's live figures."""

    def test_formats(self):
        self.assertEqual(d.fmt_uptime(None), "–")
        self.assertEqual(d.fmt_uptime(12 * 60 + 5), "12 m")
        self.assertEqual(d.fmt_uptime(5 * 3600 + 7 * 60), "5 h 07 m")
        self.assertEqual(d.fmt_uptime(3 * 86400 + 4 * 3600), "3 d 04 h")
        self.assertEqual(d.fmt_rate(830), "830 B/s")
        self.assertEqual(d.fmt_rate(12_400), "12 kB/s")
        self.assertEqual(d.fmt_rate(1_234_000), "1.2 MB/s")
        self.assertEqual(d.fmt_use(None), "–")
        self.assertEqual(d.fmt_use(0.01), "< 0.1 %")
        self.assertEqual(d.fmt_use(0.25), "0.2 %")
        self.assertEqual(d.fmt_use(42.4), "42 %")

    def test_link_use(self):
        self.assertIsNone(d.link_use(None, 1, 100))
        self.assertIsNone(d.link_use(1, 1, 0))
        self.assertAlmostEqual(d.link_use(1_250_000, 10, 100), 10.0)   # 10 Mb/s of 100, the busier way
        self.assertEqual(d.link_use(1e9, 0, 100), 100.0)

    def test_proc_files(self):
        with tempfile.TemporaryDirectory() as t:
            stat, mem = os.path.join(t, "stat"), os.path.join(t, "meminfo")
            with open(stat, "w") as f:
                f.write("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 2 3\n")
            a = d.read_cpu(stat)
            with open(stat, "w") as f:
                f.write("cpu  150 0 150 750 150 0 0 0 0 0\n")
            self.assertAlmostEqual(d.cpu_percent(a, d.read_cpu(stat)), 50.0)
            self.assertIsNone(d.cpu_percent(None, a))
            with open(mem, "w") as f:
                f.write("MemTotal:  1000 kB\nMemFree: 100 kB\nMemAvailable:  750 kB\n")
            self.assertAlmostEqual(d.mem_percent(mem), 25.0)
            self.assertIsNone(d.mem_percent(os.path.join(t, "missing")))

    def test_sound_card(self):
        with tempfile.TemporaryDirectory() as t:
            hat, cards = os.path.join(t, "hat"), os.path.join(t, "cards")
            with open(cards, "w") as f:
                f.write(" 0 [sndrpihifiberry]: HifiberryDigi - snd_rpi_hifiberry_digi\n"
                        "                      snd_rpi_hifiberry_digi\n")
            self.assertEqual(d.sound_card(hat, cards), "snd_rpi_hifiberry_digi")
            os.mkdir(hat)
            for k, v in (("vendor", "HiFiBerry\0"), ("product", "Digi2 Pro\0")):
                with open(os.path.join(hat, k), "w") as f:
                    f.write(v)
            self.assertEqual(d.sound_card(hat, cards), "HiFiBerry Digi2 Pro")

    @staticmethod
    def answer(names, service="_mucstream._tcp.local"):
        """An mDNS reply with a PTR answer per name, the later ones naming the service by pointer."""
        import struct
        q = d.mdns_query_packet(service)
        out = bytearray(struct.pack("!6H", 0, 0x8400, 1, len(names), 0, 0)) + q[12:]
        svc_at = 12
        for n in names:
            label = n.encode()
            rdata = bytes([len(label)]) + label + struct.pack("!H", 0xC000 | svc_at)
            out += struct.pack("!H", 0xC000 | svc_at) + struct.pack("!HHIH", 12, 1, 120, len(rdata)) + rdata
        return bytes(out)

    def test_mdns(self):
        q = d.mdns_query_packet()
        self.assertIn(b"\x0a_mucstream\x04_tcp\x05local\x00\x00\x0c\x00\x01", q)
        self.assertEqual(d.mdns_instances(self.answer(["duet", "triad"])), ["duet", "triad"])
        self.assertEqual(d.mdns_instances(self.answer(["x"], "_other._tcp.local")), [])
        self.assertEqual(d.mdns_instances(b"\x00" * 5), [])
        self.assertEqual(d.mdns_instances(self.answer(["duet"])[:-3]), [])   # cut short: nothing, no error

    def test_friends_expire_and_skip_this_streamer(self):
        now = [1000.0]
        live = d.LiveStats(clock=lambda: now[0], friends=lambda: set())
        live.thread = object()   # don't start looking
        import socket
        live.seen = {"duet": 1000.0, socket.gethostname(): 1000.0, "old": 1000.0 - d.FRIEND_TTL - 1}
        self.assertEqual(live.friends(), ["duet"])
        now[0] += d.FRIEND_TTL
        self.assertEqual(live.friends(), [])


    def test_figures_are_read_off_the_drawing_thread(self):
        """latest(): the first call reads at once; after that a background thread keeps reading, so a
        slow read (a process started) never holds up a frame."""
        live = d.LiveStats(friends=lambda: set())
        live.thread = object()   # don't look for friends
        calls = []
        real = live.sample
        live.sample = lambda fig, friends=True: calls.append(threading.current_thread().name) or real(fig, False)
        v = live.latest({"iface": ""})
        self.assertIn("cpu", v)
        self.assertEqual(calls, [threading.current_thread().name])
        deadline = time.monotonic() + 3
        while "figures" not in calls and time.monotonic() < deadline:
            live.latest({"iface": ""})
            time.sleep(0.1)
        self.assertIn("figures", calls)   # read again, in the background
        live.asked = -1e9                 # the screen stops asking: the reader ends
        live.sampler.join(2.5)
        self.assertFalse(live.sampler.is_alive())

class PausedLine(unittest.TestCase):
    def test_paused_line_keeps_moving_in_place(self):
        """Paused: the playhead stays, the burst keeps sounding there and the bits keep streaming in."""
        bits = d.phrase_bits("joy")
        a = d.wire_points(bits, 60.0, 300.0, 10.0, 100, 1100, 500, crawl=60.0)
        b = d.wire_points(bits, 60.0, 300.0, 10.4, 100, 1100, 500, crawl=60.4)
        self.assertEqual(a[0][0][0], b[0][0][0])         # the bits start at the same playhead
        self.assertNotEqual(a[0], b[0])                  # ... but have moved along
        self.assertNotEqual(a[1], b[1])                  # the burst oscillates
        xs = lambda segs: (min(x for s in segs for x, _ in s), max(x for s in segs for x, _ in s))
        self.assertEqual(xs(a[1]), xs(b[1]))             # in place


class LogoLine(unittest.TestCase):
    """The nothing-playing logo's line: the phrase's bits flow into the analogue part, which runs on."""

    def test_bits_do_not_flash_as_they_move(self):
        """A run of the bits line moved by a fraction of a pixel keeps the same ink, pixel for pixel
        shifted: its edge pixels get their exact share, so it can't flash."""
        if pygame is None:
            self.skipTest("pygame not installed")
        os.environ["SDL_VIDEODRIVER"] = "dummy"
        pygame.init()
        sc = d.Screen.__new__(d.Screen)
        sc.pg = pygame
        inks, widths = [], []
        for i in range(8):
            surf = pygame.Surface((60, 40))
            surf.fill((0, 0, 0))
            dx = i / 8
            sc.square_lines(surf, (200, 200, 200), [(10 + dx, 30), (25 + dx, 30), (25 + dx, 10), (40 + dx, 10)], 5.3)
            a = pygame.surfarray.array3d(surf)[:, :, 0]
            inks.append(int(a.sum()))
            widths.append(int(a[:, 20].sum()))   # across the upright run
        self.assertLess(max(inks) - min(inks), 0.01 * max(inks))
        self.assertLess(max(widths) - min(widths), 0.02 * max(widths))

    def test_phase_keeps_the_logos_crests(self):
        for i, x in enumerate(d.LOGO_HALVES):
            self.assertAlmostEqual(d.logo_phase(x), i * 3.141592653589793)
        xs = range(d.LOGO_BITS[1], d.LOGO_END, 5)
        self.assertTrue(all(d.logo_phase(a) < d.logo_phase(b) for a, b in zip(xs, xs[1:])))

    def test_bits_stream_into_the_analogue_part(self):
        sc = d.Screen.__new__(d.Screen)
        bits = d.phrase_bits("joy")
        digital, analog = d.Screen.logo_line(sc, bits, 0.0)
        self.assertEqual(analog[0], digital[-1])   # one line: the bits run into the sound
        self.assertTrue(all(d.LOGO_BITS[0] <= x <= d.LOGO_BITS[1] for x, _ in digital))
        # The bit nearest the analogue part at t = 0 is the phrase's first; a bit later the next one.
        self.assertEqual(digital[-2][1] < d.LOGO_MID, bool(bits[0]))
        later, _ = d.Screen.logo_line(sc, bits, 1.01 / d.BIT_RATE)
        self.assertEqual(later[-2][1] < d.LOGO_MID, bool(bits[1]))
        # The analogue part stays inside the logo's envelope and moves with time.
        self.assertTrue(all(abs(y - d.LOGO_MID) <= max(d.LOGO_ENV) + 1e-6 for _, y in analog))
        far = [y for x, y in analog if x > d.LOGO_BITS[1] + d.LOGO_JOIN]
        self.assertTrue(far)
        _, moved = d.Screen.logo_line(sc, bits, 0.2)
        self.assertNotEqual(analog, moved)


    def test_analogue_starts_at_the_bit_going_in(self):
        """The analogue line starts at the level of the bit going in, not the middle, and swings to
        the new level quickly (within LOGO_SWING) when that bit changes."""
        sc = d.Screen.__new__(d.Screen)
        bits = [1, 0]
        up, down = d.LOGO_MID - d.LOGO_BIT_AMP, d.LOGO_MID + d.LOGO_BIT_AMP
        start = lambda t: d.Screen.logo_line(sc, bits, t)[1][0][1]
        self.assertAlmostEqual(start(0.3 / d.BIT_RATE), up)
        self.assertAlmostEqual(start(1.3 / d.BIT_RATE), down)
        mid = start(1 / d.BIT_RATE + d.LOGO_SWING / 2)      # half way through the swing
        self.assertLess(up + 5, mid)
        self.assertLess(mid, down - 5)
        self.assertAlmostEqual(start(1 / d.BIT_RATE + d.LOGO_SWING), down)
        # It eases back to the ripple: past LOGO_JOIN the line is the logo's own.
        _, a = d.Screen.logo_line(sc, bits, 0.3 / d.BIT_RATE)
        _, b = d.Screen.logo_line(sc, [0, 1], 0.3 / d.BIT_RATE)
        for (x, y1), (_, y2) in zip(a, b):
            if x >= d.LOGO_BITS[1] + d.LOGO_JOIN:
                self.assertAlmostEqual(y1, y2)


class BurstDirection(unittest.TestCase):
    def test_wire_sound_runs_into_the_bits(self):
        """On the wire line the bits come in from the right; the burst's ripple runs left to right,
        towards the playhead, into them."""
        def crest(t):   # x of the burst's highest point (y smallest), well inside its envelope
            _, burst, _ = d.wire_points([1, 0], 50, 100, t, 100, 1100, 50)
            pts = [pt for seg in burst for pt in seg if 600 - 40 < pt[0] < 600 - 8]
            return min(pts, key=lambda q: q[1])[0]
        dt = 0.02   # a small step: the crest moves well under half a ripple
        moves = [crest(t + dt) - crest(t) for t in (1.0, 1.3, 1.7)]
        self.assertTrue(sum(1 for m in moves if m > 0) >= 2, moves)


class Smooth(unittest.TestCase):
    """What keeps the strip from flickering or jumping on a slow Pi."""

    def test_position_moves_between_readings(self):
        app = d.App.__new__(d.App)
        app.polled_at, app.shown_el, app.shown_at = 100.0, 0.0, None
        now = {"elapsed": 10.0, "duration": 200}
        self.assertAlmostEqual(app.elapsed(now, True, clock=lambda: 100.25), 10.25)
        self.assertAlmostEqual(app.elapsed(now, True, clock=lambda: 100.45), 10.45)
        app.polled_at = 100.5   # a fresh reading a hair behind the clock: keep moving, a little slower
        el = app.elapsed({"elapsed": 10.40, "duration": 200}, True, clock=lambda: 100.5)
        self.assertTrue(10.45 < el < 10.5, el)
        app.polled_at = 101.0   # a seek back is taken at once
        self.assertAlmostEqual(app.elapsed({"elapsed": 3.0, "duration": 200}, True, clock=lambda: 101.0), 3.0)
        self.assertAlmostEqual(app.elapsed({"elapsed": 3.0, "duration": 200}, False, clock=lambda: 109.0), 3.0)
        self.assertAlmostEqual(app.elapsed({"elapsed": 199.9, "duration": 200}, True, clock=lambda: 109.0), 200)

    def test_late_readings_are_steered_in_not_jumped(self):
        """Readings that land up to a tenth of a second off move the line at a steady pace: no step
        between frames is ever much bigger or smaller than the time between them."""
        app = d.App.__new__(d.App)
        app.polled_at, app.shown_el, app.shown_at = 0.0, 0.0, None
        r = __import__("random").Random(3)
        shown, frame, reading = [], 1 / 30, {"elapsed": 0.0, "duration": 1000}
        for i in range(1, 30 * 20):
            at = i * frame
            if i % 15 == 0:   # every half second, a reading up to 0.1 s off
                app.polled_at = at
                reading = {"elapsed": at + r.uniform(-0.1, 0.1), "duration": 1000}
            shown.append(app.elapsed(reading, True, clock=lambda: at))
        steps = [b - a for a, b in zip(shown, shown[1:])]
        self.assertTrue(all(0 <= s < 2.5 * frame for s in steps), (min(steps), max(steps)))
        self.assertAlmostEqual(shown[-1], 20.0, delta=0.15)

    def test_faint_line_does_not_shimmer(self):
        a = [d.faint_noise(x, 1.00) for x in range(0, 600, 3)]
        b = [d.faint_noise(x, 1.20) for x in range(0, 600, 3)]   # a few frames later: the same
        c = [d.faint_noise(x, 1.30) for x in range(0, 600, 3)]   # renewed 4 times a second
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertTrue(all(abs(v) <= 0.8 for v in a))

class Helpers(unittest.TestCase):
    def test_times(self):
        self.assertEqual(d.fmt_time(134.9), "2:14")
        self.assertEqual(d.fmt_time(3725), "1:02:05")
        self.assertEqual(d.fmt_time(-3), "0:00")
        self.assertEqual(d.parse_hms("0:05:21.000"), 321)
        self.assertIsNone(d.parse_hms("junk"))
        self.assertEqual(d.pretty_format("192000:24:2"), "24 / 192")
        self.assertEqual(d.pretty_format("44100:16:2"), "16 / 44.1")

    def test_settings(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "display.conf")
            self.assertEqual(d.read_settings(p), {"title": True, "saver_minutes": 1, "progress": "wire",
                                                   "art_speed": 5, "render": "native", "idle": "details"})
            with open(p, "w") as f:
                f.write("title = off\nsaver_minutes = 10\nprogress = classic\nart_speed = 2.4\nrender = scaled\nidle = record\n# x = y\n")
            self.assertEqual(d.read_settings(p), {"title": False, "saver_minutes": 10, "progress": "classic",
                                                  "art_speed": 2.4, "render": "scaled", "idle": "record"})

    def test_hdmi_status(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertFalse(d.hdmi_connected(t))
            os.makedirs(os.path.join(t, "card1-HDMI-A-1"))
            with open(os.path.join(t, "card1-HDMI-A-1", "status"), "w") as f:
                f.write("disconnected\n")
            self.assertFalse(d.hdmi_connected(t))
            os.makedirs(os.path.join(t, "card1-HDMI-A-2"))
            with open(os.path.join(t, "card1-HDMI-A-2", "status"), "w") as f:
                f.write("connected\n")
            self.assertTrue(d.hdmi_connected(t))

    def test_didl(self):
        xml = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
               'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
               '<item id="1"><dc:title>So What</dc:title><upnp:artist>Miles Davis</upnp:artist>'
               '<upnp:albumArtURI>http://nas/art.jpg</upnp:albumArtURI>'
               '<res duration="0:09:22.000" protocolInfo="http-get:*:audio/flac:*">http://nas/1.flac</res>'
               '</item></DIDL-Lite>')
        t = d.didl_track(xml)
        self.assertEqual((t["title"], t["artist"], t["art"], t["duration"], t["uri"]),
                         ("So What", "Miles Davis", "http://nas/art.jpg", 562, "http://nas/1.flac"))
        self.assertEqual(d.didl_track(""), {})
        self.assertEqual(d.didl_track("<not xml"), {})

    def test_ss(self):
        text = ("0      0      192.0.2.70:43210      151.101.2.1:443\n"
                "\t cubic wscale:7,7 rto:204 rtt:3.1/1.5 bytes_sent:500 bytes_received:123456 "
                "segs_in:100 rcv_ooopack:4 rcv_space:14480\n"
                "0      0      127.0.0.1:6600      127.0.0.1:40000\n"
                "\t cubic bytes_received:99999999\n")
        conns = netmon.parse_ss(text)
        self.assertEqual(conns[0], {"peer": "151.101.2.1:443", "received": 123456, "ooo": 4})
        self.assertTrue(netmon.is_loopback(conns[1]["peer"]))
        self.assertFalse(netmon.is_loopback("[2606:4700::1]:443"))


class StreamHealthColour(unittest.TestCase):
    good = {"playing": True, "smooth": True, "link_up": True, "signal": -50, "iface": "wlan0",
            "link_mbps": 300, "need_bps": 1_500_000, "ooo": 0}

    def run_of(self, n, **change):
        return [dict(self.good)] * (60 - n) + [dict(self.good, **change)] * n

    def test_good(self):
        self.assertEqual(d.classify([self.good] * 60), "good")
        self.assertEqual(d.classify([]), "good")

    def test_stall_is_impacted(self):
        self.assertEqual(d.classify(self.run_of(3, smooth=False)), "impacted")
        self.assertEqual(d.classify(self.run_of(1, link_up=False)), "impacted")

    def test_warning_signs_are_at_risk(self):
        self.assertEqual(d.classify(self.run_of(1, smooth=False)), "at risk")   # one hiccup
        self.assertEqual(d.classify(self.run_of(1, signal=-80)), "at risk")
        self.assertEqual(d.classify(self.run_of(1, ooo=3)), "at risk")
        self.assertEqual(d.classify(self.run_of(1, link_mbps=5)), "at risk")    # 2.5 Mb/s usable < 2 x 1.5

    def test_warning_fades_after_30_seconds(self):
        old = [dict(self.good, signal=-80)] + [dict(self.good)] * 30
        self.assertEqual(d.classify(old), "good")
        self.assertEqual(d.classify(old[:-1]), "at risk")

    def test_not_playing_is_not_a_stall(self):
        self.assertEqual(d.classify(self.run_of(5, playing=False, smooth=False)), "good")



class SharedSampler(unittest.TestCase):
    """The screen reads the control service's sampler over a local socket; the connection is its lease."""

    def test_feed(self):
        h = d.StreamHealth("/nonexistent")
        h.running.set()
        wlan = [1000, 100, 0, 3.2, 0, 1, -50, 300]
        h.feed({"sample": {"wlan0": wlan, "_mpd": [1, 1411, 1], "_music": [180000, 0]}}, iface="wlan0")
        self.assertEqual(h.state, "good")
        self.assertEqual(h.figures, {"iface": "wlan0", "signal": -50, "link": 300, "need": 1411000,
                                     "disconnects": 0})
        self.assertEqual(h.samples[-1]["need_bps"], 1411000)
        for _ in range(3):
            h.feed({"sample": {"wlan0": wlan, "_mpd": [1, 1411, 0]}}, iface="wlan0")
        self.assertEqual(h.state, "impacted")   # mpd stopped keeping time
        h.feed({"sample": {"wlan0": [0, 0, 0, None, 0, 0, None, None], "_mpd": [1, 1411, 1]}}, iface="wlan0")
        self.assertEqual(h.figures["disconnects"], 1)

    def test_other_player_rate_from_the_music_connection(self):
        h = d.StreamHealth("/nonexistent")
        h.running.set()
        h.feed({"sample": {"eth0": [0, 0, 0, 1.0, 0, 1, None, 100], "_mpd": [0, 0, 1], "_music": [40000, 5]}},
               iface="eth0")
        self.assertEqual(h.samples[-1]["need_bps"], 320000)
        self.assertEqual(h.state, "at risk")   # out-of-order packets: the server is resending

    def test_lease_follows_the_connection(self):
        class Monitor:
            def __init__(self):
                self.watchers, self.seq = {}, 0

            def watch(self, name):
                self.watchers[name] = True

            def unwatch(self, name):
                self.watchers.pop(name, None)

            def since(self, after, name):
                self.seq += 1
                return {"seq": self.seq, "audio": "44100:16:2", "other": "",
                        "samples": [{"eth0": [0, 0, 0, 1.0, 0, 1, None, 1000], "_mpd": [1, 1411, 1]}]}

        import socket
        import time
        m = Monitor()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "net", "net.sock")
            srv = netmon.serve_local(m, path, group="no-such-group-here")
            try:
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
                c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                c.connect(path)
                line = json.loads(c.makefile("r").readline())
                self.assertEqual(line["audio"], "44100:16:2")
                self.assertIn("_mpd", line["sample"])
                self.assertEqual(list(m.watchers), [netmon.LOCAL_PREFIX + "1"])
                c.close()
                for _ in range(40):
                    if not m.watchers:
                        break
                    time.sleep(0.1)
                self.assertEqual(m.watchers, {})   # closing the connection ends the lease
            finally:
                srv.close()

    def test_the_sampler_pings_nothing(self):
        src = read("src", "mucstream", "mucstream_netmon.py")
        self.assertNotIn('"ping"', src)
        self.assertNotIn("Pinger", src)
        self.assertFalse(hasattr(netmon, "Pinger"))


class PiModel(unittest.TestCase):
    def test_names(self):
        for raw, name, short in (("Raspberry Pi 5 Model B Rev 1.0", "Raspberry Pi 5", "Raspberry Pi 5"),
                                 ("Raspberry Pi 3 Model B Plus Rev 1.3", "Raspberry Pi 3 B+", "Pi 3 B+"),
                                 ("Raspberry Pi 2 Model B Rev 1.1", "Raspberry Pi 2", "Raspberry Pi 2"),
                                 ("Raspberry Pi Zero 2 W Rev 1.0", "Raspberry Pi Zero 2 W", "Pi Zero 2 W")):
            with tempfile.NamedTemporaryFile("w") as f:
                f.write(raw + "\0")
                f.flush()
                self.assertEqual(d.pi_model(f.name), name)
            self.assertEqual(d.short_pi(name), short)
        self.assertEqual(d.pi_model("/nonexistent"), "")


class Packaging(unittest.TestCase):
    def test_every_unit_is_installed_enabled_and_removed(self):
        meson, postinst, prerm = read("meson.build"), read("debian", "mucstreamer.postinst"), \
            read("debian", "mucstreamer.prerm")
        units = os.listdir(os.path.join(SRC, "systemd"))
        for f in units:
            if f.endswith((".service", ".timer")):
                self.assertIn(f"systemd/{f}", meson)
                # A service its timer starts is enabled and removed through the timer.
                timer = f[:-len(".service")] + ".timer"
                name = timer if f.endswith(".service") and timer in units else f
                self.assertIn(name, postinst)
                self.assertIn(name, prerm)

    def test_display_user_and_groups(self):
        users = read("systemd", "mucstream.sysusers")
        self.assertRegex(users, r"(?m)^u mucstream-display ")
        self.assertRegex(users, r"(?m)^m mucstream-display video$")
        self.assertRegex(users, r"(?m)^m mucstream-display render$")
        unit = read("systemd", "mucstream-display.service")
        self.assertIn("User=mucstream-display", unit)
        self.assertIn("CPUSchedulingPolicy=idle", unit)
        self.assertIn("SDL_VIDEODRIVER=kmsdrm", unit)

    def test_never_touches_the_sound_card(self):
        code = read("src", "mucstream", "mucstream_display.py")
        self.assertNotRegex(code, r"/dev/snd|alsaaudio|pygame\.mixer\.init|SDL_AUDIODRIVER")
        self.assertIn("pygame.display.init()", code)   # never pygame.init(), which opens audio too

    def test_depends(self):
        control = read("debian", "control")
        for pkg in ("python3-pygame", "libegl1", "libgles2", "libgl1-mesa-dri", "iproute2"):
            self.assertRegex(control, rf"(?m)^ {re.escape(pkg)},$")



try:
    import pygame  # noqa: F401
except ImportError:
    pygame = None


@unittest.skipIf(pygame is None, "pygame not installed")
class Render(unittest.TestCase):
    """Each screen drawn once with SDL's off-screen driver; set MUCSTREAM_RENDER_DIR to keep the PNGs."""

    @classmethod
    def setUpClass(cls):
        os.environ["SDL_VIDEODRIVER"] = "dummy"
        d.FONTS = os.path.join(SRC, "www", "fonts")
        d.WWW = os.path.join(SRC, "www")

        class H:
            state = "good"
            figures = {"iface": "wlan0", "signal": -37, "link": 351, "rtt": 3.2, "disconnects": 0}
        cls.screen = d.Screen(H(), size=(1920, 1080))   # a 1080p TV, drawn at its own size
        cls.out = os.environ.get("MUCSTREAM_RENDER_DIR")

    @classmethod
    def tearDownClass(cls):
        cls.screen.close()

    def save(self, name):
        if self.out:
            pygame.image.save(self.screen.win, os.path.join(self.out, name + ".png"))

    def test_hebrew_line(self):
        """A Hebrew title is drawn from right to left in its own letters, no taller than any other line; cut,
        it ends in … on the left."""
        sc = self.screen

        def line(s, width=1000):
            img = sc.render_line(s, "inter_600.ttf", d.TITLE_SIZE, d.TITLE_COLOUR, width)
            return img.get_size(), pygame.image.tobytes(img, "RGBA")
        self.assertNotEqual(line("אב")[1], line("בא")[1])
        self.assertNotEqual(line("אב")[1], line("גד")[1])   # not a box for each
        self.assertEqual(line("שלום")[0][1], line("Hello")[0][1])
        self.assertLessEqual(line("ירושלים של זהב " * 20)[0][0], 1000)

    def test_now_playing(self):
        sc = self.screen
        for health in ("good", "at risk", "impacted"):
            bg = sc.now_playing_background((5, -3))
            sc.win.blit(bg, (0, 0))
            rect = sc.draw_strip(sc.win, bg, {"duration": 321, "elapsed": 134}, "love is on the pathway to joy",
                                 3.3, health, True)
            self.assertEqual(rect.bottom, sc.size[1])
            self.save("now-playing-" + health.replace(" ", "-"))
        for el in (4, 40):
            sc.draw_strip(sc.win, bg, {"duration": 321, "elapsed": el}, "love is on the pathway to joy", 3.3,
                          "good", True)
            self.save(f"now-playing-wire-{el}s")
        sc.draw_strip(sc.win, bg, {"duration": 321, "elapsed": 134}, "love is on the pathway to joy", 3.3,
                      "good", True, "classic")
        self.save("now-playing-classic")

    def test_no_cover_record(self):
        """A track with no cover: a 45 in the art's place, its label printed with the live figures."""
        sc = self.screen
        v = {"cpu": 12, "temp": 48.2, "mem": 31, "uptime": 273600, "power": "OK", "output": "spdif",
             "card": "Digi2 Pro", "pi": "Raspberry Pi 5", "services": {"mpd": "active", "upmpdcli": "active"}, "iface": "wlan0",
             "band": "5 GHz", "signal": -37, "link": 866, "need": 1.1e6, "address": "192.0.2.70",
             "rx": 1.2e6, "tx": 1e5, "disconnects": 0, "friends": ["duet", "triad"]}
        lines = d.label_lines(v, "24 / 192", "1.37.1", "quintet")
        self.assertEqual(lines["title"], "QUINTET")
        self.assertEqual(lines["right"][3], [("mpd", None, d.HEALTH_COLOURS["good"])])
        self.assertEqual(lines["net"][1], (" · −37 dBm", d.hint("signal", -37), None))   # figures keep their hint
        self.assertEqual(lines["left"][0], [("Raspberry Pi 5", None, None)])
        self.assertEqual(len(lines["left"]), len(lines["right"]))   # no uptime: the columns are level
        self.assertEqual(lines["left"][1][1], ("12 %", d.hint("cpu", 12), None))
        cols = [c for _, c, _ in lines["link"]]
        self.assertEqual((cols[0], cols[2]), (d.LABEL_INK, d.LABEL_INK))   # "Music / link" and the rates in ink
        self.assertEqual(cols[1], d.hint("music", 0.25))   # the percentage in its hint (1.1 of 433 Mb/s)
        self.assertTrue(lines["link"][1][0].endswith("%"))   # only the percentage is coloured
        rim = "".join(text for text, _, _ in lines["rim"])
        self.assertNotIn("Friends", rim)
        self.assertIn("0 disconnects", rim)
        eth = d.label_lines(dict(v, iface="eth0", signal=None, util=3.0), "", "", "duet")["net"]
        self.assertEqual("".join(x for x, _, _ in eth), "ETHERNET · 3.0 %")   # no "busy": the colour says it
        try:
            sc.set_caption("Sunday Morning", "Some Artist · Some Album", d.quality("FLAC", "192000:24:2"))
            t0 = time.monotonic()
            sc.set_record(lines)
            first = time.monotonic() - t0
            art = sc.art
            sc.set_record(lines)
            self.assertIs(sc.art, art)   # drawn again only when the figures change
            t0 = time.monotonic()
            sc.set_record(d.label_lines(dict(v, cpu=13), "24 / 192", "1.37.1", "quintet"))
            again = time.monotonic() - t0
            self.assertIsNot(sc.art, art)
            self.assertEqual(sc.art.get_size(), (int(sc.s(d.ART)),) * 2)
            mid = sc.art.get_at((sc.art.get_width() // 2 + int(sc.s(d.ART) * 0.08), sc.art.get_height() // 2))
            self.assertLess(sum(abs(a - b) for a, b in zip(mid[:3], d.LABEL_PAPER)), 60)   # the label's paper
            bg = sc.now_playing_background((d.ART_X, d.ART_Y))
            sc.win.blit(bg, (0, 0))
            sc.draw_strip(sc.win, bg, {"duration": 321, "elapsed": 134}, "joy", 3.3, "good", True)
            wave, (wx, wy) = sc.label_wave(3.3, sc.bits("joy"))
            wave = wave.copy()
            sc.win.blit(wave, (int(sc.s(d.ART_X)) + wx, int(sc.s(d.ART_Y)) + wy))
            self.save("now-playing-record")
            later, _ = sc.label_wave(3.6, sc.bits("joy"))
            self.assertNotEqual(pygame.image.tobytes(wave, "RGB"), pygame.image.tobytes(later, "RGB"))   # it moves
            sc.win.blit(bg, (0, 0))
            sc.draw_strip(sc.win, bg, {"duration": 321, "elapsed": 134}, "joy", 3.3, "good", False)
            self.save("paused-record")   # paused: no times at the ends
            print(f"record: first {first * 1000:.0f} ms, again {again * 1000:.0f} ms")
        finally:
            sc.art = sc.art_for = sc.record_for = None
            sc.set_caption("", "", "")

    def test_song_lines_under_the_art(self):
        """As in the app: the song, Artist · Album, the format, left-aligned with the art, cut to its width."""
        sc = self.screen
        art = pygame.Surface((1200, 1200))
        art.fill((40, 90, 160))
        sc.art, sc.art_for = sc.opaque(pygame.transform.smoothscale(art, (int(sc.s(d.ART)),) * 2)), ("t", "")
        try:
            sc.set_caption("Shine On You Crazy Diamond (Parts I–V) and a very long name that will not fit",
                           "Pink Floyd · Wish You Were Here", d.quality("FLAC", "96000:24:2"))
            card = sc.art_card()
            self.assertIs(card, sc.art_card())   # drawn once until something changes
            self.assertEqual(card.get_size(), (int(sc.s(d.ART)), int(sc.s(d.ART + d.CAPTION_H))))
            below = card.subsurface(pygame.Rect(0, int(sc.s(d.ART)), card.get_width(),
                                                card.get_height() - int(sc.s(d.ART))))
            ink = pygame.mask.from_threshold(below, d.TITLE_COLOUR + (255,), (40, 40, 40, 255))
            brass = pygame.mask.from_threshold(below, d.BRASS + (255,), (30, 30, 30, 255))
            self.assertGreater(ink.count(), 200)
            self.assertGreater(brass.count(), 20)
            self.assertLess(max(x for x, _ in ink.outline() or [(0, 0)]), card.get_width())
            bg = sc.now_playing_background((d.ART_X, d.ART_Y))
            sc.win.blit(bg, (0, 0))
            sc.draw_strip(sc.win, bg, {"duration": 321, "elapsed": 134}, "joy", 3.3, "good", True)
            self.save("now-playing-lines")
        finally:
            sc.art = sc.art_for = None
            sc.set_caption("", "", "")

    def test_format_line_like_the_app(self):
        self.assertEqual(d.quality("FLAC", "96000:24:2"), "FLAC 96/24")
        self.assertEqual(d.quality("FLAC", "44100:16:2"), "FLAC 44.1/16")
        self.assertEqual(d.quality("MP3", "44100:16:2", 320), "MP3 320")
        self.assertEqual(d.quality("DSD", "dsd64:2"), "DSD DSD64")
        self.assertEqual(d.codec_name("audio/x-flac"), "FLAC")
        self.assertEqual(d.codec_name("", "http://nas/music/a.flac"), "FLAC")
        self.assertEqual(d.codec_name("", "/music/a.m4a"), "AAC")
        self.assertEqual(d.didl_track('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                                      'xmlns:dc="http://purl.org/dc/elements/1.1/" '
                                      'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"><item>'
                                      '<dc:title>T</dc:title><upnp:album>A</upnp:album>'
                                      '<res protocolInfo="http-get:*:audio/flac:*">http://x/y</res>'
                                      '</item></DIDL-Lite>')["mime"], "audio/flac")

    def test_graphics_chip_frames(self):
        """Drawing through a renderer (SDL's software one here): the art is a texture moved by the
        renderer, only the strip is sent each frame, and the picture matches the whole-frame path."""
        class H:
            state = "good"
        gpu = d.Screen(H(), size=(1280, 720), gpu=True)
        try:
            self.assertIsNotNone(gpu.gpu)
            art = pygame.Surface((400, 600))
            art.fill((200, 40, 40))
            gpu.art, gpu.art_for = gpu.opaque(art), ("a", "")
            now = {"duration": 321, "elapsed": 134}
            bg = gpu.now_playing_background((300, 20))
            self.assertEqual(bg.get_at((640, 300))[:3], (0, 0, 0))   # the art is not in the background
            for i, pos in enumerate(((300, 20), (310, 22))):
                spent = gpu.show_now_playing(bg, i == 0, pos, now, "joy", 3.3, "good", True, "wire")
                self.assertGreater(spent, 0)
                shot = gpu.gpu.to_surface()
                # The art is drawn centred in its square, where the chip put it this frame.
                x = pos[0] + d.ART // 2
                self.assertEqual(shot.get_at((x, pos[1] + 300))[:3], (200, 40, 40))
                self.assertEqual(shot.get_at((pos[0] + 20, pos[1] + 300))[:3], (0, 0, 0))   # pillarbox
            self.assertEqual(gpu.strip_tex.get_rect().size, (1280, 720 - d.STRIP_TOP))
            # The strip in the shot is the strip that was drawn.
            strip = pygame.Rect(0, d.STRIP_TOP, 1280, 720 - d.STRIP_TOP)
            self.assertEqual(pygame.image.tobytes(shot.subsurface(strip), "RGB"),
                             pygame.image.tobytes(gpu.win.subsurface(strip), "RGB"))
            # No art: the detailed screen with the line, through the chip; the line matches what was drawn.
            gpu.show_idle(gpu.idle_parts({"services": {}}, "1.32.1", ""), 3.3, (0, 0), (0, 1), d.W / 2,
                          (now, "joy", "good", True, "wire"))
            shot = gpu.gpu.to_surface()
            self.assertEqual(pygame.image.tobytes(shot.subsurface(strip), "RGB"),
                             pygame.image.tobytes(gpu.win.subsurface(strip), "RGB"))
            gpu.win.fill((9, 9, 9))
            gpu.present()   # the slow screens: the whole picture
            self.assertEqual(gpu.gpu.to_surface().get_at((5, 5))[:3], (9, 9, 9))
        finally:
            gpu.gpu = gpu.strip_tex = gpu.art_tex = gpu.bg_tex = gpu.full_tex = None
            gpu.window.destroy()   # not close(): that would end the display for the other tests

    def test_systemctl_stop_ends_it(self):
        """SIGTERM ends the service: SDL must not swallow it as a Quit event (which reopened the screen
        and made systemd wait 90 s, then kill it)."""
        import signal
        self.assertEqual(os.environ.get("SDL_NO_SIGNAL_HANDLERS"), "1")
        old = signal.getsignal(signal.SIGTERM)
        try:
            d.stop_on_sigterm()
            with self.assertRaises(SystemExit):
                os.kill(os.getpid(), signal.SIGTERM)
                time.sleep(1)
        finally:
            signal.signal(signal.SIGTERM, old)

    def test_4k_is_drawn_at_1080p(self):
        """A 4K screen is drawn at 1080 rows and scaled up by the graphics chip."""
        class H:
            state = "good"
        big = d.Screen(H(), size=(3840, 2160), gpu=True)
        try:
            self.assertEqual(big.win.get_size(), (1920, 1080))
            self.assertEqual(big.gpu.logical_size, (1920, 1080))
            self.assertEqual(big.k, 1.5)
        finally:
            big.gpu = big.strip_tex = big.art_tex = big.full_tex = None
            big.window.destroy()

    def test_nothing_to_play_shows_the_purple_record(self):
        """Stopped, with idle = record: the purple record, no strip; then a track with no cover plays: the usual one, at once."""
        app = d.App.__new__(d.App)
        app.settings = dict(d.read_settings("/nonexistent"), idle="record")
        app.phrases, app.phrases_seen, app.phrase_i = ["one phrase"], d.phrases_stamp(), 0
        app.version, app.last_format, app.polled_at, app.shown_el, app.shown_at = "1", "", 0.0, 0.0, None
        sc, seen = self.screen, []

        class P:
            def poll(self):
                if len(seen) < 3:
                    return {"state": "stop"}
                return {"state": "play", "key": "mpd:7", "elapsed": 1.0, "duration": 200.0, "title": "t",
                        "artist": "", "album": "", "codec": "", "art": "", "uri": "", "format": "", "kbps": 0}

        class Live:
            def latest(self, fig):
                return {}

        class Health:
            figures, state = {}, "good"
            running = threading.Event()

        app.player, app.live, app.health = P(), Live(), Health()
        real, old = sc.show_now_playing, d.hdmi_connected

        def show(bg, whole, pos, now, phrase, t, *rest, **kw):
            real(bg, whole, pos, now, phrase, t, *rest, **kw)
            side = int(sc.s(d.ART))
            seen.append((now is None, sc.art.get_at((side // 2 + int(side * .08), side // 2))[:3]))
            if now is None and len(seen) == 3:
                self.save("nothing-to-play")
            if now is not None or len(seen) > 100:
                raise StopIteration
            app.polled_at = 0.0
            return 0.0

        sc.show_now_playing, d.hdmi_connected = show, lambda: True
        try:
            with self.assertRaises(StopIteration):
                app.loop(sc)
        finally:
            sc.show_now_playing, d.hdmi_connected = real, old
            sc.art = sc.art_for = sc.record_for = sc.cover = None
            sc.record_idle = False
        self.assertEqual(seen[0], (True, d.IDLE_PAPER))
        self.assertEqual(seen[-1], (False, d.LABEL_PAPER))

    def test_the_drift_never_stops(self):
        """Each track's art starts at the left (the same one played again after a stop, too), then drifts on,
        through a long pause as well, when the record takes its place (burn-in)."""
        app = d.App.__new__(d.App)
        app.settings = dict(d.read_settings("/nonexistent"), saver_minutes=0)   # a pause is a long one at once
        app.phrases, app.phrases_seen, app.phrase_i = ["one phrase"], d.phrases_stamp(), 0
        app.version, app.last_format, app.polled_at, app.shown_el, app.shown_at = "1", "", 0.0, 0.0, None
        polls, drift = [], []
        script = [("play", 7), ("play", 8), ("pause", 8), ("pause", 8), ("play", 8), ("play", 9), ("stop", 9), ("play", 9)]   # one each half second

        class P:
            def poll(self):
                if len(polls) == len(script):
                    raise StopIteration
                polls.append(script[len(polls)])
                return {"state": polls[-1][0], "key": f"mpd:{polls[-1][1]}", "elapsed": 1.0, "duration": 200.0,
                        "title": "t", "artist": "", "album": "", "codec": "", "art": "", "uri": "", "format": "", "kbps": 0}

        class Live:
            def latest(self, fig):
                return {}

        class Health:
            figures, state = {}, "good"
            running = threading.Event()

        app.player, app.live, app.health = P(), Live(), Health()
        real, old = d.art_position, d.hdmi_connected

        def position(t, *a):
            drift.append((len(polls), t))
            return real(t, *a)

        d.art_position, d.hdmi_connected = position, lambda: True
        try:
            with self.assertRaises(StopIteration):
                app.loop(self.screen)
        finally:
            d.art_position, d.hdmi_connected = real, old
            sc = self.screen
            sc.art = sc.art_for = sc.record_for = sc.cover = None
        first = {n: next(t for m, t in drift if m == n) for n, _ in drift}   # as each poll came in
        for n in (1, 2, 6, 8):
            self.assertEqual(first[n], 0, n)
        for n in (3, 4, 5):
            self.assertGreater(first[n] - first[n - 1], 0.3, n)

    def test_long_pause_keeps_the_phrase(self):
        """Paused past saver_minutes the record stands in for the cover; the track must not look new each
        frame (that once switched the phrase every frame, and the bits flashed between two patterns)."""
        app = d.App.__new__(d.App)
        app.settings = dict(d.read_settings("/nonexistent"), saver_minutes=0)
        app.phrases, app.phrases_seen, app.phrase_i = ["one phrase", "another phrase"], d.phrases_stamp(), 0
        app.version, app.last_format, app.polled_at, app.shown_el, app.shown_at = "1", "", 0.0, 0.0, None

        class P:
            def poll(self):
                return {"state": "pause", "key": "mpd:7", "elapsed": 30.0, "duration": 200.0, "title": "t",
                        "artist": "", "album": "", "codec": "", "art": "", "uri": "", "format": "", "kbps": 0}

        class Live:
            def latest(self, fig):
                return {}

        class Health:
            figures, state = {}, "good"
            running = threading.Event()

        app.player, app.live, app.health = P(), Live(), Health()
        sc = self.screen
        seen, real = [], sc.show_now_playing

        def show(bg, whole, pos, now, phrase, t, *rest, **kw):
            seen.append((phrase, sc.record_for is not None))
            if len(seen) >= 6:
                raise StopIteration
            return real(bg, whole, pos, now, phrase, t, *rest, **kw)

        sc.show_now_playing = show
        old = d.hdmi_connected
        d.hdmi_connected = lambda: True
        try:
            with self.assertRaises(StopIteration):
                app.loop(sc)
        finally:
            sc.show_now_playing, d.hdmi_connected = real, old
            sc.art = sc.art_for = sc.record_for = sc.cover = None
        self.assertEqual(set(seen), {("another phrase", True)})   # the record, one phrase frame after frame
        self.assertEqual(app.phrase_i, 1)     # moved on once, for the track

    def test_frame_rate_is_a_fraction_of_the_refresh(self):
        self.assertEqual(d.frame_rate(0.0), 20)   # FPS_MAX
        self.assertEqual(d.frame_rate(d.CPU_SHARE / 20), 20)
        self.assertEqual(d.frame_rate(d.CPU_SHARE / 18), 15)
        self.assertEqual(d.frame_rate(d.CPU_SHARE / 11), 10)
        self.assertEqual(d.frame_rate(1.0), d.FPS_MIN)
        for w in (0.001, 0.02, 0.03, 0.05, 0.08):
            self.assertIn(60 % d.frame_rate(w), (0,))

    def test_no_cover_shows_the_detailed_screen_with_the_line(self):
        """A track with no cover: the detailed screen, every row above the progress line wherever the
        screen has drifted, and the progress line along the bottom."""
        sc = self.screen
        v = {"cpu": 7.0, "temp": 48.2, "mem": 31.0, "uptime": 90000, "power": "OK", "iface": "eth0",
             "signal": None, "link": 1000, "need": 1_100_000, "util": 0.2, "rx": 184000, "tx": 2100,
             "services": {"mpd": "active"}, "output": "analog", "card": "HiFiBerry DAC+", "friends": ["x"]}
        parts = sc.idle_parts(v, "1.32.1", "16 / 44.1",
                              ("Wish You Were Here", "Pink Floyd · Wish You Were Here", "FLAC 44.1/16"))
        names = [p[0] for p in parts]
        self.assertIn("song", names)   # the song's lines, as under album art ...
        self.assertEqual(len([n for n in names if n.startswith("row")]), 4)   # ... in Friends' place
        song = dict((p[0], p) for p in parts)["song"][2]
        self.assertGreater(pygame.mask.from_threshold(song, d.BRASS + (255,), (30, 30, 30, 255)).count(), 10)
        for name, (x, y), img in parts:
            self.assertLessEqual(y + img.get_height() / sc.k + d.IDLE_DRIFT[1], d.STRIP_TOP, name)
        strip = ({"duration": 300, "elapsed": 60}, "joy", "good", True, "wire")
        sc.show_idle(parts, 3.0, (0, d.IDLE_DRIFT[1]), sc.bits("joy"), d.logo_x(0), strip)
        self.save("no-cover-playing")
        line = sc.win.subsurface(pygame.Rect(0, int(sc.s(d.STRIP_TOP)), sc.size[0],
                                             sc.size[1] - int(sc.s(d.STRIP_TOP))))
        lit = pygame.mask.from_threshold(line, (0, 0, 0, 255), (20, 20, 20, 255))
        self.assertLess(lit.count(), line.get_width() * line.get_height())   # the line and times are drawn

    def test_figures_get_a_hint_of_colour(self):
        """Mostly green, then yellow, orange and red as a figure worsens; always light except red."""
        self.assertEqual(d.hint("cpu", None), d.INK)
        levels = [d.hint("cpu", x) for x in (7, 70, 85, 99)]
        self.assertEqual(len(set(levels)), 4)
        g, y, o, r = levels
        self.assertGreater(g[1], g[0])                 # greenish
        self.assertGreater(r[0], r[1] + 60)            # clearly red
        self.assertEqual(d.hint("signal", -50), g)     # signal: lower is worse
        self.assertEqual(d.hint("signal", -90), r)
        self.assertEqual(d.hint("temp", 80), r)        # firmware throttles from 80 °C
        self.assertEqual(d.hint("disconnects", 0), g)

    def test_link_cell(self):
        """Link speed alone, or while music plays: the music's rate over the practical link, and its share."""
        self.assertEqual(d.link_cell({"link": 1000})["value"], "1000 Mb/s")
        c = d.link_cell({"link": 1000, "need": 1_100_000, "iface": "eth0"})
        self.assertEqual(c["value"], "1.1/940 Mb/s")
        self.assertEqual(c["caption"], "Music / link · 0.1 %")
        self.assertEqual(d.link_cell({"link": 866, "need": 4_600_000, "iface": "wlan0"})["value"], "4.6/433 Mb/s")
        self.assertEqual(d.link_cell({})["value"], "–")

    def test_hint_levels_drawn(self):
        """A preview with every level: CPU green, memory yellow, temperature orange, signal red."""
        sc = self.screen
        v = {"cpu": 7.0, "temp": 77.0, "mem": 88.0, "uptime": 90000, "power": "OK", "iface": "wlan0",
             "signal": -84, "link": 433, "need": 4_600_000, "rx": 584000, "tx": 2100, "disconnects": 2,
             "services": {"mpd": "active", "upmpdcli": "active"}, "output": "spdif", "card": "HiFiBerry Digi2 Pro"}
        parts = sc.idle_parts(v, "1.34.1", "24 / 96")
        sc.show_idle(parts, 3.0, (0, 0), sc.bits("joy"), d.logo_x(0), None)
        self.save("hint-levels")

    def test_note_drawn_smaller_in_place(self):
        """The model's note shrinks to NOTE_SCALE, its head (bottom left) at NOTE_LEFT, same height."""
        def box(img):
            area = pygame.Rect(d.NOTE_X0, d.LOGO_LETTERING, img.get_width() - d.NOTE_X0,
                               img.get_height() - d.LOGO_LETTERING)
            rs = pygame.mask.from_surface(img.subsurface(area), 8).get_bounding_rects()
            return rs[0].unionall(rs[1:]).move(area.topleft)
        for name in d.LOGOS.values():
            img = pygame.image.load(os.path.join(d.WWW, name))
            brass = pygame.mask.from_threshold(img, d.LOGO_BRASS + (128,), (60, 60, 60, 255))
            brass.to_surface(surface=img, setcolor=(0, 0, 0, 0), unsetcolor=None)
            before = box(img)
            d.shrink_note(pygame, img)
            after = box(img)
            self.assertAlmostEqual(after.h / before.h, d.NOTE_SCALE, delta=0.03, msg=name)
            self.assertLessEqual(after.left, d.NOTE_LEFT + 2, name)
            self.assertLessEqual(after.right, d.LOGO_END - d.NOTE_INSET + 2, name)   # ends before the line does
            self.assertLessEqual(abs(after.bottom - before.bottom), 2, name)

    def test_changed_rows_drawn_one_a_frame(self):
        """With redraw=1 only one changed part is drawn per call; the rest catch up on later calls."""
        sc = self.screen
        v = {"cpu": 7.0, "temp": 48.0, "mem": 31.0, "iface": "eth0", "link": 1000, "services": {}}
        sc.idle_parts(v, "1.34.1", "")
        drawn = lambda ps: {n: id(img) for n, _, img in ps}
        before = drawn(sc.idle_parts(v, "1.34.1", "", redraw=1))
        v2 = dict(v, cpu=9.0, link=100)   # System and Network rows both change
        first = drawn(sc.idle_parts(v2, "1.34.1", "", redraw=1))
        self.assertEqual(sum(first[n] != before[n] for n in first), 1)
        second = drawn(sc.idle_parts(v2, "1.34.1", "", redraw=1))
        self.assertEqual(sum(second[n] != before[n] for n in second), 2)

    def test_logo_and_host_line_sweep(self):
        """The logo moves its whole width and more, and the host line stays under it, on the screen."""
        sc = self.screen
        v = {"address": "192.0.2.70", "services": {}}
        parts = sc.idle_parts(v, "1.32.1", "")

        def red_columns():
            px = pygame.surfarray.pixels3d(sc.win)
            reds = (px[:, :, 0] > 150) & (px[:, :, 1] < 60)
            cols = reds.any(axis=1).nonzero()[0]
            del px
            return cols.min(), cols.max()
        for lx in d.LOGO_SWEEP:
            sc.show_idle(parts, 3.0, (0, 0), (0, 1), lx)
            lo, hi = red_columns()
            self.assertAlmostEqual((lo + hi) / 2 / sc.k, lx, delta=d.LOGO_BOX[0] / 2)
            if lx == d.LOGO_SWEEP[0]:
                left = hi
            self.save(f"nothing-playing-logo-{lx}")
        self.assertLess(left, lo)   # at the two ends the logo doesn't overlap itself at all

    def test_strip_drawn_off_screen_in_one_blit(self):
        sc = self.screen
        bg = sc.now_playing_background((d.ART_X, d.ART_Y))
        sc.win.blit(bg, (0, 0))
        rect = sc.draw_strip(sc.win, bg, {"duration": 300, "elapsed": 60}, "joy", 2.0, "good", True)
        top = sc.win.subsurface(rect).copy()
        self.assertEqual(pygame.image.tostring(top, "RGB"),
                         pygame.image.tostring(sc.frame.subsurface(rect), "RGB"))
        self.assertNotEqual(pygame.image.tostring(top, "RGB"),
                            pygame.image.tostring(bg.subsurface(rect), "RGB"))   # something was drawn

    def test_black_around_the_art(self):
        sc = self.screen
        art = pygame.Surface((600, 600))
        art.fill((30, 40, 90))
        pygame.draw.ellipse(art, (240, 200, 150), (180, 150, 240, 300))   # a bright face in the middle
        sc.fetch_art = lambda url: art
        sc.art_for = None
        try:
            sc.set_art("test")
            bg = sc.now_playing_background((900, 22))
            w, h = bg.get_size()
            for x in range(0, int(sc.s(900)), max(1, w // 64)):   # left of the art: no ghost of it
                for y in range(0, h, max(1, h // 36)):
                    self.assertEqual(bg.get_at((x, y))[:3], (0, 0, 0), (x, y))
        finally:
            del sc.fetch_art
            sc.art = sc.art_for = None

    def test_nothing_playing(self):
        sc = self.screen
        v = {"cpu": 7.0, "temp": 48.2, "mem": 31.0, "uptime": 90000, "power": "OK", "iface": "wlan0",
             "signal": -41, "link": 433, "disconnects": 0, "address": "192.0.2.70", "band": "5 GHz",
             "rx": 184000, "tx": 2100, "services": {"mpd": "active", "upmpdcli": "failed"},
             "output": "spdif", "card": "HiFiBerry Digi2 Pro", "friends": ["duet"],
             "temps": [48, 48.5, 49], "signals": [-41, -42, -40]}
        parts = sc.idle_parts(v, "1.29.0", "24 / 192")
        self.assertEqual({p[0] for p in parts}, {"host", "row0", "row1", "row2", "row3", "row4"})
        again = sc.idle_parts(v, "1.29.0", "24 / 192")   # nothing changed: nothing drawn again
        self.assertTrue(all(a[2] is b[2] for a, b in zip(parts, again)))
        changed = sc.idle_parts(dict(v, cpu=8.0), "1.29.0", "24 / 192")
        self.assertEqual([a[0] for a, b in zip(parts, changed) if a[2] is not b[2]], ["row0"])
        sc.show_idle(changed, 3.0, (0, 0))
        self.assertEqual(sc.win.get_at((2, 2))[:3], (0, 0, 0))   # black, like the other screens
        self.save("nothing-playing")
        # The logo's own brass line is taken out (it is drawn live): no brass left in the red-only logo.
        px = pygame.PixelArray(sc.logo_red)
        w, h = sc.logo_red.get_size()
        brass = sum(1 for x in range(0, w, 2) for y in range(0, h, 2)
                    if (lambda c: c[3] > 128 and c[1] > 120)(sc.logo_red.unmap_rgb(px[x, y])))
        del px
        self.assertEqual(brass, 0)
        # On a cable there is no signal: how busy the link is takes its place.
        eth = sc.idle_parts(dict(v, iface="eth0", signal=None, link=1000, util=0.2, utils=[0.1, 0.2]),
                            "1.29.0", "")
        sc.show_idle(eth, 3.0, (0, 0))
        self.save("nothing-playing-ethernet")


def _flac(*blocks, padding=8192):
    """A FLAC file's start: fLaC, a STREAMINFO, [blocks] as (type, body), padding last; then "audio"."""
    out, blocks = bytearray(b"fLaC"), [(0, bytes(34))] + list(blocks) + [(1, bytes(padding))]
    for n, (kind, body) in enumerate(blocks):
        out += bytes([kind | (0x80 if n == len(blocks) - 1 else 0)]) + len(body).to_bytes(3, "big") + body
    return bytes(out) + b"\xff\xf8audio"


def _picture(ptype, data, mime="image/jpeg", desc=b""):
    u32 = lambda v: v.to_bytes(4, "big")
    return (6, u32(ptype) + u32(len(mime)) + mime.encode() + u32(len(desc)) + desc
            + u32(1200) + u32(1200) + u32(24) + u32(0) + u32(len(data)) + data)


class EmbeddedArt(unittest.TestCase):
    def test_no_picture(self):
        self.assertIsNone(d.flac_picture(_flac()))
        self.assertIsNone(d.flac_picture(b"ID3\x04 not a bare FLAC"))

    def test_front_cover_wins(self):
        f = _flac(_picture(0, b"other"), _picture(4, b"back"), _picture(3, b"front"))
        self.assertEqual(d.flac_picture(f), ("image/jpeg", b"front"))
        self.assertEqual(d.flac_picture(_flac(_picture(0, b"other"), _picture(4, b"back"))), ("image/jpeg", b"back"))
        self.assertEqual(d.flac_picture(_flac(_picture(3, b"png", "image/png"))), ("image/png", b"png"))

    def test_link_and_broken_blocks_are_skipped(self):
        self.assertIsNone(d.flac_picture(_flac(_picture(3, b"http://x/y.jpg", "-->"))))
        self.assertIsNone(d.flac_picture(_flac((6, b"\x00\x00\x00\x03\x00\x00\x00\x40short"))))

    def test_asks_for_more_when_metadata_runs_past_the_head(self):
        f = _flac(_picture(3, bytes(300000)))
        need = d.flac_picture(f[:1000])
        self.assertIsInstance(need, int)
        self.assertGreater(need, 300000)
        self.assertEqual(d.flac_picture(f[:need]), ("image/jpeg", bytes(300000)))
        self.assertEqual(d.flac_picture(f[:20]), 46)   # STREAMINFO is 4 + 34 bytes; the next header ends at 46

    def test_only_nas_flac_urls(self):
        ok = "http://192.0.2.61:8200/MediaItems/123.flac"
        self.assertEqual(d.embedded_art_source(ok, {"192.0.2.70"}), ok)
        for uri in ("http://127.0.0.1:49149/tunes/track/1.flac",   # a server of upmpdcli's own
                    "http://192.0.2.70:9790/dropbox/1.flac",                     # this streamer
                    "http://192.0.2.61:8200/MediaItems/123.mp3",
                    "https://example.com/x.flac", "", None):
            self.assertEqual(d.embedded_art_source(uri, {"192.0.2.70"}), "", uri)

    def test_fetch_reads_only_the_start_of_the_file(self):
        import http.server, threading, types
        f = _flac(_picture(3, b"\x01" * 400000), padding=8192) + bytes(3 * 2**20)
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                a, b = self.headers["Range"].split("=")[1].split("-")
                seen.append((int(a), int(b)))
                body = f[int(a):int(b) + 1]
                self.send_response(206)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        loaded = []
        stub = types.SimpleNamespace(pg=types.SimpleNamespace(
            error=RuntimeError, image=types.SimpleNamespace(load=lambda b, name: loaded.append((b.read(), name)) or
                                                          types.SimpleNamespace(convert=lambda: "surface"))),
            opaque=lambda img: img.convert())
        real = d.embedded_art_source
        d.embedded_art_source = lambda uri, mine=(): uri    # the test server is on 127.0.0.1
        try:
            uri = "http://127.0.0.1:%d/MediaItems/1.flac" % srv.server_port
            self.assertEqual(d.Screen.fetch_embedded_art(stub, uri), "surface")
        finally:
            d.embedded_art_source = real
            srv.shutdown()
        self.assertEqual(loaded, [(b"\x01" * 400000, "art.jpg")])
        self.assertEqual(seen[0], (0, d.FLAC_HEAD - 1))
        self.assertEqual(len(seen), 2)
        self.assertLess(seen[1][1], 500000)   # never the audio


if __name__ == "__main__":
    unittest.main()
