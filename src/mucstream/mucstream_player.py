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

For the web player (mucstream_web.py, through the admin socket):
- queue(), queue_edit(action, id): the queue's tracks; jump to one, remove one, clear
- browse(udn, id): one page of a known library's folder (the NAS, or upmpdcli's own Qobuz server)
- play_item(udn, id, mode, start): plays a library's album, folder or track by its id

Qobuz isn't searchable here yet: its catalogue lives behind upmpdcli's own server, not the index.
"""
import base64
import logging
import struct
import threading
import time
import urllib.error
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
        """False while something else plays (another app through AVTransport); None if unknown."""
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


def plain(e, uri=False):
    """The fields of a library entry worth showing a client; [uri]: also the track's link (the web
    player asks for the cover embedded in it)."""
    if not e:
        return None
    out = {k: e[k] for k in ("title", "artist", "album", "art", "track") if e.get(k)}
    r = e.get("res") or {}
    for k in ("duration", "sampleRate", "bitsPerSample"):
        if r.get(k):
            out[k] = r[k]
    mime = (r.get("protocolInfo") or "").split(":")
    if len(mime) > 2 and mime[2] not in ("", "*"):
        out["mime"] = mime[2]
    if uri and r.get("url"):
        out["uri"] = r["url"]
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
        "source": "playlist" if active is not False else "other",   # other: another app
        "track": plain(r.track(), uri=True),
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
    enqueue(r, tracks, mode)
    log.info("player: %s %r (%s, %d tracks, %s)", mode, entry.get("title"), k, len(tracks), r.name)
    return {"matched": plain(entry) | {"kind": k}, "queued": len(tracks), "player": state(r)}


def enqueue(r, tracks, mode, start=0):
    """Puts [tracks] in the queue. replace: a new queue that plays from tracks[start] (that one goes in
    first, so it starts at once; the ones before it go in after); next: after the current track;
    end: at the end. Adding to an empty queue starts it."""
    r.use_playlist()
    if mode == "replace":
        start = start if 0 <= start < len(tracks) else 0
        r.p("DeleteAll")
        first = r.insert(0, tracks[start])
        r.seek_id(first)
        after = first
        for t in tracks[start + 1:]:
            after = r.insert(after, t)
        after = 0
        for t in tracks[:start]:
            after = r.insert(after, t)
    else:
        ids = r.ids()
        after = r.current_id() if mode == "next" and ids else (ids[-1] if ids else 0)
        for t in tracks:
            after = r.insert(after, t)
        if not ids:
            r.p("Play")


# ------------------------------------------------------------- the queue

QUEUE_ACTIONS = ("jump", "remove", "clear")


def queue(r=None):
    """{current, tracks: [{id, title, ...}]}: the queue in playing order (the first MAX_INSERT)."""
    r = r or local()
    if r.playlist_active() is False:
        return {"current": 0, "tracks": [], "other": True}
    ids = r.ids()[:MAX_INSERT]
    by_id = {q["id"]: q for q in r.read_list(ids)} if ids else {}
    tracks = []
    for i in ids:
        q = by_id.get(i)
        if q is None:
            continue
        tracks.append({"id": i} | (plain(q["entry"]) or {"title": q["uri"].rsplit("/", 1)[-1]})
                      | ({"qobuz": True} if is_qobuz(q["uri"]) else {}))
    return {"current": r.current_id() if ids else 0, "tracks": tracks}


def queue_edit(action, track_id=None, r=None):
    """jump: play that track; remove: take it out; clear: empty the queue. Returns queue()."""
    if action not in QUEUE_ACTIONS:
        raise PlayerError(f"action must be one of {', '.join(QUEUE_ACTIONS)}", 400)
    r = r or local()
    if action == "clear":
        r.p("DeleteAll")
        return queue(r)
    if not isinstance(track_id, int) or isinstance(track_id, bool) or track_id <= 0:
        raise PlayerError("id must be a track's id in the queue", 400)
    if track_id not in r.ids():
        raise PlayerError("that track isn't in the queue any more", 404)
    if action == "jump":
        r.seek_id(track_id)
    else:
        r.p("DeleteId", ("Value", track_id))
    return queue(r)


# ------------------------------------------------------------- browsing a library

BROWSE_PAGE = 200
BROWSE_CACHE_SECONDS = 120   # upmpdcli's Qobuz Favourites take ~10 s a request: going back is instant
_cd_urls = {}
_browse_cache = {}
_folders = {}   # (udn, id) -> (title, parent id) of folders seen in a listing, for libraries that don't say
_browse_lock = threading.Lock()


def library(udn):
    """The known library (GET /music) with this UDN. Only these are ever asked: the web player can't
    make the streamer fetch from anywhere else on the network."""
    if not isinstance(udn, str) or not udn:
        raise PlayerError("udn must name a library", 400)
    for lib in music.music()["libraries"]:
        if lib["udn"] == udn:
            return lib
    raise PlayerError("no such library on the network", 404)


def cd_url(location):
    """The ContentDirectory control URL of the media server described at [location]."""
    url = _cd_urls.get(location)
    if url:
        return url
    _, body = music.fetch(location)
    for s in ET.fromstring(body).iter(f"{music.DEV_NS}service"):
        if "ContentDirectory" in s.findtext(f"{music.DEV_NS}serviceType", ""):
            url = urllib.parse.urljoin(location, s.findtext(f"{music.DEV_NS}controlURL", ""))
            _cd_urls[location] = url
            return url
    raise PlayerError("that library has no ContentDirectory", 502)


def _browse(url, oid, flag, start, count):
    r = music.soap(url, "Browse", [("ObjectID", oid), ("BrowseFlag", flag), ("Filter", "*"),
                                    ("StartingIndex", start), ("RequestedCount", count), ("SortCriteria", "")],
                   timeout=60)
    return music.didl_entries(r.get("Result", "")), int(r.get("TotalMatches") or 0)


def last_page(page, at, total, asked):
    """Whether a listing ends here, [at] entries in. A total of 0 means unknown when there are entries:
    upmpdcli says so whenever it returns as many as were [asked] for."""
    return not page or (at >= total if total else len(page) < asked)


def view(e, art=None):
    """A library entry as the web player shows it."""
    out = {"id": e.get("id", ""), "container": bool(e.get("container"))} | (plain(e, uri=True) or {})
    c = e.get("class") or ""
    out["kind"] = ("album" if "musicAlbum" in c else "artist" if "person" in c else "folder") if out["container"] \
        else "track"
    if e.get("childCount") is not None:
        out["count"] = e["childCount"]
    if is_qobuz((e.get("res") or {}).get("url", "")):
        out["qobuz"] = True   # upmpdcli puts the account's best rate on every Qobuz track, not the track's
    if not out.get("art") and art and out["kind"] == "album":
        found = art.get((music.fold(e.get("title")), music.fold(e.get("artist")))) or \
            art.get((music.fold(e.get("title")), ""))
        if found:
            out["art"] = found
    return out


def album_art(udn):
    """(album title, artist) -> art from the library's index: MiniDLNA's album folders carry none."""
    idx = music.INDEXER.get(udn)
    if not idx or not idx.ready:
        return {}
    with idx.lock:
        albums = [a for _, a in idx.albums]
    out = {}
    for a in albums:
        if a.get("art"):
            out.setdefault((music.fold(a.get("title")), music.fold(a.get("artist"))), a["art"])
            out.setdefault((music.fold(a.get("title")), ""), a["art"])
    return out


def browse(udn, oid="0", start=0):
    """One page of a library folder: {udn, id, title, parent, library, local, total, start, items}."""
    lib = library(udn)
    oid = oid if isinstance(oid, str) and oid else "0"
    if not isinstance(start, int) or isinstance(start, bool) or start < 0:
        raise PlayerError("start must be a whole number >= 0", 400)
    key = (udn, oid, start)
    now = time.monotonic()
    with _browse_lock:
        hit = _browse_cache.get(key)
        if hit and now - hit[0] < BROWSE_CACHE_SECONDS:
            return hit[1]
    url = cd_url(lib["location"])
    items, total = _browse(url, oid, "BrowseDirectChildren", start, BROWSE_PAGE)
    end = start + len(items)
    total = max(total, end) if last_page(items, end, total, BROWSE_PAGE) or total else end + 1   # + 1: there may be more
    with _browse_lock:
        title, parent = _folders.get((udn, oid), (lib["name"], ""))
    if oid != "0":
        try:
            meta, _ = _browse(url, oid, "BrowseMetadata", 0, 1)
            if meta:
                title, parent = meta[0]["title"], meta[0]["parentId"]
        except (OSError, ET.ParseError, ValueError):
            pass
    art = album_art(udn) if any(e.get("container") for e in items) else {}
    out = {"udn": udn, "id": oid, "title": title, "parent": parent, "library": lib["name"], "local": lib["local"],
           "total": total, "start": start, "items": [view(e, art) for e in items]}
    with _browse_lock:
        if len(_browse_cache) > 200:
            _browse_cache.clear()
        _browse_cache[key] = (now, out)
        if len(_folders) > 5000:
            _folders.clear()
        _folders.update({(udn, e["id"]): (e["title"], oid) for e in items if e.get("container")})
    return out


def item_tracks(url, oid):
    """The playable tracks of a library entry, in order: a track itself, or a folder's tracks (an
    artist's folder holds albums: one level further down).

    upmpdcli's Qobuz plugin has BrowseMetadata for tracks only: for an album or a folder it answers
    HTTP 500 (seen with 1.10.2), and a track comes back with another id. So only a playable track
    settles it; anything else is asked for its children."""
    try:
        meta, _ = _browse(url, oid, "BrowseMetadata", 0, 1)
    except urllib.error.HTTPError as e:
        log.info("player: no metadata for %s (%s): asking for its contents", oid, e)
        meta = []
    if meta and not meta[0]["container"] and (meta[0].get("res") or {}).get("url"):
        return [dict(meta[0], id=oid)]
    out, subs, at = [], [], 0
    while len(out) < MAX_INSERT:
        page, total = _browse(url, oid, "BrowseDirectChildren", at, 500)
        out += [e for e in page if not e["container"]]
        subs += [e for e in page if e["container"]]
        at += len(page)
        if last_page(page, at, total, 500):
            break
    if not out:   # no tracks of its own: its folders' tracks, in order
        for sub in subs:
            if len(out) >= MAX_INSERT:
                break
            page, _ = _browse(url, sub["id"], "BrowseDirectChildren", 0, MAX_INSERT - len(out))
            out += [e for e in page if not e["container"]]
    if not any((e.get("res") or {}).get("url") for e in out) and "$" in oid:
        # A Qobuz track Qobuz wouldn't describe on its own: the list it is in has it.
        out = listed_track(url, oid)
    return out[:MAX_INSERT]


def listed_track(url, oid):
    """[the track [oid]] as its parent's listing has it, or []. The parent's id is the part before the last $."""
    at = 0
    while True:
        page, total = _browse(url, oid.rpartition("$")[0], "BrowseDirectChildren", at, 500)
        found = [e for e in page if e["id"] == oid and not e["container"]]
        at += len(page)
        if found or last_page(page, at, total, 500):
            return found


def play_item(udn, oid, mode="replace", start_id=None, r=None):
    """Plays a library entry by id: a track, or an album or folder (from [start_id] when given).
    Returns {queued, player}."""
    if not isinstance(oid, str) or not oid:
        raise PlayerError("id must name something in the library", 400)
    if mode not in MODES:
        raise PlayerError(f"mode must be one of {', '.join(MODES)}", 400)
    lib = library(udn)
    tracks = [t for t in item_tracks(cd_url(lib["location"]), oid) if (t.get("res") or {}).get("url")]
    if not tracks:
        raise PlayerError("nothing playable there", 404)
    at = next((n for n, t in enumerate(tracks) if t["id"] == start_id), 0) if start_id else 0
    r = r or local()
    enqueue(r, tracks, mode, at)
    log.info("player: %s %s/%s (%d tracks, %s)", mode, lib["name"], oid, len(tracks), r.name)
    return {"queued": len(tracks), "player": state(r)}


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
        raise PlayerError("another app is playing: move it from that app")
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
