# MUCstreamer developer guide

For people who want to control a MUCstreamer from their own software: a voice assistant, a local AI,
a home-automation system or a script. To build and install the streamer itself, see
[BUILDING.md](../BUILDING.md); for how it works inside, see the [README](../README.md).

Everything here stays on your local network. The streamer has no cloud service and opens no port to
the internet.

## The control API

Every streamer runs `mucstream-control`, which serves a JSON API over **HTTPS on port 47120**. It
announces itself by mDNS as `_mucstream._tcp`, so `avahi-browse -r _mucstream._tcp` (or any mDNS
browser) lists the streamers on the network.

The full reference is the OpenAPI description, [control-api.yaml](control-api.yaml). Most tools
that understand OpenAPI can generate a client, or tools for an AI, from it.

### Trust: mutual TLS

Each streamer is its own small certificate authority. Every request except `POST /pair` must
present a **client certificate issued by that streamer**, and a client should trust the streamer
by the CA certificate it received when pairing, not by its hostname (the streamer may be reached
by name or by address). There are no passwords or tokens.

### Clients: phones and assistants

A streamer has two kinds of paired client:

| Kind | Paired with | May use |
|---|---|---|
| **phone** | the app's Bluetooth setup, a code from a paired phone, or `sudo mucstream-pair` | everything |
| **assistant** | a code from `sudo mucstream-pair --assistant`, or `POST /pair/code {"role": "assistant"}` from a phone | the player, the library, status, output format, reading update status, and unpairing itself |

An assistant gets **403** for everything else: Wi-Fi, pairing other clients, the paired list,
updates, service restarts, shutdown and reboot. The streamer enforces this; it doesn't rely on the
assistant behaving. `GET /status` never shows an assistant the PINs of browsers waiting to sign in.
The operations an assistant may use are tagged `assistant` in [control-api.yaml](control-api.yaml)
(and listed in `ASSISTANT_ROUTES` in `src/mucstream/mucstream_control.py`).

Give an AI an assistant pairing, never a phone pairing.

### Pairing a client

1. On the streamer: `sudo mucstream-pair --assistant`. It prints a 6-digit code, good for
   5 minutes and one use (five wrong tries burn it).
2. Make a P-256 key pair and send its public key with the code:

   ```
   POST /pair   {"pubkey": "<base64 DER SubjectPublicKeyInfo>", "name": "Home AI", "code": "123456"}
   → 200 {"cert": "<base64 DER client certificate>", "ca": "<base64 DER of the streamer's CA>"}
   ```

   This one request has no client certificate, so it can't check the streamer yet; from the next
   request on, check the streamer against the CA it returned.
3. Use the certificate and key for every request after that.

`tools/mucstream-mcp pair` does all of this for you (below).

### Unpairing

- The client itself: `POST /unpair`.
- On the streamer: `sudo mucstream-pair --list` shows phones, assistants and browsers;
  `sudo mucstream-pair --revoke ID` removes one.
- In the app or the web settings, the paired list shows assistants with their kind.
- A client unused for 60 days is dropped automatically.

## The player API

The app drives the streamer's player (upmpdcli's OpenHome services) itself over UPnP. Other clients
don't have to: these endpoints do that work on the streamer and answer in plain JSON.

| Endpoint | |
|---|---|
| `GET /player` | what's playing: `state` (Playing, Paused, Stopped, Buffering), `source` (`playlist`, or `other` while another app plays), `track` (title, artist, album, art, sample rate, bits), `seconds`, `duration`, `queue` (tracks), `output` (the format sent to the sound card now) |
| `POST /player {"action"}` | `play`, `pause`, `stop`, `next`, `previous`, or `seek` with `"seconds"`; answers with the new state |
| `POST /player/play {"query", "kind"?, "mode"?}` | finds music in the library and plays it. `kind`: `auto` (default: best album, else artist, else track), `album`, `artist`, `track`. `mode`: `replace` (default: a new queue, now), `next` (after the current track), `end` (end of the queue). Answers with what it matched and how many tracks it queued |
| `GET /player/label` | for a paired phone (not an assistant): the record label the app shows in place of a missing cover: `lines`, each a list of `[text, colour or null, dot colour or null]`, and `phrases`, what the bits on it spell. `?idle=1`: in the colours of the purple label, for when there is nothing to play, with `song`, the `title`, `artist` and `album` to credit |
| `GET /player/streamers` | the other streamers' players on the network |
| `POST /player/move {"to"}` | moves the whole queue, from the same second, to the streamer named `to`, as the app's swipe does; the receiver's queue is replaced and this streamer stops |

