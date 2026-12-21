#!/usr/bin/python3
"""Keeps the whole streamer up to date: Debian, Raspberry Pi, upmpdcli and MUCstreamer, with an
unattended `apt-get full-upgrade` from every apt source the streamer has.

Runs as root in mucstream-update.service, which mucstream-update.timer starts every 30 minutes and Update now
(app or web settings) starts at once. Never inside mucstream-control: the upgrade restarts that service.

Each timer run decides for itself whether to do anything:

    mode       auto   check and install in the window (the default)
               check  check in the window and report what's waiting; install only on Update now
               off    nothing on a schedule; Update now still works
    window     "HH:MM-HH:MM" in the streamer's time zone (may wrap midnight)
    every      daily or weekly
    autoRestart  restart after an update that needs it (kernel, firmware, C library, systemd)

It waits while music is playing (an open ALSA playback stream), keeps existing config files when a package
ships a new one (--force-confold: no prompt can stop an unattended run), backs up MUCstreamer's state first
(the deploy list, /usr/share/mucstreamer/muc-state), runs muc-check afterwards, and records the result for
the app and the web settings in /var/lib/mucstream/update-state.json.

The Pi's lights: while a run checks and installs, the red light flashes (half a second on, half off) and green
is off. When it has finished without trouble, green flashes the same way for 10 seconds, then both go back to
what they were doing; after a failure, or a run put off (music playing, another apt), they go straight back.

    python3 mucstream_update.py run      what the timer runs
    python3 mucstream_update.py now      the same, ignoring mode, window, schedule and playback (Update now:
                                         it installs and, with auto-restart on, restarts even mid-song)
    python3 mucstream_update.py status   prints the status as JSON
"""
import fcntl
import json
import os
import re
import subprocess
import sys
import time

SETTINGS = "/var/lib/mucstream/updates.json"
STATE = "/var/lib/mucstream/update-state.json"
BACKUP = "/var/lib/mucstream/update-backup.tgz"
NOW_FLAG = "/run/mucstream/update-now"
LOCK = "/run/mucstream/update.lock"
REBOOT_FLAG = "/run/mucstream/reboot-needed"      # the settings page's "Restart needed" (mucstream_settings)
MUC_STATE = "/usr/share/mucstreamer/muc-state"
MUC_CHECK = "/usr/lib/mucstreamer/muc-check"
UNIT = "mucstream-update.service"

MODES = ("auto", "check", "off")
EVERY = {"daily": 20 * 3600, "weekly": 6 * 86400 + 12 * 3600}   # a little under, so the window is never missed
DEFAULTS = {"mode": "auto", "window": "03:00-05:00", "every": "daily", "autoRestart": True}
# Security updates waiting longer than this turn the marker red (a pick, not from any standard).
OVERDUE_DAYS = 30
# Upgrading one of these needs a restart to take effect.
REBOOT_PACKAGES = re.compile(r"^(linux-image-.*|raspi-firmware|raspberrypi-kernel|raspberrypi-bootloader|"
                             r"rpi-eeprom|libc6|systemd|dbus|dbus-daemon|libssl3t64|openssl)$")
_WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "APT_LISTCHANGES_FRONTEND": "none", "NEEDRESTART_MODE": "a"}
DPKG_OPTS = ["-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"]
# A /deploy install may hold apt's locks: wait for them up to 10 minutes, then try again later in the window.
LOCK_WAIT = ["-o", "DPkg::Lock::Timeout=600"]
DPKG_FRONTEND_LOCK = "/var/lib/dpkg/lock-frontend"
LIGHT_FLASH = (500, 500)     # ms on, ms off: slower than the install script's failure flash and IDENTIFY's blink
LIGHTS_DONE_SECONDS = 10


def _lock_failure(text):
    return "Could not get lock" in text or "Unable to acquire the dpkg frontend lock" in text or \
        "Unable to lock directory" in text


def apt_busy():
    """Is another apt or dpkg running (holding dpkg's frontend lock)? apt takes it with fcntl locks."""
    try:
        fd = os.open(DPKG_FRONTEND_LOCK, os.O_RDWR)
    except OSError:
        return False
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.lockf(fd, fcntl.LOCK_UN)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def log(msg):
    print(msg, flush=True)   # the journal of mucstream-update.service


