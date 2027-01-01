"""Hebrew and other letters on the HDMI screen (mucstream_text)."""
import os
import sys
import unittest

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_text as t  # noqa: E402

FONTS = os.path.join(SRC, "www", "fonts")


class Text(unittest.TestCase):
    def test_order_on_screen(self):
        for text, want in (
                ("Dvořák: Symphony No. 9", "Dvořák: Symphony No. 9"),
                ("שלום", "םולש"),
                ("שלום עולם", "םלוע םולש"),
                ("שיר (Live 1999)", "(Live 1999) ריש"),
                ("שיר 12", "12 ריש"),
                ("Live: שלום עולם 7", "Live: 7 םלוע םולש"),
                ("Song (שיר)", "Song (ריש)"),
                ("שיר (חי)", "(יח) ריש"),
                ("עידן רייכל · ממעמקים", "םיקמעממ · לכייר ןדיע")):
            self.assertEqual("".join(t.visual(text)), want, text)

    def test_vowel_points_stay_on_their_letter(self):
        self.assertEqual(t.visual("שָׁלוֹם"), ["ם", "וֹ", "ל", t.clusters("שָׁ")[0]])

    def test_fonts(self):
        own = os.path.join(FONTS, "inter_600.ttf")
        for c, want in (("a", "inter_600"), ("ř", "inter_more_600"), ("ł", "inter_more_600"), ("Ж", "inter_more_600"),
                        ("Ω", "inter_more_600"), ("ש", "noto_hebrew_600"), ("שָׁ", "noto_hebrew_600")):
            self.assertEqual(os.path.basename(t.font_for(c, own, FONTS)), want + ".ttf", c)
        self.assertEqual(t.font_for("\U0010fffd", own, FONTS), own)   # nobody has it
        self.assertEqual(t.letters("/nonexistent"), frozenset())


if __name__ == "__main__":
    unittest.main()
