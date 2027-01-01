"""Software updates (mucstream_update.py): the schedule, the simulation parser, the importance level and the
settings file. Needs no Pi and runs no apt."""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_update as up   # noqa: E402
import mucstream_identify as identify   # noqa: E402

SIMULATION = """NOTE: This is only a simulation!
Reading package lists...
Calculating upgrade...
The following packages will be upgraded:
Inst libssl3t64 [3.5.1-1] (3.5.1-1+deb13u1 Debian-Security:13/stable-security [arm64])
Inst raspi-firmware [1:1.20250430-1] (1:1.20250915-1 Raspberry Pi Foundation:trixie [all])
Inst mucstreamer [1.31.0] (1.32.0 MUC:trixie [all])
Inst newdep (2.0 Debian:13.2/stable [arm64])
Remv oldpkg [1.0]
Conf libssl3t64 (3.5.1-1+deb13u1 Debian-Security:13/stable-security [arm64])
Conf mucstreamer (1.32.0 MUC:trixie [all])
"""


def at(hh, mm):
    return time.struct_time((2026, 12, 15, hh, mm, 0, 1, 349, 0))


class AptBusy(unittest.TestCase):
    def test_detects_a_held_frontend_lock(self):
        import fcntl
        with tempfile.TemporaryDirectory() as d:
            lock = os.path.join(d, "lock-frontend")
            open(lock, "w").close()
            with mock.patch.object(up, "DPKG_FRONTEND_LOCK", lock):
                self.assertFalse(up.apt_busy())
                pid = os.fork()
                if pid == 0:   # another process holds it, as apt would
                    fd = os.open(lock, os.O_RDWR)
                    fcntl.lockf(fd, fcntl.LOCK_EX)
                    time.sleep(2)
                    os._exit(0)
                time.sleep(0.5)
                try:
                    self.assertTrue(up.apt_busy())
                finally:
                    os.waitpid(pid, 0)
                self.assertFalse(up.apt_busy())


class Window(unittest.TestCase):
    def test_plain(self):
        self.assertTrue(up.in_window("03:00-05:00", at(3, 0)))
        self.assertTrue(up.in_window("03:00-05:00", at(4, 59)))
        self.assertFalse(up.in_window("03:00-05:00", at(5, 0)))
        self.assertFalse(up.in_window("03:00-05:00", at(2, 59)))

    def test_wraps_midnight(self):
        self.assertTrue(up.in_window("23:30-01:00", at(23, 45)))
        self.assertTrue(up.in_window("23:30-01:00", at(0, 30)))
        self.assertFalse(up.in_window("23:30-01:00", at(12, 0)))


class Schedule(unittest.TestCase):
    def test_daily_and_weekly(self):
        now = 1_000_000_000
        self.assertTrue(up.due({"every": "daily"}, {}, now))
        self.assertFalse(up.due({"every": "daily"}, {"lastDone": now - 3600}, now))
        self.assertTrue(up.due({"every": "daily"}, {"lastDone": now - 86400}, now))
        self.assertFalse(up.due({"every": "weekly"}, {"lastDone": now - 3 * 86400}, now))
        self.assertTrue(up.due({"every": "weekly"}, {"lastDone": now - 7 * 86400}, now))


class Simulation(unittest.TestCase):
    def test_parse(self):
        pending, removed = up.parse_simulation(SIMULATION)
        self.assertEqual([p["name"] for p in pending], ["libssl3t64", "raspi-firmware", "mucstreamer", "newdep"])
        self.assertEqual(removed, ["oldpkg"])
        ssl, fw, muc, new = pending
        self.assertTrue(ssl["security"])
        self.assertEqual((ssl["from"], ssl["to"]), ("3.5.1-1", "3.5.1-1+deb13u1"))
        self.assertEqual(fw["origin"], "Raspberry Pi Foundation:trixie")
        self.assertFalse(fw["security"] or muc["security"] or new["security"])
        self.assertEqual((muc["from"], muc["to"], muc["origin"]), ("1.31.0", "1.32.0", "MUC:trixie"))
        self.assertEqual(new["from"], "")

    def test_reboot_packages(self):
        self.assertTrue(up.needs_reboot(["raspi-firmware"]) or os.path.exists("/run/reboot-required"))
        self.assertTrue(up.needs_reboot(["linux-image-6.12.47+rpt-rpi-2712"]))
        if not os.path.exists("/run/reboot-required"):
            self.assertFalse(up.needs_reboot(["mucstreamer", "upmpdcli"]))


