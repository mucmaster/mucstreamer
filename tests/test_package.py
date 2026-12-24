"""Checks that need no Pi: every module compiles, units point at installed paths, the Pi's PIN
encoding matches the vectors the Android app is tested against (PinCodecTest.kt), and the version comes
from BUILD-INFO / the release tag."""
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
MODS = os.path.join(SRC, "src", "mucstream")


class Compile(unittest.TestCase):
    def test_modules_compile(self):
        with tempfile.TemporaryDirectory() as d:
            for name in sorted(os.listdir(MODS)):
                if name.endswith(".py"):
                    py_compile.compile(os.path.join(MODS, name), cfile=os.path.join(d, name + "c"), doraise=True)


class Paths(unittest.TestCase):
    def test_no_usr_local(self):
        """The package installs under /usr; a leftover /usr/local path would point at a manual install."""
        for top in ("src", "bin", "systemd", "conf"):
            for root, _, files in os.walk(os.path.join(SRC, top)):
                for f in files:
                    with open(os.path.join(root, f), encoding="utf-8", errors="replace") as fh:
                        self.assertNotIn("/usr/local", fh.read(), os.path.join(root, f))

    def test_units_run_installed_files(self):
        installed = set(os.listdir(MODS))
        for f in os.listdir(os.path.join(SRC, "systemd")):
            if not f.endswith(".service"):
                continue
            with open(os.path.join(SRC, "systemd", f), encoding="utf-8") as fh:
                for m in re.finditer(r"/usr/lib/mucstream/(\S+)", fh.read()):
                    self.assertIn(m.group(1), installed, f)


class BuildInfo(unittest.TestCase):
    """The version comes from BUILD-INFO (JSON, written by a release build) and falls back to VERSION."""

    def setUp(self):
        sys.path.insert(0, MODS)
        import mucstream_buildinfo
        self.b = mucstream_buildinfo
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            f.write(text)

    def test_build_info_wins(self):
        self.write("VERSION", "1.28\n")
        self.write("BUILD-INFO", json.dumps({"version": "1.29.0+git3.gabc1234", "commit": "abc1234def",
                                             "branch": "main", "build_time": "2026-12-05T21:00:00Z"}))
        info = self.b.read(self.d)
        self.assertEqual(info, {"version": "1.29.0+git3.gabc1234", "commit": "abc1234def", "branch": "main",
                                "built": "2026-12-05T21:00:00Z", "source": "BUILD-INFO"})
        self.assertEqual(self.deb_version(), "1.29.0+git3.gabc1234")

    def test_version_fallback(self):
        self.write("VERSION", "1.28\n")
        self.write("BUILD-INFO", "not json")
        self.assertEqual(self.b.read(self.d)["version"], "1.28")
        self.assertEqual(self.b.read(self.d)["source"], "VERSION")
        self.assertEqual(self.deb_version(), "")  # debian/changelog's version stays

    def test_nothing(self):
        self.assertEqual(self.b.read(self.d)["version"], "")

    def test_order(self):
        k = self.b.version_key
        self.assertEqual(k("1.28"), k("1.28.0"))
        self.assertLess(k("1.28"), k("1.29.0"))
        self.assertLess(k("1.29.0"), k("1.29.0+git3.gabc1234"))
        self.assertLess(k("1.29.0+git3.gabc1234"), k("1.29.0+git12.gdef5678"))
        self.assertLess(k("1.29.0+git99.gabc1234"), k("1.29.1"))
        self.assertIsNone(k("unknown"))

    def test_repository_version_parses(self):
        # The repository has no VERSION file: only a build with BUILD-INFO has a version here.
        if not os.path.exists(os.path.join(SRC, "BUILD-INFO")):
            self.skipTest("no BUILD-INFO in this build")
        self.assertIsNotNone(self.b.version_key(self.b.read(SRC)["version"]))

    def deb_version(self):
        r = subprocess.run([sys.executable, os.path.join(MODS, "mucstream_buildinfo.py"), "--deb-version", self.d],
                           capture_output=True, text=True, check=True)
        return r.stdout.strip()


