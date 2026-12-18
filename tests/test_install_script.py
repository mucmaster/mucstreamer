"""docs/install.sh, the first-install script served at https://mucbits.ca/install.sh.

Runs the real script with curl, gpg, apt-get, dpkg, dpkg-query and systemctl replaced by stubs, into a
temporary root (MUC_ROOT), so nothing on this machine changes.
"""
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "docs" / "install.sh"
UPMPDCLI = "F8E3347256922A8AE767605B7808CE96D38B9201"
WORKING = "575DB4923D28159B53D651537EB931019B5B0423"
BACKUP = "D608679180205D1D2D7FE2838FD97E2273EA14B8"

# A stub "keyring" is a text file of fingerprints; the stub gpg prints them as gpg --with-colons would.
STUBS = {
    "curl": r"""
        out=""; url=""
        while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift 2 ;; -*) shift ;; *) url=$1; shift ;; esac; done
        echo "curl $url" >>"$CALLS"
        case $url in
            *lesbonscomptes.gpg) printf '%s\n' "$UPMPDCLI_KEY" >"$out" ;;
            *upmpdcli-rtrixie.sources) echo "upmpdcli sources" >"$out" ;;
            *muc-archive-keyring.pgp) printf '%s\n' $MUC_KEYS >"$out" ;;
            *) exit 22 ;;
        esac
    """,
    "gpg": r"""
        for f; do :; done
        while read -r fpr; do echo "pub:-:255:22:X:1:::::::"; echo "fpr:::::::::$fpr:"; echo "sub:-"; echo "fpr:::::::::SUB$fpr:"; done <"$f"
    """,
    "apt-get": r"""echo "apt-get $*" >>"$CALLS"; [ -z "${APT_FAIL:-}" ] || case "$*" in *"$APT_FAIL"*) exit 100 ;; esac""",
    "dpkg": r"""echo "${ARCH:-arm64}" """,
    "dpkg-query": r"""
        case "$*" in *Status*) [ -n "${INSTALLED:-}" ] && echo "install ok installed" || exit 1 ;; *) echo "mucstreamer 1.32.0" ;; esac
    """,
    "systemctl": r"""echo "systemctl $*" >>"$CALLS" """,
}


class InstallScript(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "root"
        bin_ = self.tmp / "bin"
        bin_.mkdir()
        for name, body in STUBS.items():
            f = bin_ / name
            f.write_text("#!/bin/sh\n" + textwrap.dedent(body))
            f.chmod(0o755)
        self.os_release = self.tmp / "os-release"
        self.os_release.write_text('ID=debian\nVERSION_CODENAME=trixie\n')
        self.calls = self.tmp / "calls"
        self.env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", MUC_ROOT=str(self.root),
                        MUC_OS_RELEASE=str(self.os_release), CALLS=str(self.calls),
                        UPMPDCLI_KEY=UPMPDCLI, MUC_KEYS=f"{WORKING} {BACKUP}")

    def run_script(self, *args, **env):
        p = subprocess.run(["sh", str(SCRIPT), *args], env=dict(self.env, **env), capture_output=True, text=True,
                           timeout=60)
        calls = self.calls.read_text().splitlines() if self.calls.exists() else []
        return p, calls

    def test_fresh_install(self):
        p, calls = self.run_script()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        sources = self.root / "etc/apt/sources.list.d"
        self.assertEqual((sources / "muc.sources").read_text(), textwrap.dedent("""\
            Types: deb
            URIs: https://apt.mucbits.ca/
            Suites: trixie
            Components: main
            Signed-By: /usr/share/keyrings/muc-archive-keyring.pgp
            """))
        self.assertTrue((sources / "upmpdcli-rtrixie.sources").exists())
        self.assertTrue((self.root / "usr/share/keyrings/muc-archive-keyring.pgp").exists())
        apt = [c for c in calls if c.startswith("apt-get")]
        self.assertIn("update", apt[0])
        self.assertIn("full-upgrade", apt[1])
        self.assertIn("--force-confold", apt[1])
        self.assertTrue(apt[2].endswith("install mucstreamer"), apt)
        self.assertEqual(calls[-1], "systemctl reboot")
        self.assertIn("rebooting", (self.root / "var/log/mucstreamer-install.log").read_text())

    def test_no_reboot_and_second_run(self):
        p, calls = self.run_script("--no-reboot")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(any(c.startswith("systemctl") for c in calls))
        self.calls.unlink()
        p, calls = self.run_script(INSTALLED="1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(any(c.startswith("systemctl") for c in calls), "no reboot when already installed")

    def stopped_before_install(self, p, calls, text):
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(text, p.stdout + p.stderr)
        self.assertFalse(any("install mucstreamer" in c for c in calls))
        self.assertFalse((self.root / "etc/apt/sources.list.d/muc.sources").exists())

    def test_wrong_muc_key(self):
        p, calls = self.run_script(MUC_KEYS=f"{WORKING} {'0' * 40}")
        self.stopped_before_install(p, calls, "MUC keyring holds")

    def test_extra_muc_key(self):
        p, calls = self.run_script(MUC_KEYS=f"{WORKING} {BACKUP} {'1' * 40}")
        self.stopped_before_install(p, calls, "MUC keyring holds")

    def test_missing_muc_key(self):
        p, calls = self.run_script(MUC_KEYS=WORKING)
        self.stopped_before_install(p, calls, "MUC keyring holds")

    def test_wrong_upmpdcli_key(self):
        p, calls = self.run_script(UPMPDCLI_KEY="0" * 40)
        self.stopped_before_install(p, calls, "upmpdcli key")
        self.assertFalse((self.root / "etc/apt/sources.list.d/upmpdcli-rtrixie.sources").exists())

    def test_not_trixie(self):
        self.os_release.write_text("VERSION_CODENAME=bookworm\n")
        p, calls = self.run_script()
        self.stopped_before_install(p, calls, "trixie")
        self.assertEqual(calls, [])

    def test_wrong_arch(self):
        p, calls = self.run_script(ARCH="amd64")
        self.stopped_before_install(p, calls, "arm64 or armhf")

    def test_apt_failure_fails_the_script(self):
        p, calls = self.run_script(APT_FAIL="full-upgrade")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("failed", p.stderr)
        self.assertFalse(any(c.startswith("systemctl") for c in calls))

    def test_bad_argument(self):
        p, _ = self.run_script("--frobnicate")
        self.assertEqual(p.returncode, 2)

    def test_fingerprints_match_readme(self):
        readme = re.sub(r"\s", "", (REPO / "README.md").read_text())
        for fpr in (UPMPDCLI, WORKING, BACKUP):
            self.assertIn(fpr, readme)
        script = SCRIPT.read_text()
        for fpr in (UPMPDCLI, WORKING, BACKUP):
            self.assertIn(fpr, script)

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck not installed")
    def test_shellcheck(self):
        p = subprocess.run(["shellcheck", "-s", "sh", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout)


if __name__ == "__main__":
    unittest.main()
