"""This streamer's favorites (mucstream_favorites): adding from a NAS, an add-on and Dropbox, order, removal,
the saved file, finding entries again after a NAS rebuild, and the web player's ops. No network."""
import json
import os
import stat
import sys
import tempfile
import types
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mucstream_admin as admin  # noqa: E402
import mucstream_favorites as favorites  # noqa: E402
import mucstream_music as music  # noqa: E402
import mucstream_player as player  # noqa: E402
from fake_addon import tunes  # noqa: E402
from test_player import FakeIndex, FakeRenderer, track  # noqa: E402

NAS = {"name": "nas", "location": "http://nas:8200/rootDesc.xml", "udn": "uuid:nas", "local": False}
TUNES = {"name": "Tunes", "location": "http://192.0.2.70:49152/desc.xml", "udn": "uuid:tunes", "local": True}


def album(oid, title, artist):
    return {"id": oid, "parentId": "1$7", "title": title, "artist": artist, "container": True,
            "class": "object.container.album.musicAlbum"}


SO_WHAT = track("So What", "Miles Davis", "Kind of Blue", 1, "http://nas:8200/MediaItems/1.flac")
NAIMA = track("Naima", "John Coltrane", "Giant Steps", 6, "http://nas:8200/MediaItems/2.flac")
KOB = album("1$7$1", "Kind of Blue", "Miles Davis")
QTRACK = track("Roygbiv", "Boards of Canada", "Music Has the Right", 9,
               "http://10.0.0.9:9090/tunes/track/77")
DTRACK = {"id": "dropbox:/Live/Set.flac", "parentId": "dropbox:/Live", "title": "Set", "container": False,
          "class": "object.item.audioItem.musicTrack", "art": "https://dl.dropboxusercontent.com/cover",
          "res": {"url": "https://uc1.dl.dropboxusercontent.com/x", "protocolInfo": "http-get:*:audio/flac:*"}}


