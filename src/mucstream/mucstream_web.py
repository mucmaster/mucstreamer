#!/usr/bin/env python3
"""MucStream web settings page: HTTPS on port 443 (and a redirect on port 80).

Runs as the unprivileged user mucstream-web. Anything that needs root goes
through the control service's admin socket (mucstream_admin.py).

Who gets in: a browser signed in with a PIN from the app (mucstream_browsers.py)
and holding its cookie (`muc`: HttpOnly, Secure, SameSite=Strict). Without one,
only these are served:
    /signin, /static/*       the sign-in page
    /root.crt                the root, for anyone who wants no certificate warning
    POST /api/signin/request {name} -> {request, expires, unclaimed}: the app shows a PIN;
                             or {signedIn} with the cookie for the first browser on an
                             unclaimed streamer in the power-on window (mucstream_browsers)
    POST /api/signin         {request, pin} -> sets the cookie

The server certificate comes from mucstream_webca.py (throwaway root ->
delegate limited to .local and LAN addresses -> server certificate); it is
re-read whenever the control service re-issues it. Installing its root is
optional: without it the browser shows a warning and the person continues past it.

Cross-site requests: the cookie is SameSite=Strict, and every POST must also
carry the header `X-MUC: 1` and a same-site Origin, which another site can't
send without a CORS preflight that this server never answers.
"""
import base64
import http.cookies
import ipaddress
import json
import logging
import mimetypes
import os
import re
import socket
import ssl
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding

COOKIE = "muc"
COOKIE_DAYS = 30   # as long as the streamer keeps an unused browser (mucstream_browsers.EXPIRE_SECONDS)


def session_cookie(token):
    return f"{COOKIE}={token}; Max-Age={COOKIE_DAYS * 86400}; Path=/; Secure; HttpOnly; SameSite=Strict"

