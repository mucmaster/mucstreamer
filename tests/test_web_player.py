"""The web player's server side: the queue, browsing a library by folder, playing by id (mucstream_player),
covers through the streamer (mucstream_art) and the admin socket's ops for them (mucstream_admin).
A small fake media server answers real UPnP Browse requests; the OpenHome player is faked."""
import base64
import http.server
import os
import re
import sys
import threading
import unittest
import urllib.parse
import xml.etree.ElementTree as ET

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mucstream_admin as admin  # noqa: E402
import mucstream_art as art  # noqa: E402
import mucstream_display as display  # noqa: E402
import mucstream_label as label  # noqa: E402
import mucstream_music as music  # noqa: E402
import mucstream_netmon as netmon  # noqa: E402
import mucstream_player as player  # noqa: E402
import mucstream_settings as settings  # noqa: E402
from unittest import mock  # noqa: E402

from fake_addon import tunes  # noqa: E402
from test_player import FakeRenderer  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"cover" * 20


def didl(*entries):
    out = ['<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
           'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">']
    for e in entries:
        out.append(e)
    out.append("</DIDL-Lite>")
    return "".join(out)


def container(oid, parent, title, cls="object.container.storageFolder", artist=""):
    a = f"<upnp:artist>{artist}</upnp:artist>" if artist else ""
    return f'<container id="{oid}" parentID="{parent}" childCount="3"><dc:title>{title}</dc:title>{a}' \
           f"<upnp:class>{cls}</upnp:class></container>"


def item(oid, parent, title, n, base, art=""):
    a = f"<upnp:albumArtURI>{base}{art}</upnp:albumArtURI>" if art else ""
    return (f'<item id="{oid}" parentID="{parent}"><dc:title>{title}</dc:title><upnp:artist>Miles Davis</upnp:artist>'
            f"<upnp:album>Kind of Blue</upnp:album><upnp:originalTrackNumber>{n}</upnp:originalTrackNumber>{a}"
            f"<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
            f'<res protocolInfo="http-get:*:audio/x-flac:*" duration="0:05:0{n}.000" sampleFrequency="44100" '
            f'bitsPerSample="16">{base}/MediaItems/{oid}.flac</res></item>')


