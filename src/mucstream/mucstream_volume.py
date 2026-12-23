"""The optional volume control: off unless the person turns it on, for each streamer.

Off: mpd's output has mixer_type "none", so mpd makes no volume stage at all and nothing scales the
samples; the amplifier sets the level. On: mixer_type "software", and mpd multiplies every sample by the
level (16-bit music becomes 24-bit first, even at 100%). mpd reads mixer_type only when it starts, so
switching rewrites /etc/mucstream/mpd.conf (mucstream_svcconf) and restarts mpd. The choice is
"volumeControl" in settings.json; mpd keeps the level itself, in its state file.

GET/POST /volume (the app) and /api/volume (the web pages) end up here.
"""
import logging
import subprocess
import threading
import time

import mucstream_music as music
import mucstream_svcconf as svcconf

log = logging.getLogger("mucstream-control")
START_SECONDS = 8   # how long mpd gets to answer after its restart
_lock = threading.Lock()


class VolumeError(Exception):
    """A request that can't be carried out; `status` is the HTTP code to answer with."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _mpd():
    """mpd's `status` as a dict; {} if it isn't answering."""
    try:
        text = music.mpd_command("status")
    except OSError:
        return {}
    return dict(line.split(": ", 1) for line in text.splitlines() if ": " in line)


def _level(status):
    try:
        level = int(status["volume"])
    except (KeyError, ValueError):   # no volume stage, or mpd is still starting
        return None
    return level if 0 <= level <= 100 else None


def state():
    """{enabled, level}: level is 0 to 100, or None while off or while mpd isn't answering."""
    enabled = svcconf.volume_control(svcconf.load_settings())
    return {"enabled": enabled, "level": _level(_mpd()) if enabled else None}


def set_level(level):
    if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 100:
        raise VolumeError("level must be a whole number from 0 to 100")
    if not svcconf.volume_control(svcconf.load_settings()):
        raise VolumeError("the volume control is off", 409)
    try:
        music.mpd_command(f"setvol {level}")
    except OSError as e:
        raise VolumeError(f"the player didn't answer: {e}", 502)
    return state()


def set_enabled(on):
    """Puts the volume stage in or takes it out. Taking it out means full level at once, so music that is
    playing below 100 is paused first; it stays paused (mpd keeps that across its restart)."""
    if not isinstance(on, bool):
        raise VolumeError("enabled must be true or false")
    with _lock:
        if on == svcconf.volume_control(svcconf.load_settings()):
            return state()
        if not on:
            now = _mpd()
            if now.get("state") == "play" and _level(now) != 100:
                try:
                    music.mpd_command("pause 1")
                except OSError:
                    pass
                if _mpd().get("state") == "play":
                    raise VolumeError("couldn't pause the music, so the volume control stays on", 502)
        try:
            svcconf.save_setting("volumeControl", on)
        except (OSError, ValueError) as e:
            raise VolumeError(f"couldn't save the setting: {e}", 500)
        try:
            music.write_service_configs()   # restarts mpd: its file changed
        except (OSError, subprocess.SubprocessError) as e:
            raise VolumeError(f"couldn't restart the player: {e}", 500)
        log.info("volume control turned %s", "on" if on else "off")
        until = time.monotonic() + START_SECONDS
        while time.monotonic() < until:
            now = _mpd()
            if now and (not on or _level(now) is not None):
                break
            time.sleep(0.2)
        return state()


def change(body):
    """What POST /volume does: {"enabled"?: bool, "level"?: 0-100}. Returns state()."""
    if not isinstance(body, dict) or not {"enabled", "level"} & set(body):
        raise VolumeError("give enabled or level")
    out = None
    if "enabled" in body:
        out = set_enabled(body["enabled"])
    if "level" in body:
        out = set_level(body["level"])
    return out
