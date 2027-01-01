"""This streamer's favorites: albums and tracks, whatever they come from (the NAS, Dropbox).

One list per streamer, shared by every phone and browser signed in to it, in the order its owner
put it. The app reads and edits it at /favorites on the control service, the web player through
the admin socket.

The app and the web pages call it the Anthology; the file and the API keep the first name, favorites.

Beside the favorites the owner can make tabs, lists with a name ("Mood music"): {id, name, items}.
A tab's albums and tracks are entries like the favorites, in one order. An entry's id ("fav") is
unique across them all, so it can be taken out, moved or played without saying where it is.

Played Today is a third kind of list: every track that has played here since 3:30 this morning, the latest
first, filled in by the streamer itself (mucstream_played.py). Its entries can be moved or copied to the
favorites and the tabs, never the other way; it starts again empty at 3:30, in the streamer's time zone, so
that a late evening stays in one list.

An entry is what the library said about it (mucstream_music.didl_entries), so it can be shown and
played without asking the library again, plus:
    fav        its id
    kind       "album" or "track"
    source     "library" (a media server), "dropbox", or an add-on's key (mucstream_ext)
    udn        the library it is in ("" for Dropbox)
    available  false while its library is off the network, or no longer has it (added when read)

Reading the list brings entries up to date, without writing anything:
- An add-on's links point at this streamer's own server for it, at its address now.
- A NAS gives everything new ids when it rebuilds its database: an entry whose id no longer fits is
  found again in the library index by its title, artist and album.
- Dropbox: only the file's or folder's path and name are kept, never a link or a sign-in. It plays
  from a phone signed in to that Dropbox; the streamer can't fetch it by itself.

Files: /var/lib/mucstream/favorites.json and, for Played Today, played.json beside it (root only, written
only when a list changes). A factory reset empties that directory.
"""
import datetime
import json
import logging
import os
import secrets
import threading
import time
import urllib.parse

import mucstream_music as music
import mucstream_player as player

log = logging.getLogger("mucstream-control")

FILE = os.path.join(os.environ.get("MUCSTREAM_STATE_DIR", "/var/lib/mucstream"), "favorites.json")
FORMAT = 1
MAX = player.MAX_INSERT   # of each kind, so the whole list of tracks fits in the queue
MAX_TABS = 20
MAX_NAME = 40
KINDS = ("album", "track")
DROPBOX = "dropbox:"      # the app's ids for Dropbox files (Dropbox.kt)
VIEW_SECONDS = 30         # how long a brought-up-to-date list is reused (the web player asks every 2 s)

PLAYED = "Played Today"
DAY_STARTS = datetime.timedelta(hours=3, minutes=30)

_lock = threading.RLock()
_items = None             # what is saved, {favorites, tabs}; None until read
_played = None            # {day: "2026-12-23", items}: what played that day; None until read
_view = (0.0, None)       # (monotonic time, the same as shown)


# ------------------------------------------------------------- the file

def _load():
    global _items
    if _items is None:
        def entries(items):
            return [e for e in items if e.get("kind") in KINDS and e.get("fav")]
        try:
            with open(FILE) as f:
                saved = json.load(f)
            _items = {"favorites": entries(saved["favorites"]),
                      "tabs": [{"id": t["id"], "name": t["name"], "items": entries(t["items"])}
                               for t in saved.get("tabs", [])]}
        except FileNotFoundError:
            _items = {"favorites": [], "tabs": []}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("favorites unreadable (%s): kept as %s.bad", e, FILE)
            try:
                os.replace(FILE, FILE + ".bad")
            except OSError:
                pass
            _items = {"favorites": [], "tabs": []}
    return _items


def _copy():
    """What is saved, to edit and hand to _save."""
    saved = _load()
    return {"favorites": list(saved["favorites"]), "tabs": [dict(t, items=list(t["items"])) for t in saved["tabs"]]}


def _lists(data):
    """Every list in [data]: the favorites, then each tab."""
    return [data["favorites"]] + [t["items"] for t in data["tabs"]]


def _tab(data, tab):
    t = next((t for t in data["tabs"] if t["id"] == tab), None)
    if t is None:
        raise player.PlayerError("that tab isn't there any more", 404)
    return t


