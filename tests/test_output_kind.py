"""The sound card's output type that GET /status reports, for the app's model mark."""
import os
import sys
import tempfile
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_music as mm  # noqa: E402


class OutputKind(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.hat = os.path.join(self.dir.name, "hat")
        self.config = os.path.join(self.dir.name, "config.txt")

    def tearDown(self):
        self.dir.cleanup()

    def chip(self, vendor, product):
        os.makedirs(self.hat, exist_ok=True)
        for name, value in (("vendor", vendor), ("product", product)):
            with open(os.path.join(self.hat, name), "w") as f:
                f.write(value + "\0")

    def overlay(self, text):
        with open(self.config, "w") as f:
            f.write(text)

    def kind(self):
        return mm.output_kind(hat_dir=self.hat, config=self.config)

    def test_id_chip(self):
        self.chip("HiFiBerry", "Digi2 Pro")
        self.assertEqual(self.kind(), "spdif")
        self.chip("HiFiBerry", "DAC+")
        self.assertEqual(self.kind(), "analog")

    def test_overlay_line(self):
        self.overlay("[all]\n# MucStream\ndtoverlay=hifiberry-digi-pro\n")
        self.assertEqual(self.kind(), "spdif")
        self.overlay("dtoverlay=hifiberry-dacplus,slave\n")
        self.assertEqual(self.kind(), "analog")

    def test_commented_or_unknown(self):
        self.overlay("#dtoverlay=hifiberry-digi\ndtoverlay=hifiberry-amp\n")
        self.assertEqual(self.kind(), "")
        os.remove(self.config)
        self.assertEqual(self.kind(), "")

    def test_other_vendor_chip_falls_back_to_overlay(self):
        self.chip("Other", "DAC")
        self.overlay("dtoverlay=hifiberry-digi\n")
        self.assertEqual(self.kind(), "spdif")


if __name__ == "__main__":
    unittest.main()
