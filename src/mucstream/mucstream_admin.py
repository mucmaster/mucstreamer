"""The control service's local admin socket, for the web settings page.

The web server (mucstream_web.py) runs as the unprivileged user mucstream-web.
Everything that needs root it asks for here, over a Unix socket that only root
and that user's group can open. Each request is one JSON line
{"op": ..., "args": {...}} and gets one JSON line back {"ok": true, ...} or
{"ok": false, "error": "..."}. Only the operations below exist, so a fault
in the web server can't do more than the settings page itself can.

The web server asks `auth` whether a browser's cookie belongs to a signed-in
browser (mucstream_browsers.py), because sign-in, removal and the 30-day
expiry live here.
"""
import grp
import json
import logging
import os
import pwd
import socket
import socketserver
import struct
import threading
import base64
import time

import mucstream_art as art
import mucstream_browsers as browsers
import mucstream_ca as ca
import mucstream_favorites as favorites
import mucstream_label as label
import mucstream_music as music
import mucstream_played as played
import mucstream_player as player
import mucstream_reset as reset
import mucstream_settings as settings
import mucstream_sshkeys as sshkeys
import mucstream_update as update
import mucstream_volume as volume
import mucstream_webca as webca

SOCKET = os.environ.get("MUCSTREAM_ADMIN_SOCKET", "/run/mucstream-admin/admin.sock")
WEB_USER = "mucstream-web"
MAX_REQUEST = 65536
LOG_UNITS = ["mucstream-control", "mucstream-update", "mucstream-web", "mucstream-provision", "mucstream-wifiwatch",
             "mpd", "upmpdcli", "NetworkManager"]
log = logging.getLogger("mucstream-admin")


class Failure(Exception):
    pass


def device_list(me=None):
    """Paired phones and assistants, then signed-in browsers: [{id, name, kind, added, seen, you}];
    kind is "phone", "assistant" (mucstream_control.ASSISTANT_ROUTES) or "browser"."""
    out = []
    for kind, items in (("phone", ca.phones()), ("browser", browsers.browsers())):
        out += [{"id": k, "name": v.get("name", ""), "kind": v.get("role", kind),
                 "added": v.get("added", 0), "seen": v.get("seen", 0), "you": k == me}
                for k, v in sorted(items.items(), key=lambda kv: kv[1].get("added", 0))]
    return out


def remove_device(did):
    """Removes a paired phone or a signed-in browser by id."""
    return ca.remove_phone(did) or browsers.remove(did)


def _output():
    try:
        return music.card_output()
    except Exception:   # best effort: mpd may be restarting
        return {}


