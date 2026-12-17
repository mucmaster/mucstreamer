"""The player, for clients other than the app: GET/POST /player on the control service.

The app drives upmpdcli's OpenHome services itself over UPnP. An assistant (a voice
assistant or a local AI, see docs/developer-guide.md) shouldn't have to: here the
streamer does that work and answers in plain JSON.

- state(): what plays, where in the track, the queue length and the sound card's format
- control(action): play, pause, stop, next, previous, seek
- play(query, kind): finds an album, artist or track in the streamer's library index
  (mucstream_music.INDEXER: the NAS) and plays it, replacing the queue or adding to it
- streamers(): the other MUCstreamers' players on the network
- move(to): what plays here moves to another streamer, as the app's swipe does (Move.kt)

Qobuz isn't searchable here yet: its catalogue lives behind upmpdcli's own server, not the index.
"""
import base64
import logging
import struct
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET

import mucstream_music as music

log = logging.getLogger("mucstream-control")

OH = "urn:av-openhome-org:service:"
ACTIONS = ("play", "pause", "stop", "next", "previous", "seek")
KINDS = ("auto", "album", "artist", "track")
MODES = ("replace", "next", "end")
MAX_INSERT = 500   # the same cap as the app (Music.MAX_INSERT)
SEEK_TRIES = 3


class PlayerError(Exception):
    """A request the player can't carry out; `status` is the HTTP code to answer with."""

    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------- OpenHome

class Renderer:
    """One upmpdcli player: its OpenHome Playlist, Time, Info and Product services."""

    def __init__(self, location):
        self.location = location
        _, body = music.fetch(location)
        root = ET.fromstring(body)
        dev = root.find(f"{music.DEV_NS}device")
        self.name = (dev.findtext(f"{music.DEV_NS}friendlyName", "") if dev is not None else "").strip()
        self.services = {}
        for s in root.iter(f"{music.DEV_NS}service"):
            stype = s.findtext(f"{music.DEV_NS}serviceType", "")
            if stype.startswith(OH):
                short = stype[len(OH):].split(":")[0]
                self.services[short] = (stype, urllib.parse.urljoin(location, s.findtext(f"{music.DEV_NS}controlURL", "")))
        if "Playlist" not in self.services:
            raise PlayerError(f"{self.name or location} has no OpenHome Playlist", 503)
        self.host = urllib.parse.urlsplit(location).hostname or ""
        self._sources = None

    def call(self, service, action, args=(), timeout=10):
        if service not in self.services:
            return {}
        stype, url = self.services[service]
        return music.soap(url, action, list(args), timeout=timeout, service=stype)

    def p(self, action, *args, timeout=10):
        return self.call("Playlist", action, args, timeout=timeout)

    def transport(self):
        return self.p("TransportState").get("Value", "")

    def current_id(self):
        return int(self.p("Id").get("Value") or 0)

    def ids(self):
        return decode_ids(self.p("IdArray").get("Array", ""))

    def read_list(self, ids):
        out = []
        for i in range(0, len(ids), 40):
            out += track_list(self.p("ReadList", ("IdList", " ".join(str(x) for x in ids[i:i + 40]))).get("TrackList", ""))
        return out

    def time(self):
        r = self.call("Time", "Time")
        return {"seconds": int(r.get("Seconds") or 0), "duration": int(r.get("Duration") or 0)} if r else None

    def track(self):
        r = self.call("Info", "Track")
        if not r:
            return None
        found = safe_entries(r.get("Metadata", ""))
        if found:
            return found[0]
        uri = r.get("Uri", "")
        return {"title": uri.rsplit("/", 1)[-1]} if uri else None

    def playlist_active(self):
        """False while something else plays (Qobuz Connect through AVTransport); None if unknown."""
        if "Product" not in self.services:
            return None
        try:
            if self._sources is None:
                xml = self.call("Product", "SourceXml").get("Value", "")
                self._sources = [(s.findtext("Type") or "") for s in ET.fromstring(xml).iter("Source")] if xml else []
            index = int(self.call("Product", "SourceIndex").get("Value") or -1)
        except (OSError, ET.ParseError, ValueError):
            return None
        if 0 <= index < len(self._sources):
            return self._sources[index].lower() == "playlist"
        return None

    def use_playlist(self):
        if "Product" in self.services:
            try:
                self.call("Product", "SetSourceIndexByName", [("Value", "Playlist")])
            except OSError:
                pass

    def insert(self, after_id, entry):
        r = self.p("Insert", ("AfterId", after_id), ("Uri", entry["res"]["url"]), ("Metadata", didl_item(entry)))
        return int(r.get("NewId") or 0)

    def seek_id(self, track_id):
        self.use_playlist()
        self.p("SeekId", ("Value", track_id))


