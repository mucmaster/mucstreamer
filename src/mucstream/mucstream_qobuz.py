"""Qobuz sign-in. Only in the mucstreamer-qobuz package, which only a build with MUCSTREAMER_QOBUZ=1 makes
(BUILDING.md, "Qobuz"); the mucstreamer package has no Qobuz. mucstream_music imports this module when it is there.

upmpdcli's Qobuz plugin does the browsing and playing; it signs in with a token that Qobuz's own sign-in
page hands it. This module makes the link to that page, and signs out."""
import os
import subprocess
import threading
import time

import mucstream_music as music

PLUGIN = "/usr/share/upmpdcli/cdplugins/qobuz"
DIR = "/var/cache/upmpdcli/qobuz"
TOKEN = DIR + "/config"
UNAVAILABLE = "Qobuz sign-in unavailable"
_app = {"id": None, "at": 0.0}
_app_lock = threading.Lock()   # one scrape at a time; the app asks every few seconds


def signed_in():
    """upmpdcli 1.10 signs in with a token that Qobuz's web sign-in hands it (no password)."""
    keys = {}
    try:
        with open(TOKEN) as f:
            for line in f:
                k, sep, v = line.partition("=")
                if sep:
                    keys[k.strip()] = v.strip()
    except OSError:
        return False
    return bool(keys.get("user_auth_token")) and bool(keys.get("user_id"))


def app_id():
    """The app id the plugin's sign-in uses, which the plugin scrapes from play.qobuz.com; cached for
    6 hours. MUCstreamer carries no built-in id: if the scrape fails this is "" (tried again in 5 minutes)
    and sign-in is unavailable."""
    with _app_lock:
        return _app_id()


def _app_id():
    if time.time() - _app["at"] < (6 * 3600 if _app["id"] else 300):
        return _app["id"] or ""
    code = ("import sys; sys.path[:0] = [%r, %r]; from api.bundle import Bundle; print(Bundle().get_app_id())"
            % (PLUGIN, os.path.join(os.path.dirname(PLUGIN), "pycommon")))
    try:
        out = subprocess.run(["python3", "-c", code], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    app = out.splitlines()[-1] if out and out.splitlines()[-1].isdigit() else ""
    _app.update(id=app or None, at=time.time())
    return app


def status(address):
    """{signedIn, link, unavailable}: link is Qobuz's sign-in page, which sends the browser back to
    upmpdcli on [address] (the Pi's address the phone used) with a one-time code. Without an app id
    from the plugin, link is "" and unavailable says why."""
    if not os.path.isdir(PLUGIN):
        return {"signedIn": False, "link": "", "unavailable": ""}
    is_in = signed_in()
    app = app_id()
    if not app:
        return {"signedIn": is_in, "link": "", "unavailable": UNAVAILABLE}
    port = music.conf_value(music.UPMPD_CONF, "plgmicrohttpport") or "49149"
    redirect = f"http://{music.url_host(address)}:{port}/qobuz/oauth/"
    link = "https://www.qobuz.com/signin/oauth?ext_app_id=" + app + "&redirect_url=" + redirect
    return {"signedIn": is_in, "link": link, "unavailable": ""}


def sign_out():
    try:
        os.remove(TOKEN)
    except FileNotFoundError:
        pass
    subprocess.run(["systemctl", "restart", "upmpdcli"], timeout=60)


def configure():
    """Keeps the Qobuz token private: folder 700, token file 600. The plugin writes the file with
    upmpdcli's umask (0077 in MUCstreamer's drop-in; older installs left it 644), so fix any file
    already there. The Qobuz media server's settings are in MUCstreamer's upmpdcli file (mucstream_svcconf)."""
    if not os.path.isdir(PLUGIN):
        return
    import pwd
    u = pwd.getpwnam("upmpdcli")
    os.makedirs(DIR, exist_ok=True)
    os.chown(DIR, u.pw_uid, u.pw_gid)
    os.chmod(DIR, 0o700)
    try:
        os.chmod(TOKEN, 0o600)
    except FileNotFoundError:
        pass


def main(args):
    """`mucstream-qobuz`: Qobuz sign-in from the command line."""
    if os.geteuid() != 0:
        print("Run it with sudo.")
        return 1
    if args[:1] == ["--off"]:
        sign_out()
        print("Signed out of Qobuz.")
        return 0
    if args:
        print("usage: sudo mucstream-qobuz [--off]")
        return 2
    configure()
    music.write_service_configs()   # restarts upmpdcli if its file changed
    if signed_in():
        print("Signed in to Qobuz.")
        return 0
    addr = next(iter(sorted(a for a in music.local_addresses() if not a.startswith("127."))), "127.0.0.1")
    s = status(addr)
    if not s["link"]:
        print(s["unavailable"] or UNAVAILABLE)
        return 1
    print("Open this in a browser and sign in to Qobuz:")
    print(s["link"])
    return 0
