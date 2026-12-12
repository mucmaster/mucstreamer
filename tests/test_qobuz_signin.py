"""Qobuz sign-in link (mucstream_music): the app id comes only from the upmpdcli plugin's scrape of
play.qobuz.com. MUCstreamer carries no built-in id; without one, sign-in is unavailable."""
import os
import subprocess
import sys
import tempfile
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_music as music  # noqa: E402


class Scrape:
    def __init__(self, out):
        self.out, self.calls = out, 0

    def __call__(self, *a, **kw):
        self.calls += 1
        if isinstance(self.out, Exception):
            raise self.out
        return subprocess.CompletedProcess(a, 0, stdout=self.out, stderr="")


class QobuzSignIn(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = music.subprocess.run, music.QOBUZ_PLUGIN, music.QOBUZ_TOKEN, music.UPMPD_CONF, dict(music._qobuz_app)
        music.QOBUZ_PLUGIN = self.tmp.name
        music.QOBUZ_TOKEN = os.path.join(self.tmp.name, "config")
        music.UPMPD_CONF = os.path.join(self.tmp.name, "upmpdcli.conf")
        music._qobuz_app.update(id=None, at=0.0)

    def tearDown(self):
        music.subprocess.run, music.QOBUZ_PLUGIN, music.QOBUZ_TOKEN, music.UPMPD_CONF, app = self.saved
        music._qobuz_app.clear()
        music._qobuz_app.update(app)
        self.tmp.cleanup()

    def test_no_built_in_app_id(self):
        self.assertFalse(hasattr(music, "QOBUZ_APP_ID"))
        with open(os.path.join(SRC, "src", "mucstream", "mucstream_music.py"), encoding="utf-8") as f:
            self.assertNotRegex(f.read(), r"app_id=\d|APP_ID\s*=\s*\"\d")

    def test_scraped_id_gives_a_link(self):
        music.subprocess.run = Scrape("noise\n123456789\n")
        s = music.qobuz_status("192.0.2.10")
        self.assertIn("ext_app_id=123456789", s["link"])
        self.assertIn("redirect_url=http://192.0.2.10:49149/qobuz/oauth/", s["link"])
        self.assertEqual(s["unavailable"], "")

    def test_redirect_host_from_dual_stack_socket(self):
        """The control service listens dual-stack: an IPv4 phone's local address reads ::ffff:a.b.c.d.
        Qobuz must send the browser back to a loadable URL (plain IPv4, or IPv6 in brackets)."""
        music.subprocess.run = Scrape("123456789\n")
        for addr, host in (("::ffff:192.0.2.65", "192.0.2.65"), ("192.0.2.65", "192.0.2.65"),
                           ("fd00::5", "[fd00::5]"), ("fe80::1%wlan0", "[fe80::1]"), ("[fd00::5]", "[fd00::5]")):
            with self.subTest(addr=addr):
                link = music.qobuz_status(addr)["link"]
                self.assertIn(f"redirect_url=http://{host}:49149/qobuz/oauth/", link)

    def test_failed_scrape_means_unavailable(self):
        for out in ("", "Traceback ...\nKeyError: 'app_id'\n", subprocess.TimeoutExpired("python3", 30)):
            with self.subTest(out=out):
                music._qobuz_app.update(id=None, at=0.0)
                music.subprocess.run = Scrape(out)
                s = music.qobuz_status("192.0.2.10")
                self.assertEqual(s["link"], "")
                self.assertEqual(s["unavailable"], "Qobuz sign-in unavailable")

    def test_failure_retried_soon_success_cached(self):
        music.subprocess.run = fail = Scrape("")
        music.qobuz_app_id()
        music.qobuz_app_id()
        self.assertEqual(fail.calls, 1)            # a failure is not re-scraped on every page load...
        music._qobuz_app["at"] -= 301
        music.subprocess.run = ok = Scrape("987654321\n")
        self.assertEqual(music.qobuz_app_id(), "987654321")   # ...but is tried again after 5 minutes
        music._qobuz_app["at"] -= 3600
        self.assertEqual(music.qobuz_app_id(), "987654321")
        self.assertEqual(ok.calls, 1)

    def test_one_scrape_at_a_time(self):
        """The app asks every few seconds; a slow scrape must not start more scrapes beside it."""
        import threading
        import time
        ok = Scrape("987654321\n")

        def slow(*a, **kw):
            time.sleep(0.2)
            return ok(*a, **kw)
        music.subprocess.run = slow
        threads = [threading.Thread(target=music.qobuz_app_id) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(ok.calls, 1)
        self.assertEqual(music.qobuz_app_id(), "987654321")

    def test_no_plugin(self):
        music.QOBUZ_PLUGIN = os.path.join(self.tmp.name, "missing")
        self.assertEqual(music.qobuz_status("192.0.2.10"), {"signedIn": False, "link": "", "unavailable": ""})


if __name__ == "__main__":
    unittest.main()
