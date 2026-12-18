"""Identify: the streamer blinks its green activity light, and an HDMI screen shows its name, for a
little while, so the person can tell which box is which.

The app asks for it over Bluetooth during setup (mucstream_provision) and over Wi-Fi from the
streamer's page (POST /identify, mucstream_control). Asking again extends it; 0 seconds stops it.

While it runs, FLAG holds the Unix time it ends. The file is world-readable: the HDMI screen
(mucstream_display, its own user) reads it and shows the name in large type.

The light is /sys/class/leds/ACT (led0 on older kernels). Its trigger (normally the SD card's
activity) is put back afterwards.
"""
import os
import threading
import time

FLAG = os.environ.get("MUCSTREAM_IDENTIFY_FLAG", "/run/mucstream-identify")
LEDS = os.environ.get("MUCSTREAM_LEDS", "/sys/class/leds")
LED_NAMES = ("ACT", "led0")
SECONDS = 30
MAX_SECONDS = 120
BLINK = 0.15   # seconds on, then off

_lock = threading.Lock()
_until = 0.0
_thread = None


def led_dir(root=None):
    root = root or LEDS
    for name in LED_NAMES:
        path = os.path.join(root, name)
        if os.path.isdir(path):
            return path
    return None


def current_trigger(text):
    """The trigger in brackets in /sys/class/leds/*/trigger ("none [mmc0] timer" -> "mmc0")."""
    for word in text.split():
        if word.startswith("[") and word.endswith("]"):
            return word[1:-1]
    return ""


def _put(path, value):
    try:
        with open(path, "w") as f:
            f.write(value)
        return True
    except OSError:
        return False


def _get(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def until(flag=None):
    """When identifying ends (Unix time), or 0 if it isn't running."""
    try:
        end = float(_get(flag or FLAG).strip() or 0)
    except ValueError:
        return 0.0
    return end if end > time.time() else 0.0


def start(seconds=SECONDS):
    """Blink for [seconds] (at most MAX_SECONDS; 0 stops). Returns the end time, or 0."""
    global _until, _thread
    try:
        seconds = max(0, min(MAX_SECONDS, int(seconds)))
    except (TypeError, ValueError):
        seconds = SECONDS
    with _lock:
        _until = time.time() + seconds
        if seconds:
            tmp = FLAG + ".tmp"
            if _put(tmp, f"{_until:.0f}\n"):
                os.chmod(tmp, 0o644)
                os.replace(tmp, FLAG)
            if _thread is None or not _thread.is_alive():
                _thread = threading.Thread(target=_blink, name="identify", daemon=True)
                _thread.start()
        else:
            _clear_flag()
    return int(_until) if seconds else 0


def _clear_flag():
    try:
        os.remove(FLAG)
    except OSError:
        pass


def _blink():
    global _thread
    led = led_dir()
    old = current_trigger(_get(os.path.join(led, "trigger"))) if led else ""
    try:
        if led:
            _put(os.path.join(led, "trigger"), "none")
        on = False
        while time.time() < _until:
            on = not on
            if led:
                _put(os.path.join(led, "brightness"), "1" if on else "0")
            time.sleep(BLINK)
    finally:
        if led:
            _put(os.path.join(led, "brightness"), "0")
            if old:
                _put(os.path.join(led, "trigger"), old)
        with _lock:
            if time.time() >= _until:
                _clear_flag()
            else:   # asked again just as this run ended: carry on
                _thread = threading.Thread(target=_blink, name="identify", daemon=True)
                _thread.start()
