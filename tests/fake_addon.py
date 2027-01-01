"""A stand-in for an add-on (mucstream_ext): a service called Tunes."""
import types

calls = []


def control(method, path, body, address):
    calls.append((method, path, body, address))
    return (200, {"signedIn": True}) if path == "/tunes" else None


def web(body, address):
    calls.append(("web", body, address))
    return {"signedIn": body is None}


tunes = types.SimpleNamespace(
    KEY="tunes", LINK="/tunes/", IDS="0$tunes$", ART_HOSTS=(".tunes.example",), ASSISTANT_ROUTES={("GET", "/tunes")},
    ready=lambda: True, configure=lambda: calls.append("configure"),
    upmpdcli=lambda settings: {"tunesuser": "me", "tunespass": None}, control=control, web=web,
    main=lambda args: calls.append(args) or 0)