def decode_ids(b64):
    """OpenHome IdArray (base64 of big-endian uint32s) -> [int]."""
    if not b64 or not b64.strip():
        return []
    raw = base64.b64decode(b64)
    return list(struct.unpack(f">{len(raw) // 4}I", raw[:len(raw) // 4 * 4]))


def safe_entries(xml):
    try:
        return music.didl_entries(xml)
    except ET.ParseError:
        return []


def track_list(xml):
    """ReadList's TrackList -> [{id, uri, entry}]."""
    if not xml:
        return []
    out = []
    for e in ET.fromstring(xml).iter("Entry"):
        found = safe_entries(e.findtext("Metadata") or "")
        out.append({"id": int(e.findtext("Id") or 0), "uri": (e.findtext("Uri") or "").strip(),
                    "entry": found[0] if found else None})
    return out


def didl_item(e):
    """Metadata for one track as OpenHome Insert wants it (the app's Didl.item)."""
    x = music.xml_escape
    parts = ['<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
             'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">',
             f'<item id="{x(str(e.get("id", "")))}" parentID="{x(str(e.get("parentId", "")))}" restricted="1">',
             f'<dc:title>{x(e.get("title", ""))}</dc:title>']
    if e.get("artist"):
        parts.append(f'<upnp:artist>{x(e["artist"])}</upnp:artist><dc:creator>{x(e["artist"])}</dc:creator>')
    if e.get("album"):
        parts.append(f'<upnp:album>{x(e["album"])}</upnp:album>')
    if e.get("art"):
        parts.append(f'<upnp:albumArtURI>{x(e["art"])}</upnp:albumArtURI>')
    if e.get("track"):
        parts.append(f'<upnp:originalTrackNumber>{int(e["track"])}</upnp:originalTrackNumber>')
    parts.append(f'<upnp:class>{x(e.get("class") or "object.item.audioItem.musicTrack")}</upnp:class>')
    r = e.get("res") or {}
    if r.get("url"):
        attrs = f' protocolInfo="{x(r.get("protocolInfo") or "http-get:*:*:*")}"'
        if r.get("duration"):
            attrs += f' duration="{x(str(r["duration"]))}"'
        if r.get("sampleRate"):
            attrs += f' sampleFrequency="{int(r["sampleRate"])}"'
        if r.get("bitsPerSample"):
            attrs += f' bitsPerSample="{int(r["bitsPerSample"])}"'
        parts.append(f'<res{attrs}>{x(r["url"])}</res>')
    parts.append("</item></DIDL-Lite>")
    return "".join(parts)


def plain(e):
    """The fields of a library entry worth showing a client."""
    if not e:
        return None
    out = {k: e[k] for k in ("title", "artist", "album", "art", "track") if e.get(k)}
    r = e.get("res") or {}
    for k in ("duration", "sampleRate", "bitsPerSample"):
        if r.get(k):
            out[k] = r[k]
    return out


# ------------------------------------------------------------- this streamer

_renderers = {}
_renderer_lock = threading.Lock()


def renderer_at(location):
    with _renderer_lock:
        r = _renderers.get(location)
    if r is None:
        r = Renderer(location)
        with _renderer_lock:
            _renderers[location] = r
    return r


def local():
    found = music.music().get("renderer")
    if not found:
        raise PlayerError("the player (upmpdcli) isn't running", 503)
    return renderer_at(found["location"])


def state(r=None):
    """What GET /player returns."""
    r = r or local()
    t = r.time() or {}
    active = r.playlist_active()
    try:
        output = music.card_output()
    except Exception:   # best effort: the card may be changing hands
        output = {}
    return {
        "name": r.name,
        "state": r.transport() if active is not False else "Playing" if output else "Stopped",
        "source": "playlist" if active is not False else "other",   # other: Qobuz Connect or another app
        "track": plain(r.track()),
        "seconds": t.get("seconds", 0),
        "duration": t.get("duration", 0),
        "queue": len(r.ids()) if active is not False else 0,
        "output": output,
    }


def control(action, seconds=None, r=None):
    if action not in ACTIONS:
        raise PlayerError(f"action must be one of {', '.join(ACTIONS)}", 400)
    r = r or local()
    if action == "play":
        r.use_playlist()
        if not r.ids():
            raise PlayerError("the queue is empty: use /player/play with something to play")
        r.p("Play")
    elif action == "seek":
        if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds < 0:
            raise PlayerError("seek needs whole seconds >= 0", 400)
        r.p("SeekSecondAbsolute", ("Value", seconds))
    else:
        r.p(action.capitalize())
    return state(r)


# ------------------------------------------------------------- the library

def indexes():
    return [i for i in music.INDEXER.indexes.values() if i.ready]


def find(query, kind="auto"):
    """Best match for [query] in the indexed libraries: (kind, entry, index) or None.
    auto prefers an album, then an artist, then a track, by the order search ranks them."""
    if kind not in KINDS:
        raise PlayerError(f"kind must be one of {', '.join(KINDS)}", 400)
    order = ("album", "artist", "track") if kind == "auto" else (kind,)
    for idx in indexes():
        hits = idx.search(query)
        for k in order:
            if hits.get(k + "s"):
                return k, hits[k + "s"][0], idx
    return None


def tracks_for(kind, entry, idx):
    """The tracks to queue for a match, in playing order."""
    if kind == "track":
        return [entry]
    with idx.lock:
        everything = [e for _, e in idx.tracks]
    if kind == "artist":
        name = music.fold(entry["title"])
        out = [t for t in everything if music.fold(t.get("artist")) == name]
        return sorted(out, key=lambda t: (music.fold(t.get("album")), t.get("track") or 0))[:MAX_INSERT]
    # An album: browse the server's own container (all of it, in order), else match by title.
    try:
        out = [e for e in idx.browse_all(idx.control(), entry["id"], limit=MAX_INSERT) if not e["container"] and "res" in e]
    except (OSError, ET.ParseError, ValueError, KeyError) as e:
        log.info("browsing album %s failed (%s): matching by title", entry.get("title"), e)
        out = []
    if not out:
        title, artist = music.fold(entry["title"]), music.fold(entry.get("artist"))
        out = [t for t in everything if music.fold(t.get("album")) == title
               and (not artist or music.fold(t.get("artist")) == artist)]
        out.sort(key=lambda t: t.get("track") or 0)
    return out[:MAX_INSERT]


def play(query, kind="auto", mode="replace", r=None):
    """Finds [query] and plays it. replace: a new queue, playing now; next: after the current
    track; end: at the end of the queue. Returns {matched, kind, queued, player}."""
    if not isinstance(query, str) or not query.strip():
        raise PlayerError("query must be some text to search for", 400)
    if mode not in MODES:
        raise PlayerError(f"mode must be one of {', '.join(MODES)}", 400)
    if not indexes():
        raise PlayerError("no library is indexed yet", 503)
    hit = find(query, kind)
    if not hit:
        raise PlayerError(f"nothing in the library matches {query!r}", 404)
    k, entry, idx = hit
    tracks = [t for t in tracks_for(k, entry, idx) if (t.get("res") or {}).get("url")]
    if not tracks:
        raise PlayerError(f"{entry.get('title')!r} has no playable tracks", 404)
    r = r or local()
    r.use_playlist()
    if mode == "replace":
        r.p("DeleteAll")
        first = r.insert(0, tracks[0])
        r.seek_id(first)
        after = first
        for t in tracks[1:]:
            after = r.insert(after, t)
    else:
        ids = r.ids()
        after = r.current_id() if mode == "next" and ids else (ids[-1] if ids else 0)
        for t in tracks:
            after = r.insert(after, t)
        if not ids:
            r.p("Play")
    log.info("player: %s %r (%s, %d tracks, %s)", mode, entry.get("title"), k, len(tracks), r.name)
    return {"matched": plain(entry) | {"kind": k}, "queued": len(tracks), "player": state(r)}


# ------------------------------------------------------------- other streamers

def streamers():
    """[{name, location}] of the other MUCstreamers' players (upmpdcli with OpenHome) on the network."""
    mine = music.local_addresses()
    out, seen = [], set()
    for loc, sts in music.ssdp_search(music.OH_PLAYLIST, 2).items():
        if music.is_local(loc, mine):
            continue
        info = music.describe(loc)
        if not info or music.OH_PLAYLIST not in info["services"] or info["udn"] in seen:
            continue
        seen.add(info["udn"])
        out.append({"name": info["name"], "location": info["location"]})
    return sorted(out, key=lambda s: s["name"].lower())


def is_qobuz(uri):
    return urllib.parse.urlsplit(uri).path.startswith("/qobuz/")


def link_for(uri, host):
    """[uri] as the streamer at [host] should play it: a Qobuz link points at that streamer's own Qobuz
    server (same port everywhere), so it plays with its own sign-in. NAS and Dropbox links stay."""
    if not is_qobuz(uri):
        return uri
    u = urllib.parse.urlsplit(uri)
    h = f"[{host}]" if ":" in host and not host.startswith("[") else host
    netloc = h + (f":{u.port}" if u.port else "")
    return urllib.parse.urlunsplit((u.scheme, netloc, u.path, u.query, ""))


def entry_for(q, host):
    link = link_for(q["uri"], host)
    e = dict(q["entry"] or {"id": "", "parentId": "", "title": q["uri"].rsplit("/", 1)[-1],
                            "class": "object.item.audioItem.musicTrack"})
    e["res"] = dict(e.get("res") or {"protocolInfo": "http-get:*:*:*"}, url=link)
    return e


def seek_when_ready(target, at):
    """Seeks once mpd has the new track open: while it buffers, upmpdcli's seek times out (-911)."""
    for _ in range(100):   # up to ~20 s for the first second of playback
        try:
            t = target.time() or {}
            if t.get("seconds", 0) > 0 or target.transport() == "Paused":
                break
        except OSError:
            pass
        time.sleep(0.2)
    for _ in range(SEEK_TRIES):
        want = at()
        try:
            target.p("SeekSecondAbsolute", ("Value", want))
            return
        except OSError:
            pass
        time.sleep(1.5)
        try:
            now = (target.time() or {}).get("seconds")
        except OSError:
            continue
        if now is not None and abs(now - at()) <= 2:
            return


def move(to, r=None):
    """Moves this streamer's queue and place to the streamer named [to] (its whole queue; the
    receiver's is replaced; this one keeps its own, stopped). Returns once the receiver plays; the
    rest of the queue fills in behind it."""
    if not isinstance(to, str) or not to.strip():
        raise PlayerError("to must name a streamer", 400)
    r = r or local()
    if r.playlist_active() is False:
        raise PlayerError("Qobuz Connect or another app is playing: move it from that app")
    t0 = time.time()
    tm = r.time() or {}
    playing = r.transport() in ("Playing", "Buffering")
    current = r.current_id()
    ids = r.ids()
    by_id = {q["id"]: q for q in r.read_list(ids)}
    queue = [by_id[i] for i in ids if i in by_id][:MAX_INSERT]
    if not queue:
        raise PlayerError("nothing to move: the queue is empty")
    at = next((n for n, q in enumerate(queue) if q["id"] == current), 0)
    want = to.strip().lower()
    match = next((s for s in streamers() if s["name"].lower() in (want, want.removesuffix(".local"))), None)
    if not match:
        raise PlayerError(f"no streamer called {to!r} answered on the network", 404)
    target = renderer_at(match["location"])
    target.use_playlist()
    target.p("DeleteAll")
    start = target.insert(0, entry_for(queue[at], target.host))
    target.seek_id(start)
    if not playing:
        target.p("Pause")
    seconds = tm.get("seconds", 0)
    if seconds > 0:
        seek_when_ready(target, lambda: seconds + (round(time.time() - t0) if playing else 0))
    try:   # a seek that timed out can leave mpd stopped: make sure it plays
        if playing and target.transport() == "Stopped":
            target.seek_id(start)
    except OSError:
        pass
    if playing:
        try:
            r.p("Stop")   # only now: a moment of both rather than a gap
        except OSError:
            pass

    def fill():
        try:
            after = start
            for q in queue[at + 1:]:
                after = target.insert(after, entry_for(q, target.host))
            after = 0
            for q in queue[:at]:
                after = target.insert(after, entry_for(q, target.host))
        except (OSError, ET.ParseError, ValueError) as e:
            log.warning("move to %s: part of the queue didn't move: %s", target.name, e)
    threading.Thread(target=fill, daemon=True, name="move-fill").start()
    log.info("player: moved %d tracks to %s", len(queue), target.name)
    return {"to": target.name, "tracks": len(queue)}
