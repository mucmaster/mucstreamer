"""SSH keys for the streamer's login, from the web settings (Access > SSH).

A factory reset (mucstream_reset) removes every authorized key, so this is how SSH access comes back:
paste a public key (one line of ~/.ssh/id_ed25519.pub) and log in as the streamer's login.

The login is the person's account that Raspberry Pi Imager (or the first-boot setup) made: the first
one with a uid from 1000. Only plain public keys are accepted (no options such as command=...).
"""
import base64
import hashlib
import os
import pwd
import re
import struct

ROOT = os.environ.get("MUCSTREAM_RESET_ROOT", "")   # tests: a fake filesystem
TYPES = ("ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
         "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com")
MAX_KEYS = 20
_LINE = re.compile(r"^(\S+)\s+([A-Za-z0-9+/]+={0,3})(?:\s+(.*))?$")


class BadKey(ValueError):
    pass


def login():
    """(name, home, uid, gid) of the person's login, or None."""
    for pw in sorted(pwd.getpwall(), key=lambda x: x.pw_uid):
        if 1000 <= pw.pw_uid < 60000 and pw.pw_dir.startswith("/home/") and os.path.isdir(ROOT + pw.pw_dir):
            return pw.pw_name, ROOT + pw.pw_dir, pw.pw_uid, pw.pw_gid
    return None


def parse(line):
    """(type, base64, comment) of a public key line; raises BadKey if it isn't one."""
    m = _LINE.match(line.strip())
    if not m or m.group(1) not in TYPES:
        raise BadKey("paste one public key, as in id_ed25519.pub")
    kind, b64, comment = m.group(1), m.group(2), (m.group(3) or "").strip()
    try:
        blob = base64.b64decode(b64, validate=True)
        n = struct.unpack(">I", blob[:4])[0]
        inner = blob[4:4 + n].decode()
    except (ValueError, struct.error, UnicodeDecodeError):
        raise BadKey("that key is damaged")
    if inner != kind or len(blob) < 4 + n + 16:
        raise BadKey("that key is damaged")
    comment = "".join(ch for ch in comment if ch.isprintable())[:100]
    return kind, b64, comment


def fingerprint(b64):
    digest = hashlib.sha256(base64.b64decode(b64)).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def _path(home):
    return os.path.join(home, ".ssh", "authorized_keys")


def _lines(home):
    try:
        with open(_path(home)) as f:
            return f.read().splitlines()
    except OSError:
        return []


def keys(who=None):
    """{login, keys: [{type, comment, fingerprint}]} (login "" if there is none)."""
    who = who or login()
    if not who:
        return {"login": "", "keys": []}
    out = []
    for line in _lines(who[1]):
        try:
            kind, b64, comment = parse(line)
        except BadKey:
            continue   # options, comments: shown nowhere, left alone
        out.append({"type": kind, "comment": comment, "fingerprint": fingerprint(b64)})
    return {"login": who[0], "keys": out}


def _save(who, lines):
    name, home, uid, gid = who
    d = os.path.join(home, ".ssh")
    os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = _path(home) + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("".join(l + "\n" for l in lines))
    os.replace(tmp, _path(home))
    if os.geteuid() == 0:
        for path in (d, _path(home)):
            os.chown(path, uid, gid)


def add(line, who=None):
    who = who or login()
    if not who:
        raise BadKey("this streamer has no login to add a key to")
    kind, b64, comment = parse(line)
    have = _lines(who[1])
    if any(fingerprint(b64) == k["fingerprint"] for k in keys(who)["keys"]):
        raise BadKey("that key is already there")
    if len(have) >= MAX_KEYS:
        raise BadKey(f"at most {MAX_KEYS} keys")
    _save(who, have + [" ".join(x for x in (kind, b64, comment) if x)])
    return keys(who)


def remove(fp, who=None):
    who = who or login()
    if not who:
        raise BadKey("no such key")
    have = _lines(who[1])
    keep = []
    for line in have:
        try:
            if fingerprint(parse(line)[1]) == fp:
                continue
        except BadKey:
            pass
        keep.append(line)
    if len(keep) == len(have):
        raise BadKey("no such key")
    _save(who, keep)
    return keys(who)