class Pin(unittest.TestCase):
    def test_vectors_match_app(self):
        try:
            sys.path.insert(0, MODS)
            import mucstream_provision as p
        except ImportError as e:  # dbus-next missing outside the build root
            self.skipTest(str(e))
        self.assertEqual(p.encode_pin("012345", "DC:A6:32:01:02:03").hex(), "831de8bd")
        self.assertEqual(p.encode_pin("999999", "DC:A6:32:01:02:03").hex(), "8c6fee78")


sys.path.insert(0, os.path.join(SRC, "scripts"))
import version as ver  # noqa: E402  (scripts/version.py)


class Version(unittest.TestCase):
    def test_describe_forms(self):
        self.assertEqual(ver.from_describe("v1.29.0-0-gabc1234"), "1.29.0")
        self.assertEqual(ver.from_describe("v1.29.0-3-gabc1234\n"), "1.29.0+git3.gabc1234")
        self.assertEqual(ver.from_describe("v1.29.0-3-gabc1234-dirty"), "1.29.0+git3.gabc1234+dirty")
        self.assertEqual(ver.from_describe("v1.29.0-0-gabc1234-dirty"), "1.29.0+dirty")
        self.assertIsNone(ver.from_describe("v1.29-3-gabc1234"))  # not three numbers: no guess

    def test_meson_build_info_wins(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(ver.from_build_info(d))
            with open(os.path.join(d, "BUILD-INFO"), "w") as f:
                json.dump({"format": 1, "version": "1.29.0+git3.gabc1234"}, f)
            self.assertEqual(ver.version(d), "1.29.0+git3.gabc1234")
            with open(os.path.join(d, "BUILD-INFO"), "w") as f:
                f.write("version=1.0; not json")
            self.assertIsNone(ver.from_build_info(d))

    def test_release_build_info_checked(self):
        """A copy with no git (a release source tarball) builds only from a well-formed BUILD-INFO."""
        with tempfile.TemporaryDirectory() as d:
            def write(info):
                with open(os.path.join(d, "BUILD-INFO"), "w") as f:
                    f.write(info if isinstance(info, str) else json.dumps(info))
            write({"format": 1, "version": "1.30.1", "commit": "e3eb4d9" + "0" * 33})
            self.assertEqual(ver.check_build_info(d), ("1.30.1", "e3eb4d9" + "0" * 33))
            # mucbuild's BUILD-INFO: short commit plus commit_full
            write({"version": "1.30.1+git5.gabc1234", "commit": "abc1234", "commit_full": "abc1234" + "f" * 33})
            self.assertEqual(ver.check_build_info(d)[1], "abc1234" + "f" * 33)
            for bad in ({"version": "1.30", "commit": "abc1234"}, {"version": "1.30.1"},
                        {"version": "1.30.1", "commit": "HEAD"}, "not json", "[]"):
                write(bad)
                with self.assertRaises(ValueError):
                    ver.check_build_info(d)

    def test_git_only_at_top_of_tree(self):
        """A copy unpacked inside some other git repository doesn't take that repository's version."""
        with tempfile.TemporaryDirectory() as d:
            try:
                subprocess.run(["git", "init", "-q", d], capture_output=True, check=True)
            except (OSError, subprocess.CalledProcessError):
                self.skipTest("no git")
            sub = os.path.join(d, "mucstreamer")
            os.mkdir(sub)
            self.assertTrue(ver.is_checkout(d))
            self.assertFalse(ver.is_checkout(sub))
            self.assertIsNone(ver.from_git(sub))

    def test_build_deb_refuses_zip(self):
        """scripts/build-deb.sh in a copy with no git and no BUILD-INFO (GitHub's zip) stops and says why."""
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "scripts"))
            for f in ("build-deb.sh", "version.py"):
                shutil.copy(os.path.join(SRC, "scripts", f), os.path.join(d, "scripts", f))
            p = subprocess.run(["sh", os.path.join(d, "scripts", "build-deb.sh")], capture_output=True, text=True,
                               env=dict(os.environ, GIT_CEILING_DIRECTORIES=os.path.dirname(d)))
            self.assertEqual(p.returncode, 1)
            self.assertIn("Download ZIP", p.stderr)
            self.assertIn("source.tar.gz", p.stderr)

    def test_no_version_file(self):
        """The release tag is the one version; a VERSION file would be a second, hand-edited one."""
        self.assertFalse(os.path.exists(os.path.join(SRC, "VERSION")))

    def test_package_version_is_build_info(self):
        """In a build with BUILD-INFO, meson's version (and so the package's) is BUILD-INFO's."""
        if not os.path.exists(os.path.join(SRC, "BUILD-INFO")):
            self.skipTest("no BUILD-INFO in this build")
        with open(os.path.join(SRC, "BUILD-INFO"), encoding="utf-8") as f:
            info = json.load(f)
        if "MUCSTREAM_VERSION" in os.environ:
            self.assertEqual(os.environ["MUCSTREAM_VERSION"], info["version"])



