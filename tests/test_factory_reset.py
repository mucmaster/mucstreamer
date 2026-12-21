"""Factory reset (mucstream_reset), the cloud-init scrub after first boot, SSH keys from the web settings
(mucstream_sshkeys) and Identify (mucstream_identify), on a throwaway filesystem."""
import base64
import os
import struct
import sys
import tempfile
import time
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))

import mucstream_identify as identify  # noqa: E402
import mucstream_reset as reset  # noqa: E402
import mucstream_sshkeys as sshkeys  # noqa: E402


def put(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def pubkey(kind="ssh-ed25519", body=b"k" * 32, comment="me@laptop"):
    blob = struct.pack(">I", len(kind)) + kind.encode() + struct.pack(">I", len(body)) + body
    return f"{kind} {base64.b64encode(blob).decode()} {comment}".strip()


class Runner:
    """Records commands; answers nmcli's connection list."""

    def __init__(self, connections=""):
        self.calls, self.connections = [], connections

    def __call__(self, *args, timeout=120):
        self.calls.append(args)
        if args[:2] == ("nmcli", "-t"):
            return 0, self.connections, ""
        return 0, "", ""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.saved = reset.ROOT
        reset.ROOT = self.root

    def tearDown(self):
        reset.ROOT = self.saved
        self.tmp.cleanup()

    def r(self, path):
        return self.root + path


class CloudInit(Base):
    def first_boot(self, done=True):
        put(self.r("/boot/firmware/user-data"), "users: [{name: me, passwd: '$y$hash'}]")
        put(self.r("/boot/firmware/network-config"), "wifis: {wlan0: {access-points: {home: {password: secret}}}}")
        put(self.r("/boot/firmware/meta-data"), "instance_id: rpios")
        put(self.r("/var/lib/cloud/instances/rpios/user-data.txt"), "secret")
        put(self.r("/var/log/cloud-init-output.log"), "log")
        if done:
            put(self.r("/var/lib/cloud/instance/boot-finished"), "done")

    def test_scrubbed_once_first_boot_is_over(self):
        self.first_boot()
        gone = reset.scrub_after_first_boot()
        self.assertTrue(gone)
        for path in ("/boot/firmware/user-data", "/boot/firmware/network-config", "/var/lib/cloud",
                     "/var/log/cloud-init-output.log"):
            self.assertFalse(os.path.exists(self.r(path)), path)
        self.assertTrue(os.path.exists(self.r("/boot/firmware/meta-data")))
        self.assertTrue(os.path.exists(self.r(reset.CLOUD_OFF)))
        self.assertEqual(reset.scrub_after_first_boot(), [])   # nothing more to do

    def test_left_alone_while_cloud_init_runs(self):
        """Its last step may be the restart after the install: never pull the files from under it."""
        self.first_boot(done=False)
        self.assertEqual(reset.scrub_after_first_boot(), [])
        self.assertTrue(os.path.exists(self.r("/boot/firmware/network-config")))

    def test_nothing_where_cloud_init_was_never_used(self):
        self.assertEqual(reset.scrub_after_first_boot(), [])
        self.assertFalse(os.path.exists(self.r(reset.CLOUD_OFF)))


class Wifi(Base):
    def test_wifi_goes_ethernet_stays(self):
        put(self.r("/etc/netplan/50-cloud-init.yaml"), "network:\n  wifis:\n    wlan0: {}\n")
        put(self.r("/etc/netplan/10-eth.yaml"), "network:\n  ethernets:\n    eth0: {dhcp4: true}\n")
        put(self.r("/etc/NetworkManager/system-connections/home.nmconnection"), "[connection]\ntype=wifi\n")
        put(self.r("/etc/NetworkManager/system-connections/wired.nmconnection"), "[connection]\ntype=ethernet\n")
        run = Runner("u1:802-11-wireless:mucstream-home\nu2:802-3-ethernet:Wired connection 1\n"
                     "u3:802-11-wireless:netplan-wlan0-home\\:5G\n")
        gone = reset.forget_wifi(run)
        deleted = [c[-1] for c in run.calls if c[:3] == ("nmcli", "connection", "delete")]
        self.assertEqual(deleted, ["u1", "u3"])
        self.assertIn("netplan-wlan0-home:5G", gone)
        self.assertFalse(os.path.exists(self.r("/etc/netplan/50-cloud-init.yaml")))
        self.assertTrue(os.path.exists(self.r("/etc/netplan/10-eth.yaml")))
        self.assertFalse(os.path.exists(self.r("/etc/NetworkManager/system-connections/home.nmconnection")))
        self.assertTrue(os.path.exists(self.r("/etc/NetworkManager/system-connections/wired.nmconnection")))


class Ssh(Base):
    def test_host_keys_and_logins(self):
        put(self.r("/etc/ssh/ssh_host_ed25519_key"), "old")
        put(self.r("/etc/ssh/sshd_config"), "keep")
        home = self.r("/home/me")
        for n in ("authorized_keys", "known_hosts", "id_ed25519", "id_ed25519.pub", "config"):
            put(os.path.join(home, ".ssh", n))
        run = Runner()
        reset.new_ssh_keys(run, users=[("me", home, 1000, 1000)])
        self.assertFalse(os.path.exists(self.r("/etc/ssh/ssh_host_ed25519_key")))
        self.assertTrue(os.path.exists(self.r("/etc/ssh/sshd_config")))
        self.assertIn(("ssh-keygen", "-A"), run.calls)
        self.assertEqual(sorted(os.listdir(os.path.join(home, ".ssh"))), ["config"])
        keygen = [c for c in run.calls if c[:2] == ("runuser", "-u")]
        self.assertEqual(len(keygen), 1)   # a new key pair, because there was one
        self.assertIn("me@mucstreamer", keygen[0])


class Reset(Base):
    def test_clears_state_keeps_board(self):
        for path in ("/var/lib/mucstream/ca/ca.key", "/var/lib/mucstream/browsers.json",
                     "/var/lib/mucstream/library/x", "/etc/mucstream/settings.json", "/etc/mucstream/libraries",
                     "/etc/mucstream/board", "/var/cache/upmpdcli/qobuz/config", "/run/mucstream/pair-code"):
            put(self.r(path))
        put(self.r("/etc/hosts"), "127.0.0.1\tlocalhost\n127.0.1.1\tquintet\n")
        run = Runner()
        reset.factory_reset(run, reboot=False)
        self.assertEqual(os.listdir(self.r("/var/lib/mucstream")), [])
        self.assertEqual(os.listdir(self.r("/etc/mucstream")), ["board"])
        self.assertEqual(os.listdir(self.r("/var/cache/upmpdcli/qobuz")), [])
        self.assertEqual(os.listdir(self.r("/run/mucstream")), [])
        with open(self.r("/etc/hosts")) as f:
            self.assertIn("127.0.1.1\tmucstreamer", f.read())
        self.assertIn(("hostnamectl", "set-hostname", "mucstreamer"), run.calls)
        self.assertIn(("systemctl", "stop", "mucstream-control"), run.calls)
        self.assertTrue(any(c[-1:] == ("configure-audio",) for c in run.calls))
        self.assertFalse(any(c == ("systemctl", "reboot") for c in run.calls))

    def test_web_request_needs_the_phones_pin(self):
        os.makedirs(self.r("/run/mucstream"))
        reset.request("browser1", "Firefox", "10.0.0.5")
        waiting = reset.pending()
        self.assertEqual(len(waiting), 1)
        pin = waiting[0]["pin"]
        wrong = "000000" if pin != "000000" else "111111"
        self.assertFalse(reset.confirm("browser2", pin))       # another browser can't finish it
        self.assertFalse(reset.confirm("browser1", wrong))
        self.assertTrue(reset.confirm("browser1", pin))
        self.assertEqual(reset.pending(), [])
        self.assertFalse(reset.confirm("browser1", pin))       # once only

    def test_wrong_pins_end_the_request(self):
        os.makedirs(self.r("/run/mucstream"))
        reset.request("b", "Firefox", "10.0.0.5")
        pin = reset.pending()[0]["pin"]
        wrong = "000000" if pin != "000000" else "111111"
        for _ in range(reset.MAX_TRIES):
            reset.confirm("b", wrong)
        self.assertEqual(reset.pending(), [])
        self.assertFalse(reset.confirm("b", pin))

    def test_deny(self):
        os.makedirs(self.r("/run/mucstream"))
        reset.request("b", "Firefox", "10.0.0.5")
        reset.cancel()
        self.assertEqual(reset.pending(), [])


class SshKeys(Base):
    def who(self):
        home = self.r("/home/me")
        os.makedirs(home)
        return ("me", home, os.getuid(), os.getgid())

    def test_add_list_remove(self):
        who = self.who()
        k = sshkeys.add(pubkey(), who)
        self.assertEqual(k["login"], "me")
        self.assertEqual([x["comment"] for x in k["keys"]], ["me@laptop"])
        self.assertEqual(os.stat(os.path.join(who[1], ".ssh", "authorized_keys")).st_mode & 0o777, 0o600)
        with self.assertRaises(sshkeys.BadKey):
            sshkeys.add(pubkey(), who)                       # already there
        fp = k["keys"][0]["fingerprint"]
        self.assertTrue(fp.startswith("SHA256:"))
        self.assertEqual(sshkeys.remove(fp, who)["keys"], [])

    def test_refuses_what_isnt_a_plain_key(self):
        who = self.who()
        for bad in ("", "hello", 'command="rm -rf /" ' + pubkey(), "ssh-rsa " + pubkey().split()[1],
                    "ssh-ed25519 !!!!", pubkey() + "\n" + pubkey(comment="two")):
            with self.assertRaises(sshkeys.BadKey, msg=bad):
                sshkeys.add(bad, who)


class Identify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = identify.FLAG, identify.LEDS, identify.BLINK
        identify.FLAG = os.path.join(self.tmp.name, "identify")
        identify.LEDS = os.path.join(self.tmp.name, "leds")
        identify.BLINK = 0.01
        put(os.path.join(identify.LEDS, "ACT", "trigger"), "none [mmc0] timer heartbeat")
        put(os.path.join(identify.LEDS, "ACT", "brightness"), "0")

    def tearDown(self):
        identify.start(0)
        time.sleep(0.05)
        identify.FLAG, identify.LEDS, identify.BLINK = self.saved
        self.tmp.cleanup()

    def test_blinks_then_puts_the_light_back(self):
        end = identify.start(1)
        self.assertGreater(end, time.time())
        self.assertGreater(identify.until(), 0)
        time.sleep(0.1)
        with open(os.path.join(identify.LEDS, "ACT", "trigger")) as f:
            self.assertEqual(f.read(), "none")
        identify.start(0)
        self.assertEqual(identify.until(), 0)
        # The blink thread puts the trigger back once it wakes; on a busy CI runner that can take over 0.1 s.
        trigger = os.path.join(identify.LEDS, "ACT", "trigger")
        for _ in range(200):
            with open(trigger) as f:
                if f.read() == "mmc0":
                    break
            time.sleep(0.01)
        with open(trigger) as f:
            self.assertEqual(f.read(), "mmc0")

    def test_show_and_restore(self):
        put(os.path.join(identify.LEDS, "PWR", "trigger"), "[none] timer")   # a Pi 5's red: off, no trigger
        put(os.path.join(identify.LEDS, "PWR", "brightness"), "0")
        snap = identify.snapshot()
        identify.show(red=(500, 500), green="off")
        with open(os.path.join(identify.LEDS, "PWR", "trigger")) as f:
            self.assertEqual(f.read(), "timer")
        with open(os.path.join(identify.LEDS, "PWR", "delay_off")) as f:
            self.assertEqual(f.read(), "500")
        identify.restore(snap)
        for name, f, want in (("ACT", "trigger", "mmc0"), ("PWR", "trigger", "none"), ("PWR", "brightness", "0")):
            with open(os.path.join(identify.LEDS, name, f)) as fh:
                self.assertEqual(fh.read(), want)

    def test_trigger_parse(self):
        self.assertEqual(identify.current_trigger("none [mmc0] timer"), "mmc0")
        self.assertEqual(identify.current_trigger("none timer"), "")


if __name__ == "__main__":
    unittest.main()