The streamer's favorites, which the app and the web pages show as the **Anthology**, for a paired phone (not an assistant). Every answer is the whole list, in order:
`{"favorites": [{fav, kind, source, udn, available, ...}], "tabs": [{id, name, items: [...]}], "played": [...]}`, each entry with the
fields of a `/search` entry. `tabs` are lists the owner made, with entries like the favorites. `played` is Played Today: the tracks played since 3:30 in the morning, streamer time, the
latest first, each with `saved` (whether it is in one of the other lists). The streamer fills it in; `/favorites/send` and `/remove` take its
entries, and nothing can be added to it.

| Endpoint | |
|---|---|
| `GET /favorites` | the list. `kind`: `album` or `track`; `source`: `library` or `dropbox`; `available`: false while its library is off the network or no longer has it |
| `POST /favorites/add {"entry", "udn"?, "tab"?}` | adds an album or track, given as `/search` or a UPnP browse shows it, at the top of its kind, or of the tab with that id; `added` is its id. `udn`: its library (needed for an album) |
| `POST /favorites/move {"fav", "before"?}` | puts it just above another of its list (among the favorites, of its kind), or at the end |
| `POST /favorites/remove {"fav"}` | takes it out |
| `POST /favorites/send {"fav", "tab"?, "copy"?}` | moves it to the top of a tab, or without `tab` of the favorites; with `copy: true` it stays where it was too |
| `POST /favorites/tabs/add {"name"}` | makes a tab; `added` is its id |
| `POST /favorites/tabs/rename {"tab", "name"}` | renames it |
| `POST /favorites/tabs/remove {"tab"}` | deletes it, with its list |

Example with curl, after pairing (`cert.pem`, `key.pem`, `ca.pem` from `/pair`):

```sh
S="--cert cert.pem --key key.pem --cacert ca.pem"
curl $S https://quintet.local:47120/player
curl $S -d '{"action": "pause"}' https://quintet.local:47120/player
curl $S -d '{"query": "kind of blue"}' https://quintet.local:47120/player/play
curl $S -d '{"to": "triad"}' https://quintet.local:47120/player/move
```

(curl checks the certificate's name: use the streamer's `name.local`, which its certificate names.)

Errors come back as `{"error": "..."}` with 400 (a bad request), 404 (nothing matched, no such
streamer), 409 (can't do it now, such as moving while another app plays), 502 (the player didn't
answer) or 503 (the player isn't running, or the library isn't indexed yet).

### What it can't do

- **Volume.** Off by default, on purpose: the streamer then sends music to the DAC without a mixer or any
  processing, and loudness is set on the amplifier. The owner can turn a volume control on for a streamer; a
  phone sets it with `/volume`, an assistant can't.
- **Search beyond the NAS.** `/player/play` searches the streamer's index of its music libraries (the NAS).
- **Play on several streamers in sync.** A move is a hand-over, not a copy.

## Tools for an AI: mucstream-mcp

[`tools/mucstream-mcp`](../tools/mucstream-mcp) offers the streamers to an AI assistant as tools,
over MCP (the Model Context Protocol, an open standard that many AI apps use for tools). It runs on
the computer where the assistant runs, not on a streamer, and needs only Python 3 and, to pair,
python3-cryptography.

```sh
# on each streamer
sudo mucstream-pair --assistant
# on the assistant's computer
tools/mucstream-mcp pair quintet.local 123456 --name "Home AI"
tools/mucstream-mcp list
```

Then add it to the assistant's MCP settings as a stdio server whose command is the full path of
`mucstream-mcp`. In the common JSON format that is:

```json
{"mcpServers": {"mucstream": {"command": "/path/to/mucstream-mcp"}}}
```

(Each AI app has its own place for this; see its documentation.)

The tools: `list_streamers`, `now_playing`, `player_control`, `play_music`, `search_library`,
`move_playback`, `streamer_status`. Keys and certificates are kept in
`~/.config/mucstream-mcp/<streamer>/` (mode 600). `mucstream-mcp forget NAME` unpairs.

### Security notes

- An assistant pairing limits what any AI can do, whatever it is told: no network, pairing, updates
  or power.
- Track titles, album names and other metadata are text the AI reads. A file with a hostile title
  could try to steer it ("prompt injection"). The streamer's limits above are the backstop.
- The UPnP player itself (upmpdcli) answers anyone on the local network without a login, as every
  UPnP renderer does. The control API adds no new exposure there; it adds a checked way in.

## Dropbox in the app

How the Android app reaches a person's own Dropbox. The streamer takes no part except playing the links it
is given. Code: `android/.../Dropbox.kt` (key, sign-in, calls), `DropboxUi.kt` (screens), `StreamerStore.kt`
(storage).

