"""Assistants (a voice assistant or local AI): paired with an assistant code, they may play music and read
status (mucstream_control.ASSISTANT_ROUTES) and nothing else. Runs the real control server on this machine
with a throwaway CA, pairs tools/mucstream-mcp with it, and talks MCP to that. The player is faked."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
ca = control = None   # imported in setUpClass: other tests set the state directories before their imports

MCP = os.path.join(SRC, "tools", "mucstream-mcp")
NOW = {"name": "testpi", "state": "Playing", "source": "playlist", "track": {"title": "So What"},
       "seconds": 12, "duration": 545, "queue": 5, "output": {"rate": 44100, "bits": 16}}


class Assistant(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global ca, control
        import mucstream_ca
        import mucstream_control
        ca, control = mucstream_ca, mucstream_control
        load_shim()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.saved = ca.CA_DIR, control.PAIR_FILE, control.player.state, control.player.control, \
            control.socket.gethostname
        ca.CA_DIR = os.path.join(cls.tmp.name, "ca")
        control.PAIR_FILE = os.path.join(cls.tmp.name, "run", "pair-code")
        control.socket.gethostname = lambda: "testpi"
        cls.actions = []
        control.player.state = lambda r=None: NOW
        control.player.control = lambda a, s=None, r=None: cls.actions.append(a) or NOW
        ca.ensure_ca()
        cls.server = control.make_server(port=0, host6="::1", host4="127.0.0.1")
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.env = dict(os.environ, XDG_CONFIG_HOME=os.path.join(cls.tmp.name, "config"))
        cls.host = f"localhost:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        ca.CA_DIR, control.PAIR_FILE, control.player.state, control.player.control, \
            control.socket.gethostname = cls.saved
        cls.tmp.cleanup()

    def mcp(self, *args, stdin=None):
        return subprocess.run([sys.executable, MCP, *args], input=stdin, capture_output=True, text=True,
                              env=self.env, timeout=60)

    def pair(self, role):
        code, _ = control.new_pair_code(role)
        p = self.mcp("pair", self.host, code, "--name", "Home AI")
        self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def rpc(self, *calls):
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"}]
        msgs += [{"jsonrpc": "2.0", "id": i + 1, "method": m, "params": p} for i, (m, p) in enumerate(calls)]
        p = self.mcp(stdin="".join(json.dumps(m) + "\n" for m in msgs))
        out = [json.loads(line) for line in p.stdout.splitlines()]
        self.assertEqual(out[0]["result"]["protocolVersion"], "2025-06-18")
        return [o["result"] for o in out[1:]]

    def tool(self, name, **args):
        (r,) = self.rpc(("tools/call", {"name": name, "arguments": args}))
        return r

    def test_assistant_pairs_plays_and_is_kept_out_of_the_rest(self):
        self.pair("assistant")
        self.assertIn("testpi", self.mcp("list").stdout)
        serial = next(k for k, v in ca.phones().items() if v["name"] == "Home AI")
        self.assertEqual(ca.role_of(serial), "assistant")
        self.assertIn({"assistant"}, [{d["kind"]} for d in control.mucstream_admin.device_list() if d["id"] == serial])

        (tools,) = self.rpc(("tools/list", {}))
        names = {t["name"] for t in tools["tools"]}
        self.assertTrue({"now_playing", "play_music", "player_control", "move_playback"} <= names)

        r = self.tool("now_playing", streamer="testpi")
        self.assertFalse(r["isError"])
        self.assertEqual(json.loads(r["content"][0]["text"])["track"]["title"], "So What")
        r = self.tool("player_control", streamer="testpi", action="pause")
        self.assertFalse(r["isError"], r)
        self.assertEqual(self.actions[-1], "pause")
        r = self.tool("streamer_status", streamer="testpi")
        self.assertNotIn("signin", json.loads(r["content"][0]["text"]))

        # Everything outside the list: refused by the streamer itself, not just missing from the tools.
        import mucstream_mcp_shim as m
        m.CONFIG = os.path.join(self.env["XDG_CONFIG_HOME"], "mucstream-mcp")
        for method, path in (("GET", "/wifi"), ("POST", "/pair/code"), ("GET", "/phones"), ("POST", "/reboot"),
                             ("POST", "/updates/run"), ("POST", "/service/restart")):
            status, _ = m.request(self.host, method, path, {} if method == "POST" else None, name="testpi")
            self.assertEqual(status, 403, path)

        self.assertTrue(self.tool("now_playing", streamer="elsewhere")["isError"])
        self.assertEqual(self.mcp("forget", "testpi").returncode, 0)
        self.assertNotIn(serial, ca.phones())

    def test_a_phone_code_still_pairs_a_phone(self):
        code, _ = control.new_pair_code()
        self.assertEqual(control.take_pair_code(code), "phone")
        code, _ = control.new_pair_code("assistant")
        self.assertIsNone(control.take_pair_code("000000" if code != "000000" else "111111"))
        self.assertEqual(control.take_pair_code(code), "assistant")
        self.assertIsNone(control.take_pair_code(code))   # one use only

    def test_old_code_files_pair_phones(self):
        os.makedirs(os.path.dirname(control.PAIR_FILE), exist_ok=True)
        with open(control.PAIR_FILE, "w") as f:
            f.write("123456 9999999999\n")
        self.assertEqual(control.take_pair_code("123456"), "phone")

    def test_no_code_window_shut_once_a_browser_is_in(self):
        b = control.browsers
        saved = control.pair_window_open, control.ca.phones, b.browsers, b.browser_led
        try:
            control.pair_window_open, control.ca.phones = (lambda: True), (lambda: {})
            b.browsers, b.browser_led = (lambda: {}), (lambda: False)
            self.assertTrue(control.first_pairing_open())
            b.browsers = lambda: {"b1": {"name": "Safari iOS"}}
            self.assertFalse(control.first_pairing_open())   # a browser is in: the streamer is claimed
            b.browsers, b.browser_led = (lambda: {}), (lambda: True)
            self.assertFalse(control.first_pairing_open())   # browser-first: phones always need a code
        finally:
            control.pair_window_open, control.ca.phones, b.browsers, b.browser_led = saved

    def test_recovery_file_unpairs_phones_and_browsers(self):
        b = control.browsers
        boot = os.path.join(self.tmp.name, "boot")
        os.makedirs(boot, exist_ok=True)
        saved = b.BOOT_DIRS, control.ca.remove_all_phones, b.remove_all
        try:
            b.BOOT_DIRS, control.ca.remove_all_phones, b.remove_all = [boot], (lambda: 2), (lambda: 1)
            self.assertIsNone(control.recover_from_card())                 # no file, nothing happens
            open(os.path.join(boot, "mucstreamer-signin"), "w").close()
            self.assertEqual(control.recover_from_card(), (2, 1))
            self.assertFalse(os.path.exists(os.path.join(boot, "mucstreamer-signin")))   # used once
        finally:
            b.BOOT_DIRS, control.ca.remove_all_phones, b.remove_all = saved

    def test_assistants_cannot_reach_the_dangerous_routes(self):
        for route in (("POST", "/wifi"), ("POST", "/pair/code"), ("POST", "/phones/remove"), ("POST", "/shutdown"),
                      ("POST", "/reboot"), ("POST", "/updates"), ("POST", "/updates/run"), ("POST", "/qobuz"),
                      ("GET", "/phones"), ("GET", "/net"), ("POST", "/service/restart"),
                      ("POST", "/factory-reset"), ("POST", "/factory-reset/deny"), ("POST", "/name"),
                      ("POST", "/identify"), ("GET", "/libraries"), ("POST", "/libraries/add"),
                      ("POST", "/libraries/remove"), ("GET", "/volume"), ("POST", "/volume")):
            self.assertNotIn(route, control.ASSISTANT_ROUTES)

    def test_the_published_spec_matches(self):
        """docs/control-api.yaml lists every route, and tags exactly the assistant's ones."""
        try:
            import yaml
        except ImportError:
            self.skipTest("python3-yaml isn't installed")
        with open(os.path.join(SRC, "docs", "control-api.yaml"), encoding="utf-8") as f:
            spec = yaml.safe_load(f)
        ops = {(m.upper(), p): op for p, item in spec["paths"].items() for m, op in item.items()}
        tagged = {r for r, op in ops.items() if "assistant" in op.get("tags", [])}
        self.assertEqual(tagged, control.ASSISTANT_ROUTES)
        import re
        with open(os.path.join(SRC, "src", "mucstream", "mucstream_control.py"), encoding="utf-8") as f:
            routes = set(re.findall(r'\("(GET|POST)", "(/[a-z/]+)"\)', f.read()))
        self.assertLessEqual(routes, set(ops))


def load_shim():
    """tools/mucstream-mcp has no .py name: load it as a module for direct requests."""
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("mucstream_mcp_shim", MCP)
    spec = importlib.util.spec_from_loader("mucstream_mcp_shim", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    sys.modules["mucstream_mcp_shim"] = mod
    return mod


if __name__ == "__main__":
    unittest.main()
