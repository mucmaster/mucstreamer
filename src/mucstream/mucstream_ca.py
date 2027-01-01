"""The streamer's own certificate authority.

Each streamer is a tiny CA. It certifies the phones that pair with it and
its own TLS server certificate, so the app and the streamer authenticate
each other with mutual TLS.

Files in /var/lib/mucstream/ca (root only):
    ca.key, ca.pem          the CA, made on first use, valid ~30 years
    server.key, server.pem  this streamer's TLS certificate
    phones.json             paired phones: {serial hex: {name, added, seen, role?}};
                            role "assistant" marks a client with limited rights
                            (mucstream_control.ASSISTANT_ROUTES), absent for a phone
    preauth.json            phone keys approved over Bluetooth setup,
                            waiting to collect their certificate over Wi-Fi

Certificates are back-dated to 2020 so a Pi that boots without the right
time (it has no real-time clock) still accepts them.

Works with python3-cryptography 38 (Debian 12).
"""
import base64
import datetime
import fcntl
import hashlib
import json
import os
import socket
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_DIR = os.environ.get("MUCSTREAM_CA_DIR", "/var/lib/mucstream/ca")
PREAUTH_SECONDS = 3600
EXPIRE_SECONDS = 60 * 86400   # a phone unused this long is dropped
SEEN_RESOLUTION = 3600        # write "seen" at most hourly (SD card wear)
NOT_BEFORE = datetime.datetime(2020, 1, 1)
NOT_AFTER = datetime.datetime(2055, 1, 1)


def _path(name):
    return os.path.join(CA_DIR, name)


def _write(name, data: bytes):
    tmp = _path(name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, _path(name))


def _read_json(name):
    try:
        with open(_path(name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _key_pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "MUC"),
                      x509.NameAttribute(NameOID.COMMON_NAME, cn)])


class _Lock:
    def __enter__(self):
        os.makedirs(CA_DIR, mode=0o700, exist_ok=True)
        self.f = open(_path(".lock"), "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)

    def __exit__(self, *exc):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def ensure_ca():
    """Create the CA and server certificate if they don't exist yet."""
    with _Lock():
        if os.path.exists(_path("ca.pem")) and os.path.exists(_path("server.pem")):
            return
        host = socket.gethostname()
        ca_key = ec.generate_private_key(ec.SECP256R1())
        ca_cert = (x509.CertificateBuilder()
                   .subject_name(_name(f"{host} CA")).issuer_name(_name(f"{host} CA"))
                   .public_key(ca_key.public_key())
                   .serial_number(x509.random_serial_number())
                   .not_valid_before(NOT_BEFORE).not_valid_after(NOT_AFTER)
                   .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                   .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                                  critical=True)
                   .sign(ca_key, hashes.SHA256()))
        srv_key = ec.generate_private_key(ec.SECP256R1())
        srv_cert = (x509.CertificateBuilder()
                    .subject_name(_name(host)).issuer_name(ca_cert.subject)
                    .public_key(srv_key.public_key())
                    .serial_number(x509.random_serial_number())
                    .not_valid_before(NOT_BEFORE).not_valid_after(NOT_AFTER)
                    .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                    .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                    .add_extension(x509.SubjectAlternativeName([x509.DNSName(host), x509.DNSName(host + ".local")]),
                                   critical=False)
                    .sign(ca_key, hashes.SHA256()))
        _write("ca.key", _key_pem(ca_key))
        _write("server.key", _key_pem(srv_key))
        _write("server.pem", srv_cert.public_bytes(serialization.Encoding.PEM)
               + ca_cert.public_bytes(serialization.Encoding.PEM))
        _write("ca.pem", ca_cert.public_bytes(serialization.Encoding.PEM))
        _write("phones.json", b"{}")


def ca_cert():
    with open(_path("ca.pem"), "rb") as f:
        return x509.load_pem_x509_certificate(f.read())


def ca_fingerprint() -> str:
    """sha256 of the CA certificate (DER), hex. The app pins this."""
    return hashlib.sha256(ca_cert().public_bytes(serialization.Encoding.DER)).hexdigest()


def server_files():
    return _path("server.pem"), _path("server.key"), _path("ca.pem")


def pubkey_id(spki_der: bytes) -> str:
    return hashlib.sha256(spki_der).hexdigest()


