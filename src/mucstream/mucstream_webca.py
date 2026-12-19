"""Certificates for the streamer's web settings page (HTTPS on port 443).

Chain:  root  ->  delegate  ->  server certificate

  root      Made once on this streamer, valid 10 years. It signs the delegate
            and its private key is thrown away at once, so nothing else can
            ever chain to it. You install root.pem in your browsers.
  delegate  Valid 10 years. Can only sign server certificates (EKU), cannot
            create further CAs (pathLen 0), and only for names ending in
            .local and private (LAN) addresses (Name Constraints), so a
            stolen delegate key can't impersonate any public website.
  server    <hostname>.local plus the current LAN addresses, 1 year.
            Re-issued by the delegate whenever the name or an address
            changes and a month before it expires; browsers don't notice.

The root is named after the Pi's board serial number, which never changes
(the hostname can be renamed): "MUCstreamer root · <serial> · <date> · <tag>",
and the delegate "MUCstreamer <serial> web · <tag>". <tag> is 4 random hex
digits, new for each root. Without it a rebuilt or reset streamer made a root
with the same name as the old one but a new key; a browser that still trusted
the old root then matched by name, failed the signature check, and gave no way
past the warning (seen in Firefox 162, Dec 2026).

Renewal (about every 10 years, or if the delegate key may have leaked):
`renew` makes a new root + delegate under next/, `switch` puts them in use.
In between, the page offers next/root.pem for download over the old,
still-trusted connection.

Files in /var/lib/mucstream/web (root only, except the server files, which
the web service's user reads):
    root.pem                the root to install in browsers (public)
    delegate.key/.pem       the delegate
    server.key, server.pem  the current server certificate (+ delegate)
    next/                   a renewed root + delegate, until `switch`

Installing the root is optional: without it browsers warn about the page and
the person continues past the warning. Browsers prove who they are with a PIN
from the app and a cookie (mucstream_browsers.py), not certificates.

Works with python3-cryptography 38 (Debian 12).
"""
import datetime
import grp
import hashlib
import ipaddress
import os
import secrets
import shutil
import socket
import subprocess

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

WEB_DIR = os.environ.get("MUCSTREAM_WEB_DIR", "/var/lib/mucstream/web")
WEB_GROUP = "mucstream-web"
ROOT_YEARS = 10
SERVER_DAYS = 365
RENEW_SERVER_DAYS = 30        # re-issue the server certificate this long before it runs out
WARN_ROOT_DAYS = 365          # the page offers renewal from a year before the root runs out
PRIVATE_NETS = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",   # IPv4 LAN and link-local
    "fc00::/7", "fe80::/10")]                                             # IPv6 unique-local, link-local


def _now():
    return datetime.datetime.utcnow().replace(microsecond=0)


def _path(*name):
    return os.path.join(WEB_DIR, *name)


def board_serial():
    """The Pi's board serial (stable for the life of the board). Falls back to the
    machine id on other hardware."""
    for p in ("/proc/device-tree/serial-number", "/sys/firmware/devicetree/base/serial-number"):
        try:
            with open(p, "rb") as f:
                s = f.read().strip(b"\0\n ").decode()
            if s:
                return s.lstrip("0")[-8:].upper() or s
        except OSError:
            pass
    try:
        with open("/etc/machine-id") as f:
            return f.read().strip()[:8].upper()
    except OSError:
        return "00000000"


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "MUC"),
                      x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _constraints():
    return x509.NameConstraints(
        permitted_subtrees=[x509.DNSName("local")] + [x509.IPAddress(n) for n in PRIVATE_NETS],
        excluded_subtrees=None)


def _ca_usage():
    return x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                         data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                         encipher_only=False, decipher_only=False)


def _write(path, data: bytes, mode=0o600, group=None):
    os.makedirs(os.path.dirname(path), mode=0o750, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(tmp, mode)
    if group is not None:
        os.chown(tmp, -1, group)
    os.replace(tmp, path)


def _web_gid():
    try:
        return grp.getgrnam(WEB_GROUP).gr_gid
    except KeyError:
        return None


def _pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM)


def _key_pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def _load_cert(path):
    with open(path, "rb") as f:
        return x509.load_pem_x509_certificate(f.read())


def fingerprint(cert) -> str:
    """SHA-256 of the certificate, as browsers show it (AA:BB:...)."""
    h = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def make_root_and_delegate(directory):
    """A new root (key discarded) and delegate in `directory`."""
    now = _now()
    start = now - datetime.timedelta(days=1)
    end = now + datetime.timedelta(days=365 * ROOT_YEARS + 2)
    serial = board_serial()
    root_key = ec.generate_private_key(ec.SECP256R1())   # lives only in this function
    tag = secrets.token_hex(2).upper()   # names must differ from any earlier root's (see the module notes)
    root_name = _name(f"MUCstreamer root · {serial} · {now:%Y-%m-%d} · {tag}")
    root = (x509.CertificateBuilder()
            .subject_name(root_name).issuer_name(root_name)
            .public_key(root_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(start).not_valid_after(end)
            .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
            .add_extension(_ca_usage(), critical=True)
            # Also on the root: browsers that honour constraints on trust anchors get a second fence.
            .add_extension(_constraints(), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()), critical=False)
            .sign(root_key, hashes.SHA256()))
    del_key = ec.generate_private_key(ec.SECP256R1())
    delegate = (x509.CertificateBuilder()
                .subject_name(_name(f"MUCstreamer {serial} web · {tag}")).issuer_name(root_name)
                .public_key(del_key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(start).not_valid_after(end - datetime.timedelta(days=1))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(_ca_usage(), critical=True)
                .add_extension(_constraints(), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(del_key.public_key()), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()),
                               critical=False)
                .sign(root_key, hashes.SHA256()))
    del root_key   # thrown away: the root can sign nothing more
    os.makedirs(directory, mode=0o750, exist_ok=True)
    _write(os.path.join(directory, "delegate.key"), _key_pem(del_key))
    _write(os.path.join(directory, "delegate.pem"), _pem(delegate), 0o644)
    _write(os.path.join(directory, "root.pem"), _pem(root), 0o644)


