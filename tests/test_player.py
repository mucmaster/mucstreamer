"""The player API for assistants (mucstream_player): finding music in the library index and queueing it,
the OpenHome helpers, and moving links between streamers. The UPnP player is faked."""
import base64
import os
import struct
import sys
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_music as music  # noqa: E402
import mucstream_player as player  # noqa: E402
from fake_addon import tunes  # noqa: E402


def track(title, artist, album, n, url):
    return {"id": f"t{n}{title}", "parentId": "a", "title": title, "artist": artist, "album": album, "track": n,
            "class": "object.item.audioItem.musicTrack",
            "res": {"url": url, "protocolInfo": "http-get:*:audio/flac:*", "duration": "0:05:00",
                    "sampleRate": 44100, "bitsPerSample": 16}}


class FakeIndex(music.LibraryIndex):
    """A ready index whose album containers can't be browsed (so albums match by title)."""

    def __init__(self, tracks, albums, artists):
        super().__init__("http://nas:8200/rootDesc.xml", "uuid:nas")
        self.install(tracks, albums, artists, {}, "1", 0)

    def control(self):
        raise OSError("no network in tests")


class FakeRenderer:
    name = "quintet"
    host = "192.0.2.70"

    def __init__(self, queue=()):
        self.queue = list(queue)   # [(id, entry)]
        self.next_id = 100
        self.current = self.queue[0][0] if self.queue else 0
        self.calls = []
        self.state = "Stopped"

    def use_playlist(self):
        self.calls.append("use_playlist")

    def p(self, action, *args, timeout=10):
        self.calls.append(action)
        if action == "DeleteAll":
            self.queue = []
        elif action in ("Play", "SeekId"):
            self.state = "Playing"
        elif action == "Pause":
            self.state = "Paused"
        elif action == "TransportState":
            return {"Value": self.state}
        return {}

    def insert(self, after, entry):
        self.next_id += 1
        at = 0 if after == 0 else [i for i, _ in self.queue].index(after) + 1
        self.queue.insert(at, (self.next_id, entry))
        return self.next_id

    def seek_id(self, i):
        self.current = i
        self.p("SeekId")

    def ids(self):
        return [i for i, _ in self.queue]

    def current_id(self):
        return self.current

    def transport(self):
        return self.state

    def time(self):
        return {"seconds": 12, "duration": 300}

    def playlist_active(self):
        return True

    def track(self):
        return dict(self.queue)[self.current] if self.queue else None

    def titles(self):
        return [e["title"] for _, e in self.queue]


class Library(unittest.TestCase):
    def setUp(self):
        kob = [track(t, "Miles Davis", "Kind of Blue", n, f"http://nas:8200/MediaItems/{n}.flac")
               for n, t in enumerate(["So What", "Freddie Freeloader", "Blue in Green"], 1)]
        other = [track("Wish You Were Here", "Pink Floyd", "Wish You Were Here", 4, "http://nas:8200/MediaItems/9.flac")]
        albums = [{"id": "a1", "title": "Kind of Blue", "artist": "Miles Davis", "container": True,
                   "class": "object.container.album.musicAlbum"},
                  {"id": "a2", "title": "Wish You Were Here", "artist": "Pink Floyd", "container": True,
                   "class": "object.container.album.musicAlbum"}]
        artists = [{"id": "p1", "title": "Miles Davis", "container": True},
                   {"id": "p2", "title": "Pink Floyd", "container": True}]
        self.saved = dict(music.INDEXER.indexes)
        music.INDEXER.indexes.clear()
        music.INDEXER.indexes["uuid:nas"] = FakeIndex(kob + other, albums, artists)
        self.saved_state = player.state
        player.state = lambda r=None: {"name": r.name}

    def tearDown(self):
        music.INDEXER.indexes.clear()
        music.INDEXER.indexes.update(self.saved)
        player.state = self.saved_state

    def test_album_replaces_the_queue_in_track_order(self):
        r = FakeRenderer([(1, track("Old", "x", "y", 1, "http://nas/old.flac"))])
        out = player.play("kind of blue", r=r)
        self.assertEqual(out["matched"]["kind"], "album")
        self.assertEqual(out["queued"], 3)
        self.assertEqual(r.titles(), ["So What", "Freddie Freeloader", "Blue in Green"])
        self.assertEqual(r.current, r.ids()[0])
        self.assertEqual(r.state, "Playing")

    def test_artist_plays_all_their_tracks(self):
        r = FakeRenderer()
        out = player.play("miles", kind="artist", r=r)
        self.assertEqual(out["queued"], 3)

    def test_track_next_goes_after_the_current_one(self):
        r = FakeRenderer([(1, track("A", "x", "y", 1, "http://nas/a.flac")), (2, track("B", "x", "y", 2, "http://nas/b.flac"))])
        player.play("freddie", kind="track", mode="next", r=r)
        self.assertEqual(r.titles(), ["A", "Freddie Freeloader", "B"])
        self.assertNotIn("DeleteAll", r.calls)

    def test_end_on_an_empty_queue_starts_playing(self):
        r = FakeRenderer()
        player.play("so what", kind="track", mode="end", r=r)
        self.assertEqual(r.titles(), ["So What"])
        self.assertIn("Play", r.calls)

    def test_no_match_is_404_and_bad_args_400(self):
        with self.assertRaises(player.PlayerError) as e:
            player.play("nothing like this", r=FakeRenderer())
        self.assertEqual(e.exception.status, 404)
        for kw in ({"kind": "podcast"}, {"mode": "shuffle"}):
            with self.assertRaises(player.PlayerError) as e:
                player.play("blue", r=FakeRenderer(), **kw)
            self.assertEqual(e.exception.status, 400)
        with self.assertRaises(player.PlayerError):
            player.play("", r=FakeRenderer())


