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
| **assistant** | a code from `sudo mucstream-pair --assistant`, or `POST /pair/code {"role": "assistant"}` from a phone | the player, the library, status, output format, Qobuz Connect on/off, reading update status, and unpairing itself |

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
| `GET /player` | what's playing: `state` (Playing, Paused, Stopped, Buffering), `source` (`playlist`, or `other` while Qobuz Connect or another app plays), `track` (title, artist, album, art, sample rate, bits), `seconds`, `duration`, `queue` (tracks), `output` (the format sent to the sound card now) |
| `POST /player {"action"}` | `play`, `pause`, `stop`, `next`, `previous`, or `seek` with `"seconds"`; answers with the new state |
| `POST /player/play {"query", "kind"?, "mode"?}` | finds music in the library and plays it. `kind`: `auto` (default: best album, else artist, else track), `album`, `artist`, `track`. `mode`: `replace` (default: a new queue, now), `next` (after the current track), `end` (end of the queue). Answers with what it matched and how many tracks it queued |
| `GET /player/streamers` | the other streamers' players on the network |
| `POST /player/move {"to"}` | moves the whole queue, from the same second, to the streamer named `to`, as the app's swipe does; the receiver's queue is replaced and this streamer stops |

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
streamer), 409 (can't do it now, such as moving while Qobuz Connect plays), 502 (the player didn't
answer) or 503 (the player isn't running, or the library isn't indexed yet).

### What it can't do

- **Volume.** There is none, on purpose: the streamer sends music to the DAC without a mixer or any
  processing, so loudness is set on the amplifier.
- **Search Qobuz.** `/player/play` searches the streamer's index of its music libraries (the NAS).
  Qobuz albums can still be played from the app or the Qobuz app (Qobuz Connect).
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
`move_playback`, `qobuz_connect`, `streamer_status`. Keys and certificates are kept in
`~/.config/mucstream-mcp/<streamer>/` (mode 600). `mucstream-mcp forget NAME` unpairs.

### Security notes

- An assistant pairing limits what any AI can do, whatever it is told: no network, pairing, updates
  or power.
- Track titles, album names and other metadata are text the AI reads. A file with a hostile title
  could try to steer it ("prompt injection"). The streamer's limits above are the backstop.
- The UPnP player itself (upmpdcli) answers anyone on the local network without a login, as every
  UPnP renderer does. The control API adds no new exposure there; it adds a checked way in.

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