def _run(args, timeout=600, env=None):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, **(env or {})})
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


def _save(path, data, mode=0o644):
    os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
    tmp = path + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


# ------------------------------------------------------------------ settings

def settings(path=None):
    path = path or SETTINGS
    s = dict(DEFAULTS)
    s.update({k: v for k, v in _load(path, {}).items() if k in DEFAULTS})
    try:
        _check(s)
    except ValueError:
        s = dict(DEFAULTS)
    return s


def _check(s):
    if s["mode"] not in MODES:
        raise ValueError("mode: auto, check or off")
    if not isinstance(s["window"], str) or not _WINDOW_RE.match(s["window"]) or \
            s["window"][:5] == s["window"][6:]:
        raise ValueError("window: HH:MM-HH:MM, two different times")
    if s["every"] not in EVERY:
        raise ValueError("every: daily or weekly")
    if not isinstance(s["autoRestart"], bool):
        raise ValueError("autoRestart: on or off")


def set_settings(changes, path=None):
    """Saves any subset of the settings; returns them all."""
    path = path or SETTINGS
    if not isinstance(changes, dict) or not changes:
        raise ValueError("bad request")
    unknown = set(changes) - set(DEFAULTS)
    if unknown:
        raise ValueError("unknown setting " + ", ".join(sorted(unknown)))
    s = settings(path)
    s.update(changes)
    _check(s)
    _save(path, s)
    return s


def in_window(window, t):
    """Is local time t (a struct_time) inside window "HH:MM-HH:MM"? A window may wrap midnight."""
    m = _WINDOW_RE.match(window)
    start, end = int(m.group(1)) * 60 + int(m.group(2)), int(m.group(3)) * 60 + int(m.group(4))
    now = t.tm_hour * 60 + t.tm_min
    return start <= now < end if start < end else now >= start or now < end


def due(s, st, now):
    """Has the schedule come round since the last completed scheduled run?"""
    return now - float(st.get("lastDone") or 0) >= EVERY[s["every"]]


# ------------------------------------------------------------------ apt

_INST = re.compile(r"^Inst (\S+) (?:\[([^\]]*)\] )?\((\S+) ([^\[)]*?)(?: \[[^\]]*\])?\)")


def parse_simulation(text):
    """What `apt-get -s full-upgrade` would install: [{name, from, to, origin, security}], plus removals."""
    out, removed = [], []
    for line in text.splitlines():
        m = _INST.match(line)
        if m:
            name, old, new, origin = m.group(1), m.group(2) or "", m.group(3), m.group(4).strip()
            out.append({"name": name, "from": old, "to": new, "origin": origin,
                        "security": "security" in origin.lower()})
        elif line.startswith("Remv "):
            removed.append(line.split()[1])
    return out, removed


def pending_updates():
    """Simulates the upgrade (no lock taken, nothing changes)."""
    rc, out, err = _run(["apt-get", "-s", "-o", "Debug::NoLocking=1", *DPKG_OPTS, "full-upgrade"], timeout=300,
                        env=APT_ENV)
    if rc != 0:
        raise RuntimeError((err or out).strip().splitlines()[-1:] or ["apt-get -s failed"])
    return parse_simulation(out)


def needs_reboot(names):
    return os.path.exists("/run/reboot-required") or any(REBOOT_PACKAGES.match(n) for n in names)


def playing():
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import mucstream_music
        return bool(mucstream_music.card_output().get("rate"))
    except Exception:
        return False


def _lights():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import mucstream_identify
    return mucstream_identify


def lights_working():
    """Red flashing, green off. Returns what the lights were doing, for lights_finished; None if there are none."""
    try:
        lights = _lights()
        snap = lights.snapshot()
        if snap:
            lights.show(red=LIGHT_FLASH, green="off")
        return snap or None
    except Exception:
        return None


def lights_finished(snap, ok):
    """After a good run, green flashes for LIGHTS_DONE_SECONDS; then the lights go back to what they were."""
    if not snap:
        return
    try:
        lights = _lights()
        if ok:
            lights.show(red="off", green=LIGHT_FLASH)
            time.sleep(LIGHTS_DONE_SECONDS)
        lights.restore(snap)
    except Exception:
        pass