class Level(unittest.TestCase):
    def test_levels(self):
        now = 1_000_000_000
        self.assertEqual(up.level({}, now), "none")
        self.assertEqual(up.level({"pending": [{"security": False}]}, now), "routine")
        st = {"pending": [{"security": False}, {"security": True}], "securitySince": now - 86400}
        self.assertEqual(up.level(st, now), "security")
        st["securitySince"] = now - (up.OVERDUE_DAYS + 1) * 86400
        self.assertEqual(up.level(st, now), "overdue")


class Settings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "updates.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults(self):
        self.assertEqual(up.settings(self.path), up.DEFAULTS)
        self.assertEqual(up.DEFAULTS["mode"], "auto")

    def test_set_and_keep(self):
        s = up.set_settings({"mode": "check", "window": "22:00-02:00"}, self.path)
        self.assertEqual((s["mode"], s["window"], s["every"]), ("check", "22:00-02:00", "daily"))
        self.assertEqual(up.settings(self.path)["mode"], "check")

    def test_refuses_bad_values(self):
        for bad in ({"mode": "sometimes"}, {"window": "3-5"}, {"window": "03:00-03:00"}, {"every": "hourly"},
                    {"autoRestart": "yes"}, {"colour": "red"}, {}, None):
            with self.assertRaises(ValueError, msg=bad):
                up.set_settings(bad, self.path)
        self.assertFalse(os.path.exists(self.path))

    def test_broken_file_means_defaults(self):
        with open(self.path, "w") as f:
            json.dump({"mode": "nonsense"}, f)
        self.assertEqual(up.settings(self.path), up.DEFAULTS)


