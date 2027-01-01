"""The phrases the HDMI screen spells in bits, set from the web settings page (mucstream_settings), and
the screen picking up the edit (mucstream_display.phrases_stamp)."""
import os
import sys
import tempfile
import time
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_display as d  # noqa: E402
import mucstream_settings as st  # noqa: E402


class Phrases(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.own = os.path.join(self.dir.name, "phrases")
        self.pkg = os.path.join(self.dir.name, "default")
        with open(self.pkg, "w") as f:
            f.write("# comment\nlove is on the pathway to joy\n")
        self.saved = st.PHRASES_FILE, st.PHRASES_DEFAULT
        st.PHRASES_FILE, st.PHRASES_DEFAULT = self.own, self.pkg

    def tearDown(self):
        st.PHRASES_FILE, st.PHRASES_DEFAULT = self.saved
        self.dir.cleanup()

    def test_own_phrases_saved_and_read_back(self):
        self.assertEqual(st.phrases(), ["love is on the pathway to joy"])
        st.set_phrases(["  God speaks in   music ", "", "Gratitude is on the path to joy"])
        self.assertEqual(st.phrases(), ["God speaks in music", "Gratitude is on the path to joy"])
        self.assertEqual(oct(os.stat(self.own).st_mode & 0o777), "0o644")
        self.assertEqual(d.load_phrases([self.own, self.pkg]), st.phrases())   # the screen reads the same

    def test_empty_goes_back_to_the_package(self):
        st.set_phrases(["mine"])
        st.set_phrases(["", "  "])
        self.assertFalse(os.path.exists(self.own))
        self.assertEqual(st.phrases(), ["love is on the pathway to joy"])
        st.set_phrases([])   # nothing to remove: fine

    def test_refused(self):
        for bad in ("not a list", [1], ["é"], ["x" * (st.MAX_PHRASE_LEN + 1)], ["a"] * (st.MAX_PHRASES + 1)):
            with self.assertRaises(ValueError, msg=repr(bad)):
                st.set_phrases(bad)
        self.assertFalse(os.path.exists(self.own))

    def test_apply_takes_phrases(self):
        real, st.get = st.get, lambda: {}   # skip reading the live system's settings
        try:
            st.apply({"phrases": ["music is love"]})
        finally:
            st.get = real
        self.assertEqual(st.phrases(), ["music is love"])

    def test_song(self):
        """The song credited when there is nothing to play: the streamer's own, or ours."""
        saved, st.SONG_FILE = st.SONG_FILE, os.path.join(self.dir.name, "song")
        try:
            self.assertEqual(st.song(), st.SONG)
            st.set_song({"title": "  Été \n sans fin ", "artist": "", "album": 'Say "hush"'})
            self.assertEqual(st.song(), {"title": "Été sans fin", "artist": "", "album": 'Say "hush"'})
            for bad in ("x", {"title": 1}, {"title": "", "artist": "me"}, {"title": "x" * (st.MAX_SONG_LEN + 1)}, {"title": "a\x07"}):
                with self.assertRaises(ValueError, msg=repr(bad)):
                    st.set_song(bad)
            self.assertEqual(st.song()["title"], "Été sans fin")   # a refused one changes nothing
            st.set_song({"title": "", "artist": " ", "album": ""})
            self.assertFalse(os.path.exists(st.SONG_FILE))
            self.assertEqual(st.song(), st.SONG)
            with open(st.SONG_FILE, "w") as f:
                f.write("[broken")
            self.assertEqual(st.song(), st.SONG)
        finally:
            st.SONG_FILE = saved

    def test_screen_notices_an_edit(self):
        a = d.phrases_stamp([self.own, self.pkg])
        self.assertEqual(a, d.phrases_stamp([self.own, self.pkg]))
        time.sleep(0.01)
        st.set_phrases(["new"])
        self.assertNotEqual(a, d.phrases_stamp([self.own, self.pkg]))


if __name__ == "__main__":
    unittest.main()