### The App key

A Dropbox App key is the public ID of a Dropbox app (in the [App Console](https://www.dropbox.com/developers/apps):
scoped access, Full Dropbox, permissions `files.metadata.read` and `files.content.read`, redirect URI
`mucstream://dropbox-callback`). It is not a secret: the sign-in uses PKCE, so there is no App secret and the
app must never carry one. The app takes its key from, in order:

1. The build: `DROPBOX_APP_KEY` / `-PdropboxAppKey` (BUILDING.md). With one, the app never asks and there is
   nothing to remove. The APK published on the Releases has none.
2. A key typed into the app: with no build key, **Dropbox** shows grey in the Library and opening it asks for
   the key (field, **ADD**; **GET A KEY** opens `GET_A_KEY`, the MUC WhatsApp group). The text is trimmed and
   lower-cased and must be 10 to 32 letters `a-z` and digits (`DbKey.valid`); anything else is refused with
   "That isn't a Dropbox key". It is stored in the app's private preferences (`db-key`), which survive app
   updates signed with the same key but not an uninstall, clearing the app's data, or a new phone (the app's
   data is excluded from backup and device transfer).

Long-press **Dropbox › Remove Dropbox key** deletes a typed key (only when there is no build key). Adding or
removing a key first signs out (below), because a Dropbox sign-in belongs to one Dropbox app.

### Sign-in (OAuth 2 with PKCE)

1. **SIGN IN** makes a random verifier (48 characters) and state (16), keeps them encrypted on the phone
   (`db-pending`), and opens in a Custom Tab
   `https://www.dropbox.com/oauth2/authorize?client_id=KEY&response_type=code&redirect_uri=mucstream://dropbox-callback&code_challenge_method=S256&code_challenge=…&state=…&token_access_type=offline&scope=files.metadata.read files.content.read`.
2. Dropbox returns to `mucstream://dropbox-callback?code=…&state=…`. The app accepts it only if the state
   matches the pending one and the sign-in started less than 15 minutes ago; the pending entry is used once.
3. The app POSTs `grant_type=authorization_code`, the code, the redirect URI, `client_id=KEY` and the verifier
   to `https://api.dropboxapi.com/oauth2/token`. The refresh token it gets back is stored encrypted with an
   Android keystore key (`db-refresh`, like the saved Wi-Fi passwords) and never leaves the phone. The
   short-lived access token (Dropbox: 4 hours) is kept in memory only and renewed with
   `grant_type=refresh_token` and `client_id=KEY`.

### Calls and what the streamer gets

The app calls `files/list_folder` (+ `/continue`), `files/search_v2` and `files/get_temporary_link` on
`https://api.dropboxapi.com/2/`. For each track it puts in a streamer's queue it asks for a temporary link to
that one file (Dropbox: valid 4 hours); mpd fetches the file straight from Dropbox. The app reuses a link for
an hour and, while the player is open, renews queued ones older than three hours. The streamer never gets the
App key, the refresh token or the access token.

### Sign-out and failures

- **Sign out** (long-press Dropbox) forgets the refresh token and pending sign-in, clears cached folders and
  links, and asks Dropbox to revoke the token (`auth/token/revoke`).
- A refresh answered with `invalid_grant` (the person removed MUCstreamer from Dropbox's Connected apps)
  shows "Signed out of Dropbox".
- A refresh answered with `invalid_client` shows "This Dropbox key no longer works. Ask for a new one." (for
  a typed key). Expected when the Dropbox app behind the key is deleted or disabled; not yet seen in a test.

### Limits

Everyone who signs in with a key links their Dropbox to that key's Dropbox app. A Dropbox app in
development status allows 500 users and needs Dropbox's production approval once 50 have linked
(BUILDING.md). Anyone holding a key can pass it on, and it can't be withdrawn from one person: the only
way to cut people off is to disable the Dropbox app, which cuts off everyone using that key.

## Developing

- Code: `src/mucstream/mucstream_control.py` (the API and pairing), `mucstream_player.py` (the player
  endpoints), `mucstream_ca.py` (certificates and client kinds), `mucstream_music.py` (UPnP discovery
  and the library index).
- Tests: `python3 -m unittest discover -s tests`. `tests/test_assistant.py` runs the real control
  server with a throwaway CA, pairs `mucstream-mcp` as an assistant and talks MCP to it;
  `tests/test_player.py` covers the player with a fake renderer.
- When you add an endpoint, add it to [control-api.yaml](control-api.yaml) (a test checks every route
  is there) and decide whether assistants may use it (`ASSISTANT_ROUTES`; the test checks the
  `assistant` tags match).