class FakeNas(http.server.BaseHTTPRequestHandler):
    """MiniDLNA, enough of it: a description, Browse, a cover and a redirect."""
    tree = {}       # object id -> (metadata xml, [children xml])
    browses = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/rootDesc.xml":
            body = ('<root xmlns="urn:schemas-upnp-org:device-1-0"><device><friendlyName>nas</friendlyName>'
                    '<UDN>uuid:nas</UDN><deviceType>urn:schemas-upnp-org:device:MediaServer:1</deviceType>'
                    '<serviceList><service><serviceType>urn:schemas-upnp-org:service:ContentDirectory:1</serviceType>'
                    '<controlURL>/ctl/ContentDir</controlURL></service></serviceList></device></root>').encode()
            return self.answer(200, body, "text/xml")
        if self.path == "/AlbumArt/1.jpg":
            return self.answer(200, JPEG, "image/jpeg")
        if self.path == "/notimage":
            return self.answer(200, b"<html>", "text/html")
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.answer(404, b"", "text/plain")

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        root = ET.fromstring(body)
        args = {el.tag: el.text or "" for el in root.iter() if "}" not in el.tag}
        self.browses.append((args["ObjectID"], args["BrowseFlag"], int(args["StartingIndex"])))
        meta, kids = self.tree[args["ObjectID"]]
        if args["BrowseFlag"] == "BrowseMetadata":
            if meta is None:   # as upmpdcli 1.10.2 answers for an album or folder of its own
                return self.answer(500, b"<errorCode>501</errorCode>", "text/xml")
            result, total = didl(meta), 1
        else:
            start, count = int(args["StartingIndex"]), int(args["RequestedCount"])
            result, total = didl(*kids[start:start + count]), len(kids)
            if "$tunes$" in args["ObjectID"] and len(kids[start:start + count]) == count:
                total = 0   # upmpdcli doesn't know the total of a page that came back full
        x = music.xml_escape
        body = ('<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                '<u:BrowseResponse xmlns:u="urn:schemas-upnp-org:service:ContentDirectory:1">'
                f"<Result>{x(result)}</Result><NumberReturned>0</NumberReturned><TotalMatches>{total}</TotalMatches>"
                "</u:BrowseResponse></s:Body></s:Envelope>").encode()
        self.answer(200, body, "text/xml")

    def answer(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class WebPlayer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeNas)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        b = cls.base
        kob = [item(f"t{n}", "alb1", t, n, b, "/AlbumArt/1.jpg")
               for n, t in enumerate(["So What", "Freddie Freeloader", "Blue in Green"], 1)]
        FakeNas.tree = {
            "0": (container("0", "-1", "root"), [container("music", "0", "Music")]),
            "music": (container("music", "0", "Music"), [container("alb1", "music", "Kind of Blue",
                                                                    "object.container.album.musicAlbum", "Miles Davis"),
                                                          container("art1", "music", "Miles Davis",
                                                                    "object.container.person.musicArtist")]),
            "alb1": (container("alb1", "music", "Kind of Blue", "object.container.album.musicAlbum"), kob),
            "art1": (container("art1", "music", "Miles Davis", "object.container.person.musicArtist"),
                     [container("alb1", "art1", "Kind of Blue", "object.container.album.musicAlbum")]),
            "t2": (kob[1], []),
            # A server of upmpdcli's own: an error for a folder's metadata, and a track's repeats its number in the id.
            "0$tunes$/favourite_albums": (None, [container("0$tunes$/album/9", "0$tunes$/favourite_albums",
                                                           "Kind of Blue", "object.container.album.musicAlbum")]),
            "0$tunes$/album/9": (None, [item(f"0$tunes$/album/9${n}", "0$tunes$/album/9", t, n, b)
                                        for n, t in enumerate(["So What", "Freddie Freeloader"], 1)]),
            "0$tunes$/album/9$2": (item("0$tunes$/album/9$2$2", "0$tunes$/album/9$2", "Freddie Freeloader", 2, b), []),
            "0$tunes$/album/gone": (None, []),
            "0$tunes": (None, []),
        }

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.saved = music.music, player.local, player.state
        lib = {"name": "nas", "location": self.base + "/rootDesc.xml", "udn": "uuid:nas", "local": False}
        music.music = lambda fresh=False: {"renderer": None, "libraries": [lib]}
        self.r = FakeRenderer()
        player.local = lambda: self.r
        player.state = lambda r=None: {"name": "quintet"}
        player._browse_cache.clear()
        player._cd_urls.clear()
        player._folders.clear()
        art._cache.clear()
        FakeNas.browses = []

    def tearDown(self):
        music.music, player.local, player.state = self.saved

    # --- browsing
    def test_browse_a_folder(self):
        b = player.browse("uuid:nas", "music")
        self.assertEqual((b["title"], b["parent"], b["total"], b["library"]), ("Music", "0", 2, "nas"))
        self.assertEqual([(i["title"], i["kind"]) for i in b["items"]], [("Kind of Blue", "album"), ("Miles Davis", "artist")])
        self.assertEqual(b["items"][0]["artist"], "Miles Davis")

    def test_album_tracks_carry_what_the_page_shows(self):
        t = player.browse("uuid:nas", "alb1")["items"][0]
        self.assertEqual((t["kind"], t["title"], t["track"], t["mime"], t["sampleRate"]),
                         ("track", "So What", 1, "audio/x-flac", 44100))
        self.assertTrue(t["art"].endswith("/AlbumArt/1.jpg"))
        self.assertNotIn("rateUnknown", t)

    def test_browse_is_cached_briefly(self):
        player.browse("uuid:nas", "alb1")
        n = len(FakeNas.browses)
        player.browse("uuid:nas", "alb1")
        self.assertEqual(len(FakeNas.browses), n)

    def test_only_known_libraries(self):
        with self.assertRaises(player.PlayerError) as c:
            player.browse("uuid:somewhere-else", "0")
        self.assertEqual(c.exception.status, 404)
        with self.assertRaises(player.PlayerError):
            player.play_item("", "alb1")

    # --- playing by id
    def test_album_from_a_track_keeps_album_order(self):
        insert = self.r.insert
        self.r.insert = lambda after, e: self.r.calls.append("Insert") or insert(after, e)
        res = player.play_item("uuid:nas", "alb1", "replace", "t2")
        self.assertEqual(res["queued"], 3)
        self.assertEqual(self.r.titles(), ["So What", "Freddie Freeloader", "Blue in Green"])
        self.assertEqual(dict(self.r.queue)[self.r.current]["title"], "Freddie Freeloader")
        # The chosen track went in first, so it plays while the rest are added.
        self.assertEqual(self.r.calls[:4], ["use_playlist", "DeleteAll", "Insert", "SeekId"])

    def test_one_track_next(self):
        player.play_item("uuid:nas", "alb1")
        player.play_item("uuid:nas", "t2", "next")
        self.assertEqual(self.r.titles(), ["So What", "Freddie Freeloader", "Freddie Freeloader", "Blue in Green"])

    def test_artist_folder_plays_its_albums(self):
        player.play_item("uuid:nas", "art1", "end")
        self.assertEqual(self.r.titles(), ["So What", "Freddie Freeloader", "Blue in Green"])
        self.assertIn("Play", self.r.calls)   # the queue was empty: it starts

    def test_service_album_plays_and_queues(self):
        res = player.play_item("uuid:nas", "0$tunes$/album/9", "replace", "0$tunes$/album/9$2")
        self.assertEqual(res["queued"], 2)
        self.assertEqual(self.r.titles(), ["So What", "Freddie Freeloader"])
        self.assertEqual(dict(self.r.queue)[self.r.current]["title"], "Freddie Freeloader")
        player.play_item("uuid:nas", "0$tunes$/album/9", "end")
        self.assertEqual(self.r.titles(), ["So What", "Freddie Freeloader"] * 2)

    def test_service_track_queues(self):
        player.play_item("uuid:nas", "0$tunes$/album/9$2", "end")
        self.assertEqual(self.r.titles(), ["Freddie Freeloader"])
        self.assertEqual(self.r.queue[0][1]["id"], "0$tunes$/album/9$2")

    def test_service_track_without_metadata_comes_from_its_list(self):
        bogus = ('<item id="x$bogus" parentID="x"><dc:title>Service login or communication failure</dc:title>'
                 "<upnp:class>object.item</upnp:class></item>")
        track = "0$tunes$/album/9$2"
        saved, FakeNas.tree[track] = FakeNas.tree[track], (bogus, [bogus])
        try:
            player.play_item("uuid:nas", track, "end")
        finally:
            FakeNas.tree[track] = saved
        self.assertEqual(self.r.titles(), ["Freddie Freeloader"])

    def test_long_service_list_has_more_pages(self):
        fav = "0$tunes$/favourite_tracks"
        n = player.BROWSE_PAGE
        FakeNas.tree[fav] = (None, [item(f"{fav}${i}", fav, f"T{i}", 1, self.base) for i in range(n + 6)])
        try:
            b = player.browse("uuid:nas", fav)
            self.assertGreater(b["total"], n)   # the page offers More
            b = player.browse("uuid:nas", fav, n)
            self.assertEqual((len(b["items"]), b["total"]), (6, n + 6))
            self.assertEqual(len(player.item_tracks(self.base + "/ctl", fav)), n + 6)
        finally:
            del FakeNas.tree[fav]

    def test_nothing_there(self):
        with self.assertRaises(player.PlayerError) as c:
            player.play_item("uuid:nas", "0$tunes$/album/gone")
        self.assertEqual(c.exception.status, 404)
        self.assertEqual(self.r.calls, [])   # what plays is left alone

    def test_service_album_has_its_title_and_way_back(self):
        player.browse("uuid:nas", "0$tunes$/favourite_albums")
        b = player.browse("uuid:nas", "0$tunes$/album/9")
        self.assertEqual((b["title"], b["parent"]), ("Kind of Blue", "0$tunes$/favourite_albums"))

    def test_bad_mode(self):
        with self.assertRaises(player.PlayerError) as c:
            player.play_item("uuid:nas", "alb1", "shuffle")
        self.assertEqual(c.exception.status, 400)

    # --- the queue
    def test_queue_edits(self):
        player.play_item("uuid:nas", "alb1")
        ids = self.r.ids()
        self.r.read_list = lambda want: [{"id": i, "uri": e["res"]["url"], "entry": e}
                                         for i, e in self.r.queue if i in want]
        q = player.queue(self.r)
        self.assertEqual([t["title"] for t in q["tracks"]], ["So What", "Freddie Freeloader", "Blue in Green"])
        self.assertEqual(q["current"], ids[0])
        self.r.p = self._with_delete(self.r.p)
        q = player.queue_edit("remove", ids[1], self.r)
        self.assertEqual([t["title"] for t in q["tracks"]], ["So What", "Blue in Green"])
        player.queue_edit("jump", ids[2], self.r)
        self.assertEqual(self.r.current, ids[2])
        with self.assertRaises(player.PlayerError):
            player.queue_edit("jump", 99999, self.r)
        with self.assertRaises(player.PlayerError):
            player.queue_edit("remove", "x", self.r)
        self.assertEqual(player.queue_edit("clear", None, self.r)["tracks"], [])

    def _with_delete(self, p):
        def call(action, *args, **kw):
            if action == "DeleteId":
                gone = int(args[0][1])
                self.r.queue = [(i, e) for i, e in self.r.queue if i != gone]
                return {}
            return p(action, *args, **kw)
        return call

    # --- covers
    def test_cover_from_a_known_library(self):
        mime, data = art.art(self.base + "/AlbumArt/1.jpg")
        self.assertEqual((mime, data), ("image/jpeg", JPEG))

    def test_service_tracks_hide_their_rate(self):
        e = {"id": "1", "title": "So What", "container": False, "class": "object.item.audioItem.musicTrack",
             "res": {"url": "http://192.0.2.7:49149/tunes/track/1", "protocolInfo": "http-get:*:audio/flac:*", "sampleRate": 192000}}
        with mock.patch.object(music.ext, "addon", tunes):
            self.assertTrue(player.view(e)["rateUnknown"])
        with mock.patch.object(music.ext, "addon", None):
            self.assertNotIn("rateUnknown", player.view(e))

    def test_cover_anywhere_else_is_refused(self):
        hosts = art.library_hosts()
        for url in ("http://192.168.1.1/AlbumArt/1.jpg", "http://127.0.0.1:1/x.jpg", "file:///etc/shadow",
                    "https://evil.example/x.jpg", "https://img.tunes.example.evil.example/x.jpg",
                    "https://img.tunes.example:8443/x.jpg", f"http://user:pw@127.0.0.1:{self.server.server_port}/x"):
            self.assertFalse(art.allowed(url, hosts), url)
            with self.assertRaises(art.ArtError):
                art.art(url)
        cover = "https://img.tunes.example/images/covers/ab/cd/x_600.jpg"
        with mock.patch.object(music.ext, "addon", tunes):
            self.assertTrue(art.allowed(cover, hosts))
            self.assertFalse(art.allowed("https://img.tunes.example.evil.example/x.jpg", hosts))
        with mock.patch.object(music.ext, "addon", None):
            self.assertFalse(art.allowed(cover, hosts))

    def test_redirects_and_non_images_are_refused(self):
        with self.assertRaises(art.ArtError):
            art.art(self.base + "/redirect")
        with self.assertRaises(art.ArtError):
            art.art(self.base + "/notimage")

    def test_sniff(self):
        self.assertEqual(art.sniff(b"\x89PNG\r\n\x1a\nxxxx", "application/octet-stream"), "image/png")
        self.assertEqual(art.sniff(b"RIFF1234WEBPxxx"), "image/webp")
        self.assertIsNone(art.sniff(b"<svg", "image/svg+xml"))   # never passed on: it can carry script

    # --- the admin socket's ops, as the web server calls them
    def test_admin_ops(self):
        ops = admin.Ops(None)
        b = ops.op_music_browse({"udn": "uuid:nas", "id": "alb1", "start": "0"})
        self.assertEqual(len(b["items"]), 3)
        res = ops.op_player_play({"udn": "uuid:nas", "id": "alb1", "mode": "replace", "start": "t3"})
        self.assertEqual(res["queued"], 3)
        self.assertEqual(dict(self.r.queue)[self.r.current]["title"], "Blue in Green")
        a = ops.op_art({"url": self.base + "/AlbumArt/1.jpg"})
        self.assertEqual((a["type"], base64.b64decode(a["data"])), ("image/jpeg", JPEG))
        with self.assertRaises(admin.Failure):
            ops.op_art({"url": "http://10.0.0.1/"})
        with self.assertRaises(admin.Failure):
            ops.op_player_play({"udn": "uuid:nas", "id": "alb1", "mode": "loud"})
        with self.assertRaises(admin.Failure):
            ops.op_player_queue_edit({"action": "dance"})