def _lan_addresses():
    """This streamer's addresses that the delegate may certify."""
    out = []
    try:
        res = subprocess.run(["ip", "-o", "addr", "show", "scope", "global"], capture_output=True,
                             text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        res = ""
    for line in res.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[2] in ("inet", "inet6"):
            try:
                ip = ipaddress.ip_address(parts[3].split("/")[0])
            except ValueError:
                continue
            if any(ip in n for n in PRIVATE_NETS if n.version == ip.version):
                out.append(ip)
    return sorted(set(out), key=lambda a: (a.version, int(a)))


def wanted_names():
    host = socket.gethostname().split(".")[0]
    return [f"{host}.local"], _lan_addresses()


def _server_names(cert):
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return [], []
    return sorted(san.get_values_for_type(x509.DNSName)), sorted(
        san.get_values_for_type(x509.IPAddress), key=lambda a: (a.version, int(a)))


def issue_server():
    """A fresh server certificate from the delegate for the current name and addresses."""
    with open(_path("delegate.key"), "rb") as f:
        del_key = serialization.load_pem_private_key(f.read(), None)
    delegate = _load_cert(_path("delegate.pem"))
    dns, ips = wanted_names()
    now = _now()
    end = min(now + datetime.timedelta(days=SERVER_DAYS), delegate.not_valid_after)
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder()
            .subject_name(_name(dns[0])).issuer_name(delegate.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(end)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False),
                           critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(d) for d in dns]
                                                       + [x509.IPAddress(i) for i in ips]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(del_key.public_key()),
                           critical=False)
            .sign(del_key, hashes.SHA256()))
    gid = _web_gid()
    _write(_path("server.key"), _key_pem(key), 0o640, gid)
    _write(_path("server.pem"), _pem(cert) + _pem(delegate), 0o644, gid)


def ensure(force_server=False):
    """Make the chain on first use; re-issue the server certificate when the name or an
    address changed or it is close to expiry. Returns True if the server cert changed."""
    os.makedirs(WEB_DIR, mode=0o750, exist_ok=True)
    gid = _web_gid()
    if gid is not None:
        os.chown(WEB_DIR, -1, gid)
    if not (os.path.exists(_path("root.pem")) and os.path.exists(_path("delegate.key"))):
        make_root_and_delegate(WEB_DIR)
        force_server = True
    if not force_server:
        try:
            cert = _load_cert(_path("server.pem"))
            have = _server_names(cert)
            fresh = cert.not_valid_after - _now() > datetime.timedelta(days=RENEW_SERVER_DAYS)
            ok_issuer = cert.issuer == _load_cert(_path("delegate.pem")).subject
            if have == (sorted(wanted_names()[0]), wanted_names()[1]) and fresh and ok_issuer:
                return False
        except (OSError, ValueError):
            pass
    issue_server()
    return True


def server_files():
    return _path("server.pem"), _path("server.key")


def info():
    """What the Access page shows about the certificates."""
    root = _load_cert(_path("root.pem"))
    days_left = (root.not_valid_after - _now()).days
    out = {
        "root": {"name": root.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value,
                 "fingerprint": fingerprint(root), "expires": root.not_valid_after.strftime("%Y-%m-%d"),
                 "daysLeft": days_left, "renewDue": days_left < WARN_ROOT_DAYS},
        "next": None,
    }
    if os.path.exists(_path("next", "root.pem")):
        nxt = _load_cert(_path("next", "root.pem"))
        out["next"] = {"name": nxt.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value,
                       "fingerprint": fingerprint(nxt), "expires": nxt.not_valid_after.strftime("%Y-%m-%d")}
    srv = _load_cert(_path("server.pem"))
    dns, ips = _server_names(srv)
    out["server"] = {"names": dns + [str(i) for i in ips], "expires": srv.not_valid_after.strftime("%Y-%m-%d")}
    return out


def root_pem(which="current"):
    path = _path("next", "root.pem") if which == "next" else _path("root.pem")
    with open(path, "rb") as f:
        return f.read()


def renew():
    """Make the next root + delegate (the current ones stay in use until switch())."""
    shutil.rmtree(_path("next"), ignore_errors=True)
    make_root_and_delegate(_path("next"))
    return info()


def switch():
    """Put the renewed root + delegate in use. Browsers must have the new root by now."""
    if not os.path.exists(_path("next", "root.pem")):
        raise ValueError("nothing to switch to: renew first")
    for name in ("root.pem", "delegate.pem", "delegate.key"):
        os.replace(_path("next", name), _path(name))
    shutil.rmtree(_path("next"), ignore_errors=True)
    ensure(force_server=True)
    return info()
