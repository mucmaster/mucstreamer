# MUCstreamer

A network music streamer for the Raspberry Pi (Raspberry Pi OS 13 "trixie") with a HiFiBerry sound card,
and Conductor, its Android app. Four models, one sound: Adagio (Raspberry Pi 2, Ethernet only), Andante (Pi 3), Allegro (Pi 4)
and Presto (Pi 5).

- **`src/mucstream/`, `bin/`, `www/`, `systemd/`, `conf/`, `debian/`**: the Pi side, shipped as the
  `mucstreamer` Debian package.
- **`android/`**: Conductor, a Kotlin + Jetpack Compose app for Android 16 and later. How to use it: [`docs/user-guide.md`](docs/user-guide.md).

## Quick install

The Pi package comes from MUC's signed apt repository, https://apt.mucbits.ca/mucstreamer/. The app's APK is on each
[release](https://github.com/mucmaster/mucstreamer/releases/latest) (`mucstreamer-X.Y.Z.apk` with its `.sha256`),
and https://apt.mucbits.ca/app/mucstreamer/ always leads to the newest. It has no Dropbox App key, so no Dropbox
until you add a Dropbox key in the app (see Dropbox below). The release also has the source tarball with its `.sha256`;
to build the app yourself, see [BUILDING.md](BUILDING.md), "Android app".

1. Flash Raspberry Pi OS 13 Lite (64-bit; 32-bit on a Pi 2) with SSH on.
2. On the Pi: `curl -fsSL https://mucbits.ca/mucstreamer/install.sh | sudo sh`

The script ([docs/mucstreamer/install.sh](docs/mucstreamer/install.sh)) adds the upmpdcli and MUC apt sources after checking their keys'
fingerprints (below), brings the system up to date, installs mucstreamer and
reboots. While it runs, the Pi's red and green lights (ACT and PWR) take turns every half second; afterwards they go
back to what they were, and if it fails the red light flashes fast until the Pi restarts. Its log: `/var/log/mucstreamer-install.log`. By hand instead: [BUILDING.md](BUILDING.md),
"Apt repositories", then `sudo apt install mucstreamer` and a reboot.

With no SSH at all: [mucbits.ca/mucstreamer/prepare.html](https://mucbits.ca/mucstreamer/prepare.html) makes the two first-boot files
(cloud-init `user-data` and `network-config`) to copy onto a freshly written SD card's boot partition; at first boot
the Pi joins your network, runs the same script and restarts once (only if it worked; otherwise it stays up with the
red light flashing fast).

To build everything yourself: [BUILDING.md](BUILDING.md).

Licence: the code is MIT ([LICENSE](LICENSE)). The MUC name and logos are not; see [NOTICE.md](NOTICE.md).

## How it works

1. At boot the Pi scans for its saved Wi-Fi networks. If none is in range, setup opens straight away. If some are, it tries each one once, strongest first, and opens setup as soon as they have all failed (30 seconds at most). If one connects, the service exits and Bluetooth setup never opens.
2. If not, the Pi picks a random 6-digit setup PIN and advertises the BLE service. The PIN is in the advert, obfuscated with a key derived from the Pi's Bluetooth address. Any phone can connect without Bluetooth pairing, but the streamer only accepts Wi-Fi details sent with this session's PIN. After 5 wrong PINs in a row it ignores attempts for a minute.
3. The app finds the streamer, decodes and shows its setup PIN, connects, and shows the networks the Pi can see in a dropdown. The PIN is filled in for you. You pick a network, type the password and tap **Send**. The app shows when the streamer has joined.
4. The Pi creates a NetworkManager profile and tries to join. If it fails, the profile is removed and setup stays open so you can try again. If it succeeds, or if the normal Wi-Fi comes back on its own, the Pi stops advertising and the service exits.

Only WPA/WPA2 personal (PSK) networks are listed. Hidden and open networks are not supported.

### GATT service

| UUID | Access | Contents |
|---|---|---|
| `8f1d0001-6c2b-4c9e-9a3f-6d7563737472` | service, advertised with manufacturer data (ID `0xFFFF`) holding the encoded PIN | |
| `8f1d0002-…` | read | JSON array of visible SSIDs, strongest first (rescanned every 20 s) |
| `8f1d0003-…` | write | `{"ssid": "...", "password": "...", "pin": "...", "pubkey": "..."}`, sent in frames that each fit one ATT write: byte 0 is `1` if more frames follow, `0` on the last |
| `8f1d0004-…` | read, notify | `waiting`, `connecting: <ssid>`, `failed: <reason>`, `connected: <ssid>` |
| `8f1d0005-…` | read | the streamer's hostname |
| `8f1d0006-…` | write | `{"cmd": "shutdown", "pin": "..."}` (framed like credentials); powers the streamer off |
| `8f1d0007-…` | read | sha256 of the streamer's CA certificate, hex (pinned by the app) |

## Player

Tap a paired streamer to get its player: **Now** (art, transport, position), **Library** (browse and search the media servers the streamer knows) and **Queue**. The queue lives on the streamer (upmpdcli's OpenHome playlist), so playback carries on when the phone sleeps or leaves.

The app asks the streamer where things are (`GET /music` on the control service): the streamer finds its own OpenHome renderer and the media servers it can see, plus servers added by hand. A NAS on another network never answers discovery from here, so add it once on the Pi:

```sh
sudo mucstream-library add 192.168.1.50        # tries the usual description URLs
sudo mucstream-library add http://nas:8200/rootDesc.xml
mucstream-library                               # list what the app will see
sudo mucstream-library remove nas
```

Search in a NAS library is answered by the streamer from an in-memory index (`GET /search`), rebuilt when the server reports changes and every 6 hours; MiniDLNA itself takes about a second per search and serves one request at a time.

### Dropbox

Play music from your own Dropbox, in an app built with a Dropbox app key, or with a key added in the app (`BUILDING.md`, "Dropbox key in the app"). In the player, **Library › Dropbox › SIGN IN** opens Dropbox's own sign-in page; sign in and tap Allow, and the app comes back with your Dropbox's top folder. Each person signs in on their own phone and sees only their own Dropbox; nothing is set up on the streamer.

- Folders first, then the files the streamer can play (FLAC, WAV, AIFF, M4A, MP3, Ogg, DSF/DFF); other files are hidden. Track names are the file names (Dropbox's listing has no tags), and a folder's `cover.jpg` or `folder.jpg` is its picture.
- Tap a track to play it and the rest of its folder. A folder with tracks has PLAY, NEXT and QUEUE; long-press a folder to play everything under it, or a track for Play next and Add to queue. Search finds files by name anywhere in your Dropbox.
- Long-press the Dropbox row to sign out. Dropbox › Settings › Connected apps also lists MUCstreamer, and removing it there signs out every phone of yours.

The streamer never gets your Dropbox sign-in. For each track the phone asks Dropbox for a temporary link to that one file, which mpd plays straight from Dropbox, at the file's own format. A link lasts four hours, so while the player is open the app renews the queued ones every 10 minutes. With the phone away, the queue keeps playing until its links run out: a track that starts more than about four hours after it was queued or last renewed won't play, but opening the player again renews every queued link, so a queue left overnight plays again. Seeking within a track works, and a FLAC plays at its own rate and bit depth (checked on 1.30.1: a 16/44.1 FLAC reached the HiFiBerry as S16_LE at 44100).

The package also sets up the audio side:

- A HiFiBerry as the only sound card: detected from its ID chip, or `dtoverlay=hifiberry-digi-pro` in config.txt, the Pi's own and HDMI audio off (reboot once after the first install), and mpd playing straight to `hw:CARD=sndrpihifiberry` with no mixer (stock outputs commented out).
- upmpdcli: OpenHome on, named after the hostname (the plain UPnP AV device is `<hostname>-av`).
- No Spotify: MUCstreamer no longer installs or configures raspotify (librespot). Spotify gives unofficial Connect clients no audio keys ([librespot #1649](https://github.com/librespot-org/librespot/issues/1649)), so it played nothing, and it isn't an authorised Spotify client. Upgrading stops and disables an installed raspotify (it would otherwise run with its own stock settings); remove it with `sudo apt purge raspotify` and delete its apt source.

The volume control is off by default: the format is preserved, with no resampling or processing in the configuration, and the amplifier sets the level. Turning it on (the app's status page, or **Device** in the web settings) sets mpd's `mixer_type` to `"software"`, so mpd scales the samples; off puts `"none"` back, and mpd then has no volume stage.

Wi-Fi watchdog (`mucstream-wifiwatch`): the Pi 3's Wi-Fi firmware can lock up under sustained hi-res streaming (kernel log `brcmf_... -110`; the Pi keeps running but drops off the network). While traffic goes over Wi-Fi, the watchdog pings the router every 10 s; after 30 s without answers (or on those kernel errors) it reloads the `brcmfmac` driver, and if Wi-Fi is still down and the firmware errors continue it reboots, at most once every 30 minutes. It stands down when the default route is Ethernet. A Pi 4 or 5 doesn't have this problem.

## HDMI screen

Plug a TV or monitor into the Pi's HDMI port and `mucstream-display` shows what is playing; unplug it
and the service sleeps, reading only the HDMI connector's status every 5 s (no drawing, no network
checks). It draws straight to the screen through KMS/DRM with pygame (no desktop or browser), runs as
the user `mucstream-display` at idle CPU priority, and never opens the sound card: HDMI audio stays
off and nothing is added to the audio path.

- **Now playing:** the album art on black and, under it as in the app's Now playing, the song, Artist ·
  Album, and the format (for example FLAC 96/24: the codec and what goes to the sound card); the lines
  move with the art. Along
  the bottom, the progress line and the time used and left. Brass bits spelling a phrase in ASCII (8
  bits a letter) come in at the right end and stream left, crossing the line in about 9 s (the whole
  phrase then lies on it once, in order), into the burst of wave at the playhead, which turns them into
  sound that decays behind it to a faint noisy line. At the end of the track it has taken every bit. Each track's art starts at the left of the screen, all of it showing, then drifts right at 5 pixels a second and wraps round: when it is a sixth off the right edge it
  starts coming in on the left, a lap about every 5 minutes; up and down it bounces slowly.
- **Stream health:** the burst shows whether this stream is arriving and playing on time (not a test
  of the network as such). It is green when all is well, yellow when the music is at risk (a
  playback hiccup in the last 30 s, Wi-Fi under −75 dBm, out-of-order
  packets on the music's connection, or a link with less than twice the stream's rate to spare) and
  red while playback stalls or the link is down. Yellow also jitters and red breaks into gaps. The
  app's MUSIC QUALITY panel uses the same colours. The figures come from the control service's network
  sampler, the same one the app's Network page uses, so nothing is measured twice; the screen holds a
  lease on it (an open local socket, `/run/mucstream-net/net.sock`) only while a screen is plugged in,
  and the sampler stops when no phone or screen is left. The sampler pings nothing.
- **A track with no cover, or any track paused for a minute:** a 45 rpm record in the cover's place,
  moving as a cover does, with the song lines under it and the progress line below (paused, without
  the times at its ends). Its label is our own: the MUCstreamer wordmark over the logo's wave, which
  moves as on the detailed screen (the phrase's bits streaming into the analogue part). It is printed
  with the live figures where a label has its credits: CPU, temperature, memory and power on
  the left, under the Pi; the format, output, sound card, mpd and upmpdcli on the right; the streamer's name,
  address, network and the music's share of the link below; traffic, disconnects and the software
  version in small print round the rim. Figures that stand somewhere (CPU, temperature, memory,
  signal or link use, the music's share, disconnects) get the same green, yellow, amber or red hint as
  on the detailed screen. The figures are brought up to date every 2 s; the cover comes back when the
  track plays on. The web page's Player and the app show the same record at the same times (`www/record.js`,
  `RecordLabel.kt`; its figures come from `mucstream_label.py`, read only while one of them shows it).
- **Nothing playing** (stopped): the detailed screen, black, the logo
  (MUCstreamer over its line) transmitting the phrase, the streamer's name, address and software version, then
  live rows: System (CPU, temperature, memory, uptime, power), Network (Wi-Fi signal or, on a cable, how
  busy the link is; link rate, disconnects, traffic), Music (mpd, upmpdcli), Audio (output, sound card,
  processor, last format) and Friends (other MUCstreamers nearby). Against burn-in, the logo, whose solid red letters are wider
  than any small drift, sweeps slowly across the screen and back (2.4 pixels a second, a lap about
  every 11 minutes) with the name line under it, and the whole screen also wanders up to 30 pixels
  each way.
- **Nothing to play, on the web page's Player and in the app:** the record with a purple label: MUCstreamer
  in the logo's red and the rest gold, the hints of colour stronger so yellow stands apart from the gold.
  Its song is credited as "The Pathway to Joy", MUCstreamer · Between Songs, unless the web page's Device page
  (Bit Mantras) gives another (`/etc/mucstream/song`).
  `idle = record` in `display.conf` puts it on the HDMI screen too, in place of the detailed screen.
- **Where it gets the track:** mpd (position, length, format), upmpdcli (title and art of what it
  plays).

Settings, all optional: `/etc/mucstream/phrases` (one phrase per line, used one per track in turn;
the defaults are in `/usr/share/mucstream/phrases`), and `/etc/mucstream/display.conf` with
`idle = record` (nothing to play: the purple record, not the detailed screen), `title = off` (no song, artist and format lines under the art), `saver_minutes = 10` (paused this long, the album art gives way to the record), `art_speed = 2.4` (pixels a second; 0 holds the art still) or `progress = classic` (the
first progress line: bits behind the playhead, the whole phrase by the end of the track, noise ahead), or `render = scaled` (draw at 1280 × 720 and let the display smooth it up, less
work than the default, which draws sharp at the display's own resolution). Restart
`mucstream-display` after changing them.

## Install on the Pi

Install the package from the MUC apt repository (Quick install, above), or build it as described in [BUILDING.md](BUILDING.md). Installing pulls in mpd,
upmpdcli and the rest; updating works the same way. Settings in `/etc/mucstream` and pairings in
`/var/lib/mucstream` are kept across upgrades.

### A new Pi (Raspberry Pi OS 13 "trixie", 64-bit)

upmpdcli and MUCstreamer come from two apt repositories. Add them once, before the first install
(the commands are in [BUILDING.md](BUILDING.md), "Apt repositories"), and check the keys' fingerprints:

| Source | Key | Fingerprint | Where the publisher shows it |
| --- | --- | --- | --- |
| upmpdcli (lesbonscomptes) | Jean-Francois Dockes, rsa4096, 2016-02-21, expires 2028-11-02 | `F8E3 3472 5692 2A8A E767 605B 7808 CE96 D38B 9201` | [lesbonscomptes.com signatures page](https://www.lesbonscomptes.com/pages/signatures.html), and the same value on the author's second site, [recoll.org](http://www.recoll.org/pages/dockes-key.html) |
| MUC (working key, signs the repository) | ed25519, 2026-12-16, expires 2029-12-15 | `575D B492 3D28 159B 53D6  5153 7EB9 3101 9B5B 0423` | this README |
| MUC (backup key) | ed25519, 2026-12-16, expires 2029-12-15 | `D608 6791 8020 5D1D 2D7F  E283 8FD9 7E22 73EA 14B8` | this README |

Checked December 2026. To check a keyring on the Pi: `gpg --show-keys /usr/share/keyrings/<file>`.

Then install the package (above) and reboot once. The package enables mpd (Debian 13 installs it disabled)
and ships a 2-minute systemd watchdog for it (`/usr/lib/systemd/system/mpd.service.d/mucstream.conf`).

- **HiFiBerry with an ID chip (Digi2 Pro, DAC2 Pro):** nothing to do. When the firmware has read a HiFiBerry ID chip, the package adds no `dtoverlay=` line. A board without a chip (older Digi+ Pro) needs its `dtoverlay=` line in config.txt; with none, the package adds `hifiberry-digi-pro`.
- **HiFiBerry DAC boards (DAC+, DAC+ Pro, DAC2 Pro):** the DAC chip has its own volume and filters. With no mixer in mpd, the control service sets them at every start: Digital and Analogue at 0 dB, no Analogue boost, de-emphasis off (stored with `alsactl store`). Set the volume on the amplifier.
- **Pi 2 (Adagio; no Wi-Fi or Bluetooth):** use Ethernet and the 32-bit Lite image. Bluetooth setup stops at boot when there is no Wi-Fi device; the app finds the streamer on the network, and pairs within 3 minutes of power-on or with a code from `sudo mucstream-pair`.
- **Use Lite, not the Desktop image.** On the Desktop image the desktop's PipeWire holds the sound SD card's controls, the desktop catches the power button, and tty1 logs in automatically.
- **Logs across reboots:** Raspberry Pi OS keeps the journal in RAM only. To keep it, add `/etc/systemd/journald.conf.d/50-persistent.conf` with `[Journal]`, `Storage=persistent`, `SystemMaxUse=64M`.

### Setup PIN

The PIN changes every time setup opens. It is also written to the log, so you can check it or type it in by hand if the app can't read it:

```sh
journalctl -u mucstream-provision -b | grep PIN
```

The encoding is obscurity, not encryption: anyone with this code can decode the PIN from the advert. It stops casual use, not a determined attacker nearby.

The package enables `mucstream-provision.service`, which runs once at each boot.

To try it without rebooting, bring Wi-Fi down from a wired or console session and start the service:

```sh
sudo systemctl start mucstream-provision
journalctl -u mucstream-provision -f
```

The service needs NetworkManager (default on Raspberry Pi OS) and BlueZ. Profiles it creates are named `mucstream-<SSID>`.

To uninstall everything: `sudo apt remove mucstreamer`.

## Control over Wi-Fi

`mucstream-control` runs all the time on the Pi. It announces the streamer
on the local network over mDNS (`_mucstream._tcp`, via avahi) and serves
HTTPS on port 47120. The app lists streamers it finds under My streamers,
with a brass dot when they are online.

**Trust.** Each streamer is its own small certificate authority
(`mucstream_ca.py`, files in `/var/lib/mucstream/ca`, root only). It makes
its CA and server certificate on first start, back-dated to 2020 because
the Pi has no real-time clock. The phone keeps a P-256 key in the Android
keystore; at pairing the streamer certifies the phone's public key. From
then on every request uses mutual TLS: the streamer accepts only phones it
certified and still lists, and the app accepts only a server certificate
signed by that streamer's CA.

**Pairing** happens in one of three ways:

1. During Bluetooth setup. The app sends its public key with the Wi-Fi
   credentials (protected by the setup PIN) and reads the CA fingerprint
   (`8f1d0007-…`). When the streamer appears on Wi-Fi, the app collects its
   certificate automatically and checks the CA against that fingerprint.
2. With a one-time code (valid 5 minutes, five wrong tries burn it), typed
   under "Use a code instead". A paired phone makes one with ADD on its
   PHONES list (`POST /pair/code`); `sudo mucstream-pair` prints one too.
3. Only on a streamer in App first-pairing mode (the default; see Web settings sign-in),
   and only while no phone is paired and no browser signed in (first setup, or
   after every one was removed): within 3 minutes of the streamer coming online after power-on
   (its control service starting; about a minute after power-on on a Pi 2),
   unplug the streamer, plug it back
   in and tap Pair. Once a phone is paired or a browser signed in this window
   stays shut, so a restart doesn't let other devices on the network pair.
   (`mucstream_control.first_pairing_open`.)

`sudo mucstream-reset` makes a new CA and forgets every phone and browser.
`sudo mucstream-reset --factory` (or FACTORY RESET in the app, or the web
settings with a PIN from the app) is a factory reset (`mucstream_reset.py`):
it empties `/var/lib/mucstream`, `/etc/mucstream` (keeping the board choice)
and the caches, deletes Wi-Fi connections and the cloud-init seed files,
makes new SSH host keys, removes the login's authorized keys, names the host
`mucstreamer` and reboots into Bluetooth setup. Packages, the apt keyring and
sources, country, time zone and Ethernet stay. The cloud-init seed files
(`user-data`, `network-config`, which can hold a Wi-Fi password and a password
hash) are also removed once after first boot, when the control service starts.

### Web settings sign-in

The web settings (`mucstream_web.py`, HTTPS on port 443) use no client
certificates. A browser without the `muc` cookie gets the sign-in page;
**Request access** makes a request with a random 6-digit PIN good for
2 minutes (`mucstream_browsers.py`; waiting requests in
`/run/mucstream/browser-requests.json`, at most 3, one per address). Paired
phones get the PIN in `GET /status` (`signin`) and the app shows it on the
streamer's page; `sudo mucstream-pair --browser` prints it. The right PIN
sets a random token as an HttpOnly, Secure, SameSite=Strict cookie; the
streamer keeps only its SHA-256, in `/var/lib/mucstream/browsers.json`. Five
wrong PINs cancel a request. A browser unused for 30 days is dropped.

Signed-in browsers also see the waiting sign-in PINs (`GET /api/pins`, shown
above every page of the web settings).

A streamer is in App first-pairing mode unless the file `mucstreamer-browser` (or
`mucstreamer-browser.txt`) is on its boot partition: the Prepare-an-SD-card page
writes it when "First-pairing mode: Browser" is chosen, for people with no Android phone,
and a factory reset keeps it. On a browser-first streamer the first browser
gets in without a PIN, in the same power-on window as the phones' no-code
pairing (3 minutes), and only while no phone is paired and no browser signed
in (`mucstream_browsers.claim`, checked under the sessions lock so two
browsers can't both get in). Outside the window the request answers
`unclaimed: true` and the page says to restart the streamer. Every later
browser needs a PIN, phones always need a code (the web settings' Access page
makes one), and signed-in browsers also see factory reset PINs. A Bluetooth
setup still pairs the phone that completes it.

Locked out, in either mode: the file `mucstreamer-signin` (or `.txt`) on the
boot partition. At the next start the control service unpairs every phone
and assistant, signs every browser out and deletes the file
(`mucstream_control.recover_from_card`); with nobody left, the power-on
window lets the first phone or browser in again. Only someone holding the SD
card can do it.

The page's own certificate comes from the streamer (`mucstream_webca.py`):
browsers warn until its root is trusted, which is optional.

### Unpairing

- Forgetting a streamer in the app (long-press) tells it to drop this
  phone's certificate, then clears the phone's copy.
- `sudo mucstream-pair --list` shows paired phones and signed-in browsers;
  `--revoke ID` (a prefix is enough) or `--revoke all` removes them.
- A phone unused for 60 days is dropped automatically, which covers phones
  that were uninstalled or lost.
- The app's data is excluded from Android backup and device transfer, and
  its keystore key is deleted on uninstall, so a reinstall always pairs
  afresh.

| Endpoint | |
|---|---|
| `POST /pair` | `{"pubkey", "name", "code"?}` → `{"cert", "ca"}` (no client certificate needed) |
| `GET /music` | the player (OpenHome renderer) and libraries this streamer can reach |
| `GET /search?udn&q` | instant search in the streamer's index of a library |
| `GET /output` | rate, bits and format the sound card is being sent now (`{}` when idle); `paused`, for how many seconds, while the music is |
| `GET /status` | name, network, addresses, uptime, temperature, undervoltage, disk, music services; `signin`: browsers waiting with their PIN |
| `POST /net/start`, `POST /net/stop` | start or stop network sampling for this phone; it also stops 15 s after the phone's last `GET /net`, so nothing runs unless the status page (or a plugged-in HDMI screen) is watching |
| `GET /net?after=N` | 1-second samples up to 5 minutes while sampling: per interface (eth0, wlan0) bytes in/out, drops and errors, two unused slots (were the router ping; always null and 0), link up, Wi-Fi signal, link rate in Mb/s; `_mpd` is [playing, stream kbps, playback kept time]; `_music` is [bytes in per second, out-of-order packets] on the connection bringing the music in, while something plays; `audio` is mpd's format; `other` names a non-mpd player using the sound card |
| `GET /phones`, `POST /phones/remove` | paired phones and signed-in browsers (`kind`) |
| `POST /unpair` | remove the calling phone |
| `POST /pair/code` | one-time code for adding another phone |
| `GET /wifi`, `POST /wifi` | visible networks; switch network |
| `GET /updates`, `POST /updates` | software updates: status and settings (`mode`, `window`, `every`, `autoRestart`) |
| `POST /updates/run` | Update now |
| `POST /service/restart` | mpd or upmpdcli |
| `POST /shutdown`, `POST /reboot` | |
| `GET /player`, `POST /player` | what's playing; play, pause, stop, next, previous, seek (for clients other than the app) |
| `POST /player/play`, `POST /player/move`, `GET /player/streamers` | find music in the library and play it; move the queue to another streamer |

Assistants (a voice assistant or local AI) pair with `sudo mucstream-pair --assistant` and may use
only the player, library and status. The [developer guide](docs/developer-guide.md)
describes the API for other software, with its OpenAPI description
([docs/control-api.yaml](docs/control-api.yaml)) and `tools/mucstream-mcp`, which offers the
streamers to an AI as MCP tools.

## Software updates

A streamer keeps the whole system up to date by itself: Debian (security fixes included), Raspberry Pi
kernel and firmware, upmpdcli and MUCstreamer, from every apt source it has. `mucstream-update.timer`
starts `mucstream-update.service` every 30 minutes; the service (`mucstream_update.py`) decides whether to do
anything:

| Setting | |
|---|---|
| Updates | **Automatic** (default): check and install in the window. **Check only**: check and show what's waiting; install on Update now. **Off**: nothing on a schedule |
| Window | 03:00–05:00 by default, in the streamer's time zone |
| How often | daily (default) or weekly |
| Restart automatically | on by default: restarts in the window after an update that needs it (kernel, firmware, C library, systemd) |

A run waits while music is playing (an open playback stream) and tries again later in the window. It runs
`apt-get update`, then `apt-get full-upgrade` with no prompts, keeping the streamer's config files when a
package ships a new one (`--force-confold`). Before installing it finishes any install a power cut broke
(`dpkg --configure -a`) and backs up the paths in `deploy/muc-state` to `/var/lib/mucstream/update-backup.tgz`
(mode 600); afterwards it runs `muc-check` and empties apt's download cache. **Update now** (app or web
settings) means now: it runs at once, whatever the mode, window, schedule or playback, and with auto-restart on it
restarts straight after an update that needs it, mid-song or not. Settings: `/var/lib/mucstream/updates.json`; the last result:
`/var/lib/mucstream/update-state.json`; the log: `journalctl -u mucstream-update`.

The app's UPDATES row and the web settings' Updates page colour their dot by what is waiting: green nothing,
grey routine updates, brass security updates, red security updates waiting more than 30 days.

The Pi's lights: while a run checks and installs, the red light flashes (0.5 s on, 0.5 s off) and green is off;
when it has finished without trouble, green flashes the same way for 10 seconds, then both go back to normal (before
any restart). After a failed check or install, or a run put off for music or another apt, they go straight back.

MUCstreamer comes through the same run from MUC's signed apt repository; the
`muc-archive-keyring` package keeps its key and source on the streamer.

## Build the Android app

See [BUILDING.md](BUILDING.md), "Android app". On first launch the app asks for the Nearby devices permission
(Bluetooth scan and connect). It does not need location.

## Fonts

The app bundles Archivo Black, Inter and JetBrains Mono (latin subsets), all under the SIL Open Font License 1.1. The HDMI screen adds more of Inter (Central European, Vietnamese, Greek and Cyrillic letters) and Noto Sans Hebrew, under the same license. The licenses are in `android/font-licenses/`.

## Versions

One version for both the app and the Pi package, taken from the newest annotated release tag `vX.Y.Z`
(no version file to edit). A build of a later commit is `X.Y.Z+gitN.g<commit>`. The streamer's status page
in the app and in the web settings shows the version under Software. Details: [BUILDING.md](BUILDING.md).

## Licence

MIT; see [LICENSE](LICENSE). The bundled fonts keep their own licence, the SIL Open Font License 1.1
(`android/font-licenses/`). MUCstreamer runs mpd (GPL-2.0) and upmpdcli (LGPL-2.1+)
as separate programs installed from their own packages; it contains none of
their code, and their licences are unchanged.

## Trademarks

Raspberry Pi, HiFiBerry, Spotify and Dropbox are trademarks of their owners. MUC is not affiliated
with them.