class MusicCache(unittest.TestCase):
    """GET /music answers from the last search: a stale answer starts a search in the background
    instead of making the caller wait for it (the web player asks every 2 s)."""

    def setUp(self):
        self.saved = music._discover
        self.calls = []
        done = threading.Event()

        def discover():
            self.calls.append(1)
            value = {"renderer": {"n": len(self.calls)}, "libraries": []}
            with music._cache_lock:
                music._cache.update(at=music.time.time(), value=value)
            done.set()
            return value
        music._discover, self.done = discover, done
        with music._cache_lock:
            music._cache.update(at=0.0, value=None)

    def tearDown(self):
        music._discover = self.saved
        with music._cache_lock:
            music._cache.update(at=0.0, value=None)

    def test_stale_answers_at_once_and_refreshes_behind(self):
        self.assertEqual(music.music()["renderer"]["n"], 1)          # nothing yet: waits
        with music._cache_lock:
            music._cache["at"] -= music.CACHE_SECONDS + 1
        self.done.clear()
        self.assertEqual(music.music()["renderer"]["n"], 1)          # stale: the old answer, now
        self.assertTrue(self.done.wait(5))                            # ... and a search behind it
        self.assertEqual(music.music()["renderer"]["n"], 2)

    def test_too_old_or_fresh_waits(self):
        music.music()
        with music._cache_lock:
            music._cache["at"] -= music.STALE_SECONDS + 1
        self.assertEqual(music.music()["renderer"]["n"], 2)
        self.assertEqual(music.music(fresh=True)["renderer"]["n"], 3)