class Favorites(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.saved = music.music, dict(music.INDEXER.indexes), player.local, player.state, favorites.FILE, music.ext.addon
        music.ext.addon = tunes
        self.libs = [NAS, TUNES]
        music.music = lambda fresh=False: {"renderer": None, "libraries": self.libs}
        music.INDEXER.indexes.clear()
        self.r = FakeRenderer()
        player.local = lambda: self.r
        player.state = lambda r=None: {"name": "quintet"}
        favorites.FILE = os.path.join(self.dir.name, "favorites.json")
        self.reload()

    def tearDown(self):
        music.music, indexes, player.local, player.state, favorites.FILE, music.ext.addon = self.saved
        music.INDEXER.indexes.clear()
        music.INDEXER.indexes.update(indexes)
        self.reload()
        self.dir.cleanup()

    def reload(self):
        favorites._items, favorites._played, favorites._view = None, None, (0.0, None)

    def titles(self, kind="track"):
        return [f["title"] for f in favorites.listing()["favorites"] if f["kind"] == kind]

    def fav(self, title):
        return next(f["fav"] for f in favorites.listing()["favorites"] if f["title"] == title)

    # --- the list
    def test_any_source_newest_first_and_saved(self):
        favorites.add(KOB, "uuid:nas")
        for t in (SO_WHAT, QTRACK, DTRACK):
            favorites.add(t)
        self.reload()   # as after a restart
        self.assertEqual(self.titles(), ["Set", "Roygbiv", "So What"])
        self.assertEqual(self.titles("album"), ["Kind of Blue"])
        by = {f["title"]: f for f in favorites.listing()["favorites"]}
        self.assertEqual({t: f["source"] for t, f in by.items()},
                         {"Set": "dropbox", "Roygbiv": "tunes", "So What": "library", "Kind of Blue": "library"})
        self.assertEqual(by["So What"]["udn"], "uuid:nas")
        self.assertEqual(stat.S_IMODE(os.stat(favorites.FILE).st_mode), 0o600)

    def test_no_dropbox_link_is_kept(self):
        favorites.add(DTRACK)
        self.assertNotIn("dropboxusercontent", open(favorites.FILE).read())

    def test_twice_is_once(self):
        first = favorites.add(QTRACK)["added"]
        moved = dict(QTRACK, res=dict(QTRACK["res"], url=QTRACK["res"]["url"].replace("10.0.0.9", "10.0.0.8")))
        self.assertEqual(favorites.add(moved)["added"], first)
        favorites.add(KOB, "uuid:nas")
        favorites.add(dict(KOB, id="1$6$3$1"), "uuid:nas")   # the same album under its artist
        self.assertEqual(len(favorites.listing()["favorites"]), 2)

    def test_move_and_remove(self):
        for t in (SO_WHAT, NAIMA, QTRACK):
            favorites.add(t)
        favorites.add(KOB, "uuid:nas")
        self.assertEqual(self.titles(), ["Roygbiv", "Naima", "So What"])
        favorites.move(self.fav("So What"), self.fav("Roygbiv"))
        self.assertEqual(self.titles(), ["So What", "Roygbiv", "Naima"])
        favorites.move(self.fav("So What"), None)
        self.assertEqual(self.titles(), ["Roygbiv", "Naima", "So What"])
        with self.assertRaises(player.PlayerError):
            favorites.move(self.fav("So What"), self.fav("Kind of Blue"))
        self.assertEqual(self.titles(), ["Roygbiv", "Naima", "So What"])
        favorites.remove(self.fav("Naima"))
        self.reload()
        self.assertEqual(self.titles(), ["Roygbiv", "So What"])
        with self.assertRaises(player.PlayerError) as c:
            favorites.remove("gone")
        self.assertEqual(c.exception.status, 404)

    def test_refuses_what_it_cannot_play(self):
        for bad in (None, {}, dict(SO_WHAT, title=""), dict(SO_WHAT, res={"url": "file:///etc/shadow"}), dict(KOB, id="")):
            with self.assertRaises(player.PlayerError):
                favorites.add(bad, "uuid:nas")
        self.assertFalse(os.path.exists(favorites.FILE))

    def test_unreadable_file_is_set_aside(self):
        with open(favorites.FILE, "w") as f:
            f.write("{oops")
        self.assertEqual(favorites.listing()["favorites"], [])
        self.assertTrue(os.path.exists(favorites.FILE + ".bad"))

    # --- kept up to date
    def test_addon_follows_this_streamer(self):
        favorites.add(QTRACK)
        f = favorites.listing()["favorites"][0]
        self.assertEqual(f["res"]["url"], "http://192.0.2.70:9090/tunes/track/77")
        self.libs = [NAS]
        self.reload()
        self.assertFalse(favorites.listing()["favorites"][0]["available"])

    def test_nas_rebuild_gives_new_ids(self):
        favorites.add(SO_WHAT)
        favorites.add(NAIMA)
        favorites.add(KOB, "uuid:nas")
        # New ids; the old ones now belong to other music, and Naima is gone.
        moved = dict(SO_WHAT, id="n9", res=dict(SO_WHAT["res"], url="http://nas:8200/MediaItems/9.flac"))
        other = track("Other", "X", "Y", 1, "http://nas:8200/MediaItems/1.flac")
        music.INDEXER.indexes["uuid:nas"] = FakeIndex(
            [other, moved], [album("1$7$1", "Other", "X"), album("1$7$5", "Kind of Blue", "Miles Davis")], [])
        self.reload()
        by = {f["title"]: f for f in favorites.listing()["favorites"]}
        self.assertEqual(by["So What"]["res"]["url"], "http://nas:8200/MediaItems/9.flac")
        self.assertEqual(by["Kind of Blue"]["id"], "1$7$5")
        self.assertFalse(by["Naima"]["available"])
        self.assertTrue(by["So What"]["available"])

    def test_nas_off(self):
        favorites.add(SO_WHAT)
        self.libs = [TUNES]
        self.reload()
        self.assertFalse(favorites.listing()["favorites"][0]["available"])
        with self.assertRaises(player.PlayerError):
            favorites.play(self.fav("So What"))

    # --- playing
    def test_a_track_plays_the_favorites_from_it(self):
        for t in (DTRACK, SO_WHAT, NAIMA, QTRACK):
            favorites.add(t)
        favorites.play(self.fav("Naima"))
        self.assertEqual(self.r.titles(), ["Roygbiv", "Naima", "So What"])   # Dropbox plays from a phone
        self.assertEqual(dict(self.r.queue)[self.r.current]["title"], "Naima")
        favorites.play(self.fav("Naima"), "end")
        self.assertEqual(self.r.titles()[-1], "Naima")
        with self.assertRaises(player.PlayerError):
            favorites.play(self.fav("Set"))

    # --- the web player
    def test_web_ops(self):
        ops = admin.Ops(None)
        row = player.view(SO_WHAT)
        r = ops.op_favorites_add({"udn": "uuid:nas", "item": row})
        saved = r["favorites"][0]
        self.assertEqual((saved["title"], saved["res"]["url"], saved["res"]["sampleRate"], saved["res"]["protocolInfo"]),
                         ("So What", SO_WHAT["res"]["url"], 44100, "http-get:*:audio/flac:*"))
        self.assertEqual(favorites.mark("uuid:nas", [row, player.view(NAIMA)])[0]["fav"], r["added"])
        self.assertNotIn("fav", favorites.mark("uuid:nas", [player.view(NAIMA)])[0])
        for bad in (dict(row, uri="http://192.168.1.1/admin"), dict(row, kind="artist"), None):
            with self.assertRaises(admin.Failure):
                ops.op_favorites_add({"udn": "uuid:nas", "item": bad})
        with self.assertRaises(admin.Failure):
            ops.op_favorites_add({"udn": "uuid:elsewhere", "item": row})
        self.assertEqual(ops.op_favorites_remove({"fav": r["added"]})["favorites"], [])

    def test_the_playing_track(self):
        self.r.queue, self.r.current = [(5, QTRACK), (6, DTRACK)], 5
        ops = admin.Ops(None)
        player.state = lambda r=None: {"track": player.plain(self.r.track(), uri=True)}
        self.assertNotIn("fav", ops.op_player({}))
        self.assertEqual(ops.op_favorites_add({"playing": True})["added"], ops.op_player({})["fav"])
        self.r.current = 6
        self.assertNotIn("fav", ops.op_player({}))
        self.assertEqual(ops.op_favorites_add({"playing": True})["added"], ops.op_player({})["fav"])

    def test_web_routes_exist(self):
        import mucstream_web as web
        for path in ("add", "remove", "move", "play", "send", "where", "tabs/add", "tabs/rename", "tabs/remove"):
            self.assertTrue(hasattr(admin.Ops, "op_" + web.API_OPS[("POST", "/api/favorites/" + path)].replace(".", "_")))
        self.assertEqual(web.API_OPS[("GET", "/api/favorites")], "favorites")

    # --- tabs
    def tab(self, name):
        return next(t for t in favorites.listing()["tabs"] if t["name"] == name)

    def test_tabs_hold_their_own_lists(self):
        mood = favorites.tab_add(" Mood  music ")["added"]
        later = favorites.tab_add("Save for later")["added"]
        favorites.add(SO_WHAT)
        first = favorites.add(SO_WHAT, tab=mood)["added"]
        self.assertEqual(favorites.add(SO_WHAT, tab=mood)["added"], first)
        favorites.add(KOB, "uuid:nas", mood)
        favorites.add(NAIMA, tab=mood)
        self.reload()
        names = lambda: [f["title"] for f in self.tab("Mood music")["items"]]
        self.assertEqual(names(), ["Naima", "Kind of Blue", "So What"])
        self.assertEqual(self.titles(), ["So What"])
        favorites.move(first, self.tab("Mood music")["items"][1]["fav"])   # a track above an album
        self.assertEqual(names(), ["Naima", "So What", "Kind of Blue"])
        with self.assertRaises(player.PlayerError):
            favorites.move(first, self.fav("So What"))   # another list
        favorites.play(first)
        self.assertEqual(self.r.titles(), ["Naima", "So What"])
        favorites.remove(first)
        self.assertEqual((names(), self.titles()), (["Naima", "Kind of Blue"], ["So What"]))
        favorites.tab_rename(mood, "Evening")
        favorites.tab_rename(mood, "evening")   # its own name, in other letters
        favorites.tab_remove(later)
        self.assertEqual([t["name"] for t in favorites.listing()["tabs"]], ["evening"])
        with self.assertRaises(player.PlayerError) as c:
            favorites.add(SO_WHAT, tab=later)
        self.assertEqual(c.exception.status, 404)

    def test_sent_to_another_tab(self):
        a, b = (favorites.tab_add(n)["added"] for n in ("A", "B"))
        favorites.add(NAIMA, tab=a)
        favorites.add(SO_WHAT)
        shown = lambda: [self.titles()] + [[f["title"] for f in t["items"]] for t in favorites.listing()["tabs"]]
        favorites.send(self.fav("So What"), a, copy=True)
        self.assertEqual(shown(), [["So What"], ["So What", "Naima"], []])
        favorites.send(self.fav("So What"), b)
        self.assertEqual(shown(), [[], ["So What", "Naima"], ["So What"]])
        favorites.send(self.tab("B")["items"][0]["fav"], a)   # already there: no second one
        self.assertEqual(shown(), [[], ["So What", "Naima"], []])
        favorites.send(self.tab("A")["items"][1]["fav"], a)   # where it is
        favorites.send(self.tab("A")["items"][1]["fav"])
        self.assertEqual(shown(), [["Naima"], ["So What"], []])
        with self.assertRaises(player.PlayerError):
            favorites.send(self.fav("Naima"), "gone")
        self.assertEqual(self.titles(), ["Naima"])

    def test_tab_names(self):
        favorites.tab_add("Mood music")
        for bad in (None, "", "  ", "x" * 41, "mood MUSIC", "Albums", "anthology"):
            with self.assertRaises(player.PlayerError):
                favorites.tab_add(bad)
        for n in range(favorites.MAX_TABS - 1):
            favorites.tab_add(f"Tab {n}")
        with self.assertRaises(player.PlayerError):
            favorites.tab_add("One more")

    def test_a_list_saved_before_there_were_tabs(self):
        favorites.add(SO_WHAT)
        with open(favorites.FILE) as f:
            old = json.load(f)
        del old["tabs"]
        with open(favorites.FILE, "w") as f:
            json.dump(old, f)
        self.reload()
        self.assertEqual((self.titles(), favorites.listing()["tabs"]), (["So What"], []))

    def test_where_the_heart_saves(self):
        ops = admin.Ops(None)
        later = ops.op_favorites_tabs_add({"name": "Later"})["added"]
        row = {"udn": "uuid:nas", "item": player.view(SO_WHAT)}
        lists = lambda what: [(l["name"], bool(l["fav"])) for l in ops.op_favorites_where(what)["lists"]]
        self.assertEqual(lists(row), [("Anthology", False), ("Later", False)])
        fav = ops.op_favorites_add(dict(row, tab=later))["added"]
        self.assertEqual(lists(row), [("Anthology", False), ("Later", True)])
        self.assertEqual(favorites.mark("uuid:nas", [row["item"]])[0]["fav"], fav)
        ops.op_favorites_add({"fav": fav})   # from the tab into the favorites
        self.assertEqual(lists({"fav": fav}), [("Anthology", True), ("Later", True)])
        self.assertEqual(self.titles(), ["So What"])
        dropped = favorites.add(DTRACK, tab=later)["added"]
        ops.op_favorites_add({"fav": dropped})
        self.assertEqual(self.titles(), ["Set", "So What"])

    # --- Played Today
    def played(self):
        return [f["title"] for f in favorites.listing()["played"]]

    def test_played_today_latest_first_and_once(self):
        for t in (SO_WHAT, QTRACK, DTRACK, SO_WHAT):
            favorites.played(t)
        self.assertEqual(self.played(), ["So What", "Set", "Roygbiv"])
        self.reload()   # as after a restart
        self.assertEqual(self.played(), ["So What", "Set", "Roygbiv"])
        with open(os.path.join(self.dir.name, "played.json")) as f:
            self.assertNotIn("dropboxusercontent", f.read())
        self.assertEqual(self.titles(), [])
        self.assertFalse(os.path.exists(favorites.FILE))

    def test_played_today_starts_again_each_day(self):
        real = favorites.today
        self.addCleanup(setattr, favorites, "today", real)
        day = [23]
        favorites.today = lambda ahead=0: f"2026-12-{day[0] + ahead}"
        favorites.played(SO_WHAT)
        self.assertEqual(self.played(), ["So What"])
        day[0] = 22   # restarted, and the clock isn't set yet
        self.reload()
        self.assertEqual(self.played(), ["So What"])
        day[0] = 24
        self.assertEqual(self.played(), [])
        favorites.played(NAIMA)
        self.reload()
        self.assertEqual(self.played(), ["Naima"])

    def test_the_day_turns_at_half_past_three(self):
        real = favorites.datetime
        self.addCleanup(setattr, favorites, "datetime", real)
        now = []

        class Clock(real.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(*now)
        favorites.datetime = types.SimpleNamespace(datetime=Clock, timedelta=real.timedelta, time=real.time)
        for at, day, left in (((2026, 12, 24, 0, 10), "2026-12-23", 12000), ((2026, 12, 24, 3, 29, 59), "2026-12-23", 1),
                              ((2026, 12, 24, 3, 30), "2026-12-24", 86400), ((2026, 12, 24, 12, 0), "2026-12-24", 55800)):
            now[:] = at
            self.assertEqual((favorites.today(), favorites.day_left()), (day, left))

    def test_played_today_goes_to_the_anthology_only(self):
        tab = favorites.tab_add("Mood music")["added"]
        for t in (SO_WHAT, NAIMA):
            favorites.played(t)
        fav = {f["title"]: f["fav"] for f in favorites.listing()["played"]}
        now = favorites.send(fav["So What"], None, copy=True)
        self.assertEqual(self.titles(), ["So What"])
        self.assertEqual([(f["title"], f["saved"]) for f in now["played"]], [("Naima", False), ("So What", True)])
        now = favorites.send(fav["Naima"], tab)
        self.assertEqual([f["title"] for f in now["tabs"][0]["items"]], ["Naima"])
        self.assertEqual(self.played(), ["So What"])
        for to in ("played", favorites.PLAYED):
            with self.assertRaises(player.PlayerError):
                favorites.send(self.fav("So What"), to, copy=True)
            with self.assertRaises(player.PlayerError):
                favorites.add(NAIMA, tab=to)
        with self.assertRaises(player.PlayerError):
            favorites.move(self.fav("So What"), fav["So What"])
        with self.assertRaises(player.PlayerError):
            favorites.tab_add("played today")
        self.assertEqual(favorites.remove(fav["So What"])["played"], [])
        self.assertEqual(self.titles(), ["So What"])

    def test_playing_is_not_saving(self):
        """A track that only played has an empty heart."""
        favorites.played(SO_WHAT)
        self.assertIsNone(favorites.playing({"uri": SO_WHAT["res"]["url"]}))
        fav = favorites.listing()["played"][0]["fav"]
        self.assertEqual([l["fav"] for l in favorites.where({"fav": fav})["lists"]], [None])

    def test_plays_from_played_today(self):
        for t in (SO_WHAT, NAIMA, DTRACK, QTRACK):
            favorites.played(t)
        fav = next(f["fav"] for f in favorites.listing()["played"] if f["title"] == "Naima")
        favorites.play(fav, r=self.r)
        self.assertEqual(self.r.titles(), ["Roygbiv", "Naima", "So What"])
        self.assertEqual(dict(self.r.queue)[self.r.current]["title"], "Naima")

    def test_not_for_assistants(self):
        import mucstream_control as control
        self.assertFalse([r for r in control.ASSISTANT_ROUTES if r[1].startswith("/favorites")])

    def test_file_is_plain_json(self):
        favorites.add(SO_WHAT)
        self.assertEqual(json.load(open(favorites.FILE))["format"], 1)


if __name__ == "__main__":
    unittest.main()