def preauthorize(pubkey_b64: str):
    """A phone proved itself over Bluetooth setup (setup PIN); let it collect
    a certificate over Wi-Fi within the next hour without another check."""
    spki = base64.b64decode(pubkey_b64)
    serialization.load_der_public_key(spki)  # validate
    with _Lock():
        data = {k: v for k, v in _read_json("preauth.json").items() if time.time() - v < PREAUTH_SECONDS}
        data[pubkey_id(spki)] = time.time()
        _write("preauth.json", json.dumps(data).encode())


def take_preauth(spki: bytes) -> bool:
    with _Lock():
        data = _read_json("preauth.json")
        t = data.pop(pubkey_id(spki), None)
        _write("preauth.json", json.dumps(data).encode())
    return t is not None and time.time() - t < PREAUTH_SECONDS


ROLES = ("phone", "assistant")


def issue_phone_cert(spki: bytes, phone_name: str, role: str = "phone") -> bytes:
    """Certify a phone's (or an assistant's) public key. Returns the certificate (DER)."""
    if role not in ROLES:
        raise ValueError("unknown role")
    pub = serialization.load_der_public_key(spki)
    if not isinstance(pub, ec.EllipticCurvePublicKey):
        raise ValueError("phone key must be EC")
    phone_name = (phone_name or "phone")[:64]
    with open(_path("ca.key"), "rb") as f:
        ca_key = serialization.load_pem_private_key(f.read(), None)
    ca = ca_cert()
    serial = x509.random_serial_number()
    cert = (x509.CertificateBuilder()
            .subject_name(_name(phone_name)).issuer_name(ca.subject)
            .public_key(pub).serial_number(serial)
            .not_valid_before(NOT_BEFORE).not_valid_after(NOT_AFTER)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    with _Lock():
        phones = _read_json("phones.json")
        now = int(time.time())
        phones[format(serial, "x")] = {"name": phone_name, "added": now, "seen": now}
        if role != "phone":
            phones[format(serial, "x")]["role"] = role
        _write("phones.json", json.dumps(phones).encode())
    return cert.public_bytes(serialization.Encoding.DER)


def drop_browser_certs() -> int:
    """Browsers used to get client certificates from this CA (up to 1.32); they now sign in
    with a PIN from the app (mucstream_browsers.py). Forget those certificates."""
    with _Lock():
        data = _read_json("phones.json")
        keep = {k: v for k, v in data.items() if v.get("kind") != "browser"}
        if len(keep) != len(data):
            _write("phones.json", json.dumps(keep).encode())
        return len(data) - len(keep)


def ca_pem() -> bytes:
    with open(_path("ca.pem"), "rb") as f:
        return f.read()


def _expired(info, now):
    return now - max(info.get("seen", 0), info.get("added", 0)) > EXPIRE_SECONDS


def phones():
    """Paired phones, after dropping any unused for EXPIRE_SECONDS."""
    with _Lock():
        data = _read_json("phones.json")
        now = time.time()
        live = {k: v for k, v in data.items() if not _expired(v, now)}
        if len(live) != len(data):
            _write("phones.json", json.dumps(live).encode())
    return live


def role_of(serial_hex: str) -> str:
    """"phone" or "assistant" for a paired client (a client paired before roles is a phone)."""
    return _read_json("phones.json").get(serial_hex, {}).get("role", "phone")


def check_phone(serial_hex: str) -> bool:
    """True if this phone is paired and not expired; records that it was seen."""
    with _Lock():
        data = _read_json("phones.json")
        info = data.get(serial_hex)
        now = time.time()
        if info is None:
            return False
        if _expired(info, now):
            del data[serial_hex]
            _write("phones.json", json.dumps(data).encode())
            return False
        if now - info.get("seen", 0) > SEEN_RESOLUTION:
            info["seen"] = int(now)
            _write("phones.json", json.dumps(data).encode())
        return True


def remove_all_phones() -> int:
    with _Lock():
        n = len(_read_json("phones.json"))
        _write("phones.json", b"{}")
        return n


def remove_phone(serial_hex: str) -> bool:
    with _Lock():
        data = _read_json("phones.json")
        if data.pop(serial_hex, None) is None:
            return False
        _write("phones.json", json.dumps(data).encode())
        return True


def reset():
    """Factory reset of the trust: new CA, no paired phones."""
    with _Lock():
        for name in ("ca.key", "ca.pem", "server.key", "server.pem", "phones.json", "preauth.json"):
            try:
                os.remove(_path(name))
            except FileNotFoundError:
                pass
    ensure_ca()
