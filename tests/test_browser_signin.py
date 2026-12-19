"""Browser sign-in for the web settings (mucstream_browsers.py, mucstream_web.py, mucstream_admin.py):
a browser asks, a paired phone shows the PIN, the PIN buys a cookie. No client certificates. Runs the
real web server and admin socket on this machine with throwaway directories; needs no Pi."""
import http.client
import json
import os
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest

TMP = tempfile.TemporaryDirectory()
for var, sub in (("MUCSTREAM_STATE_DIR", "state"), ("MUCSTREAM_RUN_DIR", "run"), ("MUCSTREAM_CA_DIR", "ca"),
                 ("MUCSTREAM_WEB_DIR", "web")):
    os.environ[var] = os.path.join(TMP.name, sub)
os.environ["MUCSTREAM_BOOT_DIRS"] = os.path.join(TMP.name, "boot")
os.makedirs(os.environ["MUCSTREAM_BOOT_DIRS"])
FLAG = os.path.join(os.environ["MUCSTREAM_BOOT_DIRS"], "mucstreamer-browser")
os.environ["MUCSTREAM_ADMIN_SOCKET"] = os.path.join(TMP.name, "admin.sock")
SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
os.environ.setdefault("MUCSTREAM_STATIC", os.path.join(SRC, "www"))


import mucstream_admin as admin  # noqa: E402
import mucstream_browsers as browsers  # noqa: E402
import mucstream_ca as ca  # noqa: E402
import mucstream_web as web  # noqa: E402
import mucstream_webca as webca  # noqa: E402


class Browsers(unittest.TestCase):
    def setUp(self):
        browsers.remove_all()
        browsers.cancel_all_requests()

    def test_pin_buys_a_session(self):
        rid, _ = browsers.request("Firefox Linux", "172.16.20.5")
        (w,) = browsers.pending()
        self.assertEqual((w["name"], w["address"]), ("Firefox Linux", "172.16.20.5"))
        token, sid = browsers.confirm(rid, w["pin"])
        self.assertEqual(browsers.pending(), [])                   # one use
        self.assertEqual(browsers.check(token)[0], sid)
        self.assertNotIn(token, open(browsers._sessions_path()).read())   # only its hash is kept
        self.assertIsNone(browsers.confirm(rid, w["pin"]))

    def test_five_wrong_pins_cancel(self):
        rid, _ = browsers.request("x", "a")
        good = browsers.pending()[0]["pin"]
        bad = "000000" if good != "000000" else "111111"
        for _ in range(browsers.MAX_TRIES):
            self.assertIsNone(browsers.confirm(rid, bad))
        self.assertIsNone(browsers.confirm(rid, good))

    def test_requests_are_limited(self):
        browsers.request("one", "a")
        browsers.request("again", "a")     # replaces the first from the same address
        self.assertEqual([w["name"] for w in browsers.pending()], ["again"])
        for i in range(5):
            browsers.request(str(i), f"b{i}")
        self.assertEqual(len(browsers.pending()), browsers.MAX_PENDING)

    def test_browser_led_flag(self):
        self.assertFalse(browsers.browser_led())
        open(FLAG + ".txt", "w").close()                         # as Windows may save it
        self.addCleanup(os.remove, FLAG + ".txt")
        self.assertTrue(browsers.browser_led())

    def test_first_browser_claims_an_unclaimed_streamer(self):
        self.assertIsNone(browsers.claim("Safari iOS", phones_paired=True))   # a phone owns it
        token, sid = browsers.claim("Safari iOS", phones_paired=False)
        self.assertEqual(browsers.check(token)[0], sid)
        self.assertIsNone(browsers.claim("Someone else", phones_paired=False))   # only the first

    def test_unused_browser_expires(self):
        rid, _ = browsers.request("old", "a")
        token, sid = browsers.confirm(rid, browsers.pending()[0]["pin"])
        data = json.load(open(browsers._sessions_path()))
        data[sid]["seen"] = data[sid]["added"] = int(time.time()) - browsers.EXPIRE_SECONDS - 10
        browsers._write(browsers._sessions_path(), data)
        self.assertEqual(browsers.browsers(), {})
        self.assertEqual(browsers.check(token), (None, None))

    def _signed_in(self, name, age=0):
        rid, _ = browsers.request(name, name)
        token, sid = browsers.confirm(rid, [w for w in browsers.pending() if w["name"] == name][0]["pin"])
        data = json.load(open(browsers._sessions_path()))
        data[sid]["seen"] = data[sid]["added"] = int(time.time()) - age
        browsers._write(browsers._sessions_path(), data)
        return token, sid

    def test_browser_led_keeps_its_last_browser(self):
        open(FLAG, "w").close()
        self.addCleanup(os.remove, FLAG)
        old = browsers.EXPIRE_SECONDS + 10
        t1, s1 = self._signed_in("older", old + 100)
        t2, s2 = self._signed_in("last", old)
        self.assertEqual(list(browsers.browsers()), [s2])             # the most recently used one stays
        self.assertEqual(browsers.check(t1), (None, None))
        self.assertEqual(browsers.check(t2)[0], s2)                   # and still signs in
        self.assertIsNone(browsers.claim("intruder", phones_paired=False))   # so the streamer is still claimed

    def test_recovery_file_signs_every_browser_out(self):
        self.assertIsNone(browsers.recover_from_card())               # no file: nothing happens
        token, _ = self._signed_in("lost cookie")
        browsers.request("waiting", "w")
        rec = os.path.join(os.environ["MUCSTREAM_BOOT_DIRS"], "mucstreamer-signin.txt")
        open(rec, "w").close()
        self.assertEqual(browsers.recover_from_card(), 1)
        self.assertFalse(os.path.exists(rec))                         # used once
        self.assertEqual((browsers.browsers(), browsers.pending()), ({}, []))
        self.assertEqual(browsers.check(token), (None, None))
        self.assertTrue(browsers.claim("owner again", phones_paired=False))

    def test_old_browser_certificates_are_forgotten(self):
        ca.ensure_ca()
        ca._write("phones.json", json.dumps({"aa": {"name": "Pixel", "added": int(time.time())},
                                            "bb": {"name": "FF", "added": int(time.time()), "kind": "browser"}}).encode())
        self.assertEqual(ca.drop_browser_certs(), 1)
        self.assertEqual(list(ca.phones()), ["aa"])