class Embedded(unittest.TestCase):
    def test_flac_cover_from_the_file(self):
        picture = (b"\x00\x00\x00\x03" + b"\x00\x00\x00\x0aimage/jpeg" + b"\x00\x00\x00\x00" + b"\x00" * 16
                   + len(JPEG).to_bytes(4, "big") + JPEG)
        flac = b"fLaC" + bytes([0x80 | 6]) + len(picture).to_bytes(3, "big") + picture + b"audio" * 100

        class Server(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(flac)))
                self.end_headers()
                self.wfile.write(flac)
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        try:
            self.assertEqual(art.embedded(f"http://127.0.0.1:{s.server_port}/MediaItems/1.flac"), ("image/jpeg", JPEG))
        finally:
            s.shutdown()


class RecordLabel(unittest.TestCase):
    """GET /api/player/label: the HDMI record's label, read in the control service."""

    def read(self, status, samples=()):
        net = netmon.NetMonitor()
        net.running = True   # no sampler thread: the samples are given
        for i, s in enumerate(samples):
            net.samples.append((i + 1, s))
        net.seq = len(samples)
        lb = label.Label(net)
        with mock.patch.object(netmon, "mpd_status", lambda: status), \
                mock.patch.object(display, "default_iface", lambda: ("wlan0", "192.0.2.1")):
            out = lb.read()
        self.assertIn(label.WATCHER, net.watchers)   # its lease on the sampler
        self.assertIsNone(lb.live.thread)            # no looking for other streamers
        return lb, out

    def test_figures_and_colours(self):
        sample = {"wlan0": [150000, 9000, 0, None, 0, 1, -70, 433], "_mpd": [1, 1100, 1], "_music": [140000, 0]}
        lb, out = self.read({"state": "play", "audio": "192000:24:2"}, [sample])
        lines = out["lines"]
        self.assertEqual(lines["right"][0], [["24 / 192", None, None]])
        self.assertEqual(lines["net"][-1], [" · −70 dBm", label.css(display.hint("signal", -70)), None])
        self.assertEqual([c for _, c, _ in lines["link"]],
                         [label.css(display.LABEL_INK), label.css(display.hint("music", 1)), label.css(display.LABEL_INK)])
        self.assertTrue(out["phrases"])
        with mock.patch.object(netmon, "mpd_status", lambda: {"state": "stop"}):
            self.assertEqual(lb.read()["lines"]["right"][0][0][0], "24 / 192")   # kept, as on the screen

    def test_before_the_first_sample(self):
        _, out = self.read({"state": "pause"})
        self.assertTrue(out["lines"]["net"][0][0].startswith("WI-FI"))

    # paper, pressing ring, ink, faint ink, wordmark
    LOOKS = {"LABEL": [display.LABEL_PAPER, display.LABEL_RING, display.LABEL_INK, display.LABEL_FAINT, display.LABEL_INK],
             "IDLE": [display.IDLE_PAPER, display.IDLE_RING, display.IDLE_INK, display.IDLE_FAINT, display.IDLE_MARK]}

    def test_nothing_to_play_in_the_purple_labels_colours(self):
        lb, _ = self.read({"state": "stop"}, [{"wlan0": [0, 0, 0, None, 0, 1, -70, 433], "_mpd": [0, 0, 1]}])
        with mock.patch.object(netmon, "mpd_status", lambda: {"state": "stop"}):
            lines = lb.read(idle=True)["lines"]
        self.assertEqual(lines["net"][-1][1], label.css(display.IDLE_HINTS[1][0]))   # yellow, not mixed into the gold
        self.assertEqual(lines["link"][0][1], label.css(display.IDLE_INK))
        self.assertNotIn("song", lb.read())
        self.assertEqual(lb.read(idle=True)["song"], settings.song())

    def test_the_app_falls_back_on_our_song(self):
        with open(os.path.join(SRC, "android/app/src/main/java/com/mucstream/provision/RecordLabel.kt"), encoding="utf-8") as f:
            ours = re.search(r'OURS = SongCredit\("(.+?)", "(.+?)", "(.+?)"\)', f.read()).groups()
        self.assertEqual(ours, tuple(settings.SONG.values()))

    def test_the_app_draws_the_screens_record(self):
        kt = open(os.path.join(SRC, "android/app/src/main/java/com/mucstream/provision/RecordLabel.kt")).read()
        d = display
        for name, want in (("LABEL", d.RECORD_LABEL), ("WORDMARK_Y", d.LABEL_WORDMARK_Y), ("WAVE_Y", d.LABEL_WAVE_Y),
                           ("WAVE_W", d.LABEL_WAVE_W), ("MID", d.LOGO_MID), ("BIT_W", d.LOGO_BIT_W),
                           ("BIT_AMP", d.LOGO_BIT_AMP), ("STROKE", d.LOGO_STROKE), ("END", d.LOGO_END),
                           ("JOIN", d.LOGO_JOIN), ("SWING", d.LOGO_SWING), ("BIT_RATE", d.BIT_RATE),
                           ("CARRIER_HZ", d.CARRIER_HZ)):
            self.assertEqual(float(re.search(rf"const val {name} = (-?[\d.]+)", kt).group(1)), want, name)
        for name, call, want in (("BITS", "intArrayOf", d.LOGO_BITS), ("ENV", "intArrayOf", d.LOGO_ENV),
                                 ("HALVES", "intArrayOf", d.LOGO_HALVES), ("VINYL", "rgb", d.RECORD_VINYL)):
            got = re.search(rf"val {name} = {call}\(([\d,\s]+)\)", kt).group(1)
            self.assertEqual(tuple(int(x) for x in got.split(",")), want, name)
        for look, want in (("PLAYING", self.LOOKS["LABEL"]), ("IDLE", self.LOOKS["IDLE"])):
            block = re.search(rf"val {look} = Look\((.+?\))\)", kt, re.S).group(1)
            self.assertEqual([tuple(int(x) for x in c.split(",")) for c in re.findall(r"rgb\(([\d, ]+)\)", block)], want, look)

    def test_the_page_draws_the_screens_record(self):
        js = open(os.path.join(SRC, "www", "record.js")).read()

        def num(name):
            return float(re.search(rf"\b{name}: (-?[\d.]+)", js).group(1))

        def nums(name):
            return tuple(int(x) for x in re.search(rf"\b{name}: \[([\d,\s]+)\]", js).group(1).split(","))

        def rgb(name):
            return tuple(int(x) for x in re.search(rf'\b{name}: "rgb\(([\d,]+)\)"', js).group(1).split(","))
        d = display
        for name, want in (("RADIUS", d.RECORD_LABEL), ("WORDMARK_Y", d.LABEL_WORDMARK_Y), ("WAVE_Y", d.LABEL_WAVE_Y),
                           ("WAVE_W", d.LABEL_WAVE_W), ("MID", d.LOGO_MID), ("BIT_W", d.LOGO_BIT_W),
                           ("BIT_AMP", d.LOGO_BIT_AMP), ("STROKE", d.LOGO_STROKE), ("END", d.LOGO_END),
                           ("JOIN", d.LOGO_JOIN), ("SWING", d.LOGO_SWING), ("BIT_RATE", d.BIT_RATE),
                           ("CARRIER_HZ", d.CARRIER_HZ)):
            self.assertEqual(num(name), want, name)
        for name, want in (("BITS", d.LOGO_BITS), ("ENV", d.LOGO_ENV), ("HALVES", d.LOGO_HALVES)):
            self.assertEqual(nums(name), want, name)
        self.assertEqual(rgb("VINYL"), d.RECORD_VINYL)
        for look, want in self.LOOKS.items():
            line = re.search(rf"\b{look}: \{{(PAPER.+)\}}", js).group(1)
            self.assertEqual([tuple(int(x) for x in c.split(",")) for c in re.findall(r"rgb\(([\d,]+)\)", line)], want, look)


