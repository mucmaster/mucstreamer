"""Qobuz Connect (mucstream_settings): the switch starts or stops qobuz-proxy and keeps the choice across
reboots in a flag file; the control service starts it once per boot while the flag exists. It never enables
the unit, because every start is a Qobuz sign-in and Qobuz blocks more than 3 at once. systemctl is faked."""
import os
import sys
import tempfile
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_settings as st  # noqa: E402


class FakeSystemd:
    def __init__(self, installed=True, active=False, enabled=True, start_works=True):
        self.installed, self.active, self.enabled, self.start_works = installed, active, enabled, start_works
        self.calls = []

    def __call__(self, *args, timeout=10):
        self.calls.append(args[1:])
        verb = args[1]
        if verb == "cat":
            return (0 if self.installed else 1), "", ""
        if verb == "is-active":
            return 0, "active" if self.active else "inactive", ""
        if verb == "is-enabled":
            return 0, "enabled" if self.enabled else "disabled", ""
        if verb == "start":
            # the drop-in's ConditionPathExists: no flag, no start (systemctl still exits 0)
            self.active = self.start_works and os.path.exists(st.QOBUZ_CONNECT_FLAG)
        if verb == "stop":
            self.active = False
        return 0, "", ""


class QobuzConnect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = st.run, st.QOBUZ_CONNECT_FLAG, st.QOBUZ_CONNECT_BOOTED, st.QOBUZ_PROXY_DIR, st.QOBUZ_PROXY_CONF
        st.QOBUZ_CONNECT_FLAG = os.path.join(self.tmp.name, "var", "qobuz-connect")
        st.QOBUZ_CONNECT_BOOTED = os.path.join(self.tmp.name, "run", "qobuz-connect-booted")
        st.QOBUZ_PROXY_DIR = self.tmp.name
        st.QOBUZ_PROXY_CONF = os.path.join(self.tmp.name, "config.yaml")

    def tearDown(self):
        st.run, st.QOBUZ_CONNECT_FLAG, st.QOBUZ_CONNECT_BOOTED, st.QOBUZ_PROXY_DIR, st.QOBUZ_PROXY_CONF = self.saved
        self.tmp.cleanup()

    def fake(self, **kw):
        st.run = FakeSystemd(**kw)
        return st.run

    def test_on_starts_without_enabling(self):
        sd = self.fake(enabled=False)
        st.set_toggle("qobuzConnect", True)
        self.assertTrue(os.path.exists(st.QOBUZ_CONNECT_FLAG))
        self.assertIn(("start", "qobuz-proxy"), sd.calls)
        self.assertIn(("reset-failed", "qobuz-proxy"), sd.calls)
        self.assertFalse([c for c in sd.calls if c[0] in ("enable", "disable")])
        self.assertEqual(st.qobuz_connect(), {"installed": True, "on": True, "signedIn": False, "port": None})

    def test_off_stops_and_removes_flag(self):
        sd = self.fake(active=True)
        st.set_qobuz_connect(True)
        st.set_toggle("qobuzConnect", False)
        self.assertFalse(os.path.exists(st.QOBUZ_CONNECT_FLAG))
        self.assertIn(("stop", "qobuz-proxy"), sd.calls)
        self.assertFalse([c for c in sd.calls if c[0] in ("enable", "disable")])
        self.assertFalse(st.qobuz_connect()["on"])

    def test_boot_starts_when_left_on(self):
        """On at shutdown: the control service starts it at boot, once (an upgrade's restart doesn't sign in again)."""
        sd = self.fake(active=True)
        st.set_qobuz_connect(True)
        sd = self.fake(active=False)   # rebooted: the flag is kept, the marker in /run is gone
        self.assertTrue(st.start_qobuz_connect_at_boot())
        self.assertIn(("start", "--no-block", "qobuz-proxy"), sd.calls)
        sd.calls.clear()
        self.assertFalse(st.start_qobuz_connect_at_boot())
        self.assertFalse([c for c in sd.calls if c[0] in ("start", "restart", "enable")])

    def test_boot_stays_off_when_left_off(self):
        sd = self.fake(active=True)
        st.set_qobuz_connect(True)
        st.set_qobuz_connect(False)
        sd = self.fake(active=False)
        self.assertFalse(st.start_qobuz_connect_at_boot())
        self.assertFalse([c for c in sd.calls if c[0] == "start"])
        self.assertFalse(st.qobuz_connect()["on"])

    def test_failed_start_is_an_error(self):
        self.fake(start_works=False)
        with self.assertRaises(ValueError):
            st.set_qobuz_connect(True)

    def test_status_is_running_not_enabled(self):
        self.fake(active=False, enabled=True)
        self.assertFalse(st._on("qobuzConnect"))
        self.fake(active=True, enabled=False)
        self.assertTrue(st._on("qobuzConnect"))

    def test_no_spotify_setting(self):
        """Spotify Connect (raspotify) is gone: the web settings have no switch for it."""
        self.fake()
        self.assertNotIn("spotify", st.TOGGLES)
        with self.assertRaises(ValueError):
            st.apply({"spotify": True})

    def test_not_installed(self):
        self.fake(installed=False)
        self.assertEqual(st.qobuz_connect(), {"installed": False, "on": False, "signedIn": False, "port": None})
        with self.assertRaises(ValueError):
            st.set_toggle("qobuzConnect", True)

    def test_signed_in(self):
        self.fake(active=True)
        open(os.path.join(self.tmp.name, "credentials.json"), "w").close()
        self.assertTrue(st.qobuz_connect()["signedIn"])

    def test_sign_in_port(self):
        """The app opens qobuz-proxy's own page on this port to sign in after a sign-out there."""
        self.fake(active=True)
        with open(st.QOBUZ_PROXY_CONF, "w") as f:
            f.write("qobuz:\n  max_quality: 27\nserver:\n  http_port: 8689\n")
        self.assertEqual(st.qobuz_connect()["port"], 8689)
        self.assertEqual(st.get()["qobuzConnectPort"], 8689)


if __name__ == "__main__":
    unittest.main()
