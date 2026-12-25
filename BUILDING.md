# Building and installing MUCstreamer

To install without building: the Pi package comes from the MUC apt repository, and the app's APK is on the
[Releases](https://github.com/mucmaster/mucstreamer/releases/latest) page; see README.md, "Quick install".

Building needs a Linux shell, `git` and `apt`, and SSH to the Pi (or its own keyboard and screen) to copy and
install the packages.

Two things get built:

| What | From | Result |
| --- | --- | --- |
| The Pi package | this repository | `mucstreamer_<version>_all.deb` |
| The Android app | `android/` | `app-release.apk` |

The package is `Architecture: all` (Python, nothing compiled), so it can be built on any Debian 13
"trixie" system: the Pi itself, another computer, a container or a chroot.

## Versions

There is no version file. The version comes from the newest annotated release tag `vX.Y.Z` before the
commit being built (`scripts/version.py` for the package, `android/app/build.gradle.kts` for the app):

| Built commit | Version (package and app) |
| --- | --- |
| the tagged commit | `1.2.0` |
| 3 commits after `v1.2.0`, at `abc1234` | `1.2.0+git3.gabc1234` |
| uncommitted changes | `…+dirty` added |

So clone with full history and tags (no `--depth`), or use a release's source tarball (below). A release is
`git tag -a vX.Y.Z -m 'Release X.Y.Z' && git push origin vX.Y.Z`. The app's `versionCode` is
`major×1 000 000 + minor×10 000 + patch×100 + commits since the tag` (capped at 99), so every later build
installs over an earlier one. In a git checkout, the app build stops without a release tag or in a shallow clone.

The package build writes `BUILD-INFO` (JSON: `version`, `commit`, `branch`, `built`) at the top of the tree
and installs it in `/usr/lib/mucstream/`; the status pages show it under Software. It is never committed.

### What can be built

| Source | Builds? |
| --- | --- |
| `git clone https://github.com/mucmaster/mucstreamer` (full history, tags) | yes, any commit |
| A shallow clone (`--depth`) | no: tags and the commit count may be missing |
| `mucstreamer-X.Y.Z-source.tar.gz` from a [release](https://github.com/mucmaster/mucstreamer/releases) | yes, that release (package and app) |
| GitHub's "Download ZIP" or a release's "Source code (zip/tar.gz)" | no: for reading only |

GitHub makes the "Download ZIP" and "Source code" archives itself, for every branch and release, and they
have no git history and no `BUILD-INFO`, so nothing in them says which version they are. The build stops
rather than guess. The release's `mucstreamer-X.Y.Z-source.tar.gz` is the tagged commit's files plus the
`BUILD-INFO` that the release build wrote; in a copy with no git, `scripts/build-deb.sh` and the app build
take the version and commit from it as they are.

## The Pi package

On Debian 13 (or Raspberry Pi OS 13):

```sh
sudo apt install git build-essential devscripts debhelper meson python3 \
  python3-cryptography python3-dbus-next python3-pygame   # pygame is optional: only for the HDMI screen tests
git clone https://github.com/mucmaster/mucstreamer
cd mucstreamer
scripts/build-deb.sh            # writes BUILD-INFO, runs dpkg-buildpackage -us -uc -b
ls ../mucstreamer_*_all.deb
```

From a release's source tarball instead (no git needed; `BUILD-INFO` inside gives the version):

```sh
tar xzf mucstreamer-X.Y.Z-source.tar.gz
cd mucstreamer-X.Y.Z
scripts/build-deb.sh            # keeps the tarball's BUILD-INFO, runs dpkg-buildpackage -us -uc -b
```

The build runs the tests (`tests/`, through `meson test`). To run them alone:
`meson setup build && meson test -C build --print-errorlogs`. Under qemu emulation tests run several times
slower; `debian/rules` already allows ten times the normal time limit.

## Apt repositories (on the Pi, once)

`docs/mucstreamer/install.sh` (served as https://mucbits.ca/mucstreamer/install.sh) does all of this section and the next one in one
go. By hand:

upmpdcli (1.10 or newer) comes from its author's apt repository:

```sh
# upmpdcli, from lesbonscomptes (arm64 and armhf)
sudo curl -fsSL https://www.lesbonscomptes.com/pages/lesbonscomptes.gpg -o /usr/share/keyrings/lesbonscomptes.gpg
sudo curl -fsSL https://www.lesbonscomptes.com/upmpdcli/pages/upmpdcli-rtrixie.sources -o /etc/apt/sources.list.d/upmpdcli-rtrixie.sources

sudo apt-get update
gpg --show-keys /usr/share/keyrings/lesbonscomptes.gpg   # compare with the fingerprint in README.md
```

MUCstreamer comes from the MUC apt repository (https://apt.mucbits.ca/, signed). Add it once;
after that the `muc-archive-keyring` package keeps the key and the source up to date:

```sh
sudo curl -fsSL https://apt.mucbits.ca/muc-archive-keyring.pgp -o /usr/share/keyrings/muc-archive-keyring.pgp
gpg --show-keys /usr/share/keyrings/muc-archive-keyring.pgp   # compare with the fingerprints in README.md
sudo tee /etc/apt/sources.list.d/muc.sources >/dev/null <<'SRC'
Types: deb
URIs: https://apt.mucbits.ca/
Suites: trixie
Components: main
Signed-By: /usr/share/keyrings/muc-archive-keyring.pgp
SRC
sudo apt-get update
```

## Install on the Pi

Start from Raspberry Pi OS 13 Lite (64-bit; 32-bit on a Pi 2), with SSH, and both repositories above. Then:

```sh
sudo apt install mucstreamer   # pulls in muc-archive-keyring
sudo reboot                    # once, after the first install
```

A package you built yourself installs the same way: `sudo apt install ./mucstreamer_*_all.deb`. After that the
streamer keeps itself up to date (README.md, "Software updates"). `sudo apt remove mucstreamer` removes it; settings in
`/etc/mucstream` and pairings in `/var/lib/mucstream` are kept. README.md, "A new Pi", covers
HiFiBerry boards and pairing the app.

Upgrading from a version with Spotify: the install stops and disables raspotify (no longer used). Remove it
and its apt source: `sudo apt purge raspotify && sudo rm /etc/apt/sources.list.d/raspotify.list`.

### What the package does on install

- `preinst` moves a manual install out of the way: unit copies in `/etc/systemd/system` (they would
  override the packaged units), `/usr/local/lib/mucstream` and the `/usr/local/bin` commands.
- `postinst` creates the `mucstream-web` user and `/var/lib/mucstream`, sets the BlueZ `main.conf` keys
  (GATT `Client = false`, `Channels = 1`, `AutoEnable = true`; BlueZ reads only that file), turns Wi-Fi power
  save off, enables mpd and the five units, writes the service configs (below), runs `configure-audio` and
  restarts the services. It never brings networking down, so it is safe over SSH.
- **Service configs.** MUCstreamer never edits other packages' files. It writes its own and ships systemd
  drop-ins that make the services read them (`src/mucstream/mucstream_svcconf.py`):

  | Service | Reads (drop-in) | Generated from |
  | --- | --- | --- |
  | mpd | `/etc/mucstream/mpd.conf` | `/etc/mpd.conf` without its outputs, mixer, ReplayGain, normalisation or resampler; then one ALSA output to the HiFiBerry with `mixer_type "none"` |
  | upmpdcli | `/etc/mucstream/upmpdcli.conf` | `/etc/upmpdcli.conf-dist`, your keys, then OpenHome and the names |

  Your choices live in `/etc/mucstream/settings.json`, created on the first install and never rewritten by
  the package. Every install, rename and control-service start regenerates the two files.

## Qobuz

The published package and app have no Qobuz. The reason: upmpdcli's Qobuz plugin, which would do the browsing
and playing, signs in with the app ID of Qobuz's own web player, and Qobuz has issued none for MUCstreamer.

One build setting adds it, for a build you keep to yourself: `MUCSTREAMER_QOBUZ=1`. Never publish what it makes.

| Build | Without it (the default) | `MUCSTREAMER_QOBUZ=1` |
| --- | --- | --- |
| `scripts/build-deb.sh` | `mucstreamer_<version>_all.deb` | also `mucstreamer-qobuz_<version>_all.deb` |
| `./gradlew assembleRelease` | no Qobuz row or guide section | Qobuz sign-in on the status page, `docs/guide-qobuz.md` in the guide |

`mucstreamer` is the same package either way, so a streamer with `mucstreamer-qobuz` still takes its updates from
the apt repository and keeps Qobuz. A build tool that runs `dpkg-buildpackage` itself sets
`DEB_BUILD_PROFILES=pkg.mucstreamer.qobuz` instead. Install the two together:

```sh
sudo apt install ./mucstreamer_*_all.deb ./mucstreamer-qobuz_*_all.deb
```

The package holds the sign-in (`mucstream_qobuz.py`, the web settings' page, the `mucstream-qobuz` command) and
depends on `upmpdcli-qobuz`. Without it MUCstreamer keeps upmpdcli's Qobuz server off, even with the plugin installed.
Sign in once per streamer: in the app, the web settings, or

```sh
sudo mucstream-qobuz          # prints the sign-in link (or says you're signed in)
sudo mucstream-qobuz --off    # signs out
```

Qobuz sends the browser back to upmpdcli on the streamer (port 49149), which keeps a token in
`/var/cache/upmpdcli/qobuz/` (readable by upmpdcli only). `qobuzaudiodetails` is off: with it on the plugin asks
Qobuz once per listed track, and long lists time out. `sudo apt remove mucstreamer-qobuz` turns Qobuz off and keeps
the sign-in; `purge` deletes it too. Upgrading from 1.36 or older without the package turns Qobuz off, keeps
the old sign-in file (a factory reset deletes it), and leaves `upmpdcli-qobuz` installed and unused.

## Layout

| Folder | Installed to |
| --- | --- |
| `src/mucstream/` | `/usr/lib/mucstream/` (modules) |
| `bin/` | `/usr/bin/` (`mucstream-pair`, `-reset`, `-library`) |
| `www/` | `/usr/share/mucstream/www/` (web settings; the HDMI screen's fonts and logo) |
| `data/phrases` | `/usr/share/mucstream/phrases` (what the HDMI screen's bits spell; `/etc/mucstream/phrases` overrides it) |
| `www-qobuz/` | only in `mucstreamer-qobuz` ("Qobuz", above), with `bin/mucstream-qobuz` and `src/mucstream/mucstream_qobuz.py` |
| `systemd/` | `/usr/lib/systemd/system/` (5 units, drop-ins for mpd and upmpdcli), sysusers.d, tmpfiles.d |
| `conf/` | `/etc/avahi/services/mucstream.service`, `/usr/lib/NetworkManager/conf.d/` |
| `deploy/` | `/usr/share/mucstreamer/muc-state` (paths an install may change: back them up first), `/usr/lib/mucstreamer/muc-check` (read-only health check after an install; exit 0 = healthy) |
| `muc-project.conf` | not installed: the project name and build root (Debian 13 arm64), for build tooling |
| `scripts/` | not installed: `version.py` (the version), `build-deb.sh` |
| `android/` | not packaged: the Android app |

## Android app

Requirements: JDK 17 and the Android SDK with platform 36 (Android Studio provides both), and a clone with
its release tags, or a release's source tarball.

Note: in SDK command-line tools 24.0, `sdkmanager` runs Google's Android CLI, which records usage data
for Google. Google describes what it collects, and how to turn it off, under "Data collected" in
[Android CLI](https://developer.android.com/tools/agents/android-cli).

```sh
cd android
./gradlew testReleaseUnitTest assembleRelease
adb install app/build/outputs/apk/release/app-release.apk
```

Build settings, all optional, as environment variables:

| Variable | Meaning |
| --- | --- |
| `SIGNING_KEYSTORE`, `SIGNING_PASSWORD`, `SIGNING_ALIAS` | your release keystore (alias defaults to `mucstream`). Without them the APK is signed with the debug key, which won't install over an APK signed with another key. Keep your keystore and its password safe: every update must be signed with it, and losing it means uninstalling (which deletes the phone's pairings) to install a newer build. |
| `MUCSTREAMER_QOBUZ=1` (or `-Pqobuz=1`) | adds the Qobuz sign-in and its part of the guide ("Qobuz", below). Off by default. |
| `DROPBOX_APP_KEY` (or `-PdropboxAppKey=`) | the App key of your own Dropbox app, for Dropbox in the Library. Without it everything else works and the Library has no Dropbox entry. |

**Dropbox app.** Create one in the [Dropbox App Console](https://www.dropbox.com/developers/apps): Scoped
access, Full Dropbox, permissions `files.metadata.read` and `files.content.read` only, and the redirect URI
`mucstream://dropbox-callback`. The app signs in with PKCE, so there is no app secret: never put one in a
build. No key is kept in this repository, and the APKs published here carry none. A build you give to
others links their Dropbox to your Dropbox app (a Dropbox app in development status allows 500 users, and
needs Dropbox's production approval once 50 have linked).

**Dropbox key in the app.** A build without `DROPBOX_APP_KEY` asks for a key when Dropbox is opened: the
person types or pastes it and taps **ADD** (**GET A KEY** opens the MUC WhatsApp group, `GET_A_KEY` in
`DropboxUi.kt`; point it elsewhere for your own build). The key is kept in the app's
private data, which survives updates but not an uninstall; a new key drops the old Dropbox sign-in;
long-press Dropbox › **Remove Dropbox key** removes it. Anyone holding the key can use it and pass it on,
and every person who signs in counts against your Dropbox app's limits. A build with its own key never asks.

**Privacy policy.** The app links MUC's policy ([mucbits.ca/privacy.html](https://mucbits.ca/privacy.html),
`PRIVACY_POLICY` in `DropboxUi.kt`) next to Dropbox's SIGN IN. Anyone who distributes their own build with
their own Dropbox key (or any other service's key) is that service's developer and needs their own privacy
policy: publish one and point `PRIVACY_POLICY` at it.

The app no longer has a Spotify tab: the streamer's Spotify Connect player (raspotify) was removed, since
Spotify gives unofficial Connect clients no audio.

### CI

`.github/workflows/android.yml` runs only when started by hand (Actions, "Check Android app", Run workflow):
it compiles the app and runs its unit tests. It never runs on commits, signs nothing, keeps no APK and
publishes nothing.

### Published APK

Each release `vX.Y.Z` carries `mucstreamer-X.Y.Z.apk` and its `.sha256`, built by MUCbuilder on the tag
(not by CI) and uploaded after `deb.yml` has created the release. It has no Dropbox App key, so Dropbox
appears only once a key is added ("Dropbox key in the app"). It is signed with the MUC key; check it with
`apksigner verify --print-certs mucstreamer-X.Y.Z.apk`, whose certificate SHA-256 digest must be
`f4ca461830e7bccc2b6038f0c726e1bf0bb64ed3b28e8938c14c6af4b50395f1`.

An APK signed with any other key (your own build) won't install over it, nor it over yours: uninstall
first, which deletes the app's pairings. Android also refuses an older version code: a phone running a
build made after a tag (version `X.Y.Z+gitN`) won't take the `X.Y.Z` APK and moves on at the next release.
