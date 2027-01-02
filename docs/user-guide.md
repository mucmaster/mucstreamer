# Conductor: user guide

<!-- web-only -->
For Conductor, the Android app (Android 16 and later) as on `main` in December 2026. How the streamer works inside is in
the [README](../README.md); building and installing are in [BUILDING.md](../BUILDING.md).
<!-- /web-only -->

## Installing the app

The app is installed from its APK file, not from Google Play. From 2027, Android may need the "advanced
flow" or adb (`adb install mucstreamer-X.Y.Z.apk`) to install apps from unverified developers, as Google's
developer verification rolls out beyond the first countries
([Android developer verification](https://developer.android.com/blog/posts/android-developer-verification-building-a-safer-ecosystem-together)).

Download the APK from the [Download page](https://mucbits.ca/mucstreamer/download.html), or build it yourself (`BUILDING.md`,
"Android app"). Android updates an app only with an APK signed by the same key, so stay with one source. To
switch, uninstall first. That deletes the app's pairings, saved Wi-Fi passwords and Dropbox sign-in, so pair the phone with
each streamer again. For Dropbox, build with your Dropbox app key, or add your Dropbox key again.

## Control, remastered

You can use your MUCstreamer as a UPnP or OpenHome renderer, with other music apps. But for the best control,
we suggest Conductor, our Android app, or the streamer's own browser control.

MUCstreamer Control is our version of the Master Recording: it has all of the detail that can get lost with
each copy. And to make sure that you remain the Master of the MUC, you must first securely pair your
MUCstreamer with each phone or browser that conducts it. We make secure pairing as easy as possible, and there are two ways to do
it:

**App first-pairing mode (the usual way).** Conductor, our Android app, sets the streamer up over Bluetooth, and pairs
as it does. If the streamer is already on your network (Wi-Fi from the SD card, or Ethernet), then for your
security the first app must pair within 3 minutes of powering on your MUCstreamer. If your app refuses to
pair, reboot and try again. Every streamer is in this mode unless you choose otherwise when you prepare its
SD card.

**Browser first-pairing mode.** For any non-Android phone; selected when you prepare the SD card. Log in to
your networked MUCstreamer at `https://name.local`, with the name you gave it on the SD card
(`https://mucstreamer.local` if you kept the suggested name). Or plug in an HDMI monitor: when nothing is
playing, it shows the streamer's name and address. Like App first-pairing mode, you have 3 minutes after
powering on to log in.

Either way, once a phone or browser is paired, it can vouch for any other with a one-time PIN. And once
paired, the app plays your music and shows its stream; a browser manages the streamer and plays
music from the NAS.

Who gets in, at a glance:

- **App first-pairing (usual):** the phone that does Bluetooth setup is paired. More phones: a code from **ADD**
  in the app. Browsers: a PIN that the app, or any signed-in browser, shows. Locked out: a `mucstreamer-signin`
  file on the SD card (Web settings, below).
- **Browser first-pairing:** the first browser to ask within 3 minutes of power-on gets in with no PIN. More
  browsers: a PIN that a signed-in browser shows. Phones: a code from **Access** in the web settings.
  Locked out: a `mucstreamer-signin` file on the SD card (Web settings, below).

UPnP and OpenHome apps don't pair. Like every UPnP renderer, your MUCstreamer plays for any of them on your
home network.

## Make a new streamer

You need a Raspberry Pi with a HiFiBerry board, a microSD card and a computer with
[Raspberry Pi Imager](https://www.raspberrypi.com/software/). Any of the four models will do, with the same sound:

- **Adagio:** Raspberry Pi 2, Ethernet only
- **Andante:** Raspberry Pi 3
- **Allegro:** Raspberry Pi 4
- **Presto:** Raspberry Pi 5

Two ways to make it; both end with the same streamer.

**No SSH (recommended):**

1. In Imager, write **Raspberry Pi OS Lite (64-bit)** to the SD card (32-bit on a Pi 2). When Imager offers to
   customise the OS, choose **No**.
2. Open [mucbits.ca/mucstreamer/prepare.html](https://mucbits.ca/mucstreamer/prepare.html). Type the streamer's name, your Wi-Fi network
   and password (leave them empty if the Pi is on a cable), and **Make files**. Download **user-data** and
   **network-config**. Nothing you type leaves your browser.
3. Open the SD card's boot drive (it shows up as **bootfs**) and copy both files onto it, replacing the ones there.
4. Put the SD card in the Pi and power it on. It joins your network, installs MUCstreamer and restarts once. Allow
   about 15 minutes; it needs the internet the whole time.

**The Pi's lights tell you how it is going:**

- **Red and green taking turns, every half second (a Pi 5's one light turns red, then green):** Installing. Leave it on.
- **Back to normal after that: red steady, green flickering (a Pi 5: green):** Done: it is a MUCstreamer.
- **Red flashing fast, green off:** The install stopped. Restart the Pi or write the SD card again (below).

For the first few minutes after power on, before the install starts, the lights look normal: Raspberry Pi OS sets
itself up first. The lights may be hard to see inside some cases.

**With SSH:** write the SD card in Imager with SSH on (and your Wi-Fi), then on the Pi run

```
curl -fsSL https://mucbits.ca/mucstreamer/install.sh | sudo sh
```

It checks the package keys, installs MUCstreamer and restarts. The lights show the same as above.

**Browser first-pairing mode:** on the SD card page (step 2), choose **First-pairing mode: Browser** and fill in the Wi-Fi (or
use a cable). With SSH instead, set the Wi-Fi in Imager's settings, and before the first start put an empty
file named `mucstreamer-browser` on the SD card's boot drive. Without the app there is no other way to give the
streamer Wi-Fi. When it has started, sign in from a browser (Web settings, below). A factory reset keeps a
streamer browser-first; deleting that file from the SD card makes it app-first again.

Either way, an app-first streamer then appears under **STREAMERS NEARBY** as **Wi-Fi**: tap it to pair (below). From then
on it keeps itself up to date every night. If it hasn't appeared after 30 minutes, or the red light flashes fast,
check the Wi-Fi name and password and start again from step 1. With SSH, the install's log is `/var/log/mucstreamer-install.log`.

## The streamer's lights

- **Red and green taking turns, every half second:** First install running.
- **Red flashing fast, green off:** First install stopped.
- **Red flashing, once a second:** Checking for updates or installing them (each night in the update window, or **Update now**).
- **Green flashing, once a second, for 10 seconds:** The update check or install has finished.
- **Green blinking fast:** **IDENTIFY** was tapped.

Otherwise the lights are the Pi's own: on a Pi 2 or 3, red steady and green flickering with the SD card; on
a Pi 5, green. A Pi 5 has one light that shows either colour.

## Start screen

<p><img src="assets/app/07-my-streamers.webp" width="240" alt="Start screen with a paired streamer"></p>

- **MY STREAMERS**: streamers set up or paired from this phone. Each shows its streamer's note:
  C♯ for S/PDIF out, C♭ for analog out, red when the streamer is online, grey when not; on the right is the Wi-Fi network it is on.
  - Tap an online streamer to open its player. An unpaired one opens its status page, to pair.
  - Tap an offline one to offer its network to the phone (Android's Wi-Fi panel opens).
  - Long-press to **FORGET**: the streamer drops this phone's key, and the phone deletes its copy.
- **STREAMERS NEARBY**: streamers not in My streamers. **Bluetooth** means it is waiting for Wi-Fi
  setup; **Wi-Fi** means it is on your network and can be paired.
- **Search** looks for streamers in Bluetooth setup. The first time, Android asks for Nearby devices.

## Set up a streamer

<p><img src="assets/app/02-search.webp" width="240" alt="A new streamer found over Bluetooth"> <img src="assets/app/05-wifi-filled.webp" width="240" alt="Name, Wi-Fi network and password"> <img src="assets/app/06-connected.webp" width="240" alt="Streamer connected"></p>

A streamer waits in Bluetooth setup at power-on when none of its saved networks works: a new one, or one
that was factory reset (then it is called **mucstreamer**). Keep the phone
within a few metres of it.

An Adagio (Raspberry Pi 2) is Ethernet only, and just as easy: connect the cable, power it on, and tap it under
**STREAMERS NEARBY**, where it shows as **Wi-Fi** because it is on your network. Then pair it (below).

1. **Power the streamer on** and wait about a minute.
2. **Open the app and tap Search.** The first time, Android asks for Nearby devices: allow it.
3. **Tap New streamer** under STREAMERS NEARBY (marked Bluetooth). Every streamer in Bluetooth setup is
   listed as New streamer until the phone links to it; then its name shows (**mucstreamer** after a factory
   reset).
4. **Check it is the right one: tap IDENTIFY.** That streamer's green light blinks fast for 30 seconds,
   and a screen on its HDMI port shows its name. **STOP** ends it sooner. Useful when two new streamers
   are both called mucstreamer.
5. **Name it.** **NAME** starts as its current name. Type a new one if you like (lower-case letters,
   digits and hyphens, such as `lounge` or `pi-5`); a name already in My streamers is refused. It becomes
   the streamer's name on the network (`lounge.local`) and in every app.
6. **Pick the NETWORK** (WPA/WPA2 personal only; hidden and open networks aren't listed) and type the
   **PASSWORD**. The setup PIN is read from the streamer and filled in; a **SETUP PIN** field appears only
   if the app couldn't read it (then: `journalctl -u mucstream-provision -b | grep PIN` on the streamer).
7. **Tap Connect streamer.** The streamer takes the name, joins the network, and pairs this phone. If
   the name can't be used, the app says so and nothing else changes: pick another.
8. **Join *network* on this phone** if the phone is on another network; **Done** to finish. The streamer
   is now in MY STREAMERS.

The **SETUP TOUR** on the start screen plays these steps.

## Pair a phone

Every phone needs pairing before it can control a streamer. Pairing gives the phone its own key; the
streamer accepts only phones it has paired.

- **At Wi-Fi setup** (above): automatic.
- **With a code**: on a phone already paired, open the streamer's status page and tap **ADD** next to
  PHONES. The code works once, for 5 minutes. On the new phone, open the streamer, tap **Use a code
  instead**, type it and tap **Pair**. `sudo mucstream-pair` on the streamer prints a code too.
- **With no phone paired at all**: unplug the streamer, plug it back in, and tap **Pair** within 3
  minutes of it coming online. Once any phone is paired or browser signed in, this stays shut.
- **On a browser-first streamer**: always with a code, from **Access** in the web settings.

A phone unused for 60 days is dropped. Reinstalling the app means pairing again.

## Status page

<p><img src="assets/app/17-status-identify.webp" width="240" alt="Status page with Identify, Rename and Factory reset"> <img src="assets/app/12-status-more.webp" width="240" alt="Status page, further down"> <img src="assets/app/13-music-quality.webp" width="240" alt="Music quality"></p>

Open it with the streamer button at the top right of the player.

- **Power button** (top right): shuts the streamer down, after a confirm. **Restart *name*** and
  **Shutdown *name*** are at the bottom.
- **IDENTIFY** (next to the name): the streamer's green light blinks fast for 30 seconds and an HDMI
  screen shows its name. **STOP** ends it.
- **RENAME**: a new name (letters, digits, hyphens). The streamer renews its certificates for the new
  name; this phone follows it. Other phones find it under the new name in STREAMERS NEARBY.
- **Online / Offline**, the network, its addresses, **Temperature**, **Power** (OK or Undervoltage),
  **Disk free**. These figures, and Headroom, drops, signal and disconnects under MUSIC QUALITY, carry a
  hint of colour, as on the HDMI screen: green is normal, then yellow, orange and red as they worsen:
  - **Temperature**: 65, 75 and 80 °C (at 80 the Pi slows itself down). **Power**: red for undervoltage,
    now or since start. **Disk free**: below 4, 2 and 1 GB.
  - **Headroom**: 4×, 2× and 1.3×. **Drops**: 5, 10 and 20 in a second.
  - **Signal**: below −67, −75 and −82 dBm. **Disconnects**: 1, 3 and 10 in 5 minutes.
- **Software**: the streamer's version. Shown as a warning, with the app's version, when the streamer is
  older than the app; update the streamer.
- **MUSIC QUALITY › SHOW**: the streamer measures only while this is shown.
  - **Music**: green when playback has kept time for the last minute, yellow after a recent hiccup, red
    while it stalls. With it, the format being played and what the stream needs against what the link can
    carry (e.g. `24/96 · 4.6 of ~36 Mb/s`).
  - **Headroom**: what the link can carry over what the stream needs, now and as a bar per second for the
    last 5 minutes (taller is more room; green, yellow when the link is tight, red when playback stalled).
  - **Details**: traffic per connection, drops, and for Wi-Fi the signal and disconnects over the last 5
    minutes.
- **SERVICES**: mpd and upmpdcli, with **RESTART** for each. A red dot is a service that isn't running.
- **WI-FI › CHANGE**: move the streamer to another network. It leaves this one, so the phone must be able
  to reach it on the new one.
- **LIBRARIES**: media servers (a NAS) added by address. Servers on the streamer's own network are found
  by themselves and need nothing here. **ADD** takes a host name, address or URL; **REMOVE** drops one.
- **PHONES**: phones paired with this streamer. **ADD** makes a pairing code; **REMOVE** unpairs one.
- **FACTORY RESET** (bottom, red): see below.

## Factory reset

Makes the streamer as it was on its first start, so it can be set up again, by you or by someone else,
as a new streamer.

1. Open the streamer's status page on a paired phone and tap **FACTORY RESET**.
2. Read what it clears and keeps, type the streamer's name, and tap **Reset *name***.

It clears: every phone and browser and their keys, Wi-Fi, libraries added by address,
settings (name, display, update choices), the update backup, and SSH: new host keys, the
streamer login's authorized keys removed and its own key pair reissued. The name goes back to
**mucstreamer**, with new certificates. It keeps the installed software, the Wi-Fi country, the time zone, the
sound card setting and Ethernet.

<p><img src="assets/app/18-pair-after-reset.webp" width="240" alt="A reset streamer waiting to be paired"></p>

The streamer restarts into Bluetooth setup (above). On Ethernet it is back on the network at once: open
**mucstreamer** under STREAMERS NEARBY and tap **Pair** within 3 minutes of it starting (no code is
needed while no phone or browser is signed in), then **RENAME** it. A browser-first streamer: sign in from a
browser in those 3 minutes instead (see Web settings). This phone forgets it: its pairing and the lists saved
from it. Other phones keep it under its old name, offline; long-press it there to **FORGET**.

SSH after a factory reset (only if you use SSH):

1. Sign in to the web settings and add your public key again under **Access › SSH**: the reset removed it.
2. On your computer, `ssh` now warns "REMOTE HOST IDENTIFICATION HAS CHANGED", because the streamer has
   new host keys. That is expected. Remove the old entry: `ssh-keygen -R name.local` (with the name you
   use, also its address if you connect by address).
3. `ssh login@name.local` again and answer **yes** to the new fingerprint.

From the web settings: **System › Factory reset**. The app shows a PIN on the streamer's page (on a
browser-first streamer, the top of the web settings shows it); type it in the browser within 2 minutes. **DENY** in the app ends the request. On the streamer itself:
`sudo mucstream-reset --factory`.

## Player

Three tabs: **NOW**, **LIBRARY**, **QUEUE**. The queue lives on the streamer, so music keeps playing when
the phone sleeps or leaves. The amplifier sets the level, unless you turn on the
streamer's [volume control](#volume-control).

### Now

<p><img src="assets/app/08-now.webp" width="240" alt="Now playing"></p>

Art, title, artist and album, then the format the sound card is actually being sent (e.g. `FLAC 96/24`;
MP3 and other lossy files show their bit rate). Drag the bar to seek. Previous, play/pause, next. The heart saves
the track to your [Anthology](#anthology).

A track with no cover shows a record instead, its label printed with the streamer's live figures, green
when all is well, then yellow, amber and red. Paused for a minute, any track shows it; the cover comes back when you play on.
With nothing to play the record is purple, and the song is our own: "The Pathway to Joy", from *Between Songs*. To credit another, open **Device** on the web page and change **Song**, **Artist** and **Album**
under **Bit Mantras**; empty all three to go back to ours.
With nothing in the queue either, play opens the **Library**.

**Move to another streamer.** Swipe the cover sideways: it slides aside and your other paired
streamers that are online appear. Tap one. Its row lights up in brass, its wave moves, and a row of
gold lights blinks in sequence while the music moves; the old cover slides away. Once that streamer
is playing, its Now screen opens: the cover slides in and its name shows in place of NOW / LIBRARY /
QUEUE for a moment. To cancel before tapping, tap the edge of the cover or press Back.

The queue moves, in order, and the current track continues from the same second (it can land
up to about a second off). That streamer's own queue is replaced; the one you moved from keeps its
whole queue, stopped. Tracks the other streamer can't play are left out of the move. If it can't play the
current track, its name is grey and says why. Not offered while another app is playing on the streamer.

<p><img src="assets/app/15-move-before.webp" width="240" alt="Now playing on one streamer"> <img src="assets/app/16-move-swipe.webp" width="240" alt="Cover swiped aside: the other streamers to move to"></p>

### Library

<p><img src="assets/app/14-library-sources.webp" width="240" alt="Library: Anthology, your media servers, Dropbox and Played Today"> <img src="assets/app/09-library.webp" width="240" alt="A list in the Library"></p>

**Anthology** first, then the media servers the streamer can see, each under its own name (your NAS shows the name it gives itself), then **Dropbox**, and last **Played Today**.

- Hold **LIBRARY** at the top to come back to this first page from anywhere. A tap returns to where you left it.
- Going back from an album returns to the same place in the list.
- Tap a folder to open it, a track to play it and the tracks after it.
- An album has **PLAY**, **NEXT** (after the current track) and **QUEUE** (at the end).
- Long-press a track or folder for **Play**, **Play next**, **Add to queue**; a track or album also has
  **Add to Anthology**.
- Search: type in the box at the top. Results are grouped as ALBUMS, ARTISTS, TRACKS. A line runs along the
  bottom of the box until the search is complete.

A NAS on another network doesn't answer discovery; add it once in the web settings (**Library › Add**)
or with `sudo mucstream-library add <address>` on the streamer.

### Anthology

<p><img src="assets/app/19-favorites.webp" width="240" alt="Anthology: the ALBUMS tab"> <img src="assets/app/20-favorites-tracks.webp" width="240" alt="Anthology: the TRACKS tab"> <img src="assets/app/21-favorites-own-tab.webp" width="240" alt="Anthology: a tab of your own"> <img src="assets/app/22-favorites-move.webp" width="240" alt="Anthology: moving a track to another tab"></p>

**Library › Anthology**. Your own collection, chosen by you: each streamer keeps one list of albums and one of tracks, from the NAS
and Dropbox alike. Every phone and browser signed in to that streamer sees and edits the same lists.

- Add: tap the heart on Now (the track that is playing) or beside an album's buttons, or long-press a
  track or album › **Add to Anthology**. The heart fills; tap it again to take it out. New ones go to the top.
- **ALBUMS** and **TRACKS** at the top choose which list shows; the phone remembers the last one.
- Your own tabs: tap **+** beside them and type a name, such as Mood music or Save for later. A tab holds albums and
  tracks together, and shows in the app and the browser alike. Slide the names sideways when they don't all fit.
- Once you have tabs of your own, the heart asks where to save: **Anthology** or any of them, with a filled heart beside
  those it is already in. In a long-press menu this is **Save to…**. Something can be in several.
- Move to another tab: hold a row until it lights up, then drag. The other tabs appear along the edge of the
  screen; let go there and it goes to the lit one. Let go anywhere else and nothing changes. To copy instead, tap the
  row twice and hold the second time, then drag. The panel says **MOVE TO** or **COPY TO**.
- To rename or delete a tab, open it, then **EDIT › RENAME** or **DELETE**. Deleting takes its list with it, not the music.
- Tap an album to open it, a track to play the tracks of that tab from there on.
- Change the order: tap **EDIT**, then drag a row by the handle on its left, or hold a finger on the row until it lights up and
  drag. The others make way; let go to drop it there. Hold it at the top or bottom edge to scroll a long list.
- Take out: tap **EDIT**, then **×**; or hold it, let go, and choose **Remove from Anthology** (with your own tabs:
  **Save to…** and the list it is in). The music itself is not touched.
- **DONE** when finished. Each change is saved on the streamer as you make it.
- Grey: it can't play now. Its library is off the network or no longer has it, or it is in a Dropbox this
  phone isn't signed in to. A Dropbox album or track here keeps only the file's name and place, never a link or the
  sign-in; its name shows to everyone who uses that streamer.
- Up to 500 albums and 500 tracks in each list, and 20 tabs of your own. A factory reset deletes them.

### Played Today

**Library › Played Today**. Every track that has played on the streamer today, even for a moment, whoever started it. The
latest is on top; one that plays again moves up. It empties itself at 3:30 in the morning, in the streamer's time zone.

- Tap a track to play the list from there on.
- Keep one: hold it until it lights up, then drag it to **Anthology** or one of your own tabs. It leaves Played Today; to copy it
  instead, tap it twice and hold the second time, then drag. Or hold it, let go, and choose **Add to Anthology**
  (with your own tabs: **Save to…**), which copies it.
- Nothing can be put into Played Today: only playing does that.
- It holds the latest 500 tracks. Everyone who uses the streamer sees it.

<!-- addon -->
### Spotify

Not supported. The streamer used an unofficial Spotify Connect player (librespot), which Spotify no
longer gives audio ([librespot #1649](https://github.com/librespot-org/librespot/issues/1649)), so it
was removed, with the app's Spotify tab.

### Dropbox

In an app with no Dropbox key of its own (the published APK has none), **Dropbox** is grey and asks for one: type or
paste it and tap **ADD**. **GET A KEY** opens the [MUC WhatsApp group](https://chat.whatsapp.com/EmsiLjoN2JT2gDr2GzawxW);
ask there. The key stays in the app through updates, but not after an uninstall or on a new phone. To change
it, long-press Dropbox › **Remove Dropbox key** and add the new one; you sign in to Dropbox again. Library ›
**Dropbox › SIGN IN** (with **PRIVACY POLICY** below it) opens Dropbox's sign-in page; tap Allow. Each phone signs in to its own
Dropbox, and the streamer never gets the sign-in.

- Folders, then files the streamer can play (FLAC, WAV, AIFF, M4A, MP3, Ogg, DSF/DFF). Names are file
  names; `cover.jpg` or `folder.jpg` is a folder's picture.
- Tap a track to play it and the rest of its folder. Folders with tracks have PLAY, NEXT, QUEUE;
  long-press a folder to play everything under it. Search finds files by name.
- Dropbox tracks are queued as links that last four hours. While the player is open, the app renews them.
  With the phone away, a Dropbox track that starts more than about four hours after it was queued or last
  renewed won't play.
- Long-press the Dropbox row to sign out, or (for a key you added) to **Remove Dropbox key**.
- "This Dropbox key no longer works. Ask for a new one." means the Dropbox app behind the key is gone;
  remove the key and add a new one.

### Queue

<p><img src="assets/app/10-queue.webp" width="240" alt="Queue"></p>

Tap a track to jump to it; long-press to **Remove**. **CLEAR** empties the queue.

## Web settings

Manage the streamer from a browser at `https://<streamer>.local`.

**Sign in a browser (the usual way):**

1. Open `https://<streamer>.local`. The browser warns that the connection isn't private, because the
   streamer makes its own certificate; continue to the site. (To stop the warning, download **Root
   certificate** from the sign-in page and trust it for websites.)
2. Click **Request access**.
3. Open the streamer in the app, or the web settings in a browser that is already signed in. A **Browser
   sign-in** box shows a 6-digit PIN, the browser's name and its address. No phone at hand:
   `sudo mucstream-pair --browser` on the streamer prints the PIN.
4. Type the PIN in the browser within 2 minutes and click **Sign in**.

**The first browser on a browser-first streamer:**

1. Unplug the streamer and plug it back in. Wait about a minute for it to start (a guess; a Pi 5 is quicker
   than a Pi 2).
2. Open `https://<streamer>.local`, continue past the warning, and click **Request access** within 3 minutes
   of power-on. You are in, with no PIN. If the page asks you to restart the streamer, the 3 minutes had passed.

This works only while no phone or browser is signed in. After that, every other browser signs in the usual
way: the PIN shows at the top of the web settings in each signed-in browser. Phones need a pairing code
(**Access** makes one). The factory reset PIN shows there too. A streamer set up for the app never lets a
browser in without a PIN. To change the Wi-Fi later you need the app (**WI-FI › CHANGE**) or SSH (`nmcli`);
the web settings only show it.

**Locked out**, in either mode (a lost phone, the browser's data was cleared, or you changed browser or phone).
If another paired phone or signed-in browser is at hand, it can let you back in with a code or PIN. If not:

1. Shut the streamer down (or unplug it), take out the SD card and put an empty file named `mucstreamer-signin`
   on its boot drive.
2. Put the SD card back and power on. The streamer unpairs every phone, signs every browser out and deletes
   the file.
3. Within 3 minutes, pair the first phone (App first-pairing mode: **Pair** on the streamer, see Pair a phone)
   or sign in the first browser (Browser first-pairing mode, above).

The browser stays signed in until it goes 30 days without opening the web settings; on a browser-first
streamer the last signed-in browser stays however long it goes unused. It is listed under
PHONES in the app (marked browser) and under **Access** in the web settings; **Remove** signs it out.

**Play music from the browser.** **Player** opens first: the cover, the track, its format (while playing,
what the sound card is sent), a position bar to drag, previous, play or pause, next, and the queue below.
A track with no cover, or paused for a minute, shows the record, as in the app.
Click a queued track to play it, **×** to take it out, **Clear** (twice) to empty the queue. **Music** lists
your libraries (the NAS); open folders down to an album. **Play**, **Next**
and **Queue** at the top of an album play it now, after the current track, or at the end. Click a track to
play the album from there, or **⋯** for Play next or Add to queue. The search box finds albums, artists and
tracks on the NAS. **Music › Anthology** has the streamer's Anthology, the same lists as in the
app, with the same tabs: **Albums**, **Tracks**, your own, and **+** for a new one. The heart on Player, beside an
album's buttons or under a track's **⋯** adds or removes; once you have tabs of your own, it asks which. Drag a row and
let go on a tab to move it there; to copy it, click twice and hold the second time, then drag. On a touch screen, hold the row
first, as in the app. **Edit** shows a handle to drag each by, **×** to take it out, and **Rename tab** and **Delete tab**
for your own. Dropbox albums and tracks are grey here: they play from the app.
**Music › Played Today** lists what has played since 3:30 in the morning, as in the app: drag a row to **Anthology** or a tab
of your own to move it there, or click twice and hold to copy it.
The streamer fetches lists and covers for the page, and plays from the NAS
itself; the browser never reaches the NAS. Not in the browser yet: Dropbox, moving music to another streamer,
and controls on a phone's lock screen.

Pages: **Player**, **Music**, **Status** (output format, software, temperature, power, storage, services),
**Library** (servers found and added; add a NAS),
**Device** (name, Wi-Fi country, time zone, [volume control](#volume-control)), **Network**, **Access** (paired phones and signed-in browsers, a code
to add a phone, certificates and their renewal, SSH keys), **System** (restart, shut down, logs, factory
reset).

**SSH** (Access page): paste a public key (one line, `ssh-ed25519 AAAA… you@computer`) and click **Add
key** to sign in as the streamer's login (`ssh login@name.local`, shown on the page). **Remove** drops a
key. After a factory reset, add your key here again.

## Sound

The streamer plays each file in its own format: no resampling, mixer, volume or ReplayGain processing in
its configuration. Now shows the format the sound card is sent.

### Volume control

Off unless you turn it on, for each streamer: **VOLUME CONTROL** on the status page in the app, or **Device ›
Volume control** in the web settings. While it is on, a volume slider shows under the play buttons, on **NOW** in the
app and on **Player** in the browser.

- **Off:** the player has no volume stage, so nothing scales the music. The amplifier sets the level.
- **On:** the streamer scales every sample to the level. 16-bit music is sent as 24-bit, even at 100.
- Switching restarts the player, which interrupts the music. If music is playing below 100 when you turn it off, it
  is paused first, because the next sound is at full level: turn the amplifier down, then press play.