def _write(path, data):
    """Temp file, fsync, rename: a power cut leaves the last good list."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"format": FORMAT, **data}, f, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _save(items):
    global _items, _view
    _write(FILE, items)
    _items, _view = items, (0.0, None)


# ------------------------------------------------------------- Played Today

def _played_file():
    return os.path.join(os.path.dirname(FILE), "played.json")


def today(ahead=0):
    """The day it is for Played Today (until DAY_STARTS, still yesterday's date), or [ahead] days from it."""
    time.tzset()   # the time zone may have been changed in the settings since this service started
    return (datetime.datetime.now() - DAY_STARTS + datetime.timedelta(days=ahead)).date().isoformat()


def _todays():
    """The entries of Played Today: none once the day is over."""
    global _played, _view
    if _played is None:
        try:
            with open(_played_file()) as f:
                saved = json.load(f)
            _played = {"day": str(saved["day"]), "items": [e for e in saved["items"] if e.get("kind") == "track" and e.get("fav")]}
        except FileNotFoundError:
            _played = {"day": today(), "items": []}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("what played today is unreadable (%s): starting again", e)
            _played = {"day": today(), "items": []}
    # A Pi without a clock can start a little in the past, until it has the time from the network:
    # a list dated tomorrow is then today's.
    if _played["day"] not in (today(), today(1)):
        _played, _view = {"day": today(), "items": []}, (0.0, None)
    return _played["items"]


def _save_played(items):
    global _played, _view
    new = dict(_played, items=items)
    _write(_played_file(), new)
    _played, _view = new, (0.0, None)


def day_left():
    """Seconds until Played Today starts again."""
    time.tzset()
    at = datetime.datetime.now() - DAY_STARTS
    return (datetime.datetime.combine(at.date() + datetime.timedelta(days=1), datetime.time()) - at).total_seconds()


def played(entry):
    """Puts a track that has started to play at the top of Played Today; one already there moves up."""
    new = clean(entry)
    if new["kind"] != "track":
        return
    with _lock:
        items = _todays()
        same = set(keys(new))
        old = next((f for f in items if same & set(keys(f))), None)
        if old and old is items[0]:
            return
        _save_played([dict(new, fav=old["fav"] if old else secrets.token_hex(6))] + [f for f in items if f is not old][:MAX - 1])


# ------------------------------------------------------------- entries

def _text(v, n=500):
    return v.strip()[:n] if isinstance(v, str) else ""


def _netloc(url):
    try:
        return urllib.parse.urlsplit(url).netloc
    except ValueError:
        return ""


def _http(url):
    url = _text(url, 2000)
    return url if url.startswith(("http://", "https://")) and _netloc(url) else ""


def clean(entry, udn=""):
    """The favorite for a library entry as a client sends it: known fields only. Raises PlayerError."""
    if not isinstance(entry, dict):
        raise player.PlayerError("entry must be an album or a track", 400)
    kind = "album" if entry.get("container") else "track"
    out = {"kind": kind, "container": kind == "album", "id": _text(entry.get("id"), 2000),
           "parentId": _text(entry.get("parentId"), 2000), "title": _text(entry.get("title")),
           "class": _text(entry.get("class"), 100)
           or ("object.container.album.musicAlbum" if kind == "album" else "object.item.audioItem.musicTrack")}
    if not out["title"]:
        raise player.PlayerError("entry has no title", 400)
    for k in ("artist", "album"):
        if _text(entry.get(k)):
            out[k] = _text(entry[k])
    if _http(entry.get("art")):
        out["art"] = _http(entry["art"])
    if isinstance(entry.get("track"), int):
        out["track"] = entry["track"]
    res = entry.get("res") if isinstance(entry.get("res"), dict) else {}
    if kind == "track":
        out["res"] = {"url": _http(res.get("url")), "protocolInfo": _text(res.get("protocolInfo"), 200) or "http-get:*:*:*"}
        if _text(res.get("duration"), 20):
            out["res"]["duration"] = _text(res["duration"], 20)
        for k in ("sampleRate", "bitsPerSample", "bitrate"):
            if isinstance(res.get(k), int):
                out["res"][k] = res[k]
    if out["id"].startswith(DROPBOX):
        out.update(source="dropbox", udn="")
        out.pop("art", None)          # a temporary link
        if kind == "track":
            out["res"]["url"] = ""    # so is this one
        return out
    url = out["res"]["url"] if kind == "track" else ""
    if kind == "track" and not url:
        raise player.PlayerError("that track has no link to play", 400)
    if kind == "album" and not (out["id"] and udn):
        raise player.PlayerError("that album isn't in a library", 400)
    out["source"] = music.ext.key() if music.ext.owns_link(url) or music.ext.owns_id(out["id"]) else "library"
    out["udn"] = _text(udn, 200) or next(
        (lib["udn"] for lib in music.music()["libraries"] if url and _netloc(lib["location"]) == _netloc(url)), "")
    return out


def _link(url):
    """What makes a track's link the same track: an add-on's link without the streamer's address."""
    if not music.ext.owns_link(url):
        return url
    u = urllib.parse.urlsplit(url)
    return u.path + "?" + u.query


def keys(e):
    """What an entry is recognised by: two entries that share a key are the same album or track. A NAS
    shows one album under several folders (by artist, by genre), so its albums also go by title and
    artist. The app does the same (Favorites.keys)."""
    if e["source"] == "dropbox":
        return [("dropbox", e["id"].lower())]
    if e["kind"] == "track":
        return [("track", _link(e["res"]["url"]))]
    if e["source"] != "library":   # an add-on's: several editions can share a title, so only the id counts
        return [(e["source"], e["id"])]
    out = [("album", e["udn"], e["id"])]
    if e.get("artist"):
        out.append(("album", e["udn"], e["title"], e["artist"]))
    return out


# ------------------------------------------------------------- reading

class _Catalogue:
    """Finds entries again in a library's index (mucstream_music.LibraryIndex)."""

    def __init__(self, idx):
        with idx.lock:
            self.tracks = [e for _, e in idx.tracks]
            self.albums = [e for _, e in idx.albums]
        self.by_url = {(e.get("res") or {}).get("url"): e for e in self.tracks}
        self.by_id = {e["id"]: e for e in self.albums}

    def track(self, f):
        e = self.by_url.get(f["res"]["url"])
        if e and e["title"] == f["title"]:
            return e
        want = (f["title"], f.get("artist"), f.get("album"))
        return next((e for e in self.tracks if (e["title"], e.get("artist"), e.get("album")) == want), None)

    def album(self, f):
        e = self.by_id.get(f["id"])
        if e and e["title"] == f["title"]:
            return e
        named = [e for e in self.albums if e["title"] == f["title"]]
        exact = [e for e in named if e.get("artist") == f.get("artist")]
        return exact[0] if exact else named[0] if len(named) == 1 else None


def _current(f, libs, catalogues):
    """[f] as it is now (see the module notes)."""
    f = dict(f, available=True)
    if f["source"] == "dropbox":
        return f
    lib = next((l for l in libs if l["udn"] == f["udn"]), None)
    if f["source"] != "library":   # an add-on's: gone while this streamer has no server for it
        lib = lib or next((l for l in libs if l["local"]), None)
        if lib is None:
            return dict(f, available=False)
        f["udn"] = lib["udn"]
        if f["kind"] == "track":
            host = urllib.parse.urlsplit(lib["location"]).hostname or ""
            f["res"] = dict(f["res"], url=player.link_for(f["res"]["url"], host))
        return f
    if lib is None:
        return dict(f, available=not f["udn"])   # no library known: just a link
    if f["udn"] not in catalogues:
        idx = music.INDEXER.get(f["udn"])
        catalogues[f["udn"]] = _Catalogue(idx) if idx and idx.ready else None
    cat = catalogues[f["udn"]]
    if cat is None:
        return f
    if f["kind"] == "track":
        found = cat.track(f)
        return dict(f, **{k: found[k] for k in ("id", "parentId", "art", "res") if found.get(k)}) if found \
            else dict(f, available=False)
    # An album folder the index doesn't list may still be there: opening it tells.
    found = cat.album(f)
    return dict(f, **{k: found[k] for k in ("id", "parentId", "art") if found.get(k)}) if found else f


def listing():
    """{favorites: [...], tabs: [{id, name, items: [...]}], played: [...]}, in order: what GET /favorites
    returns. An entry of played has "saved": whether it is in the favorites or a tab too."""
    global _view
    with _lock:
        played_now = _todays()   # first: a new day drops the view
        at, view = _view
        if view is None or time.monotonic() - at > VIEW_SECONDS:
            saved = _load()
            libs = music.music()["libraries"] \
                if any(f["source"] != "dropbox" for l in _lists(saved) + [played_now] for f in l) else []
            catalogues = {}
            def now(items):
                return [_current(f, libs, catalogues) for f in items]
            view = {"favorites": now(saved["favorites"]), "tabs": [dict(t, items=now(t["items"])) for t in saved["tabs"]]}
            known = {k for l in _lists(view) for f in l for k in keys(f)}
            view["played"] = [dict(f, saved=any(k in known for k in keys(f))) for f in now(played_now)]
            _view = (time.monotonic(), view)
        return dict(view)


def _known(items):
    return {k: f["fav"] for f in items for k in keys(f)}


def _anywhere():
    """As _known, for the favorites and every tab: what a heart shows."""
    known = {}
    for items in reversed(_lists(listing())):
        known.update(_known(items))
    return known


def mark(udn, items):
    """The web player's library rows (mucstream_player.view), each one that is in the
    favorites or a tab with its id there as "fav"."""
    known = _anywhere()
    if not known:
        return items
    out = []
    for i in items:
        fav = None
        if i.get("kind") in KINDS:
            try:
                e = clean(_from_view(i), udn)
                fav = next((known[k] for k in keys(e) if k in known), None)
            except player.PlayerError:
                pass
        out.append(dict(i, fav=fav) if fav else i)
    return out


def playing(track):
    """The id, in the favorites or a tab, of the track that is playing (mucstream_player.state's), or None."""
    uri = (track or {}).get("uri", "")
    if not uri:
        return None
    known = _anywhere()
    if (urllib.parse.urlsplit(uri).hostname or "").endswith(".dropboxusercontent.com"):
        entry = player.local().track() or {}   # its link is temporary: go by the path in its id
        return known.get(("dropbox", entry.get("id", "").lower()))
    return known.get(("track", _link(uri)))


# ------------------------------------------------------------- editing

def add(entry, udn="", tab=None):
    """Puts an album or track at the top of the favorites, or of a tab; one already there stays where it
    is. Returns the lists with its id as "added"."""
    new = clean(entry, udn)
    with _lock:
        data = _copy()
        items = _tab(data, tab)["items"] if tab else data["favorites"]
        now = listing()
        known = _known(items) | _known(_tab(now, tab)["items"] if tab else now["favorites"])
        if any(k in known for k in keys(new)):
            return dict(now, added=next(known[k] for k in keys(new) if k in known))
        if sum(f["kind"] == new["kind"] for f in items) >= MAX:
            raise player.PlayerError(f"the list is full ({MAX} {new['kind']}s)")
        fav = secrets.token_hex(6)
        items.insert(0, dict(new, fav=fav))
        _save(data)
        return dict(listing(), added=fav)


def _from_view(item):
    """A row of the web player (mucstream_player.view) as a library entry."""
    return {"container": item.get("kind") == "album", "res": {
        "url": item.get("uri"), "protocolInfo": f"http-get:*:{item.get('mime') or '*'}:*",
        **{k: item[k] for k in ("duration", "sampleRate", "bitsPerSample") if k in item}},
        **{k: item[k] for k in ("id", "title", "artist", "album", "art", "track") if k in item}}


def _asked(a):
    """(entry, library) for what the web player's heart is on: {playing: true}, {fav} an entry of one of
    these lists, or {udn, item} a row of a library. A row's link must lead to the library it says it is in: a browser
    can't make the streamer fetch from anywhere else on the network (as mucstream_player.library)."""
    if a.get("playing") is True:
        entry = player.local().track()
        if not entry:
            raise player.PlayerError("nothing is playing")
        return entry, ""
    if a.get("fav"):
        f = _find(listing(), a["fav"])[1]
        return f, f["udn"]
    udn, item = str(a.get("udn", "")), a.get("item")
    if not isinstance(item, dict) or item.get("kind") not in KINDS:
        raise player.PlayerError("only albums and tracks can be in the Anthology", 400)
    lib = player.library(udn)
    url = _http(item.get("uri"))
    if item["kind"] == "track" and not (music.ext.owns_link(url) if lib["local"] else _netloc(url) == _netloc(lib["location"])):
        raise player.PlayerError("that track isn't in that library", 400)
    return _from_view(item), udn


def add_asked(a):
    """Adds what the web player's heart is on (_asked) to the favorites, or to the tab {tab}."""
    entry, udn = _asked(a)
    return add(entry, udn, a.get("tab"))


def where(a):
    """What the web player's heart offers: {lists: [{tab: null or a tab's id, name, fav: its id there or null}]}."""
    want = keys(clean(*_asked(a)))
    now = listing()
    def fav(items):
        known = _known(items)
        return next((known[k] for k in want if k in known), None)
    return {"lists": [{"tab": None, "name": "Anthology", "fav": fav(now["favorites"])}]
            + [{"tab": t["id"], "name": t["name"], "fav": fav(t["items"])} for t in now["tabs"]]}


def _index(items, fav):
    at = next((n for n, f in enumerate(items) if f["fav"] == fav), None)
    if at is None:
        raise player.PlayerError("that isn't in the list any more", 404)
    return at


def _find(data, fav):
    """(the list that [fav] is in, its entry). Played Today counts where [data] has it."""
    items = next((l for l in _lists(data) + [data.get("played", [])] if any(f["fav"] == fav for f in l)), [])
    return items, items[_index(items, fav)]


def remove(fav):
    with _lock:
        if any(f["fav"] == fav for f in _todays()):
            _save_played([f for f in _todays() if f["fav"] != fav])
            return listing()
        data = _copy()
        items, f = _find(data, fav)
        items.remove(f)
        _save(data)
        return listing()


def send(fav, tab=None, copy=False):
    """Moves an entry, or with [copy] copies it, to the top of another list: a tab, or the favorites.
    One already there stays where it is. Nothing can be sent to Played Today."""
    with _lock:
        data = dict(_copy(), played=_todays())
        items, f = _find(data, fav)
        to = _tab(data, tab)["items"] if tab else data["favorites"]
        if to is items:
            return listing()
        add(f, f["udn"], tab)
        return listing() if copy else remove(fav)


def move(fav, before=None):
    """Moves an entry to just above [before], or to the end. [before] is in the same list; among the
    favorites, whose albums and tracks are shown apart, of the same kind too."""
    with _lock:
        data = _copy()
        items, f = _find(data, fav)
        if before == fav:
            return listing()
        items.remove(f)
        if before:
            at = _index(items, before)
            if items is data["favorites"] and items[at]["kind"] != f["kind"]:
                raise player.PlayerError("albums and tracks are separate lists", 400)
            items.insert(at, f)
        else:
            items.append(f)
        if data != _load():
            _save(data)
        return listing()


# ------------------------------------------------------------- tabs

def _name(data, name, but=None):
    """[name] as a tab's name. Raises PlayerError if it can't be one."""
    name = " ".join(name.split()) if isinstance(name, str) else ""
    if not name or len(name) > MAX_NAME:
        raise player.PlayerError(f"a tab's name is 1 to {MAX_NAME} characters", 400)
    if name.lower() in ["anthology", "albums", "tracks", PLAYED.lower()] + [t["name"].lower() for t in data["tabs"] if t["id"] != but]:
        raise player.PlayerError(f"there is already a tab called {name}", 400)
    return name


def tab_add(name):
    """Makes an empty tab, after the others. Returns the lists with its id as "added"."""
    with _lock:
        data = _copy()
        name = _name(data, name)
        if len(data["tabs"]) >= MAX_TABS:
            raise player.PlayerError(f"there can be {MAX_TABS} tabs")
        tab = secrets.token_hex(6)
        data["tabs"].append({"id": tab, "name": name, "items": []})
        _save(data)
        return dict(listing(), added=tab)


def tab_rename(tab, name):
    with _lock:
        data = _copy()
        t = _tab(data, tab)
        t["name"] = _name(data, name, but=tab)
        _save(data)
        return listing()


def tab_remove(tab):
    """Deletes a tab and what is listed in it."""
    with _lock:
        data = _copy()
        data["tabs"].remove(_tab(data, tab))
        _save(data)
        return listing()


# ------------------------------------------------------------- playing (the web player)

def play(fav, mode="replace", r=None):
    """Plays a favorite. A track with mode "replace" plays its list's tracks from that one on, as a
    tap in the app does; else just it. Returns {queued, player}."""
    if mode not in player.MODES:
        raise player.PlayerError(f"mode must be one of {', '.join(player.MODES)}", 400)
    items, f = _find(listing(), fav)
    if f["source"] == "dropbox":
        raise player.PlayerError("Dropbox music plays from the app")
    if not f["available"]:
        raise player.PlayerError("its library isn't on the network, or no longer has it", 404)
    if f["kind"] == "album":
        return player.play_item(f["udn"], f["id"], mode, None, r)
    tracks = [t for t in items if t["kind"] == "track" and t["available"] and t["source"] != "dropbox"] \
        if mode == "replace" else [f]
    r = r or player.local()
    player.enqueue(r, tracks, mode, _index(tracks, fav))
    log.info("player: %s favorite %r (%d tracks, %s)", mode, f["title"], len(tracks), r.name)
    return {"queued": len(tracks), "player": player.state(r)}
