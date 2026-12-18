#!/usr/bin/env python3
"""Factory reset: the streamer forgets everything that belongs to its owner and comes back as a new,
unprovisioned "mucstreamer", waiting for Bluetooth setup. The installed software stays.

Cleared:
- MUCstreamer's own state and settings: /var/lib/mucstream (pairing CA, phones, assistants, browsers,
  web certificates, library catalogue, update settings and backup), /etc/mucstream (settings.json,
  generated mpd and upmpdcli files, added libraries, HDMI phrases and display settings; the board choice
  stays), /run/mucstream and the HDMI screen's cache
- the Qobuz sign-in (upmpdcli's token; it isn't revoked at Qobuz, which has no call for that)
- every Wi-Fi network: NetworkManager's Wi-Fi connections and netplan files with Wi-Fi in them
- cloud-init's first-boot files (scrub_cloud_init), which hold the Wi-Fi password and the login
- SSH: new host keys; every login's authorized_keys, known_hosts and key pair (a new key pair is made
  for a login that had one). SSH access comes back by adding a public key in the web settings.
- the system journal
- the name: back to NAME
Kept: the packages and their apt sources and keys, Wi-Fi country, time zone, config.txt (the sound
card), Ethernet settings and the login itself.

Then the service files are written again as on a first install, and the streamer restarts.

How it starts: `mucstream-reset --factory` on the streamer, POST /factory-reset from a paired phone
(mucstream_control), or the web settings with a PIN that a paired phone shows (request/confirm below).
It runs as its own systemd unit (UNIT), so stopping the control service doesn't stop it.

Also here: scrub_after_first_boot(), which the control service runs at every start. Once cloud-init has
finished its first boot, its files (the Wi-Fi password in network-config, the login in user-data) are
deleted and cloud-init is switched off, so they don't wait on the card for anyone who reads it.
"""
import fcntl
import hmac
import json
import logging
import os
import pwd
import re
import secrets
import shutil
import subprocess
import sys
import time

ROOT = os.environ.get("MUCSTREAM_RESET_ROOT", "")   # tests: a fake filesystem
NAME = "mucstreamer"
UNIT = "mucstream-factory-reset"
SCRIPT = "/usr/lib/mucstream/mucstream_reset.py"
STATE = "/var/lib/mucstream"
ETC = "/etc/mucstream"
ETC_KEEP = {"board"}
RUN = "/run/mucstream"
CACHES = ["/var/cache/upmpdcli/qobuz", "/var/cache/mucstream-display"]
BOOT_DIRS = ["/boot/firmware", "/boot"]
CLOUD_FILES = ["user-data", "network-config"]
CLOUD_STATE = "/var/lib/cloud"
CLOUD_DONE = CLOUD_STATE + "/instance/boot-finished"
CLOUD_OFF = "/etc/cloud/cloud-init.disabled"
CLOUD_LOGS = ["/var/log/cloud-init.log", "/var/log/cloud-init-output.log"]
NETPLAN = "/etc/netplan"
NM_KEYFILES = "/etc/NetworkManager/system-connections"
SSH_DIR = "/etc/ssh"
USER_SSH_FILES = ["authorized_keys", "authorized_keys2", "known_hosts", "known_hosts.old"]
STOP_FIRST = ["mucstream-web", "mucstream-display", "mucstream-control", "upmpdcli"]
REQUEST_FILE = RUN + "/reset-request.json"
REQUEST_SECONDS = 120
MAX_TRIES = 5
log = logging.getLogger("mucstream-reset")


def p(path):
    return ROOT + path


def run(*args, timeout=120):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def _remove(path):
    """Removes a file, link or folder; True if something was there."""
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
        return True
    except FileNotFoundError:
        return False
    except OSError as e:
        log.warning("could not remove %s: %s", path, e)
        return False


def empty_dir(path, keep=()):
    """Removes everything inside [path] except the names in [keep]. Returns the names removed."""
    try:
        names = sorted(os.listdir(path))
    except OSError:
        return []
    return [n for n in names if n not in keep and _remove(os.path.join(path, n))]


# ------------------------------------------------------------------ Wi-Fi