class Control(unittest.TestCase):
    def setUp(self):
        self.saved_state = player.state
        player.state = lambda r=None: {}

    def tearDown(self):
        player.state = self.saved_state

    def test_actions(self):
        r = FakeRenderer([(1, track("A", "x", "y", 1, "http://nas/a.flac"))])
        for a in ("pause", "next", "previous", "stop", "play"):
            player.control(a, r=r)
        self.assertEqual([c for c in r.calls if c != "use_playlist"], ["Pause", "Next", "Previous", "Stop", "Play"])
        player.control("seek", 30, r=r)
        self.assertIn("SeekSecondAbsolute", r.calls)

    def test_refusals(self):
        with self.assertRaises(player.PlayerError) as e:
            player.control("shuffle", r=FakeRenderer())
        self.assertEqual(e.exception.status, 400)
        with self.assertRaises(player.PlayerError):
            player.control("seek", -1, r=FakeRenderer())
        with self.assertRaises(player.PlayerError):
            player.control("play", r=FakeRenderer())   # nothing queued


class Helpers(unittest.TestCase):
    def test_ids(self):
        b64 = base64.b64encode(struct.pack(">3I", 7, 8, 4000000000)).decode()
        self.assertEqual(player.decode_ids(b64), [7, 8, 4000000000])
        self.assertEqual(player.decode_ids(""), [])

    def test_didl_round_trip(self):
        e = track("Blue & Green <live>", "Miles Davis", "Kind of Blue", 3, "http://nas:8200/MediaItems/3.flac?x=1&y=2")
        back = music.didl_entries(player.didl_item(e))[0]
        for k in ("title", "artist", "album", "track"):
            self.assertEqual(back[k], e[k])
        self.assertEqual(back["res"]["url"], e["res"]["url"])
        self.assertEqual(back["res"]["sampleRate"], 44100)

    def test_track_list(self):
        meta = player.didl_item(track("So What", "Miles Davis", "Kind of Blue", 1, "http://nas/1.flac"))
        xml = ("<TrackList><Entry><Id>5</Id><Uri>http://nas/1.flac</Uri><Metadata>"
               + music.xml_escape(meta) + "</Metadata></Entry></TrackList>")
        got = player.track_list(xml)
        self.assertEqual(got[0]["id"], 5)
        self.assertEqual(got[0]["entry"]["title"], "So What")

    def test_addon_links_follow_the_receiver(self):
        q = "http://192.0.2.70:49149/tunes/track/123?x=1"
        self.addCleanup(setattr, music.ext, "addon", music.ext.addon)
        music.ext.addon = tunes
        self.assertEqual(player.link_for(q, "192.0.2.65"), "http://192.0.2.65:49149/tunes/track/123?x=1")
        self.assertEqual(player.link_for(q, "fe80::1"), "http://[fe80::1]:49149/tunes/track/123?x=1")
        nas = "http://192.0.2.61:8200/MediaItems/3.flac"
        self.assertEqual(player.link_for(nas, "192.0.2.65"), nas)
        e = player.entry_for({"uri": q, "entry": None}, "192.0.2.65")
        self.assertTrue(e["res"]["url"].startswith("http://192.0.2.65:49149/"))


if __name__ == "__main__":
    unittest.main()
