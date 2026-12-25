"""docs/mucstreamer/prepare.js, the "Prepare a card" page's file builder (run with node).

Raspberry Pi Imager 2 wrote these on a real streamer's card (Dec 2026; values replaced); the page's files must
keep that layout, which Raspberry Pi OS 13's cloud-init reads at first boot.
"""
import json
import pathlib
import shutil
import subprocess
import textwrap
import unittest

try:
    import yaml
except ImportError:  # the package build's test run has no PyYAML
    yaml = None

REPO = pathlib.Path(__file__).resolve().parent.parent
PREPARE = REPO / "docs" / "mucstreamer" / "prepare.js"

IMAGER_NETWORK_TEXT = textwrap.dedent("""\
    network:
      version: 2
      ethernets:
        eth0:
          dhcp4: true
          dhcp6: true
          optional: true
      wifis:
        wlan0:
          dhcp4: true
          regulatory-domain: "CA"
          access-points:
            "home":
              password: "secret12"
          optional: true
    """)
IMAGER_USER_DATA_KEYS = {"manage_resolv_conf", "hostname", "manage_etc_hosts", "packages", "apt", "timezone",
                         "user", "ssh_pwauth", "runcmd"}

BASE = {"name": "quartet", "user": "muc", "ssid": "home", "password": "secret12", "country": "CA",
        "timezone": "America/Vancouver", "key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ me@box"}


@unittest.skipUnless(shutil.which("node") and yaml, "needs node and PyYAML")
class PreparePage(unittest.TestCase):
    def build(self, **changes):
        v = dict(BASE, **changes)
        js = (f"const p = require({json.dumps(str(PREPARE))}); const v = {json.dumps(v)};"
              "console.log(JSON.stringify({problems: p.problems(v), userData: p.userData(v),"
              " networkConfig: p.networkConfig(v)}));")
        out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        return out["problems"], out["userData"], out["networkConfig"]

    def test_network_config_matches_imager(self):
        problems, _, net = self.build()
        self.assertEqual(problems, [])
        self.assertEqual(yaml.safe_load(net), yaml.safe_load(IMAGER_NETWORK_TEXT))

    def test_ethernet_only(self):
        _, _, net = self.build(ssid="", password="")
        self.assertNotIn("wifis", yaml.safe_load(net)["network"])

    def test_open_network(self):
        _, _, net = self.build(password="")
        self.assertEqual(yaml.safe_load(net)["network"]["wifis"]["wlan0"]["access-points"], {"home": {}})

    def test_awkward_wifi_names_survive_quoting(self):
        ssid, pw = 'my "home": net #1', "p@ss: \"w0rd\"\\x'"
        _, _, net = self.build(ssid=ssid, password=pw)
        self.assertEqual(yaml.safe_load(net)["network"]["wifis"]["wlan0"]["access-points"], {ssid: {"password": pw}})

    def test_user_data(self):
        _, ud, _ = self.build()
        self.assertTrue(ud.startswith("#cloud-config\n"))
        d = yaml.safe_load(ud)
        self.assertLessEqual(IMAGER_USER_DATA_KEYS, set(d))
        self.assertEqual(d["hostname"], "quartet")
        self.assertEqual(d["user"]["name"], "muc")
        self.assertIs(d["user"]["lock_passwd"], True)
        self.assertNotIn("passwd", d["user"])
        self.assertEqual(d["user"]["ssh_authorized_keys"], [BASE["key"]])
        self.assertIn(["systemctl", "enable", "--now", "ssh"], d["runcmd"])
        script = d["runcmd"][-1][2]
        self.assertIn("NTPSynchronized", script)
        self.assertIn("https://mucbits.ca/mucstreamer/install.sh &&", script)
        self.assertIn("--no-reboot", script)
        self.assertEqual(d["power_state"]["mode"], "reboot")
        # Restarts only when the install worked; otherwise it stays up with the red light flashing fast.
        self.assertIn("then touch /run/mucstreamer-installed", script)
        self.assertEqual(d["power_state"]["condition"], "test -e /run/mucstreamer-installed")
        self.assertIn("echo timer >$l/trigger", script)

    def test_browser_led_card_sets_the_flag(self):
        flag = ["touch", "/boot/firmware/mucstreamer-browser"]
        self.assertNotIn(flag, yaml.safe_load(self.build()[1])["runcmd"])            # app-led by default
        d = yaml.safe_load(self.build(lead="browser")[1])
        self.assertIn(flag, d["runcmd"])
        self.assertIn("install.sh", d["runcmd"][-1][2])                               # the install still runs last

    def test_no_key_no_ssh(self):
        _, ud, _ = self.build(key="")
        d = yaml.safe_load(ud)
        self.assertNotIn("ssh_authorized_keys", d["user"])
        self.assertNotIn(["systemctl", "enable", "--now", "ssh"], d["runcmd"])

    def test_problems(self):
        self.assertTrue(self.build(name="Bad Name")[0])
        self.assertTrue(self.build(password="short")[0])
        self.assertTrue(self.build(country="Canada")[0])
        self.assertTrue(self.build(key="not a key")[0])
        self.assertEqual(self.build(ssid="", country="")[0], [])


if __name__ == "__main__":
    unittest.main()