class Page(unittest.TestCase):
    """The page's files: the player script is loaded, and needs nothing the CSP forbids."""

    def test_index_loads_the_player(self):
        html = open(os.path.join(SRC, "www", "index.html")).read()
        self.assertIn('src="/static/player.js"', html)
        self.assertLess(html.index("app.js"), html.index("player.js"))
        self.assertLess(html.index("record.js"), html.index("player.js"))
        self.assertIn('href="#player"', html)

    def test_no_inline_styles_or_handlers(self):
        for name in ("player.js", "record.js"):
            js = open(os.path.join(SRC, "www", name)).read()
            self.assertNotIn("innerHTML", js)
            self.assertNotIn("style=", js)
            self.assertNotIn(".style.", js)

    def test_web_routes_exist(self):
        import mucstream_web as web
        for route in (("GET", "/api/player"), ("POST", "/api/player"), ("GET", "/api/player/queue"), ("GET", "/api/player/label"),
                      ("POST", "/api/player/queue"), ("POST", "/api/player/play"), ("GET", "/api/music/browse"),
                      ("GET", "/api/music/search"), ("GET", "/api/volume"), ("POST", "/api/volume")):
            op = web.API_OPS[route]
            self.assertTrue(hasattr(admin.Ops, "op_" + op.replace(".", "_")), op)


if __name__ == "__main__":
    unittest.main()
