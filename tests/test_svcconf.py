"""MUCstreamer's own mpd, upmpdcli and raspotify files (mucstream_svcconf): format preserved, no processing,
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
                             "msfriendlyname = Qobuz\nmsrootalias = 0$qobuz$\nqobuzuser = oauth\n"
                             "qobuzformatid = 27\nqobuzaudiodetails = 0\nqobuzpass = secret\n"
                             "checkcontentformat = 0\n")
# raspotify's conf as configure-audio left it, plus things that must not survive.
SPOTIFY_EDITED = '''LIBRESPOT_QUIET=
LIBRESPOT_DISABLE_AUDIO_CACHE=
LIBRESPOT_DISABLE_CREDENTIAL_CACHE=
LIBRESPOT_ENABLE_VOLUME_NORMALISATION=
LIBRESPOT_NAME="old-name"
LIBRESPOT_BITRATE="160"
LIBRESPOT_DITHER="tpdf"
TMPDIR=/tmp
'''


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

    def test_stable(self):
        self.assertEqual(sc.render_mpd(STOCK_MPD), sc.render_mpd(STOCK_MPD))


class Upmpdcli(unittest.TestCase):
    def test_managed_and_extras(self):
        s = dict(sc.DEFAULTS, upmpdcli={"checkcontentformat": "0", "friendlyname": "ignored"})
        kv = sc.parse_kv(sc.render_upmpdcli(UPMPD_DIST, "kitchen", s, qobuz=True))
        self.assertEqual(kv["friendlyname"], "kitchen")          # MUCstreamer's name wins
        self.assertEqual(kv["avfriendlyname"], "kitchen-av")
        self.assertEqual(kv["openhome"], "1")
        self.assertEqual(kv["qobuzformatid"], "27")
        self.assertEqual(kv["qobuzuser"], "oauth")
        self.assertEqual(kv["checkcontentformat"], "0")          # the person's setting
        self.assertEqual(kv["uprcltitle"], "Local Music")        # the distribution's default
        self.assertNotIn("qobuzpass", kv)
        self.assertEqual(kv["upnpiface"], "*")                   # clients on other subnets too

    def test_upnpiface_setting_wins(self):
        s = dict(sc.DEFAULTS, upmpdcli={"upnpiface": "wlan0"})
        kv = sc.parse_kv(sc.render_upmpdcli(UPMPD_DIST, "q", s, qobuz=False))
        self.assertEqual(kv["upnpiface"], "wlan0")

    def test_no_qobuz_plugin(self):
        kv = sc.parse_kv(sc.render_upmpdcli(UPMPD_DIST, "q", dict(sc.DEFAULTS), qobuz=False))
        self.assertNotIn("qobuzformatid", kv)


class Raspotify(unittest.TestCase):
    def test_no_processing(self):
        s = dict(sc.DEFAULTS, raspotify={"LIBRESPOT_ENABLE_VOLUME_NORMALISATION": ""})
        kv = sc.parse_kv(sc.render_raspotify(SPOTIFY_EDITED, "kitchen", s, has_card=True))
        self.assertNotIn("LIBRESPOT_ENABLE_VOLUME_NORMALISATION", kv)   # even if asked for in settings
        self.assertNotIn("LIBRESPOT_DISABLE_CREDENTIAL_CACHE", kv)
        self.assertEqual(kv["LIBRESPOT_DITHER"], '"none"')
        self.assertEqual(kv["LIBRESPOT_FORMAT"], '"S24"')
        self.assertEqual(kv["LIBRESPOT_VOLUME_CTRL"], '"fixed"')
        self.assertEqual(kv["LIBRESPOT_INITIAL_VOLUME"], '"100"')
        self.assertEqual(kv["LIBRESPOT_BITRATE"], '"320"')
        self.assertEqual(kv["LIBRESPOT_NAME"], '"kitchen"')
        self.assertEqual(kv["LIBRESPOT_DEVICE"], '"hw:CARD=sndrpihifiberry,DEV=0"')
        self.assertEqual(kv["TMPDIR"], "/tmp")                   # the distribution's own

    def test_no_card(self):
        kv = sc.parse_kv(sc.render_raspotify(SPOTIFY_EDITED, "q", dict(sc.DEFAULTS), has_card=False))
        self.assertNotIn("LIBRESPOT_DEVICE", kv)
        self.assertNotIn("LIBRESPOT_DITHER", kv)


class Migration(unittest.TestCase):
    def test_old_edits_become_settings(self):
        upmpd, spotify = sc.migrate_extras(UPMPD_EDITED, UPMPD_DIST, SPOTIFY_EDITED, "kitchen", True, True)
        self.assertEqual(upmpd, {"checkcontentformat": "0"})     # only the person's own key
        self.assertNotIn("LIBRESPOT_NAME", spotify)
        self.assertNotIn("LIBRESPOT_DITHER", spotify)
        self.assertNotIn("LIBRESPOT_ENABLE_VOLUME_NORMALISATION", spotify)
        self.assertEqual(spotify["TMPDIR"], "/tmp")


if __name__ == "__main__":
    unittest.main()