def backup():
    """MUCstreamer's state, as a deploy would back it up first (mode 600: it holds sign-ins)."""
    try:
        with open(MUC_STATE, encoding="utf-8") as f:
            paths = [l.strip() for l in f if l.strip().startswith("/")]
    except OSError:
        return False
    paths = [p.lstrip("/") for p in paths if os.path.exists(p) and not p.startswith(os.path.dirname(BACKUP))]
    paths += [os.path.relpath(p, "/") for p in (SETTINGS,) if os.path.exists(p)]
    if not paths:
        return False
    old = os.umask(0o077)
    try:
        rc, _, err = _run(["tar", "-czf", BACKUP + ".new", "-C", "/", "--ignore-failed-read", *paths], timeout=300)
    finally:
        os.umask(old)
    if rc not in (0, 1):   # 1: a file changed while being read
        log("backup failed: " + err.strip())
        return False
    os.replace(BACKUP + ".new", BACKUP)
    return True


# ------------------------------------------------------------------ status

def level(st, now):
    """How much an update is waiting: none, routine, security, or overdue (security waiting > OVERDUE_DAYS).
    The app and web settings colour their marker by this."""
    pending = st.get("pending") or []
    if not pending:
        return "none"
    if not any(p.get("security") for p in pending):
        return "routine"
    since = float(st.get("securitySince") or now)
    return "overdue" if now - since > OVERDUE_DAYS * 86400 else "security"


def running():
    return _run(["systemctl", "is-active", UNIT], timeout=10)[1].strip() in ("active", "activating")


def status(now=None):
    now = now or time.time()
    st = _load(STATE, {})
    return {"settings": settings(), "running": running(), "level": level(st, now),
            "lastCheck": st.get("lastCheck"), "lastUpdate": st.get("lastUpdate"), "result": st.get("result", ""),
            "pending": len(st.get("pending") or []),
            "securityPending": sum(1 for p in st.get("pending") or [] if p.get("security")),
            "changed": st.get("changed") or [], "check": st.get("check", ""),
            "waiting": st.get("waiting", ""), "restartNeeded": os.path.exists(REBOOT_FLAG)}


def start_now():
    """Update now: the service ignores mode, window, schedule and playback for this run."""
    os.makedirs(os.path.dirname(NOW_FLAG), mode=0o755, exist_ok=True)
    with open(NOW_FLAG, "w"):
        pass
    rc, _, err = _run(["systemctl", "start", "--no-block", UNIT], timeout=30)
    if rc != 0:
        raise ValueError(err.strip() or "could not start the update")


# ------------------------------------------------------------------ the run

