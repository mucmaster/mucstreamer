"""mucstream_mdnsname: avahi is put back on the real hostname after a false conflict, with backoff when the
name really is taken, and every module is installed."""
import os
import re
import sys
import unittest
from unittest import mock

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_mdnsname as mn  # noqa: E402


class Fake:
    def __init__(self, have):
        self.have, self.sets = have, []

    def __call__(self, *args):
        r = mock.Mock(returncode=0, stdout="")
        if args[0] == "GetHostName":
            if self.have is None:
                return None
            r.stdout = '{"type":"s","data":["%s"]}' % self.have
        else:
            self.sets.append(args[2])
        return r


class MdnsName(unittest.TestCase):
    def run_checks(self, fake, times, n):
        state = {"gap": mn.CHECK}
        with mock.patch.object(mn, "_busctl", fake), mock.patch.object(mn, "wanted_name", return_value="kitchen"), \
                mock.patch.object(mn.time, "monotonic", side_effect=times):
            for _ in range(n):
                mn.check_once(state)
        return state

    def test_parses_busctl(self):
        with mock.patch.object(mn, "_busctl", Fake("kitchen-2")):
            self.assertEqual(mn.avahi_name(), "kitchen-2")
        with mock.patch.object(mn, "_busctl", Fake(None)):
            self.assertIsNone(mn.avahi_name())

    def test_right_name_left_alone(self):
        fake = Fake("kitchen")
        self.run_checks(fake, [0, 60, 120], 3)
        self.assertEqual(fake.sets, [])

    def test_wrong_name_set_back(self):
        fake = Fake("kitchen-2")
        self.run_checks(fake, [0], 1)
        self.assertEqual(fake.sets, ["kitchen"])

    def test_backoff_when_name_taken(self):
        """avahi keeps falling back to -2: tries at 0, 60, 180, 420 s (gap doubles), not every minute."""
        fake = Fake("kitchen-2")
        times = [i * 60 for i in range(8)]
        self.run_checks(fake, times, 8)
        self.assertEqual(len(fake.sets), 4)

    def test_avahi_down_is_quiet(self):
        fake = Fake(None)
        self.run_checks(fake, [0], 1)
        self.assertEqual(fake.sets, [])

    def test_control_starts_it(self):
        with open(os.path.join(SRC, "src", "mucstream", "mucstream_control.py"), encoding="utf-8") as f:
            self.assertIn("mucstream_mdnsname.start()", f.read())

    def test_every_module_installed(self):
        with open(os.path.join(SRC, "meson.build"), encoding="utf-8") as f:
            listed = set(re.findall(r"src/mucstream/([\w.-]+)", f.read()))
        for name in os.listdir(os.path.join(SRC, "src", "mucstream")):
            if name.endswith(".py") and name != "mucstream_addon.py":   # mucstream_ext: another package's
                self.assertIn(name, listed)


if __name__ == "__main__":
    unittest.main()
