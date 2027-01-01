"""mucstream_ext: everything works without an add-on, and a broken one is left out."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
MODS = os.path.join(SRC, "src", "mucstream")
sys.path.insert(0, MODS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fake_addon  # noqa: E402
import mucstream_admin as admin  # noqa: E402
import mucstream_ext as ext  # noqa: E402

CODE = """
import mucstream_music as m, mucstream_control
e = m.ext
print(e.addon, e.on(), e.key() == "", e.owns_link("http://h/x/1"), e.owns_id("0$x$"), e.art_hosts(), e.upmpdcli({}),
      e.configure(), e.control("GET", "/x", {}, ""), e.web(None, ""), e.assistant_route(("GET", "/x")))
raise SystemExit(e.main([]))
"""


class Ext(unittest.TestCase):
    def run_with(self, addon=None):
        with tempfile.TemporaryDirectory() as d:
            for name in os.listdir(MODS):
                if name.endswith(".py") and name != "mucstream_addon.py":
                    shutil.copy(os.path.join(MODS, name), d)
            if addon is not None:
                with open(os.path.join(d, "mucstream_addon.py"), "w", encoding="utf-8") as f:
                    f.write(addon)
            r = subprocess.run([sys.executable, "-c", CODE], cwd=d, capture_output=True, text=True,
                               env=dict(os.environ, PYTHONPATH=d, PYTHONDONTWRITEBYTECODE="1"))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "None False True False False () {} None None None False")

    def test_runs_without_an_addon(self):
        self.run_with()

    def test_broken_or_old_addon_is_left_out(self):
        self.run_with("raise RuntimeError('broken')")
        self.run_with("KEY = 'old'")

    def test_addon_is_asked(self):
        saved, ext.addon = ext.addon, fake_addon.tunes
        try:
            self.assertTrue(ext.owns_link("http://192.0.2.7:49149/tunes/track/1"))
            self.assertFalse(ext.owns_link("http://nas:8200/MediaItems/1.flac"))
            self.assertTrue(ext.owns_id("0$tunes$/album/1"))
            self.assertIsNone(ext.control("GET", "/other", {}, ""))
            self.assertEqual(ext.control("GET", "/tunes", {}, "192.0.2.7"), (200, {"signedIn": True}))
            ops = admin.Ops(None)
            self.assertEqual(ops.op_addon({"address": "192.0.2.7"}), {"signedIn": True})
            self.assertEqual(ops.op_addon_set({"address": "192.0.2.7", "signOut": True}), {"signedIn": False})
            self.assertEqual(fake_addon.calls[-1], ("web", {"signOut": True}, "192.0.2.7"))
        finally:
            ext.addon = saved

    def test_no_addon_no_page(self):
        saved, ext.addon = ext.addon, None
        try:
            with self.assertRaises(admin.Failure):
                admin.Ops(None).op_addon({})
        finally:
            ext.addon = saved


if __name__ == "__main__":
    unittest.main()