def split_terse(line):
    out, cur, esc = [], "", False
    for ch in line:
        if esc:
            cur, esc = cur + ch, False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def forget_wifi(runner=run):
    """Deletes every Wi-Fi connection, and netplan files that describe Wi-Fi (cloud-init writes the one
    Imager's network-config makes). Ethernet is left as it is. Returns what went."""
    gone = []
    _, out, _ = runner("nmcli", "-t", "-f", "UUID,TYPE,NAME", "connection", "show")
    for line in out.splitlines():
        f = split_terse(line)
        if len(f) >= 3 and f[1] in ("802-11-wireless", "wifi"):
            if runner("nmcli", "connection", "delete", "uuid", f[0])[0] == 0:
                gone.append(f[2])
    for d in (p(NETPLAN), p(NM_KEYFILES)):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            path = os.path.join(d, n)
            try:
                with open(path, errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            wifi = re.search(r"^\s*wifis\s*:", text, re.M) if d.endswith("netplan") else \
                re.search(r"^\s*type\s*=\s*(wifi|802-11-wireless)\s*$", text, re.M)
            if wifi and _remove(path):
                gone.append(path)
    return gone


# --------------------------------------------------------------- cloud-init

def cloud_files():
    """cloud-init's first-boot files on the boot partition that are still there."""
    return [os.path.join(p(d), n) for d in BOOT_DIRS for n in CLOUD_FILES if os.path.isfile(os.path.join(p(d), n))]


def scrub_cloud_init():
    """Deletes cloud-init's first-boot files and what it kept of them, and switches it off for good
    (with its files gone it must never run again as on a first boot). Returns what went."""
    gone = []
    os.makedirs(os.path.dirname(p(CLOUD_OFF)), exist_ok=True)
    if not os.path.exists(p(CLOUD_OFF)):
        with open(p(CLOUD_OFF), "w") as f:
            f.write("# MUCstreamer: first boot is over; its files (Wi-Fi password, login) were deleted.\n")
        gone.append("(cloud-init switched off)")
    for path in cloud_files() + [p(CLOUD_STATE)] + [p(x) for x in CLOUD_LOGS]:
        if _remove(path):
            gone.append(path)
    return gone


def scrub_after_first_boot():
    """At every control-service start: once cloud-init has finished a first boot, delete its files.
    Does nothing while cloud-init is still running (its last step may be a restart) or where it was
    never used. Returns what went."""
    if not os.path.exists(p(CLOUD_DONE)):
        return []
    if not cloud_files() and os.path.exists(p(CLOUD_OFF)):
        return []
    return scrub_cloud_init()


# ------------------------------------------------------------------ SSH

def logins():
    """(name, home) of root and each person's login (uid 1000-59999 with a home folder)."""
    out = []
    for pw in pwd.getpwall():
        if pw.pw_uid == 0 or 1000 <= pw.pw_uid < 60000:
            home = p(pw.pw_dir)
            if pw.pw_dir and pw.pw_dir != "/nonexistent" and os.path.isdir(home):
                out.append((pw.pw_name, home, pw.pw_uid, pw.pw_gid))
    return out


def new_ssh_keys(runner=run, users=None):
    """New host keys; each login's authorized_keys and known_hosts go; a login with a key pair gets a new one.
    Returns a summary."""
    done = []
    try:
        for n in os.listdir(p(SSH_DIR)):
            if n.startswith("ssh_host_") and _remove(os.path.join(p(SSH_DIR), n)):
                done.append(n)
    except OSError:
        pass
    if os.path.isdir(p(SSH_DIR)):
        rc, _, err = runner("ssh-keygen", "-A")
        if rc != 0:
            log.warning("ssh-keygen -A: %s", err.strip())
    for name, home, uid, gid in (users if users is not None else logins()):
        d = os.path.join(home, ".ssh")
        if not os.path.isdir(d):
            continue
        had_pair = False
        for n in sorted(os.listdir(d)):
            if n.startswith("id_"):
                had_pair = True
            if n in USER_SSH_FILES or n.startswith("id_"):
                if _remove(os.path.join(d, n)):
                    done.append(f"{name}: {n}")
        if had_pair and name != "root":
            key = os.path.join(d, "id_ed25519")
            rc, _, err = runner("runuser", "-u", name, "--", "ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                                "-C", f"{name}@{NAME}", "-f", key)
            if rc != 0:
                log.warning("new key pair for %s: %s", name, err.strip())
    return done


# ------------------------------------------------------------------ name

def set_name(runner=run, name=NAME):
    runner("hostnamectl", "set-hostname", name)
    hosts = p("/etc/hosts")
    try:
        with open(hosts) as f:
            text = f.read()
    except OSError:
        return
    if re.search(r"^127\.0\.1\.1\s", text, re.M):
        text = re.sub(r"^127\.0\.1\.1\s.*$", f"127.0.1.1\t{name}", text, flags=re.M)
    else:
        text += f"127.0.1.1\t{name}\n"
    with open(hosts, "r+") as f:   # keeps owner and mode
        f.seek(0)
        f.write(text)
        f.truncate()


# ------------------------------------------------------------------ the reset

def factory_reset(runner=run, reboot=True):
    log.info("factory reset: starting")
    for unit in STOP_FIRST:
        runner("systemctl", "stop", unit, timeout=60)
    for d in CACHES:
        log.info("%s: %s", d, ", ".join(empty_dir(p(d))) or "empty")
    log.info("state: %s", ", ".join(empty_dir(p(STATE))) or "empty")
    log.info("settings: %s", ", ".join(empty_dir(p(ETC), ETC_KEEP)) or "empty")
    empty_dir(p(RUN))
    log.info("Wi-Fi: %s", ", ".join(forget_wifi(runner)) or "none")
    log.info("cloud-init: %s", ", ".join(scrub_cloud_init()) or "nothing")
    log.info("SSH: %s", ", ".join(new_ssh_keys(runner)) or "nothing")
    set_name(runner)
    runner("journalctl", "--rotate")
    runner("journalctl", "--vacuum-time=1s")
    # As on a first install: settings.json and the generated mpd and upmpdcli files, for the new name.
    rc, _, err = runner("python3", "/usr/lib/mucstream/mucstream_control.py", "configure-audio", timeout=300)
    if rc != 0:
        log.warning("configure-audio: %s", err.strip())
    log.info("factory reset: done; restarting as %s", NAME)
    if reboot:
        runner("sync")
        runner("systemctl", "reboot")


def running(runner=run):
    return runner("systemctl", "is-active", "--quiet", UNIT)[0] == 0


def start(runner=run):
    """Starts the reset in its own unit and returns at once. Raises ValueError if it can't."""
    if running(runner):
        return
    rc, _, err = runner("systemd-run", "--unit", UNIT, "--collect", "--description",
                        "MUCstreamer factory reset", "/usr/bin/python3", SCRIPT, "run")
    if rc != 0:
        raise ValueError(err.strip() or "could not start the reset")


def can_start():
    return shutil.which("systemd-run") is not None


def start_logged():
    """start(), for a timer thread: logs a failure instead of raising."""
    try:
        start()
    except Exception:
        log.exception("factory reset: could not start")


# --------------------------------------------- asked from the web settings

class _Lock:
    def __enter__(self):
        os.makedirs(os.path.dirname(p(REQUEST_FILE)), mode=0o700, exist_ok=True)
        self.f = open(p(REQUEST_FILE) + ".lock", "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)

    def __exit__(self, *exc):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def _read():
    try:
        with open(p(REQUEST_FILE)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) and data.get("expires", 0) > time.time() else {}
    except (OSError, ValueError):
        return {}


def _write(data):
    tmp = p(REQUEST_FILE) + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, p(REQUEST_FILE))


def request(browser, name, address):
    """A signed-in browser asks for a factory reset: one request at a time, for REQUEST_SECONDS, with a PIN
    that a paired phone shows. Returns its expiry."""
    now = time.time()
    with _Lock():
        _write({"browser": str(browser), "name": str(name)[:64] or "Browser", "address": str(address)[:64],
                "pin": f"{secrets.randbelow(10**6):06d}", "expires": now + REQUEST_SECONDS, "tries": 0})
    return int(now + REQUEST_SECONDS)


def pending():
    """The waiting request for a paired phone: [{pin, name, address, expires}] (empty if none)."""
    r = _read()
    return [{"pin": r["pin"], "name": r["name"], "address": r["address"], "expires": int(r["expires"])}] if r else []


def confirm(browser, pin):
    """True if [pin] is right for this browser's request (which then ends). MAX_TRIES wrong PINs end it."""
    with _Lock():
        r = _read()
        if not r or r.get("browser") != str(browser):
            return False
        if not hmac.compare_digest(r["pin"], str(pin)):
            r["tries"] += 1
            _write(r if r["tries"] < MAX_TRIES else {})
            return False
        _write({})
    return True


def cancel():
    with _Lock():
        _write({})


def main(argv):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if argv[1:] == ["run"]:
        factory_reset()
        return 0
    print("usage: mucstream_reset.py run   (use: sudo mucstream-reset --factory)")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