class RootNames(unittest.TestCase):
    """A rebuilt or reset streamer must not reuse its old root's or delegate's name with a new key:
    a browser that still trusts the old root matches by name, fails the signature, and offers no way
    past the warning (Firefox 162 with duet, Dec 2026)."""

    def test_each_root_and_delegate_has_its_own_name(self):
        from cryptography import x509

        def load(d, name):
            with open(os.path.join(d, name), "rb") as f:
                return x509.load_pem_x509_certificate(f.read())

        roots, delegates = set(), set()
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(5):   # same board serial, same minute
                d = os.path.join(tmp, str(i))
                webca.make_root_and_delegate(d)
                root, delegate = load(d, "root.pem"), load(d, "delegate.pem")
                self.assertEqual(delegate.issuer, root.subject)
                self.assertNotIn(root.subject, roots)
                self.assertNotIn(delegate.subject, delegates)
                roots.add(root.subject)
                delegates.add(delegate.subject)

class Ctl:
    """The bits of mucstream_control the admin operations touch here."""
    window = False   # the power-on window

    @classmethod
    def pair_window_open(cls):
        return cls.window

    @staticmethod
    def new_pair_code():
        return "123456", time.time() + 300


class WebServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        webca.ensure()   # the real root -> delegate -> server chain, not installed in the "browser"
        server = admin._Server(os.environ["MUCSTREAM_ADMIN_SOCKET"], admin._Handler)
        server.ops, server.allowed_uids = admin.Ops(Ctl), {os.getuid()}
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.admin = server
        cls.http = web._server_class(socket.AF_INET, web.TLSContexts())(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.port = cls.http.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.admin.shutdown()

    def setUp(self):
        browsers.remove_all()
        browsers.cancel_all_requests()
        web._enrol_times.clear()
        web.forget_auth()
        Ctl.window = False
        if os.path.exists(FLAG):
            os.remove(FLAG)

    def call(self, method, path, body=None, cookie=None, origin=True):
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE   # the person clicked through the warning
        c = http.client.HTTPSConnection("127.0.0.1", self.port, context=ctx, timeout=10)
        headers = {"Host": "test.local"}
        if body is not None:
            headers.update({"Content-Type": "application/json", "X-MUC": "1"})
            if origin:
                headers["Origin"] = "https://test.local"
        if cookie:
            headers["Cookie"] = cookie
        c.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def test_no_cookie_goes_to_sign_in(self):
        r, _ = self.call("GET", "/")
        self.assertEqual((r.status, r.getheader("Location")), (303, "/signin"))
        r, _ = self.call("GET", "/api/status")
        self.assertEqual(r.status, 401)
        r, page = self.call("GET", "/signin")
        self.assertEqual(r.status, 200)
        self.assertIn(b"Request access", page)
        self.assertNotIn(b".p12", page)

    def test_sign_in_with_the_pin(self):
        r, data = self.call("POST", "/api/signin/request", {"name": "Firefox Linux"})
        self.assertEqual(r.status, 200)
        rid = json.loads(data)["request"]
        (w,) = browsers.pending()                     # what the app shows
        self.assertEqual(w["address"], "127.0.0.1")
        r, _ = self.call("POST", "/api/signin", {"request": rid, "pin": "x" + w["pin"]})
        self.assertEqual(r.status, 403)
        r, _ = self.call("POST", "/api/signin", {"request": rid, "pin": w["pin"]})
        self.assertEqual(r.status, 200)
        set_cookie = r.getheader("Set-Cookie")
        for part in ("HttpOnly", "Secure", "SameSite=Strict", f"Max-Age={30 * 86400}"):
            self.assertIn(part, set_cookie)
        cookie = set_cookie.split(";")[0]
        r, data = self.call("GET", "/api/me", cookie=cookie)
        self.assertEqual((r.status, json.loads(data)["name"]), (200, "Firefox Linux"))
        r, _ = self.call("GET", "/", cookie=cookie)
        self.assertEqual(r.status, 200)
        self.assertIn("Max-Age", r.getheader("Set-Cookie"))   # opening the page renews it
        r, data = self.call("GET", "/api/access", cookie=cookie)
        self.assertEqual(r.status, 200, data)
        (me,) = [d for d in json.loads(data)["devices"] if d["kind"] == "browser"]
        self.assertTrue(me["you"])
        r, _ = self.call("POST", "/api/access/remove", {"id": me["id"]}, cookie=cookie)
        self.assertEqual(r.status, 200)
        r, _ = self.call("GET", "/api/me", cookie=cookie)
        self.assertEqual(r.status, 401)

    def test_app_led_streamer_never_lets_a_browser_in_without_a_pin(self):
        saved = admin.ca.phones
        admin.ca.phones = lambda: {}
        self.addCleanup(setattr, admin.ca, "phones", saved)
        Ctl.window = True
        r, data = self.call("POST", "/api/signin/request", {"name": "Safari iOS"})
        res = json.loads(data)
        self.assertIn("request", res)
        self.assertFalse(res["unclaimed"])
        self.assertIsNone(r.getheader("Set-Cookie"))

    def test_signed_in_browsers_see_pins(self):
        rid, _ = browsers.request("Owner", "10.0.0.2")
        token, _ = browsers.confirm(rid, browsers.pending()[0]["pin"])
        cookie = f"muc={token}"
        browsers.request("Safari iOS", "10.0.0.9")
        r, data = self.call("GET", "/api/pins", cookie=cookie)
        p = json.loads(data)
        self.assertEqual((r.status, [w["name"] for w in p["signin"]], p["browserLed"]), (200, ["Safari iOS"], False))
        r, _ = self.call("GET", "/api/pins")
        self.assertEqual(r.status, 401)                          # not to a browser that isn't signed in

    def test_first_browser_in_the_power_on_window(self):
        open(FLAG, "w").close()                                  # a browser-first card
        saved = admin.ca.phones
        admin.ca.phones = lambda: {}                             # no phone paired (other tests pair some)
        self.addCleanup(setattr, admin.ca, "phones", saved)
        r, data = self.call("POST", "/api/signin/request", {"name": "Safari iOS"})
        self.assertTrue(json.loads(data)["unclaimed"])           # window shut: the page says restart
        self.assertIsNone(r.getheader("Set-Cookie"))
        Ctl.window = True
        r, data = self.call("POST", "/api/signin/request", {"name": "Safari iOS"})
        self.assertEqual((r.status, json.loads(data)), (200, {"ok": True, "signedIn": True}))
        cookie = r.getheader("Set-Cookie").split(";")[0]
        r, data = self.call("GET", "/api/me", cookie=cookie)
        self.assertEqual((r.status, json.loads(data)["name"]), (200, "Safari iOS"))
        r, data = self.call("POST", "/api/signin/request", {"name": "Firefox Linux"})   # still in the window
        res = json.loads(data)
        self.assertIn("request", res)                            # the second one needs a PIN
        self.assertFalse(res["unclaimed"])
        self.assertIsNone(r.getheader("Set-Cookie"))

    def test_cross_site_post_refused(self):
        r, _ = self.call("POST", "/api/signin/request", {"name": "x"}, origin=False)
        self.assertEqual(r.status, 200)   # no Origin (same-site navigation) is allowed
        c = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=10,
                                        context=ssl._create_unverified_context())
        c.request("POST", "/api/signin/request", "{}", {"Host": "test.local", "Origin": "https://evil.example",
                                                         "X-MUC": "1", "Content-Type": "application/json"})
        self.assertEqual(c.getresponse().status, 403)

    def test_server_asks_for_no_client_certificate(self):
        ctx = ssl._create_unverified_context()
        with socket.create_connection(("127.0.0.1", self.port)) as s, ctx.wrap_socket(s) as t:
            self.assertIsNotNone(t.version())   # handshake without any client certificate


if __name__ == "__main__":
    unittest.main()