class Run(unittest.TestCase):
    """The run's decisions, with apt and the clock replaced."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.patches = [mock.patch.object(up, name, os.path.join(d, name.lower()))
                        for name in ("SETTINGS", "STATE", "BACKUP", "NOW_FLAG", "LOCK", "REBOOT_FLAG")]
        # The Pi's lights as plain files (a Pi 3's: green follows the SD card, red watches the power).
        self.leds = os.path.join(d, "leds")
        for name, trigger, level in (("ACT", "none [mmc0] timer", "0"), ("PWR", "none timer [input]", "1")):
            os.makedirs(os.path.join(self.leds, name))
            for f, v in (("trigger", trigger), ("brightness", level)):
                with open(os.path.join(self.leds, name, f), "w") as fh:
                    fh.write(v + "\n")
        self.patches += [mock.patch.object(identify, "LEDS", self.leds), mock.patch.object(up, "LIGHTS_DONE_SECONDS", 0)]
        for p in self.patches:
            p.start()
        self.calls = []
        self.lights_during = []

        def fake_run(args, timeout=600, env=None):
            self.calls.append(args)
            self.lights_during.append((self.light("PWR", "trigger"), self.light("ACT", "trigger")))
            if "-s" in args:
                return 0, SIMULATION, ""
            return 0, "", ""
        self.patches.append(mock.patch.object(up, "_run", side_effect=fake_run))
        self.patches.append(mock.patch.object(up, "backup", return_value=True))
        self.patches.append(mock.patch.object(up, "apt_busy", return_value=False))
        # Nothing playing unless a test says so: playing() reads the real sound card, so music on the
        # build machine made the scheduled run wait and a test fail.
        self.patches.append(mock.patch.object(up, "playing", return_value=False))
        for p in self.patches[-4:]:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def light(self, name, f):
        with open(os.path.join(self.leds, name, f)) as fh:
            return fh.read().strip()

    def lights_back(self):
        self.assertEqual(self.light("ACT", "trigger"), "mmc0")
        self.assertEqual(self.light("PWR", "trigger"), "input")

    def test_lights_red_while_working_green_when_done(self):
        shown = []
        real_show = identify.show
        with mock.patch.object(identify, "show", side_effect=lambda **kw: (shown.append(kw), real_show(**kw))), \
                mock.patch.object(up, "playing", return_value=False):
            up.set_settings({"autoRestart": False})
            up.run(now=self.now_at(3))
        self.assertTrue(self.installed())
        self.assertEqual(set(self.lights_during), {("timer", "none")})   # red flashing, green off, the whole run
        self.assertEqual(self.light("PWR", "delay_on"), "500")
        self.assertEqual(shown, [{"red": up.LIGHT_FLASH, "green": "off"}, {"red": "off", "green": up.LIGHT_FLASH}])
        self.lights_back()

    def test_lights_no_green_after_a_failure(self):
        def failing(args, timeout=600, env=None):
            self.calls.append(args)
            return (100, "", "E: Failed to fetch") if args[-1] == "update" else (0, "", "")
        shown = []
        real_show = identify.show
        with mock.patch.object(up, "_run", side_effect=failing), \
                mock.patch.object(identify, "show", side_effect=lambda **kw: (shown.append(kw), real_show(**kw))):
            self.assertEqual(up.run(now=self.now_at(3)), 1)
        self.assertEqual(shown, [{"red": up.LIGHT_FLASH, "green": "off"}])
        self.lights_back()

    def test_lights_untouched_outside_the_window(self):
        up.run(now=self.now_at(12))
        self.assertEqual(self.light("PWR", "trigger"), "none timer [input]")

    def test_restart_comes_after_the_lights(self):
        with mock.patch.object(up, "playing", return_value=False):
            up.run(now=self.now_at(3))
        self.assertIn(["systemctl", "reboot"], self.calls)
        self.assertEqual(self.lights_during[-1], ("input", "mmc0"))   # put back before the reboot call

    def installed(self):
        return any("full-upgrade" in a and "-y" in a for a in self.calls)

    def state(self):
        with open(up.STATE) as f:
            return json.load(f)

    def now_at(self, hh):
        return time.mktime((2026, 12, 15, hh, 10, 0, 0, 0, -1))

    def test_outside_window_does_nothing(self):
        up.run(now=self.now_at(12))
        self.assertEqual(self.calls, [])

    def test_auto_installs_in_window(self):
        with mock.patch.object(up, "playing", return_value=False):
            up.run(now=self.now_at(3))
        self.assertTrue(self.installed())
        st = self.state()
        self.assertEqual(st["result"], "updated")
        self.assertEqual(st["pending"], [])
        self.assertEqual(len(st["changed"]), 4)
        self.assertTrue(os.path.exists(up.REBOOT_FLAG))   # raspi-firmware
        self.assertIn(["systemctl", "reboot"], self.calls)   # auto-restart, in the window, nothing playing

    def test_waits_while_playing(self):
        with mock.patch.object(up, "playing", return_value=True):
            up.run(now=self.now_at(3))
        self.assertFalse(self.installed())
        st = self.state()
        self.assertEqual(st["waiting"], "playing")
        self.assertNotIn("lastDone", st)   # tried again at the next tick in the window

    def test_check_only_reports(self):
        up.set_settings({"mode": "check"})
        up.run(now=self.now_at(3))
        self.assertFalse(self.installed())
        self.assertEqual(len(self.state()["pending"]), 4)

    def test_off_ignores_schedule_but_not_update_now(self):
        up.set_settings({"mode": "off", "autoRestart": False})
        up.run(now=self.now_at(3))
        self.assertEqual(self.calls, [])
        with open(up.NOW_FLAG, "w"):
            pass
        with mock.patch.object(up, "playing", return_value=True):
            up.run(now=self.now_at(12))
        self.assertTrue(self.installed())
        self.assertFalse(os.path.exists(up.NOW_FLAG))
        self.assertNotIn(["systemctl", "reboot"], self.calls)   # auto-restart off

    def test_update_now_restarts_even_while_playing(self):
        with open(up.NOW_FLAG, "w"):
            pass
        with mock.patch.object(up, "playing", return_value=True):
            up.run(now=self.now_at(12))
        self.assertTrue(self.installed())
        self.assertIn(["systemctl", "reboot"], self.calls)   # raspi-firmware, auto-restart on

    def test_update_now_leaves_the_nightly_schedule_alone(self):
        # Seen on a streamer: Update now at 15:41 made the next daily run due at 11:41, after the
        # 03:00-05:00 window, so the night's run never happened.
        up.set_settings({"autoRestart": False})
        with open(up.NOW_FLAG, "w"):
            pass
        afternoon = time.mktime((2026, 12, 15, 15, 41, 0, 0, 0, -1))
        up.run(now=afternoon)
        self.assertTrue(self.installed())
        self.calls.clear()
        up.run(now=afternoon + 11.5 * 3600)   # 03:11 next morning, in the window
        self.assertTrue(self.calls, "the nightly run went ahead")
        with open(up.STATE) as f:
            self.assertIn("lastDone", json.load(f))

    def test_schedule_never_restarts_while_playing(self):
        with open(up.REBOOT_FLAG, "w"):
            pass
        with mock.patch.object(up, "playing", return_value=True), \
                mock.patch.object(up, "pending_updates", return_value=([], [])):
            up.run(now=self.now_at(3))
        self.assertNotIn(["systemctl", "reboot"], self.calls)

    def test_lock_held_by_a_deploy_means_try_later(self):
        def locked(args, timeout=600, env=None):
            self.calls.append(args)
            if "-s" in args:
                return 0, SIMULATION, ""
            if "full-upgrade" in args:
                return 100, "", "E: Could not get lock /var/lib/dpkg/lock-frontend. It is held by process 42 (apt-get)"
            return 0, "", ""
        with mock.patch.object(up, "_run", side_effect=locked), mock.patch.object(up, "playing", return_value=False):
            up.run(now=self.now_at(3))
        st = self.state()
        self.assertEqual(st["waiting"], "apt")
        self.assertNotIn("lastDone", st)   # retried at the next tick in the window
        full = next(a for a in self.calls if "full-upgrade" in a and "-y" in a)
        self.assertIn("DPkg::Lock::Timeout=600", full)

    def test_never_restarts_under_another_dpkg(self):
        with open(up.REBOOT_FLAG, "w"):
            pass
        with mock.patch.object(up, "apt_busy", return_value=True), mock.patch.object(up, "playing", return_value=False), \
                mock.patch.object(up, "pending_updates", return_value=([], [])):
            up.run(now=self.now_at(3))
        self.assertNotIn(["systemctl", "reboot"], self.calls)

    def test_put_off_restart_happens_later_in_the_window(self):
        with open(up.STATE, "w") as f:
            json.dump({"lastDone": self.now_at(3) - 600}, f)   # already ran tonight
        with open(up.REBOOT_FLAG, "w"):
            pass
        with mock.patch.object(up, "playing", return_value=False):
            up.run(now=self.now_at(3))
        self.assertIn(["systemctl", "reboot"], self.calls)
        self.assertFalse(any("update" in a for a in self.calls if a[0] == "apt-get"))

    def test_keeps_config_files(self):
        with mock.patch.object(up, "playing", return_value=False):
            up.run(now=self.now_at(3))
        full = next(a for a in self.calls if "full-upgrade" in a and "-y" in a)
        self.assertIn("Dpkg::Options::=--force-confold", full)


class Units(unittest.TestCase):
    def test_service_never_kills_dpkg(self):
        with open(os.path.join(SRC, "systemd", "mucstream-update.service"), encoding="utf-8") as f:
            unit = f.read()
        self.assertIn("KillMode=process", unit)
        self.assertIn("Type=oneshot", unit)

    def test_postinst_never_restarts_the_update_service(self):
        """The upgrade of this package runs inside mucstream-update.service."""
        with open(os.path.join(SRC, "debian", "mucstreamer.postinst"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotRegex(text, r"(restart|stop)[^\n]*mucstream-update\.service")
        self.assertIn("systemctl enable mucstream-update.timer", text)

    def test_installed(self):
        with open(os.path.join(SRC, "meson.build"), encoding="utf-8") as f:
            meson = f.read()
        for name in ("src/mucstream/mucstream_update.py", "systemd/mucstream-update.service",
                     "systemd/mucstream-update.timer"):
            self.assertIn(f"'{name}'", meson)


if __name__ == "__main__":
    unittest.main()