class PackageFiles(unittest.TestCase):
    """What the package installs and the order its maintainer script works in."""

    def test_dropins_installed(self):
        """Every drop-in under systemd/ is installed by meson.build (the services read /etc/mucstream through them)."""
        with open(os.path.join(SRC, "meson.build"), encoding="utf-8") as f:
            meson = f.read()
        found = 0
        for d in os.listdir(os.path.join(SRC, "systemd")):
            if d.endswith(".service.d"):
                for f in os.listdir(os.path.join(SRC, "systemd", d)):
                    found += 1
                    self.assertIn(f"'systemd/{d}/{f}'", meson)
                    self.assertIn(f"unitdir / '{d}'", meson)
        self.assertGreaterEqual(found, 2)

    def test_upmpdcli_umask_private(self):
        """upmpdcli's Qobuz plugin writes the sign-in token with the process umask and no chmod:
        the drop-in keeps it owner-only, and mucstream_qobuz.configure fixes a file an older install left 644."""
        with open(os.path.join(SRC, "systemd", "upmpdcli.service.d", "mucstream.conf"), encoding="utf-8") as f:
            self.assertIn("\nUMask=0077\n", f.read())
        with open(os.path.join(MODS, "mucstream_qobuz.py"), encoding="utf-8") as f:
            self.assertIn("os.chmod(TOKEN, 0o600)", f.read())

    def test_qobuz_only_in_its_own_package(self):
        """The published package has no Qobuz: its sign-in is in mucstreamer-qobuz, which only
        MUCSTREAMER_QOBUZ=1 builds, and nothing meson installs or the main package needs brings it back."""
        def read(*p):
            with open(os.path.join(SRC, *p), encoding="utf-8") as f:
                return f.read()
        main, addon = read("debian", "control").split("\nPackage: mucstreamer-qobuz\n")
        self.assertNotIn("qobuz", main.lower())
        self.assertIn("Build-Profiles: <pkg.mucstreamer.qobuz>", addon)
        self.assertIn(" upmpdcli-qobuz", addon)
        for line in read("debian", "mucstreamer-qobuz.install").splitlines():
            path = line.split()[0]
            self.assertTrue(os.path.isfile(os.path.join(SRC, path)), path)
        meson = "\n".join(l for l in read("meson.build").splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("qobuz", meson)
        self.assertNotIn("qobuz", read("www", "index.html").lower())
        self.assertNotIn("Unofficial", read("www", "app.js"))
        for name in os.listdir(MODS):
            if name.endswith(".py") and name != "mucstream_qobuz.py":
                self.assertNotIn("ext_app_id", read("src", "mucstream", name), name)
        gradle = read("android", "app", "build.gradle.kts")
        self.assertIn('environmentVariable("MUCSTREAMER_QOBUZ")', gradle)
        self.assertIn('val withQobuz = qobuzSetting == "1"', gradle)
        ci = read(".github", "workflows", "deb.yml") + read(".github", "workflows", "android.yml")
        self.assertNotIn("MUCSTREAMER_QOBUZ", ci)

    def test_guide_has_no_qobuz(self):
        """The guide is the published one; a build with Qobuz puts docs/guide-qobuz.md at the marker."""
        with open(os.path.join(SRC, "docs", "user-guide.md"), encoding="utf-8") as f:
            guide = f.read()
        self.assertEqual(guide.count("\n<!-- qobuz -->\n"), 1)
        self.assertNotIn("qobuz", guide.replace("<!-- qobuz -->", "").lower())

    def test_qobuz_connect_removed(self):
        """Qobuz Connect (qobuz-proxy) is gone: nothing depends on or conflicts with it (an installed one is
        removed by hand), postinst never touches its data and deletes only the old switch's flag."""
        with open(os.path.join(SRC, "debian", "control"), encoding="utf-8") as f:
            control = f.read()
        self.assertNotIn("qobuz-proxy", control)
        with open(os.path.join(SRC, "debian", "mucstreamer.postinst"), encoding="utf-8") as f:
            post = f.read()
        self.assertNotIn("/var/lib/qobuz-proxy", post)
        self.assertIn("/var/lib/mucstream/qobuz-connect", post)
        self.assertFalse(os.path.exists(os.path.join(SRC, "systemd", "qobuz-proxy.service.d")))
        for root in (MODS, os.path.join(SRC, "www"), os.path.join(SRC, "tools")):
            for name in os.listdir(root):
                path = os.path.join(root, name)
                if os.path.isfile(path):
                    with open(path, encoding="utf-8", errors="replace") as f:
                        self.assertNotIn("qobuz-proxy", f.read(), path)

    def test_postinst_writes_configs_before_restarts(self):
        """The drop-ins point at /etc/mucstream: the files must be written after daemon-reload and before
        configure-audio and the restarts, without '|| true' (a failure fails the install)."""
        with open(os.path.join(SRC, "debian", "mucstreamer.postinst"), encoding="utf-8") as f:
            text = f.read()
        line = "python3 /usr/lib/mucstream/mucstream_control.py write-service-configs\n"
        self.assertIn(line, text)
        at = text.index(line)
        self.assertLess(text.index("systemctl daemon-reload"), at)
        self.assertLess(at, text.index("configure-audio"))
        self.assertLess(at, text.index("systemctl restart"))

    def test_control_rewrites_configs_at_start(self):
        """The HiFiBerry may appear only after the first reboot: the control service regenerates the files
        every start, without waiting on the restarts (it starts at boot alongside mpd)."""
        with open(os.path.join(MODS, "mucstream_control.py"), encoding="utf-8") as f:
            self.assertIn("write_service_configs(wait=False)", f.read())

    def test_no_spotify(self):
        """Spotify Connect (raspotify, librespot) is gone: not a dependency, no drop-in or hook installed,
        and an upgrade stops and disables a raspotify an older version set up."""
        with open(os.path.join(SRC, "debian", "control"), encoding="utf-8") as f:
            self.assertNotRegex(f.read(), r"(?m)^ raspotify")
        with open(os.path.join(SRC, "meson.build"), encoding="utf-8") as f:
            meson = f.read()
        self.assertNotIn("raspotify", meson)
        self.assertNotIn("spotify-event", meson)
        self.assertFalse(os.path.exists(os.path.join(SRC, "systemd", "raspotify.service.d")))
        with open(os.path.join(SRC, "debian", "mucstreamer.postinst"), encoding="utf-8") as f:
            post = f.read()
        self.assertIn("systemctl disable --now raspotify.service", post)
        self.assertIn("rm -f /etc/mucstream/raspotify.env", post)

    def test_licence_is_mit(self):
        """One licence everywhere: MIT in LICENSE and meson.build, Expat in debian/copyright, and each bundled
        font under OFL-1.1 with its licence file."""
        with open(os.path.join(SRC, "LICENSE"), encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("MIT License"))
        with open(os.path.join(SRC, "meson.build"), encoding="utf-8") as f:
            self.assertIn("license : 'MIT'", f.read())
        with open(os.path.join(SRC, "debian", "copyright"), encoding="utf-8") as f:
            cr = f.read()
        self.assertNotIn("proprietary", cr.lower())
        self.assertIn("Files: *\nCopyright: 2026 the MUCstreamer authors\nLicense: Expat\n", cr)
        fonts = os.path.join(SRC, "android", "app", "src", "main", "res", "font")
        for ttf in os.listdir(fonts):
            self.assertIn(ttf.split("_")[0], cr, ttf)
        for name in ("ArchivoBlack", "Inter", "JetBrainsMono"):
            self.assertIn(f"android/font-licenses/{name}-OFL.txt", cr)
            self.assertTrue(os.path.exists(os.path.join(SRC, "android", "font-licenses", f"{name}-OFL.txt")))

    def test_no_dropbox_key_in_source(self):
        """The Dropbox app key is a build setting (BUILDING.md), never a literal in the app's source."""
        src = os.path.join(SRC, "android", "app", "src")
        for root, _, files in os.walk(src):
            for f in files:
                if f.endswith(".kt"):
                    with open(os.path.join(root, f), encoding="utf-8") as fh:
                        code = fh.read()
                    self.assertNotRegex(code, r'APP_KEY\s*(?::\s*String\s*)?=\s*"', f)
                    self.assertNotRegex(code, r'client_id=[a-z0-9]{10,}', f)
        with open(os.path.join(SRC, "android", "app", "build.gradle.kts"), encoding="utf-8") as f:
            gradle = f.read()
        self.assertIn('environmentVariable("DROPBOX_APP_KEY")', gradle)
        self.assertIn('buildConfigField("String", "DROPBOX_APP_KEY"', gradle)
        with open(os.path.join(SRC, ".github", "workflows", "android.yml"), encoding="utf-8") as f:
            ci = f.read()
        self.assertNotIn("DROPBOX_APP_KEY:", ci)   # published APKs carry no Dropbox key


class DeployFiles(unittest.TestCase):
    """deploy/muc-state lists every path the install may change, so a deploy tool can back it up."""

    def state(self):
        with open(os.path.join(SRC, "deploy", "muc-state"), encoding="utf-8") as f:
            return [l.strip() for l in f if l.strip() and not l.startswith("#")]

    def test_state_paths_are_safe(self):
        """Plain absolute paths only: a deploy tool may refuse anything else."""
        paths = self.state()
        self.assertEqual(len(paths), len(set(paths)))
        for p in paths:
            self.assertRegex(p, r"^/[A-Za-z0-9_.+@/-]+$")

    def test_install_paths_are_listed(self):
        """Every /etc, /var or /boot path named by the maintainer scripts or the music module (configure-audio)."""
        listed = self.state()
        ignore = {"/boot/config.txt",              # the pre-bookworm location, not on trixie
                  "/etc/systemd/system",           # preinst's unit folder; the unit files are listed
                  "/etc/upmpdcli.conf-dist"}       # upmpdcli's untouched copy, only read
        for name in ("debian/mucstreamer.preinst", "debian/mucstreamer.postinst",
                     "src/mucstream/mucstream_music.py", "src/mucstream/mucstream_svcconf.py"):
            with open(os.path.join(SRC, name), encoding="utf-8") as f:
                text = f.read()
            for p in set(re.findall(r"/(?:etc|var|boot)/[A-Za-z0-9_./-]+", text)):
                p = p.rstrip("/.")
                if p in ignore:
                    continue
                self.assertTrue(any(p == l or p.startswith(l + "/") for l in listed), f"{p} ({name})")

    def test_check_compiles(self):
        with tempfile.TemporaryDirectory() as d:
            py_compile.compile(os.path.join(SRC, "deploy", "muc-check"), cfile=os.path.join(d, "c"), doraise=True)


if __name__ == "__main__":
    unittest.main()