def run(forced=False, now=None):
    os.makedirs(os.path.dirname(LOCK), mode=0o755, exist_ok=True)
    with open(LOCK, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log("another update is running")
            return 0
        if os.path.exists(NOW_FLAG):
            forced = True
            os.remove(NOW_FLAG)
        return _run_locked(forced, now or time.time())


def _done(forced, now):
    """What a finished run records for the schedule. Update now records nothing: pressed in the afternoon,
    it would otherwise push the next daily run (20 hours on) past the night's window."""
    return {} if forced else {"lastDone": now}


def _run_locked(forced, now):
    s, st = settings(), _load(STATE, {})
    if not forced:
        if s["mode"] == "off" or not in_window(s["window"], time.localtime(now)):
            return 0
        if not due(s, st, now):
            _maybe_restart(s, st, forced, now)   # a restart put off earlier (music, another apt) happens now
            return 0
    snap = lights_working()
    rc, ok, restart = 1, False, False
    try:
        rc, ok, restart = _check_and_install(s, st, forced, now)
    finally:
        lights_finished(snap, ok)
    if restart:
        _maybe_restart(s, st, forced, now)
    return rc


def _check_and_install(s, st, forced, now):
    """Returns (exit code, finished without trouble, may restart). The caller restarts, if needed, after the
    lights; a check-only run never restarts."""
    st["lastCheck"] = now
    rc, out, err = _run(["apt-get", *LOCK_WAIT, "update"], timeout=1500, env=APT_ENV)
    if rc != 0 and _lock_failure(out + err):
        return _apt_busy(st), False, False
    if rc != 0:
        st["result"] = "check failed: " + ((err or out).strip().splitlines() or ["apt-get update"])[-1]
        log(st["result"])
        _save(STATE, st)
        return 1, False, False
    try:
        pending, removals = pending_updates()
    except RuntimeError as e:
        st["result"] = "check failed: " + str(e)
        _save(STATE, st)
        return 1, False, False
    st["pending"] = pending
    st["removals"] = removals
    if any(p["security"] for p in pending):
        st.setdefault("securitySince", now)
    else:
        st.pop("securitySince", None)
    st["waiting"] = ""
    if not pending:
        st.update(result="up to date", **_done(forced, now))
        log("up to date")
        _save(STATE, st)
        return 0, True, True
    log(f"{len(pending)} updates waiting ({sum(p['security'] for p in pending)} security)")
    if s["mode"] == "check" and not forced:
        st.update(result=f"{len(pending)} updates waiting", **_done(forced, now))
        _save(STATE, st)
        return 0, True, False
    if playing() and not forced:
        st["waiting"] = "playing"
        log("music is playing: trying again later in the window")
        _save(STATE, st)
        return 0, False, False

    _run(["dpkg", "--configure", "-a"], timeout=1800, env=APT_ENV)   # finishes an install a power cut broke
    backup()
    rc, out, err = _run(["apt-get", "-y", *LOCK_WAIT, *DPKG_OPTS, "full-upgrade"], timeout=7800, env=APT_ENV)
    for line in (out + err).strip().splitlines()[-40:]:
        log(line)
    names = [p["name"] for p in pending]
    if rc != 0 and _lock_failure(out + err):
        return _apt_busy(st), False, False
    if rc != 0:
        st.update(result="update failed: " + (err.strip().splitlines() or ["apt-get full-upgrade"])[-1],
                  **_done(forced, now))
        _save(STATE, st)
        return 1, False, False
    _run(["apt-get", "clean"], timeout=300)   # the SD card keeps no downloaded packages
    st.update(result="updated", lastUpdate=now, **_done(forced, now),
              changed=[{"name": p["name"], "from": p["from"], "to": p["to"]} for p in pending])
    st["pending"], st["removals"] = [], []
    st.pop("securitySince", None)
    if os.access(MUC_CHECK, os.X_OK):
        crc, cout, _ = _run([MUC_CHECK], timeout=300)
        st["check"] = "ok" if crc == 0 else "failed: " + "; ".join(
            l for l in cout.splitlines() if "FAIL" in l)[:500]
        log("muc-check: " + st["check"])
    if needs_reboot(names):
        os.makedirs(os.path.dirname(REBOOT_FLAG), mode=0o755, exist_ok=True)
        with open(REBOOT_FLAG, "w"):
            pass
    _save(STATE, st)
    log(f"updated {len(pending)} packages")
    return 0, True, True


def _apt_busy(st):
    """Another apt or dpkg (a /deploy install) held the lock past the wait: try again later in the window."""
    st["waiting"] = "apt"
    log("another apt or dpkg is running: trying again later in the window")
    _save(STATE, st)
    return 0


def _maybe_restart(s, st, forced, now):
    """Restarts when an update needs it and auto-restart is on: on a schedule only in the window with nothing
    playing; after Update now at once, playing or not (Update now means now)."""
    if not os.path.exists(REBOOT_FLAG) or not s["autoRestart"]:
        return
    if not forced and (playing() or not in_window(s["window"], time.localtime(now))):
        return
    if apt_busy():   # e.g. a /deploy install that was waiting for our lock: never restart under dpkg
        log("restart put off: another apt or dpkg is running")
        return
    log("restarting: an update needs it")
    _run(["systemctl", "reboot"], timeout=30)


def main(argv):
    cmd = argv[0] if argv else "run"
    if cmd == "run":
        return run()
    if cmd == "now":
        return run(forced=True)
    if cmd == "status":
        print(json.dumps(status(), indent=1))
        return 0
    print("usage: mucstream_update.py run|now|status")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
