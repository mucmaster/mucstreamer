#!/usr/bin/env python3
"""Revives the Pi 3's Wi-Fi when its firmware locks up.

Under heavy streaming (e.g. 24/96 from Qobuz) the CYW43438's firmware can stop
answering: the kernel logs `brcmf_... failed w/status -110` and the Pi is alive
but off the network until rebooted. This watches for that and reloads the
driver; if Wi-Fi still doesn't come back, it reboots (at most once every 30 min).
"""
import logging
import os
import subprocess
import time

CHECK = 10          # seconds between checks
FAILS = 3           # failed checks in a row before acting
REBOOT_GAP = 1800   # never reboot more often than this
STAMP = "/var/lib/mucstream/wifiwatch-reboot"
log = logging.getLogger("mucstream-wifiwatch")


def run(*cmd, timeout=20):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def wifi_gateway():
    """The default gateway if traffic goes out over wlan0, else None (Ethernet, or no route)."""
    r = run("ip", "-4", "route", "show", "default")
    if not r:
        return None
    routes = [l.split() for l in r.stdout.splitlines() if l.startswith("default")]
    if any("eth0" in l for l in routes):
        return None   # wired: nothing to watch
    for l in routes:
        if "wlan0" in l and "via" in l:
            return l[l.index("via") + 1]
    return None


def configured_ssid():
    r = run("nmcli", "-t", "-f", "TYPE,DEVICE", "connection", "show", "--active")
    return bool(r and "wlan0" in r.stdout)


def firmware_stuck():
    """brcmfmac timeouts in the last minute of the kernel log."""
    r = run("journalctl", "-k", "--since", "-60s", "--no-pager", "-q")
    return bool(r and "brcmf" in r.stdout and "-110" in r.stdout)


def gateway_answers(gw):
    r = run("ping", "-c", "2", "-W", "2", "-I", "wlan0", gw, timeout=10)
    return bool(r and r.returncode == 0)


def reload_driver():
    log.warning("Wi-Fi firmware stopped answering: reloading brcmfmac")
    run("modprobe", "-r", "brcmfmac", timeout=30)
    time.sleep(2)
    run("modprobe", "brcmfmac", timeout=30)
    time.sleep(3)
    run("iw", "dev", "wlan0", "set", "power_save", "off")
    run("nmcli", "device", "connect", "wlan0", timeout=60)


def may_reboot():
    try:
        return time.time() - os.path.getmtime(STAMP) > REBOOT_GAP
    except OSError:
        return True


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    os.makedirs(os.path.dirname(STAMP), exist_ok=True)
    time.sleep(60)   # let the network come up after boot
    last_gw, fails, reloaded_at = None, 0, 0.0
    while True:
        time.sleep(CHECK)
        gw = wifi_gateway() or last_gw
        if not gw or not (configured_ssid() or last_gw):
            fails = 0
            continue
        if gateway_answers(gw):
            last_gw, fails = gw, 0
            continue
        fails += 1
        if fails < FAILS and not firmware_stuck():
            continue
        if time.time() - reloaded_at > 300:
            reloaded_at = time.time()
            reload_driver()
            fails = 0
            time.sleep(45)
            continue
        # Reloading didn't help. Reboot only for the firmware lockup itself, not
        # because the router is down.
        if firmware_stuck() and may_reboot():
            log.warning("Wi-Fi still down after a driver reload: rebooting")
            open(STAMP, "w").close()
            run("systemctl", "reboot")
            return
        fails = 0


if __name__ == "__main__":
    main()