class Ops:
    """One method per operation. `ctl` is the mucstream_control module (status helpers)."""

    def __init__(self, ctl):
        self.ctl = ctl

    # ---- who is asking
    def op_auth(self, a):
        sid, info = browsers.check(str(a.get("token", "")))
        if not sid:
            return {"signedIn": False}
        return {"signedIn": True, "id": sid, "name": info.get("name", "")}

    def op_signin_request(self, a):
        if browsers.browser_led() and self.ctl.pair_window_open():
            res = browsers.claim(str(a.get("name", "")), bool(ca.phones()))
            if res:
                token, sid = res
                log.info("first browser signed in without a PIN (power-on window) from %s (%s)",
                         a.get("address", "?"), sid)
                return {"token": token, "id": sid}
        rid, expires = browsers.request(str(a.get("name", "")), str(a.get("address", "")))
        log.info("browser sign-in requested from %s", a.get("address", "?"))
        # Browser-first and nobody can show a PIN yet (only `mucstream-pair --browser` over SSH):
        # the page says to restart the streamer and ask again within the window.
        unclaimed = browsers.browser_led() and not ca.phones() and not browsers.browsers()
        return {"request": rid, "expires": expires, "unclaimed": unclaimed}

    def op_signin_confirm(self, a):
        res = browsers.confirm(str(a.get("request", "")), str(a.get("pin", "")).replace(" ", ""))
        if not res:
            raise Failure("wrong or expired PIN")
        token, sid = res
        log.info("browser signed in (%s)", sid)
        return {"token": token, "id": sid}

    def op_pins(self, a):
        """PINs waiting to be passed on, for a signed-in browser: sign-ins always, factory resets
        only on a browser-first streamer (else a paired phone approves them)."""
        return {"signin": browsers.pending(),
                "reset": reset.pending() if browsers.browser_led() else [],
                "browserLed": browsers.browser_led()}

    def op_root(self, a):
        which = "next" if a.get("which") == "next" else "current"
        try:
            return {"pem": webca.root_pem(which).decode()}
        except OSError:
            raise Failure("no such certificate")

    # ---- pages
    def op_status(self, a):
        c = self.ctl
        return {"name": socket.gethostname(), "version": c.bundle_version(), "build": c.build_info(), "uptime": c.uptime(),
                "temperature": c.temperature(), "power": c.power(), "disk": c.disk(),
                "services": c.services(), "output": _output(), "kind": music.output_kind(), "addon": music.ext.on(),
                "rebootNeeded": os.path.exists(settings.REBOOT_FLAG)}

    def op_settings(self, a):
        return {"settings": settings.get()}

    def op_choices(self, a):
        return settings.choices()

    def op_set(self, a):
        try:
            new = settings.apply(a.get("changes"))
        except ValueError as e:
            raise Failure(str(e))
        webca.ensure()   # a new name needs a new server certificate
        return {"settings": new}

    # ---- the optional volume control (mucstream_volume.py)
    def op_volume(self, a):
        return volume.state()

    def op_volume_set(self, a):
        try:
            return volume.change({k: a[k] for k in ("enabled", "level") if k in a})
        except volume.VolumeError as e:
            raise Failure(str(e))

    def op_updates(self, a):
        return update.status()

    def op_updates_set(self, a):
        try:
            update.set_settings(a.get("changes"))
        except ValueError as e:
            raise Failure(str(e))
        log.info("update settings changed from the web settings")
        return update.status()

    def op_updates_run(self, a):
        log.info("update started from the web settings")
        try:
            update.start_now()
        except ValueError as e:
            raise Failure(str(e))
        return update.status()

    def op_addon(self, a):
        return self._addon(None, a)

    def op_addon_set(self, a):
        return self._addon({k: v for k, v in a.items() if k != "address"}, a)

    def _addon(self, body, a):
        out = music.ext.web(body, str(a.get("address", "")))
        if out is None:
            raise Failure("this streamer has no add-on")
        return out

    def op_libraries(self, a):
        conf = music.configured()
        libs = music.music(fresh=bool(a.get("fresh")))["libraries"]
        for lib in libs:
            lib["added"] = lib["location"] in conf
        known = {l["location"] for l in libs}
        missing = [{"name": "", "location": u, "udn": "", "local": False, "added": True, "offline": True}
                   for u in conf if u not in known]
        return {"libraries": libs + missing}

    def op_library_add(self, a):
        host = str(a.get("host", "")).strip()
        if not host or len(host) > 200 or any(ch.isspace() for ch in host):
            raise Failure("give a host name, address or URL")
        if "://" in host and not host.startswith("http://"):
            raise Failure("only http:// description URLs")
        info = music.find_description(host)
        if not info:
            raise Failure(f"no media server found at {host}")
        music.save_configured([u for u in music.configured() if u != info["location"]] + [info["location"]])
        return {"name": info["name"], "location": info["location"]}

    def op_library_remove(self, a):
        loc = str(a.get("location", ""))
        keep = [u for u in music.configured() if u != loc]
        if len(keep) == len(music.configured()):
            raise Failure("not an added library")
        music.save_configured(keep)
        return {}

    def op_network(self, a):
        c = self.ctl
        rc, out, _ = c.run("nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL,FREQ,RATE", "device", "wifi")
        wifi = None
        for line in out.splitlines():
            f = c.split_terse(line)
            if len(f) >= 5 and f[0] == "yes":
                wifi = {"ssid": f[1], "signal": int(f[2] or 0), "freq": f[3], "rate": f[4]}
        return {"wifi": wifi, "addresses": c.addresses()}

    def op_access(self, a):
        return {"devices": device_list(str(a.get("me", ""))), "certs": webca.info(),
                "expireDays": ca.EXPIRE_SECONDS // 86400, "browserExpireDays": browsers.EXPIRE_SECONDS // 86400}

    def op_access_remove(self, a):
        if not remove_device(str(a.get("id", ""))):
            raise Failure("no such device")
        return {}

    def op_access_code(self, a):
        code, expires = self.ctl.new_pair_code()
        return {"code": code, "expires": int(expires)}

    def op_certs_renew(self, a):
        return webca.renew()

    def op_certs_switch(self, a):
        try:
            return webca.switch()
        except ValueError as e:
            raise Failure(str(e))

    def op_logs(self, a):
        unit = str(a.get("unit", ""))
        if unit not in LOG_UNITS:
            raise Failure("unknown service")
        _, out, _ = self.ctl.run("journalctl", "-u", unit, "-n", "200", "--no-pager", "-o", "short-iso",
                                 timeout=20)
        return {"units": LOG_UNITS, "text": out[-60000:]}

    def op_service_restart(self, a):
        name = str(a.get("name", ""))
        if name not in self.ctl.SERVICES:
            raise Failure("unknown service")
        rc, _, err = self.ctl.run("systemctl", "restart", name, timeout=60)
        if rc != 0:
            raise Failure(err.strip() or "restart failed")
        return {}

    # ---- SSH keys for the login (a factory reset removes them all)
    def op_ssh(self, a):
        _, out, _ = self.ctl.run("systemctl", "is-active", "ssh")
        return dict(sshkeys.keys(), running=out.strip() == "active")

    def op_ssh_add(self, a):
        try:
            sshkeys.add(str(a.get("key", "")))
        except sshkeys.BadKey as e:
            raise Failure(str(e))
        log.info("SSH key added from the web settings")
        return self.op_ssh(a)

    def op_ssh_remove(self, a):
        try:
            sshkeys.remove(str(a.get("fingerprint", "")))
        except sshkeys.BadKey as e:
            raise Failure(str(e))
        log.info("SSH key removed from the web settings")
        return self.op_ssh(a)

    # ---- factory reset: the browser asks, a paired phone shows the PIN, the browser types it
    def op_reset_request(self, a):
        if update.running():
            raise Failure("an update is running; try again when it's done")
        expires = reset.request(str(a.get("browser", "")), str(a.get("name", "")), str(a.get("address", "")))
        log.info("factory reset asked from the web settings (%s)", a.get("address", "?"))
        return {"expires": expires}

    def op_reset_confirm(self, a):
        if not reset.confirm(str(a.get("browser", "")), str(a.get("pin", "")).replace(" ", "")):
            raise Failure("wrong or expired PIN")
        if not reset.can_start():
            raise Failure("systemd-run is missing")
        log.info("factory reset started from the web settings")
        # After the answer has reached the browser: the reset stops the web service at once.
        threading.Timer(1.5, reset.start_logged).start()
        return {}

    # ---- the web player (mucstream_player.py does the UPnP work, as for an assistant)
    def _player(self, fn, *args):
        try:
            return fn(*args)
        except player.PlayerError as e:
            raise Failure(str(e))
        except (OSError, ValueError) as e:   # the player or the library didn't answer, or answered nonsense
            log.info("web player: %s", e)
            raise Failure(f"the player didn't answer: {e}")

    @staticmethod
    def _int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return v

    def op_player(self, a):
        s = self._player(player.state)
        if s.get("track"):
            fav = self._player(favorites.playing, s["track"])
            if fav:
                s["fav"] = fav
        else:
            s["song"] = settings.song()   # credited when there is nothing to play
        s["volume"] = volume.state()["level"]   # None: the volume control is off, so the page shows none
        s["paused"] = played.WATCHER.paused()   # a minute of it: the page shows the record, not the cover
        return s

    def op_player_label(self, a):
        """The figures on the record that stands in for a cover (mucstream_label)."""
        return label.read(self.ctl.NET, a.get("idle") is True)

    def op_player_control(self, a):
        return self._player(player.control, str(a.get("action", "")), a.get("seconds"))

    def op_player_queue(self, a):
        return self._player(player.queue)

    def op_player_queue_edit(self, a):
        return self._player(player.queue_edit, str(a.get("action", "")), self._int(a.get("id")))

    def op_player_play(self, a):
        return self._player(player.play_item, str(a.get("udn", "")), str(a.get("id", "")),
                            str(a.get("mode") or "replace"), str(a.get("start") or "") or None)

    def op_music_browse(self, a):
        b = self._player(player.browse, str(a.get("udn", "")), str(a.get("id") or "0"),
                         self._int(a.get("start") or 0))
        b = dict(b, items=favorites.mark(b["udn"], b["items"]))
        tracks = [i for i in b["items"] if i["kind"] == "track"]
        if tracks:   # an album's page: is the album itself a favorite?
            me = {"kind": "album", "id": b["id"], "title": b["title"], "artist": tracks[0].get("artist")}
            b["fav"] = favorites.mark(b["udn"], [me])[0].get("fav")
        return b

    def op_music_search(self, a):
        """Instant search of every indexed library (the NAS; upmpdcli's own servers aren't indexed)."""
        q = str(a.get("q", ""))[:200]
        names = {lib["udn"]: lib["name"] for lib in music.music()["libraries"]}
        out = []
        for udn, idx in list(music.INDEXER.indexes.items()):
            if not idx.ready or udn not in names:
                continue
            hits = idx.search(q)
            out.append({"udn": udn, "name": names[udn],
                        **{k: favorites.mark(udn, [player.view(e) for e in hits[k]])
                           for k in ("albums", "artists", "tracks")}})
        return {"libraries": out}

    # ---- favorites (mucstream_favorites.py)
    def op_favorites(self, a):
        return self._player(favorites.listing)

    def op_favorites_add(self, a):
        return self._player(favorites.add_asked, a)

    def op_favorites_send(self, a):
        return self._player(favorites.send, a.get("fav"), a.get("tab"), a.get("copy") is True)

    def op_favorites_where(self, a):
        return self._player(favorites.where, a)

    def op_favorites_tabs_add(self, a):
        return self._player(favorites.tab_add, a.get("name"))

    def op_favorites_tabs_rename(self, a):
        return self._player(favorites.tab_rename, a.get("tab"), a.get("name"))

    def op_favorites_tabs_remove(self, a):
        return self._player(favorites.tab_remove, a.get("tab"))

    def op_favorites_remove(self, a):
        return self._player(favorites.remove, a.get("fav"))

    def op_favorites_move(self, a):
        return self._player(favorites.move, a.get("fav"), a.get("before"))

    def op_favorites_play(self, a):
        return self._player(favorites.play, a.get("fav"), str(a.get("mode") or "replace"))

    def op_art(self, a):
        try:
            mime, data = art.art(str(a.get("url", ""))[:2000], str(a.get("uri", ""))[:2000])
        except art.ArtError as e:
            raise Failure(str(e))
        return {"type": mime, "data": base64.b64encode(data).decode()}

    def op_power(self, a):
        action = {"restart": "reboot", "shutdown": "poweroff"}.get(a.get("action"))
        if not action:
            raise Failure("restart or shutdown")
        log.info("%s requested from the web settings", action)
        threading.Timer(1.5, self.ctl.run, ("systemctl", action)).start()
        return {}


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        creds = self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _, uid, _ = struct.unpack("3i", creds)
        if uid not in self.server.allowed_uids:
            log.warning("admin socket: refused uid %d", uid)
            return
        line = self.rfile.readline(MAX_REQUEST + 1)
        try:
            if len(line) > MAX_REQUEST:
                raise Failure("request too large")
            req = json.loads(line)
            op = str(req.get("op", "")).replace(".", "_")
            fn = getattr(self.server.ops, "op_" + op, None)
            if fn is None:
                raise Failure("unknown operation")
            args = req.get("args") or {}
            if not isinstance(args, dict):
                raise Failure("bad arguments")
            res = {"ok": True, **fn(args)}
        except Failure as e:
            res = {"ok": False, "error": str(e)}
        except (ValueError, TypeError) as e:
            res = {"ok": False, "error": "bad request"}
            log.warning("admin socket: %s", e)
        except Exception:
            log.exception("admin socket")
            res = {"ok": False, "error": "internal error"}
        self.wfile.write(json.dumps(res).encode() + b"\n")


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def start(ctl):
    """Serve the admin socket in background threads (called from mucstream-control)."""
    sock_dir = os.path.dirname(SOCKET)
    os.makedirs(sock_dir, mode=0o750, exist_ok=True)
    try:
        os.remove(SOCKET)
    except FileNotFoundError:
        pass
    server = _Server(SOCKET, _Handler)
    server.ops = Ops(ctl)
    server.allowed_uids = {0, os.getuid()}
    try:
        server.allowed_uids.add(pwd.getpwnam(WEB_USER).pw_uid)
        gid = grp.getgrnam(WEB_USER).gr_gid
        os.chown(sock_dir, os.getuid(), gid)
        os.chmod(sock_dir, 0o750)
        os.chown(SOCKET, os.getuid(), gid)
        os.chmod(SOCKET, 0o660)
    except KeyError:
        os.chmod(SOCKET, 0o600)   # no web user: root only
    threading.Thread(target=server.serve_forever, name="admin", daemon=True).start()

    try:   # browsers no longer use client certificates (up to 1.32 they did)
        dropped = ca.drop_browser_certs()
        if dropped:
            log.info("forgot %d browser certificate(s); browsers now sign in with a PIN", dropped)
        os.remove(os.path.join(webca.WEB_DIR, "client-ca.pem"))
    except FileNotFoundError:
        pass
    except Exception:
        log.exception("browser certificates")

    def keep_certs():
        while True:
            try:
                if webca.ensure():
                    log.info("web server certificate issued for %s", ", ".join(webca.info()["server"]["names"]))
            except Exception:
                log.exception("web certificates")
            time.sleep(60)
    threading.Thread(target=keep_certs, name="webcerts", daemon=True).start()
    return server