WEB_DIR = os.environ.get("MUCSTREAM_WEB_DIR", "/var/lib/mucstream/web")
ADMIN_SOCKET = os.environ.get("MUCSTREAM_ADMIN_SOCKET", "/run/mucstream-admin/admin.sock")
STATIC = os.environ.get("MUCSTREAM_STATIC", os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
HTTPS_PORT = int(os.environ.get("MUCSTREAM_HTTPS_PORT", "443"))
HTTP_PORT = int(os.environ.get("MUCSTREAM_HTTP_PORT", "80"))
MAX_BODY = 16384
AUTH_CACHE_SECONDS = 20
ENROL_PER_MINUTE = 10
log = logging.getLogger("mucstream-web")

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


# ------------------------------------------------------------ admin socket

def admin(op, **args):
    """Ask the control service. Returns the reply dict (raises OSError if it's down)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(90)
        s.connect(ADMIN_SOCKET)
        s.sendall(json.dumps({"op": op, "args": args}).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf or b"{}")


_auth_cache = {}
_auth_lock = threading.Lock()


def authorised(token):
    """The signed-in browser for this cookie, or None. Cached briefly (removal takes <= 20 s)."""
    now = time.time()
    with _auth_lock:
        hit = _auth_cache.get(token)
        if hit and now - hit[0] < AUTH_CACHE_SECONDS:
            return hit[1]
    try:
        res = admin("auth", token=token)
    except OSError:
        return None
    who = res if res.get("signedIn") else None
    with _auth_lock:
        if len(_auth_cache) > 256:
            _auth_cache.clear()
        _auth_cache[token] = (now, who)
    return who


def forget_auth():
    with _auth_lock:
        _auth_cache.clear()


# ------------------------------------------------------------ rate limit

_enrol_times = {}
_enrol_lock = threading.Lock()


def enrol_allowed(ip):
    now = time.time()
    with _enrol_lock:
        times = [t for t in _enrol_times.get(ip, []) if now - t < 60]
        if len(times) >= ENROL_PER_MINUTE:
            _enrol_times[ip] = times
            return False
        times.append(now)
        _enrol_times[ip] = times
        return True


# ------------------------------------------------------------------ HTTPS

API_OPS = {   # (method, path) -> admin op; everything here needs a signed-in browser
    ("GET", "/api/status"): "status",
    ("GET", "/api/settings"): "settings",
    ("GET", "/api/choices"): "choices",
    ("POST", "/api/settings"): "set",
    ("GET", "/api/addon"): "addon",   # an add-on's own page (mucstream_ext)
    ("POST", "/api/addon"): "addon.set",
    ("GET", "/api/libraries"): "libraries",
    ("POST", "/api/libraries/add"): "library.add",
    ("POST", "/api/libraries/remove"): "library.remove",
    ("GET", "/api/network"): "network",
    ("GET", "/api/access"): "access",
    ("POST", "/api/access/remove"): "access.remove",
    ("POST", "/api/access/code"): "access.code",
    ("POST", "/api/certs/renew"): "certs.renew",
    ("POST", "/api/certs/switch"): "certs.switch",
    ("GET", "/api/volume"): "volume",
    ("POST", "/api/volume"): "volume.set",
    ("GET", "/api/updates"): "updates",
    ("POST", "/api/updates"): "updates.set",
    ("POST", "/api/updates/run"): "updates.run",
    ("GET", "/api/logs"): "logs",
    ("POST", "/api/service/restart"): "service.restart",
    ("POST", "/api/power"): "power",
    ("GET", "/api/ssh"): "ssh",
    ("POST", "/api/ssh/add"): "ssh.add",
    ("POST", "/api/ssh/remove"): "ssh.remove",
    ("POST", "/api/reset/request"): "reset.request",
    ("POST", "/api/reset/confirm"): "reset.confirm",
    ("GET", "/api/pins"): "pins",
    # The web player (mucstream_player.py; GET arguments come from the query string)
    ("GET", "/api/player"): "player",
    ("POST", "/api/player"): "player.control",
    ("GET", "/api/player/label"): "player.label",
    ("GET", "/api/player/queue"): "player.queue",
    ("POST", "/api/player/queue"): "player.queue.edit",
    ("POST", "/api/player/play"): "player.play",
    ("GET", "/api/music/browse"): "music.browse",
    ("GET", "/api/music/search"): "music.search",
    ("GET", "/api/favorites"): "favorites",
    ("POST", "/api/favorites/add"): "favorites.add",
    ("POST", "/api/favorites/remove"): "favorites.remove",
    ("POST", "/api/favorites/move"): "favorites.move",
    ("POST", "/api/favorites/play"): "favorites.play",
    ("POST", "/api/favorites/send"): "favorites.send",
    ("POST", "/api/favorites/where"): "favorites.where",
    ("POST", "/api/favorites/tabs/add"): "favorites.tabs.add",
    ("POST", "/api/favorites/tabs/rename"): "favorites.tabs.rename",
    ("POST", "/api/favorites/tabs/remove"): "favorites.tabs.remove",
}


def local_address(sock):
    addr = sock.getsockname()[0]
    if addr.startswith("::ffff:"):
        addr = addr[7:]
    try:
        if ipaddress.ip_address(addr).version == 6:
            addr = f"[{addr}]"
    except ValueError:
        pass
    return addr


class Handler(BaseHTTPRequestHandler):
    server_version = "mucstream"
    sys_version = ""
    timeout = 20
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log.info("%s %s", self.client_address[0], fmt % args)

    def setup(self):
        self.request.settimeout(self.timeout)
        self.request.do_handshake()   # in this thread, not the accept loop
        super().setup()

    # ---- replies
    def send(self, code, body=b"", ctype="application/json", headers=None, cache="no-store"):
        self.send_response(code)
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Cache-Control", cache)
        if body or code != 204:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, code, obj):
        self.send(code, json.dumps(obj).encode())

    def redirect(self, where):
        self.send(303, b"", headers={"Location": where})

    def static(self, name, cookie=None):
        path = os.path.realpath(os.path.join(STATIC, name))
        if not path.startswith(os.path.realpath(STATIC) + os.sep) or not os.path.isfile(path):
            return self.send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            body = f.read()
        cache = "no-cache" if name.endswith((".html", ".js", ".css")) else "max-age=86400"
        # Opening the page renews the cookie, so it lasts as long as the streamer keeps the browser.
        headers = {"Set-Cookie": session_cookie(cookie)} if cookie else None
        self.send(200, body, ctype, cache=cache, headers=headers)

    # ---- who is this
    def token(self):
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return ""
        return jar[COOKIE].value if COOKIE in jar else ""

    def browser(self):
        token = self.token()
        who = authorised(token) if token else None
        return (who["id"], who) if who else (None, None)

    def same_site(self):
        """POSTs must come from our own page (see the module notes)."""
        if self.headers.get("X-MUC") != "1":
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        host = self.headers.get("Host", "")
        return origin in (f"https://{host}",)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > MAX_BODY:
            raise ValueError("body too large")
        raw = self.rfile.read(n) if n else b""
        return json.loads(raw or b"{}")

    # ---- routing
    def handle_any(self):
        path, _, query = self.path.partition("?")
        if self.command == "POST":
            try:
                body = self.body()
            except ValueError:
                return self.send_json(400, {"error": "bad request"})
            if not isinstance(body, dict):
                return self.send_json(400, {"error": "bad request"})
        else:
            body = {}

        # Open to anyone on the network:
        if self.command in ("GET", "HEAD") and path.startswith("/static/"):
            return self.static(path[len("/static/"):])
        if self.command in ("GET", "HEAD") and path in ("/signin", "/enrol"):
            return self.static("signin.html")
        if self.command in ("GET", "HEAD") and path == "/root.crt":
            return self.root_cert("current")
        if self.command == "POST" and path == "/api/signin/request":
            return self.signin_request(body)
        if self.command == "POST" and path == "/api/signin":
            return self.signin(body)

        serial, who = self.browser()
        if not who:
            if path.startswith("/api/"):
                return self.send_json(401, {"error": "this browser isn't signed in"})
            return self.redirect("/signin")

        if self.command in ("GET", "HEAD") and path in ("/", "/index.html"):
            return self.static("index.html", cookie=self.token())
        if self.command in ("GET", "HEAD") and path == "/root-next.crt":
            return self.root_cert("next")
        if path == "/api/me" and self.command == "GET":
            return self.send_json(200, {"id": serial, "name": who.get("name", "")})

        if self.command in ("GET", "HEAD") and path == "/api/art":
            return self.art(query)

        op = API_OPS.get((self.command, path))
        if not op:
            return self.send_json(404, {"error": "not found"})
        if self.command == "POST" and not self.same_site():
            return self.send_json(403, {"error": "cross-site request refused"})
        args = dict(body)
        if op in ("addon", "addon.set"):
            args["address"] = local_address(self.connection)
        if op == "access":
            args["me"] = serial
        if op in ("reset.request", "reset.confirm"):   # only the browser that asked can finish it
            args.update(browser=serial, name=who.get("name", ""), address=self.client_address[0])
        if op == "libraries":
            args["fresh"] = "fresh=1" in query
        if op == "player.label":
            args["idle"] = "idle=1" in query
        if op in ("music.browse", "music.search"):
            q = dict(urllib.parse.parse_qsl(query))
            args.update({k: q[k] for k in ("udn", "id", "start", "q") if k in q})
        if op == "logs":
            m = re.search(r"(?:^|&)unit=([\w.@-]+)", query)
            args["unit"] = m.group(1) if m else "mucstream-control"
        try:
            res = admin(op, **args)
        except OSError:
            return self.send_json(503, {"error": "the control service isn't running"})
        if op in ("access.remove", "certs.switch"):
            forget_auth()
        if not res.pop("ok", False):
            return self.send_json(400, {"error": res.get("error", "failed")})
        return self.send_json(200, res)

    def art(self, query):
        """A cover for the web player, fetched by the control service (mucstream_art.py): the page
        may only show images from here, and a NAS serves its covers over plain HTTP."""
        q = dict(urllib.parse.parse_qsl(query))
        try:
            res = admin("art", url=q.get("u", ""), uri=q.get("t", ""))
        except OSError:
            return self.send(503, b"unavailable", "text/plain")
        if not res.get("ok"):
            return self.send(404, b"no cover", "text/plain", cache="private, max-age=300")
        try:
            data = base64.b64decode(res["data"])
        except (KeyError, ValueError):
            return self.send(502, b"bad cover", "text/plain")
        self.send(200, data, res.get("type", "image/jpeg"), cache="private, max-age=86400")

    def root_cert(self, which):
        try:
            res = admin("root", which=which)
        except OSError:
            return self.send(503, b"unavailable", "text/plain")
        if not res.get("ok"):
            return self.send(404, b"not found", "text/plain")
        der = x509.load_pem_x509_certificate(res["pem"].encode()).public_bytes(Encoding.DER)
        name = "mucstreamer-root-next.crt" if which == "next" else "mucstreamer-root.crt"
        self.send(200, der, "application/x-x509-ca-cert",
                  headers={"Content-Disposition": f'attachment; filename="{name}"'})

    def signin_request(self, body):
        if not self.same_site():
            return self.send_json(403, {"error": "cross-site request refused"})
        if not enrol_allowed(self.client_address[0]):
            return self.send_json(429, {"error": "too many tries; wait a minute"})
        try:
            res = admin("signin.request", name=str(body.get("name", ""))[:64], address=self.client_address[0])
        except OSError:
            return self.send_json(503, {"error": "the control service isn't running"})
        if not res.pop("ok", False):
            return self.send_json(400, {"error": res.get("error", "refused")})
        if "token" in res:   # the first browser on an unclaimed streamer, in the power-on window
            return self.send(200, b'{"ok":true,"signedIn":true}', headers={"Set-Cookie": session_cookie(res["token"])})
        return self.send_json(200, res)

    def signin(self, body):
        if not self.same_site():
            return self.send_json(403, {"error": "cross-site request refused"})
        if not enrol_allowed(self.client_address[0]):
            return self.send_json(429, {"error": "too many tries; wait a minute"})
        try:
            res = admin("signin.confirm", request=str(body.get("request", ""))[:64], pin=str(body.get("pin", ""))[:12])
        except OSError:
            return self.send_json(503, {"error": "the control service isn't running"})
        if not res.get("ok"):
            return self.send_json(403, {"error": res.get("error", "refused")})
        self.send(200, b'{"ok":true}', headers={"Set-Cookie": session_cookie(res["token"])})

    do_GET = handle_any
    do_HEAD = handle_any
    do_POST = handle_any


class Redirect(BaseHTTPRequestHandler):
    """Port 80: send everyone to HTTPS."""
    server_version = "mucstream"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        host = self.headers.get("Host", "").split(":")[0]
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}|\[[0-9A-Fa-f:.]+\]", host or ""):
            host = socket.gethostname() + ".local"
        port = "" if HTTPS_PORT == 443 else f":{HTTPS_PORT}"
        path = self.path if self.path.startswith("/") else "/"
        self.send_response(301)
        self.send_header("Location", f"https://{host}{port}{path}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_HEAD = do_GET


# --------------------------------------------------------------- servers

class TLSContexts:
    """A TLS context that follows the certificate files (re-issued by the control service)."""

    def __init__(self):
        self.stamp = None
        self.ctx = None
        self.lock = threading.Lock()

    def files(self):
        return os.path.join(WEB_DIR, "server.pem"), os.path.join(WEB_DIR, "server.key")

    def get(self):
        cert, key = self.files()
        stamp = tuple(os.stat(p).st_mtime_ns for p in (cert, key))
        with self.lock:
            if stamp != self.stamp:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                ctx.load_cert_chain(cert, key)
                self.ctx, self.stamp = ctx, stamp
                log.info("certificates loaded")
            return self.ctx


class Quiet:
    daemon_threads = True

    def handle_error(self, request, client_address):
        log.info("connection from %s dropped: %s", client_address[0], sys.exc_info()[1])


def _server_class(family, tls=None):
    class S(Quiet, ThreadingHTTPServer):
        address_family = family

        def server_bind(self):
            if family == socket.AF_INET6:   # IPv4 too: mDNS may hand out either address
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            super().server_bind()

        def get_request(self):
            sock, addr = self.socket.accept()
            if tls is not None:
                sock = tls.get().wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
            return sock, addr
    return S


def serve(port, handler, tls=None):
    try:
        server = _server_class(socket.AF_INET6, tls)(("::", port), handler)
    except OSError:   # no IPv6 on this system
        server = _server_class(socket.AF_INET, tls)(("0.0.0.0", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    mimetypes.add_type("font/ttf", ".ttf")
    mimetypes.add_type("application/javascript", ".js")
    tls = TLSContexts()
    for _ in range(60):   # the control service makes the certificates on its first start
        try:
            tls.get()
            break
        except (OSError, ssl.SSLError):
            time.sleep(2)
    else:
        log.error("no certificates in %s", WEB_DIR)
        return 1
    serve(HTTPS_PORT, Handler, tls)
    if HTTP_PORT:
        try:
            serve(HTTP_PORT, Redirect)
        except OSError as e:
            log.warning("port %d: %s", HTTP_PORT, e)
    log.info("web settings on https://%s.local%s", socket.gethostname(),
             "" if HTTPS_PORT == 443 else f":{HTTPS_PORT}")
    threading.Event().wait()


if __name__ == "__main__":
    sys.exit(main())
