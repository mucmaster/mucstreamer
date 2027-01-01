"""An optional add-on: one more music service, played through a media server that upmpdcli runs on this streamer.

None is part of MUCstreamer. Another package can install one as mucstream_addon.py beside these files; without
it, every function here answers "nothing". The add-on's module has:
    KEY                 its short name: the "source" of its favorites
    LINK                how the path of its tracks' links starts, e.g. "/name/"
    IDS                 how its media server's object ids start
    ART_HOSTS           tuple of domains (".example.com") it has covers on, over HTTPS
    ASSISTANT_ROUTES    the control API routes of its own, (method, path), that an assistant may use
    ready()             whether it can run here
    configure()         called at installation, as root
    upmpdcli(settings)  {key: value} for upmpdcli's file, over everything else; None takes a key out
    control(method, path, body, address)    the answer (status, object) to one of its own control API
                        routes, or None if the route isn't its own. address: the streamer's, as the client used it
    web(body, address)  the same for its page in the web settings, www/addon.js: GET (body None) and POST /api/addon
    main(args)          `mucstream_control.py addon ARGS`
"""
import logging
import urllib.parse

log = logging.getLogger("mucstream-control")

NEEDS = ("KEY", "LINK", "IDS", "ART_HOSTS", "ASSISTANT_ROUTES", "ready", "configure", "upmpdcli", "control", "web", "main")

try:
    import mucstream_addon as addon
    missing = [n for n in NEEDS if not hasattr(addon, n)]
    if missing:
        log.error("the add-on has no %s: left out", ", ".join(missing))
        addon = None
except ModuleNotFoundError:
    addon = None
except Exception:   # everything else still works
    log.exception("the add-on can't be loaded: left out")
    addon = None


def on():
    return addon is not None and bool(addon.ready())


def key():
    return addon.KEY if addon else ""


def owns_link(url):
    """Whether [url] is a track on a streamer's own add-on server. Such a link only works with that streamer's
    sign-in, and the sample rate its server gives is the best the account allows, not the track's."""
    return addon is not None and urllib.parse.urlsplit(url or "").path.startswith(addon.LINK)


def owns_id(oid):
    return addon is not None and (oid or "").startswith(addon.IDS)


def art_hosts():
    return addon.ART_HOSTS if addon else ()


def assistant_route(route):
    return addon is not None and route in addon.ASSISTANT_ROUTES


def upmpdcli(settings):
    return addon.upmpdcli(settings) if on() else {}


def configure():
    if on():
        addon.configure()


def control(method, path, body, address):
    return addon.control(method, path, body, address) if on() else None


def web(body, address):
    return addon.web(body, address) if on() else None


def main(args):
    if not on():
        print("This streamer has no add-on.")
        return 1
    return addon.main(args)
