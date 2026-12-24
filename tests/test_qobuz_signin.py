"""Qobuz sign-in link (mucstream_qobuz): the app id comes only from the upmpdcli plugin's scrape of
play.qobuz.com. MUCstreamer carries no built-in id; without one, sign-in is unavailable."""
import os
import subprocess
import sys
import tempfile
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_music as music  # noqa: E402
import mucstream_qobuz as qobuz  # noqa: E402

REAL_RUN = subprocess.run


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
        self.saved = qobuz.subprocess.run, qobuz.PLUGIN, qobuz.TOKEN, music.UPMPD_CONF, dict(qobuz._app)
        qobuz.PLUGIN = self.tmp.name
        qobuz.TOKEN = os.path.join(self.tmp.name, "config")
        music.UPMPD_CONF = os.path.join(self.tmp.name, "upmpdcli.conf")
        qobuz._app.update(id=None, at=0.0)

    def tearDown(self):
        qobuz.subprocess.run, qobuz.PLUGIN, qobuz.TOKEN, music.UPMPD_CONF, app = self.saved
        qobuz._app.clear()
        qobuz._app.update(app)
        self.tmp.cleanup()

    def test_no_built_in_app_id(self):
        self.assertFalse(hasattr(qobuz, "APP_ID"))
        with open(os.path.join(SRC, "src", "mucstream", "mucstream_qobuz.py"), encoding="utf-8") as f:
            self.assertNotRegex(f.read(), r"app_id=\d|APP_ID\s*=\s*\"\d")

    def test_scraped_id_gives_a_link(self):
        qobuz.subprocess.run = Scrape("noise\n123456789\n")
        s = music.qobuz_status("192.0.2.10")
        self.assertIn("ext_app_id=123456789", s["link"])
        self.assertIn("redirect_url=http://192.0.2.10:49149/qobuz/oauth/", s["link"])
        self.assertEqual(s["unavailable"], "")

    def test_redirect_host_from_dual_stack_socket(self):
        """The control service listens dual-stack: an IPv4 phone's local address reads ::ffff:a.b.c.d.
        Qobuz must send the browser back to a loadable URL (plain IPv4, or IPv6 in brackets)."""
        qobuz.subprocess.run = Scrape("123456789\n")
        for addr, host in (("::ffff:192.0.2.65", "192.0.2.65"), ("192.0.2.65", "192.0.2.65"),
                           ("fd00::5", "[fd00::5]"), ("fe80::1%wlan0", "[fe80::1]"), ("[fd00::5]", "[fd00::5]")):
            with self.subTest(addr=addr):
                link = music.qobuz_status(addr)["link"]
                self.assertIn(f"redirect_url=http://{host}:49149/qobuz/oauth/", link)

    def test_failed_scrape_means_unavailable(self):
        for out in ("", "Traceback ...\nKeyError: 'app_id'\n", subprocess.TimeoutExpired("python3", 30)):
            with self.subTest(out=out):
                qobuz._app.update(id=None, at=0.0)
                qobuz.subprocess.run = Scrape(out)
                s = music.qobuz_status("192.0.2.10")
                self.assertEqual(s["link"], "")
                self.assertEqual(s["unavailable"], "Qobuz sign-in unavailable")

    def test_failure_retried_soon_success_cached(self):
        qobuz.subprocess.run = fail = Scrape("")
        qobuz.app_id()
        qobuz.app_id()
        self.assertEqual(fail.calls, 1)            # a failure is not re-scraped on every page load...
        qobuz._app["at"] -= 301
        qobuz.subprocess.run = ok = Scrape("987654321\n")
        self.assertEqual(qobuz.app_id(), "987654321")   # ...but is tried again after 5 minutes
        qobuz._app["at"] -= 3600
        self.assertEqual(qobuz.app_id(), "987654321")
        self.assertEqual(ok.calls, 1)

    def test_one_scrape_at_a_time(self):
        """The app asks every few seconds; a slow scrape must not start more scrapes beside it."""
        import threading
        import time
        ok = Scrape("987654321\n")

        def slow(*a, **kw):
            time.sleep(0.2)
            return ok(*a, **kw)
        qobuz.subprocess.run = slow
        threads = [threading.Thread(target=qobuz.app_id) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(ok.calls, 1)
        self.assertEqual(qobuz.app_id(), "987654321")

    def test_no_plugin(self):
        qobuz.PLUGIN = os.path.join(self.tmp.name, "missing")
        self.assertEqual(music.qobuz_status("192.0.2.10"), {"signedIn": False, "link": "", "unavailable": ""})

    def test_without_the_package(self):
        """No mucstream_qobuz (the published package): no Qobuz, even with upmpdcli's plugin installed and a
        sign-in left by an older version, and nothing is fetched from Qobuz."""
        with open(qobuz.TOKEN, "w") as f:
            f.write("user_auth_token = x\nuser_id = 1\n")
        qobuz.subprocess.run = scrape = Scrape("123456789\n")
        saved, music.qobuz = music.qobuz, None
        try:
            self.assertFalse(music.qobuz_on())
            self.assertEqual(music.qobuz_status("192.0.2.10"), {"signedIn": False, "link": "", "unavailable": ""})
            music.qobuz_sign_out()
            self.assertEqual(music.qobuz_main([]), 1)
        finally:
            music.qobuz = saved
        self.assertEqual(scrape.calls, 0)
        self.assertTrue(os.path.exists(qobuz.TOKEN))   # kept for mucstreamer-qobuz, if it is installed later
        self.assertTrue(music.qobuz_on())

    def test_loads_without_the_module(self):
        """The services start from an installed package that has no mucstream_qobuz.py."""
        import shutil
        with tempfile.TemporaryDirectory() as d:
            mods = os.path.join(SRC, "src", "mucstream")
            for name in os.listdir(mods):
                if name.endswith(".py") and name != "mucstream_qobuz.py":
                    shutil.copy(os.path.join(mods, name), d)
            code = "import mucstream_music as m, mucstream_admin; print(m.qobuz, m.qobuz_on())"
            r = REAL_RUN([sys.executable, "-c", code], cwd=d, capture_output=True, text=True,
                         env=dict(os.environ, PYTHONPATH=d, PYTHONDONTWRITEBYTECODE="1"))
            self.assertEqual(r.stdout.strip(), "None False", r.stderr)


if __name__ == "__main__":
    unittest.main()
