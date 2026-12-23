"""The optional volume control (mucstream_volume): the switch in settings.json, the level in mpd, and the pause
before full level. mpd is faked; restarting it is too."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_svcconf as sc  # noqa: E402
import mucstream_volume as volume  # noqa: E402


class FakeMpd:
    """mpd as far as the volume control sees it; restart() reads the switch, as the real one its config."""

    def __init__(self):
        self.mixer, self.volume, self.state, self.log, self.can_pause = False, 100, "stop", [], True

    def command(self, *cmds, timeout=3):
        for c in cmds:
            self.log.append(c)
            if c.startswith("setvol "):
                self.volume = int(c.split()[1])
            elif c == "pause 1" and self.can_pause and self.state == "play":
                self.state = "pause"
        if cmds == ("status",):
            return (f"volume: {self.volume}\n" if self.mixer else "") + f"repeat: 0\nstate: {self.state}\n"
        return ""

    def restart(self, *a, **k):
        self.log.append("restart")
        self.mixer = sc.volume_control(sc.load_settings())
        return ["mpd"]


class Volume(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, "settings.json")
        self.mpd = FakeMpd()
        for p in (mock.patch.object(sc, "SETTINGS", self.path), mock.patch.object(sc.os, "chown", lambda *a: None),
                  mock.patch.object(volume.music, "mpd_command", self.mpd.command),
                  mock.patch.object(volume.music, "write_service_configs", self.mpd.restart),
                  mock.patch.object(volume, "START_SECONDS", 0.5)):
            p.start()
            self.addCleanup(p.stop)

    def save(self, **settings):
        with open(self.path, "w") as f:
            json.dump(settings, f)

    def saved(self):
        with open(self.path) as f:
            return json.load(f)

    def test_off_by_default(self):
        self.save(format=1)   # an install from before the volume control
        self.assertEqual(volume.state(), {"enabled": False, "level": None})
        with self.assertRaises(volume.VolumeError) as e:
            volume.change({"level": 50})
        self.assertEqual(e.exception.status, 409)
        self.assertNotIn("setvol 50", self.mpd.log)

    def test_on_keeps_the_other_settings(self):
        self.save(format=1, qobuzFormatId=7, upmpdcli={"upnpiface": "wlan0"})
        self.assertEqual(volume.change({"enabled": True}), {"enabled": True, "level": 100})
        self.assertEqual(self.saved(), {"format": 1, "qobuzFormatId": 7, "upmpdcli": {"upnpiface": "wlan0"},
                                        "volumeControl": True})
        self.assertEqual(volume.change({"level": 30}), {"enabled": True, "level": 30})

    def test_turning_off_below_100_pauses_first(self):
        self.save(volumeControl=True)
        self.mpd.mixer, self.mpd.volume, self.mpd.state = True, 30, "play"
        self.assertEqual(volume.change({"enabled": False}), {"enabled": False, "level": None})
        self.assertLess(self.mpd.log.index("pause 1"), self.mpd.log.index("restart"))
        self.assertEqual(self.mpd.state, "pause")
        self.assertFalse(self.saved()["volumeControl"])

    def test_turning_off_at_100_plays_on(self):
        self.save(volumeControl=True)
        self.mpd.mixer, self.mpd.state = True, "play"
        volume.change({"enabled": False})
        self.assertNotIn("pause 1", self.mpd.log)

    def test_stays_on_if_the_music_cant_be_paused(self):
        self.save(volumeControl=True)
        self.mpd.mixer, self.mpd.volume, self.mpd.state, self.mpd.can_pause = True, 30, "play", False
        with self.assertRaises(volume.VolumeError):
            volume.change({"enabled": False})
        self.assertTrue(self.saved()["volumeControl"])
        self.assertNotIn("restart", self.mpd.log)

    def test_same_again_doesnt_restart(self):
        self.save(volumeControl=False)
        volume.change({"enabled": False})
        self.assertNotIn("restart", self.mpd.log)

    def test_a_broken_settings_file_is_left_alone(self):
        with open(self.path, "w") as f:
            f.write("{oops")
        with self.assertRaises(volume.VolumeError):
            volume.change({"enabled": True})
        with open(self.path) as f:
            self.assertEqual(f.read(), "{oops")

    def test_bad_requests(self):
        self.save(volumeControl=True)
        for body in ({}, [], {"enabled": "yes"}, {"level": 101}, {"level": -1}, {"level": True}, {"level": "5"}):
            with self.assertRaises(volume.VolumeError, msg=body) as e:
                volume.change(body)
            self.assertEqual(e.exception.status, 400)


if __name__ == "__main__":
    unittest.main()
