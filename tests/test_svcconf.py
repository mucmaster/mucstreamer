"""MUCstreamer's own mpd and upmpdcli files (mucstream_svcconf): format preserved, no processing,
the person's settings kept, the distributions' files only read."""
import os
import sys
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_svcconf as sc  # noqa: E402

# Debian 13's mpd.conf, shortened, with an active output and things that would process the sound.
STOCK_MPD = '''# An example configuration file for MPD.
music_directory		"/var/lib/mpd/music"
db_file			"/var/lib/mpd/tag_cache"
user				"mpd"
bind_to_address			"localhost"
#replaygain			"album"
replaygain "track"
volume_normalization "yes"
input {
        plugin "curl"
}
audio_output {
	type		"alsa"
	name		"My ALSA Device"
	mixer_type      "software"
}
resampler {
  plugin "soxr"
  quality "very high"
}
decoder {
        plugin        "wildmidi"
        enabled       "no"
}
include_optional "mpd_local.conf"
'''
# What an older install left in /etc/mpd.conf (outputs commented out, MUCstreamer's appended).
OLD_EDITED_MPD = '''music_directory		"/var/lib/mpd/music"
#audio_output {
#	type		"alsa"
#}

# MucStream: straight to the HiFiBerry, no mixer or resampling (format preserved).
audio_output {
    type        "alsa"
    name        "HiFiBerry Digi"
    device      "hw:CARD=sndrpihifiberry,DEV=0"
    mixer_type  "none"
}
'''
UPMPD_DIST = "# upmpdcli\n#friendlyname = UpMpd\nuprcltitle = Local Music\nbbctitle = BBC Sounds\n"
# A streamer's /etc/upmpdcli.conf, active lines, plus a hand-set key and an old password.
UPMPD_EDITED = UPMPD_DIST + ("friendlyname = kitchen\navfriendlyname = kitchen-av\nopenhome = 1\n"
                             "msfriendlyname = Tunes\nmsrootalias = 0$tunes$\ntunesuser = me\n"
                             "tunesformat = 27\ntunespass = secret\n"
                             "checkcontentformat = 0\n")

ADDON = {"tunesformat": "27", "tunespass": None, "msfriendlyname": "Tunes", "msrootalias": "0$tunes$"}


def blocks(text, word):
    return sum(1 for l in text.splitlines() if l.strip().startswith(word) and not l.strip().startswith("#"))


class Mpd(unittest.TestCase):
    def check(self, out):
        self.assertEqual(blocks(out, "audio_output"), 1)
        self.assertIn('device      "hw:CARD=sndrpihifiberry,DEV=0"', out)
        self.assertIn('mixer_type  "none"', out)
        self.assertNotIn("software", out)
        self.assertNotIn("resampler", out)
        self.assertNotIn("soxr", out)
        self.assertIn('replaygain              "off"', out)
        self.assertIn('volume_normalization    "no"', out)
        self.assertEqual(blocks(out, "replaygain"), 1)
        self.assertEqual(blocks(out, "volume_normalization"), 1)

    def test_stock(self):
        out = sc.render_mpd(STOCK_MPD, "/etc")
        self.check(out)
        self.assertIn('music_directory		"/var/lib/mpd/music"', out)
        self.assertIn('plugin "curl"', out)
        self.assertIn('plugin        "wildmidi"', out)
        self.assertIn('include_optional "/etc/mpd_local.conf"', out)   # still where it pointed

    def test_old_in_place_edit(self):
        self.check(sc.render_mpd(OLD_EDITED_MPD, "/etc"))

    def test_volume_control_changes_only_the_mixer(self):
        off, on = sc.render_mpd(STOCK_MPD), sc.render_mpd(STOCK_MPD, volume=True)
        self.assertIn('mixer_type  "software"', on)
        self.assertNotIn('mixer_type  "none"', on)

        def settings(text):
            return [l for l in text.splitlines() if l.strip() and not l.startswith("#")]
        self.assertEqual(settings(on.replace('"software"', '"none"')), settings(off))

    def test_volume_control_is_off_unless_true(self):
        self.assertFalse(sc.volume_control(sc.DEFAULTS))
        for v in (None, 0, 1, "true", "false", []):
            self.assertFalse(sc.volume_control({"volumeControl": v}))
        self.assertTrue(sc.volume_control({"volumeControl": True}))

    def test_stable(self):
        self.assertEqual(sc.render_mpd(STOCK_MPD), sc.render_mpd(STOCK_MPD))


class Upmpdcli(unittest.TestCase):
    def test_managed_and_extras(self):
        s = dict(sc.DEFAULTS, upmpdcli={"checkcontentformat": "0", "friendlyname": "ignored", "tunespass": "x"})
        kv = sc.parse_kv(sc.render_upmpdcli(UPMPD_DIST, "kitchen", s, ADDON))
        self.assertEqual(kv["friendlyname"], "kitchen")          # MUCstreamer's name wins
        self.assertEqual(kv["avfriendlyname"], "kitchen-av")
        self.assertEqual(kv["openhome"], "1")
        self.assertEqual(kv["tunesformat"], "27")                # the add-on's
        self.assertEqual(kv["checkcontentformat"], "0")          # the person's setting
        self.assertEqual(kv["uprcltitle"], "Local Music")        # the distribution's default
        self.assertNotIn("tunespass", kv)                        # None: the add-on takes it out
        self.assertEqual(kv["upnpiface"], "*")                   # clients on other subnets too

    def test_upnpiface_setting_wins(self):
        s = dict(sc.DEFAULTS, upmpdcli={"upnpiface": "wlan0"})
        kv = sc.parse_kv(sc.render_upmpdcli(UPMPD_DIST, "q", s))
        self.assertEqual(kv["upnpiface"], "wlan0")

    def test_no_addon(self):
        kv = sc.parse_kv(sc.render_upmpdcli(UPMPD_DIST, "q", dict(sc.DEFAULTS)))
        self.assertNotIn("msfriendlyname", kv)
        self.assertNotIn("msrootalias", kv)


class Migration(unittest.TestCase):
    def test_old_edits_become_settings(self):
        upmpd = sc.migrate_extras(UPMPD_EDITED, UPMPD_DIST, "kitchen", ADDON)
        self.assertEqual(upmpd, {"checkcontentformat": "0"})     # only the person's own key

    def test_old_spotify_settings_ignored(self):
        """settings.json from a version with Spotify keeps its keys; nothing is written for them."""
        self.assertNotIn("raspotify", sc.DEFAULTS)
        self.assertFalse(hasattr(sc, "SPOTIFY_ENV"))

if __name__ == "__main__":
    unittest.main()
