"""Played Today's watcher (mucstream_played) against a small fake mpd: what it notes, and when."""
import os
import queue
import socketserver
import sys
import threading
import unittest
from unittest import mock

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mucstream_favorites as favorites  # noqa: E402
import mucstream_played as played  # noqa: E402
import mucstream_player as player  # noqa: E402
from test_player import FakeRenderer, track  # noqa: E402

A = track("So What", "Miles Davis", "Kind of Blue", 1, "http://nas:8200/MediaItems/1.flac")
B = track("Naima", "John Coltrane", "Giant Steps", 6, "http://nas:8200/MediaItems/2.flac")


class Mpd(socketserver.ThreadingTCPServer):
    """status, currentsong, idle and noidle; [play] changes what plays."""
    daemon_threads = True

    def __init__(self):
        self.state, self.song, self.events = "stop", {}, queue.Queue()
        super().__init__(("127.0.0.1", 0), Session)

    def play(self, songid, tags, state="play"):
        self.state, self.song = state, dict(tags, Id=songid)
        self.events.put(True)


class Session(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"OK MPD 0.24.0\n")
        for line in self.rfile:
            line = line.decode().strip()
            song, out = self.server.song, ""
            if line == "status":
                out = f"state: {self.server.state}\n" + (f"songid: {song['Id']}\n" if song else "")
            elif line == "currentsong":
                out = "".join(f"{k}: {v}\n" for k, v in song.items())
            elif line == "idle player":
                if self.server.events.get() is None:
                    return
                out = "changed: player\n"
            self.wfile.write((out + "OK\n").encode())


class Watching(unittest.TestCase):
    def setUp(self):
        self.saved = favorites.played, player.local, played.ADDRESS
        self.noted = queue.Queue()
        favorites.played = lambda e: self.noted.put(e)
        self.r = FakeRenderer([(1, A), (2, B)])
        self.r.current = 1
        self.r.read_list = lambda ids: [{"id": i, "uri": e["res"]["url"], "entry": e} for i, e in self.r.queue if i in ids]
        player.local = lambda: self.r
        self.mpd = Mpd()
        played.ADDRESS = self.mpd.server_address
        threading.Thread(target=self.mpd.serve_forever, daemon=True).start()
        self.watcher = played.Watcher()

        def run():
            try:
                self.watcher.watch()
            except OSError:
                pass
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.mpd.events.put(None)
        self.mpd.shutdown()
        self.mpd.server_close()
        self.thread.join(5)
        favorites.played, player.local, played.ADDRESS = self.saved

    def test_each_track_as_it_starts(self):
        self.mpd.play(7, {"file": A["res"]["url"]})
        self.assertEqual(self.noted.get(timeout=5)["title"], "So What")
        self.mpd.play(7, {"file": A["res"]["url"]}, "pause")
        self.mpd.play(7, {"file": A["res"]["url"]})   # goes on: not another play
        # upmpdcli's Info is still on the track before: found in its queue.
        self.mpd.play(8, {"file": B["res"]["url"]})
        self.assertEqual(self.noted.get(timeout=5)["title"], "Naima")
        self.assertTrue(self.noted.empty())

    def test_another_apps_track_goes_by_its_tags(self):
        self.mpd.play(9, {"file": "http://phone:8080/x.flac", "Title": "Roygbiv", "Artist": "Boards of Canada"})
        e = self.noted.get(timeout=5)
        self.assertEqual((e["title"], e["artist"], e["res"]["url"]), ("Roygbiv", "Boards of Canada", "http://phone:8080/x.flac"))

    def test_a_new_day_notes_what_is_still_playing(self):
        status, song = {"state": "play", "songid": "7"}, {"file": A["res"]["url"]}
        real, day = favorites.today, ["2026-12-23"]
        self.addCleanup(setattr, favorites, "today", real)
        favorites.today = lambda: day[0]
        w = played.Watcher()
        w.look(status, song)
        w.look(status, song)
        day[0] = "2026-12-24"
        w.look(dict(status, state="pause"), song)
        self.assertEqual(self.noted.qsize(), 1)
        w.look(status, song)
        self.assertEqual(self.noted.qsize(), 2)

    def test_a_temporary_link_alone_is_not_noted(self):
        self.assertIsNone(played.describe({"file": "https://uc1.dl.dropboxusercontent.com/x", "Title": "Set"}))

    def test_how_long_paused(self):
        w = played.Watcher()
        self.assertIsNone(w.paused())
        with mock.patch.object(played.time, "monotonic", lambda: self.now):
            self.now = 100.0
            w.look({"state": "pause"}, {})
            self.now = 170.0
            w.look({"state": "pause"}, {})      # still the same pause
            self.assertEqual(w.paused(), 70.0)
            w.look({"state": "play"}, {})
            self.assertIsNone(w.paused())


if __name__ == "__main__":
    unittest.main()
