"""Album art for the web player: the streamer fetches it, because the page can't.

The web pages are HTTPS with `img-src 'self'` (mucstream_web.py), and a NAS serves its covers over plain
HTTP, so the browser would refuse them twice. The control service fetches a cover and hands the bytes to
the web server over the admin socket.

Only these are fetched, so a signed-in browser can't make the streamer reach anything else:
- http:// links on a known library's own host and port (GET /music: the NAS, upmpdcli's Qobuz server)
- https:// links on Qobuz's image hosts (*.qobuz.com)
Redirects aren't followed. A FLAC track on a known library can also give its embedded cover, which is
full size where MiniDLNA's own is a 160 px thumbnail (as the HDMI screen does, mucstream_display).
"""
import collections
import logging
import threading
import urllib.error
import urllib.parse
import urllib.request

import mucstream_display as display
import mucstream_music as music

log = logging.getLogger("mucstream-control")

MAX_BYTES = display.MAX_ART_BYTES
TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp")
HTTPS_HOSTS = (".qobuz.com",)
CACHE_ITEMS = 64
CACHE_BYTES = 24 * 2**20

_cache = collections.OrderedDict()   # (url, uri) -> (mime, bytes)
_lock = threading.Lock()


class ArtError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _host_port(url):
    u = urllib.parse.urlsplit(url)
    try:
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        return None
    return (u.hostname or "").lower(), port


def library_hosts():
    """(host, port) of every known library."""
    return {_host_port(lib["location"]) for lib in music.music()["libraries"]}


def allowed(url, hosts):
    u = urllib.parse.urlsplit(url or "")
    hp = _host_port(url or "")
    if not hp or not hp[0] or u.username or u.password:
        return False
    if u.scheme == "http":
        return hp in hosts
    if u.scheme == "https":
        return hp[1] == 443 and hp[0].endswith(HTTPS_HOSTS)
    return False


def sniff(data, given=""):
    """The image type: the server's own, if it's one we pass on, else from the first bytes."""
    given = (given or "").split(";")[0].strip().lower()
    if given in TYPES:
        return given
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _get(url, headers=None, limit=MAX_BYTES):
    req = urllib.request.Request(url, headers={"User-Agent": "mucstream", **(headers or {})})
    with _opener.open(req, timeout=8) as r:
        if r.status in (301, 302, 303, 307, 308):
            raise ArtError("redirected")
        return r.read(limit + 1), r.headers.get("Content-Type", "")


def embedded(uri):
    """(mime, bytes) of the cover inside the FLAC at [uri], or None."""
    want = display.FLAC_HEAD
    for _ in range(3):
        head, _ = _get(uri, {"Range": "bytes=0-%d" % (want - 1)}, want - 1)
        found = display.flac_picture(head[:want])
        if not isinstance(found, int):
            break
        if found > MAX_BYTES + display.FLAC_HEAD or len(head) < want:
            return None
        want = found + 4
    else:
        return None
    if not found:
        return None
    mime, data = found
    mime = sniff(data, mime)
    return (mime, data) if mime else None


def art(url="", uri=""):
    """(mime, bytes) for a cover link [url], or the cover embedded in the track at [uri] (tried first).
    Raises ArtError when there is none to give."""
    key = (url or "", uri or "")
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    hosts = library_hosts()
    found = None
    try:
        mine = music.local_addresses()
    except OSError:
        mine = set()
    if uri and allowed(uri, hosts) and urllib.parse.urlsplit(uri).scheme == "http" \
            and display.embedded_art_source(uri, mine):
        try:
            found = embedded(uri)
        except (OSError, ValueError, ArtError) as e:
            log.info("embedded art %s: %s", uri[:120], e)
    if found is None and url:
        if not allowed(url, hosts):
            raise ArtError("not a cover from a known library")
        try:
            data, ctype = _get(url)
        except (OSError, ValueError) as e:
            raise ArtError(f"couldn't fetch the cover: {e}")
        if len(data) > MAX_BYTES:
            raise ArtError("cover too large")
        mime = sniff(data, ctype)
        if not mime:
            raise ArtError("not an image")
        found = (mime, data)
    if found is None:
        raise ArtError("no cover")
    with _lock:
        _cache[key] = found
        while len(_cache) > CACHE_ITEMS or sum(len(d) for _, d in _cache.values()) > CACHE_BYTES:
            _cache.popitem(last=False)
    return found
