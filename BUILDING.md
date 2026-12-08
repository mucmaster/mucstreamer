# Building and installing MUCstreamer

Three things get built:

| What | From | Result |
| --- | --- | --- |
| The Pi package | this repository | `mucstreamer_<version>_all.deb` |
| Qobuz Connect (optional) | [qobuz-proxy](https://github.com/leolobato/qobuz-proxy) v1.7.8 with `packaging/qobuz-proxy/debian` | `qobuz-proxy_1.7.8-1_all.deb` |
| The Android app | `android/` | `app-release.apk` |

Both packages are `Architecture: all` (Python, nothing compiled), so they can be built on any Debian 13
"trixie" system: the Pi itself, another computer, a container or a chroot.

## Versions

There is no version file. The version comes from the newest annotated release tag `vX.Y.Z` before the
commit being built (`scripts/version.py` for the package, `android/app/build.gradle.kts` for the app):

| Built commit | Version (package and app) |
| --- | --- |
| the tagged commit | `1.2.0` |
| 3 commits after `v1.2.0`, at `abc1234` | `1.2.0+git3.gabc1234` |
| uncommitted changes | `…+dirty` added |

So clone with full history and tags (no `--depth`). A release is
`git tag -a vX.Y.Z -m 'Release X.Y.Z' && git push origin vX.Y.Z`. The app's `versionCode` is
`major×1 000 000 + minor×10 000 + patch×100 + commits since the tag` (capped at 99), so every later build
installs over an earlier one. The app build stops without a release tag or in a shallow clone.

The package build writes `BUILD-INFO` (JSON: `version`, `commit`, `branch`, `built`) at the top of the tree
and installs it in `/usr/lib/mucstream/`; the status pages show it under Software. It is never committed.

## The Pi package

On Debian 13 (or Raspberry Pi OS 13):

```sh
sudo apt install git build-essential devscripts debhelper meson python3 \
  python3-cryptography python3-dbus-next python3-pygame   # pygame is optional: only for the HDMI screen tests
git clone <this repository> mucstreamer
cd mucstreamer
scripts/build-deb.sh            # writes BUILD-INFO, runs dpkg-buildpackage -us -uc -b
ls ../mucstreamer_*_all.deb
```

The build runs the tests (`tests/`, through `meson test`). To run them alone:
`meson setup build && meson test -C build --print-errorlogs`. Under qemu emulation tests run several times
slower; `debian/rules` already allows ten times the normal time limit.

## qobuz-proxy (optional)

```sh
git clone --branch v1.7.8 https://github.com/leolobato/qobuz-proxy
cd qobuz-proxy
git rev-parse HEAD              # expect 12f76a28cd3b244e8053fe01a1460d1daa6acddb
cp -r ../mucstreamer/packaging/qobuz-proxy/debian .
sudo apt-get build-dep ./
dpkg-buildpackage -us -uc -b
ls ../qobuz-proxy_*_all.deb
```

The packaging regenerates upstream's protocol buffer modules with Debian's `protoc`, so they match Debian's
`python3-protobuf`. The service is installed but not enabled; the streamer's web settings turn it on.

## Apt repositories (on the Pi, once)

upmpdcli (1.10 or newer, with its Qobuz plugin) and raspotify come from their authors' apt repositories:

```sh
# upmpdcli, from lesbonscomptes (arm64 and armhf)
sudo curl -fsSL https://www.lesbonscomptes.com/pages/lesbonscomptes.gpg -o /usr/share/keyrings/lesbonscomptes.gpg
sudo curl -fsSL https://www.lesbonscomptes.com/upmpdcli/pages/upmpdcli-rtrixie.sources -o /etc/apt/sources.list.d/upmpdcli-rtrixie.sources

# raspotify
sudo curl -fsSL https://dtcooper.github.io/raspotify/key.asc -o /usr/share/keyrings/raspotify_key.asc
echo "deb [signed-by=/usr/share/keyrings/raspotify_key.asc] https://dtcooper.github.io/raspotify raspotify main" \
  | sudo tee /etc/apt/sources.list.d/raspotify.list

sudo apt-get update
gpg --show-keys /usr/share/keyrings/lesbonscomptes.gpg   # compare with the fingerprints in README.md
gpg --show-keys /usr/share/keyrings/raspotify_key.asc
```

## Install on the Pi

Start from Raspberry Pi OS 13 Lite (64-bit; 32-bit on a Pi 2), with SSH. Copy the packages over, then:

```sh
sudo apt install ./mucstreamer_*_all.deb ./qobuz-proxy_*_all.deb   # qobuz-proxy is optional
sudo reboot                                                           # once, after the first install
```

Upgrading is the same `apt install` with newer files. `sudo apt remove mucstreamer` removes it; settings in
`/etc/mucstream` and pairings in `/var/lib/mucstream` are kept. README.md, "A new Pi", covers
HiFiBerry boards, Qobuz and Spotify sign-in, and pairing the app.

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
  | upmpdcli | `/etc/mucstream/upmpdcli.conf` | `/etc/upmpdcli.conf-dist`, your keys, then OpenHome, the names and the Qobuz media server |
  | raspotify | `/etc/mucstream/raspotify.env` | `/etc/raspotify/conf`, your variables, then the name, 320 kb/s, `S24`, no dither, fixed volume, no normalisation |

  Your choices live in `/etc/mucstream/settings.json`, created on the first install and never rewritten by
  the package. Every install, rename and control-service start regenerates the three files.

## Layout

| Folder | Installed to |
| --- | --- |
| `src/mucstream/` | `/usr/lib/mucstream/` (modules, `mucstream-spotify-event`) |
| `bin/` | `/usr/bin/` (`mucstream-pair`, `-reset`, `-library`, `-qobuz`) |
| `www/` | `/usr/share/mucstream/www/` (web settings; the HDMI screen's fonts and logo) |
| `data/phrases` | `/usr/share/mucstream/phrases` (what the HDMI screen's bits spell; `/etc/mucstream/phrases` overrides it) |
| `systemd/` | `/usr/lib/systemd/system/` (5 units, drop-ins for mpd, upmpdcli and raspotify), sysusers.d, tmpfiles.d |
| `conf/` | `/etc/avahi/services/mucstream.service`, `/usr/lib/NetworkManager/conf.d/` |
| `scripts/` | not installed: `version.py` (the version), `build-deb.sh` |
| `packaging/qobuz-proxy/` | not installed: packaging for qobuz-proxy |
| `android/` | not packaged: the Android app |

## Android app

Requirements: JDK 17 and the Android SDK with platform 36 (Android Studio provides both), and a clone with
its release tags.

```sh
cd android
./gradlew testReleaseUnitTest assembleRelease
adb install app/build/outputs/apk/release/app-release.apk
```

Build settings, all optional, as environment variables:

| Variable | Meaning |
| --- | --- |
| `SIGNING_KEYSTORE`, `SIGNING_PASSWORD`, `SIGNING_ALIAS` | your release keystore (alias defaults to `mucstream`). Without them the APK is signed with the debug key, which won't install over an APK signed with another key. |
| `SPOTIFY_CLIENT_ID` (or `-PspotifyClientId=`) | the Client ID of your own Spotify app, for Spotify browsing in the app. Without it everything else works and the Spotify tab says it isn't set up. |

**Spotify app.** Create one at [developer.spotify.com](https://developer.spotify.com/dashboard) with the
redirect URI `mucstream://spotify-callback`. The app signs in with PKCE, so there is no client secret. A
Spotify app in development mode only works for the Spotify accounts you add to it in the dashboard.

### CI

`.github/workflows/android.yml` builds and tests the app on every push and pull request and uploads
`mucstreamer-<version>.apk` with its `.sha256` as the run's artifact. A push of a release tag also publishes
them as a GitHub Release, but only when the APK's version equals the tag and it was signed with the release
key. A manual run (`workflow_dispatch`) can build any commit, branch or tag given in its `commit` input; it
never publishes a Release.

| Repository setting | Kind | Meaning |
| --- | --- | --- |
| `SIGNING_KEYSTORE_B64` | secret | the release keystore, base64 |
| `SIGNING_PASSWORD` | secret | its password (store and key) |
| `SPOTIFY_CLIENT_ID` | variable | optional, as above |

Pull requests are built with a throwaway debug key and never see the secrets.
