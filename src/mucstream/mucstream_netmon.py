"""Live network monitor for the status page and the HDMI screen: one sampler for both.

Runs only while someone is watching, each on a lease:
- a phone: the app starts it when the user taps Show (POST /net/start) and renews the lease with
  every GET /net; Hide (POST /net/stop) ends it at once, and a phone that just goes away (app
  closed, phone asleep, out of Wi-Fi) loses it 15 seconds after its last request;
- the HDMI screen (mucstream-display): it keeps a connection open to the local socket
  LOCAL_SOCKET while a screen is plugged in, and the connection is its lease, renewed every
  second; unplugging the screen or stopping the service closes it.
When no lease is left the sampler stops and the samples are cleared.

Every second, for eth0 and wlan0: bytes in/out, interface drops and errors,
link up/down, Wi-Fi signal and link rate. Nothing is pinged: what matters is the stream, and the
music's own connection (below) shows how its path is doing. Up to 5 minutes are kept while it runs.

Playback comes from mpd: whether it is playing, the stream's bitrate (what
the network has to carry), and whether playback kept time that second
(elapsed advanced about one second), which is the real test of whether the
network is keeping up.

While music plays (mpd, or another player), the busiest connection bringing data
in (the music) is read with `ss` (no root needed): its bytes in per second and the out-of-order
packets it received that second, which is how a server resending lost packets shows on our side.

Each sample is {iface: [rx_Bps, tx_Bps, drops, null, 0, up, signal_dBm|null, link_Mbps|null],
"_mpd": [playing, kbps, smooth], "_music": [rx_Bps, out_of_order]}.
The response also carries "audio": mpd's current format, e.g. "44100:16:2",
and "other": the program playing to the sound card when it isn't mpd
(its process name), or "".
"""
import collections
import grp
import json
import logging
import os
import re
import select
import socket
import struct
import subprocess
import threading
import time

log = logging.getLogger("mucstream.netmon")

WINDOW = 300
IFACES = ("eth0", "wlan0")
TIMEOUT = 15
LOCAL_SOCKET = os.environ.get("MUCSTREAM_NET_SOCKET", "/run/mucstream-net/net.sock")
LOCAL_GROUP = "mucstream-display"   # the HDMI screen's user; only it and root may connect
LOCAL_PREFIX = "local-"             # lease names of local-socket watchers


def read_dev():
    """{iface: (rx_bytes, tx_bytes, errors + drops)} from /proc/net/dev."""
    out = {}
    try:
        with open("/proc/net/dev") as f:
            lines = f.readlines()[2:]
    except OSError:
        return out
    for line in lines:
        name, _, data = line.partition(":")
        name = name.strip()
        if name in IFACES:
            v = [int(x) for x in data.split()]
            out[name] = (v[0], v[8], v[2] + v[3] + v[10] + v[11])
    return out


def gateways():
    """{iface: IPv4 default gateway} from /proc/net/route."""
    gw = {}
    try:
        with open("/proc/net/route") as f:
            lines = f.readlines()[1:]
    except OSError:
        return gw
    for line in lines:
        p = line.split()
        if len(p) > 3 and p[0] in IFACES and p[1] == "00000000" and int(p[3], 16) & 2:
            gw.setdefault(p[0], socket.inet_ntoa(struct.pack("<I", int(p[2], 16))))
    return gw


def link_up(iface):
    try:
        with open(f"/sys/class/net/{iface}/operstate") as f:
            return f.read().strip() == "up"
    except OSError:
        return False


def wifi_signal(iface="wlan0"):
    """Signal level in dBm from /proc/net/wireless, or None."""
    try:
        with open("/proc/net/wireless") as f:
            for line in f.readlines()[2:]:
                name, _, data = line.partition(":")
                if name.strip() == iface:
                    level = float(data.split()[2].rstrip("."))
                    return int(level) if level < 0 else None
    except (OSError, ValueError, IndexError):
        pass
    return None


def mpd_status(host="127.0.0.1", port=6600):
    """mpd's `status` as a dict, or {} if mpd isn't answering."""
    try:
        with socket.create_connection((host, port), timeout=0.5) as s:
            f = s.makefile("rwb")
            if not f.readline().startswith(b"OK MPD"):
                return {}
            f.write(b"status\n"); f.flush()
            out = {}
            for _ in range(64):
                line = f.readline().decode("utf-8", "replace").rstrip("\n")
                if not line or line == "OK" or line.startswith("ACK"):
                    break
                k, _, v = line.partition(": ")
                out[k] = v
            return out
    except (OSError, ValueError):
        return {}


def other_player():
    """Name of a non-mpd process with an ALSA playback stream running, or ""."""
    import glob
    for path in glob.glob("/proc/asound/card*/pcm*p/sub*/status"):
        try:
            with open(path) as f:
                st = dict(l.split(":", 1) for l in f if ":" in l)
        except OSError:
            continue
        if st.get("state", "").strip() != "RUNNING":
            continue
        try:
            with open(f"/proc/{st.get('owner_pid', '').strip()}/comm") as f:
                comm = f.read().strip()
        except OSError:
            comm = "unknown"
        if comm != "mpd":
            return comm
    return ""


def link_rate(iface):
    """Negotiated link rate in Mb/s: Wi-Fi receive bitrate (from `iw`) or Ethernet speed."""
    if iface.startswith("wl"):
        try:
            out = subprocess.run(["iw", "dev", iface, "link"], capture_output=True, text=True, timeout=1).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(r"rx bitrate:\s*([\d.]+)", out) or re.search(r"tx bitrate:\s*([\d.]+)", out)
        return round(float(m.group(1))) if m else None
    try:
        with open(f"/sys/class/net/{iface}/speed") as f:
            v = int(f.read().strip())
        return v if v > 0 else None
    except (OSError, ValueError):
        return None


def parse_ss(text):
    """`ss -tinH state established` -> [{peer, received, ooo}]: bytes received and out-of-order
    packets received so far, per connection (the second line of each entry holds the counters)."""
    out, cur = [], None
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            parts = line.split()
            cur = {"peer": parts[3] if len(parts) >= 4 else "", "received": 0, "ooo": 0}
            out.append(cur)
        elif cur is not None:
            m = re.search(r"\bbytes_received:(\d+)", line)
            if m:
                cur["received"] = int(m.group(1))
            m = re.search(r"\brcv_ooopack:(\d+)", line)
            if m:
                cur["ooo"] = int(m.group(1))
    return out


def is_loopback(peer):
    host = peer.rsplit(":", 1)[0].strip("[]")
    return host.startswith("127.") or host == "::1" or host.startswith("::ffff:127.")


class MusicConnection:
    """The busiest connection bringing data in: bytes in and out-of-order packets per call."""

    def __init__(self):
        self.prev = {}

    def take(self):
        try:
            text = subprocess.run(["ss", "-tinH", "state", "established"], capture_output=True, text=True,
                                  timeout=2).stdout
        except (OSError, subprocess.SubprocessError):
            return [0, 0]
        seen, best = {}, [0, 0]
        for c in parse_ss(text):
            if is_loopback(c["peer"]):
                continue
            seen[c["peer"]] = c
            p = self.prev.get(c["peer"])
            if p and c["received"] - p["received"] > best[0]:
                best = [c["received"] - p["received"], max(0, c["ooo"] - p["ooo"])]
        self.prev = seen
        return best


class NetMonitor:
    def __init__(self):
        self.samples = collections.deque(maxlen=WINDOW)
        self.seq = 0
        self.lock = threading.Lock()
        self.watchers = {}  # phone id -> last time it asked
        self.running = False
        self.audio = ""
        self.other = ""

    def watch(self, phone):
        """A phone wants samples: start sampling if idle."""
        with self.lock:
            self.watchers[phone] = time.monotonic()
            if self.running:
                return
            self.running = True
            self.samples.clear()
        log.info("network monitor started")
        threading.Thread(target=self._run, daemon=True, name="netmon").start()

    def unwatch(self, phone):
        with self.lock:
            self.watchers.pop(phone, None)

    def _still_wanted(self):
        now = time.monotonic()
        with self.lock:
            for k in [k for k, t in self.watchers.items() if now - t > TIMEOUT]:
                del self.watchers[k]
            if self.watchers:
                return True
            self.running = False
            self.samples.clear()
            return False

    def _run(self):
        prev = read_dev()
        last_elapsed = None
        music = MusicConnection()
        due = time.monotonic()
        while self._still_wanted():
            due += 1
            delay = due - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -5:
                due = time.monotonic()
            try:
                cur = read_dev()
                entry = {}
                for iface, (rx, tx, bad) in cur.items():
                    p = prev.get(iface, (rx, tx, bad))
                    entry[iface] = [
                        max(0, rx - p[0]), max(0, tx - p[1]), max(0, bad - p[2]),
                        None, 0,   # were the router ping's time and losses; kept so old apps still parse
                        1 if link_up(iface) else 0,
                        wifi_signal(iface) if iface == "wlan0" else None,
                        link_rate(iface) if link_up(iface) else None,
                    ]
                st = mpd_status()
                playing = st.get("state") == "play"
                try:
                    elapsed = float(st.get("elapsed", ""))
                except ValueError:
                    elapsed = None
                # Smooth if playback advanced at least half a second (a new
                # track resets elapsed, which also counts as smooth).
                smooth = (not playing or last_elapsed is None or elapsed is None
                          or elapsed - last_elapsed >= 0.5 or elapsed < last_elapsed)
                last_elapsed = elapsed if playing else None
                try:
                    kbps = int(st.get("bitrate", "0"))
                except ValueError:
                    kbps = 0
                entry["_mpd"] = [1 if playing else 0, kbps, 1 if smooth else 0]
                self.audio = st.get("audio", "") if playing else ""
                self.other = "" if playing else other_player()
                if playing or self.other:
                    entry["_music"] = music.take()
                else:
                    music.prev = {}
                prev = cur
                with self.lock:
                    self.seq += 1
                    self.samples.append((self.seq, entry))
            except Exception:
                log.exception("network sample failed")
        log.info("network monitor stopped")

    def since(self, after, phone):
        """Samples newer than sequence number [after] (all of them after a restart).
        Asking keeps a watching phone alive."""
        with self.lock:
            if phone in self.watchers:
                self.watchers[phone] = time.monotonic()
            if after > self.seq:
                after = 0
            return {"seq": self.seq, "interval": 1, "audio": self.audio, "other": self.other,
                    "samples": [e for s, e in self.samples if s > after]}


def serve_local(monitor, path=LOCAL_SOCKET, group=LOCAL_GROUP):
    """The HDMI screen's feed: a client connects and gets one JSON line per new sample,
    {"seq", "audio", "other", "sample"}, while it stays connected. The open connection is its lease,
    renewed every second; when it closes the lease ends (the sampler stops 15 s after its last
    watcher, as for the app). Only root and [group] may connect."""
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o750, exist_ok=True)
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    try:
        gid = grp.getgrnam(group).gr_gid
        os.chown(d, os.getuid(), gid)
        os.chmod(d, 0o750)
        os.chown(path, os.getuid(), gid)
        os.chmod(path, 0o660)
    except KeyError:
        os.chmod(path, 0o600)   # no screen user: root only
    srv.listen(4)

    def client(conn, name):
        after = 0
        with conn:
            try:
                while True:
                    monitor.watch(name)
                    got = monitor.since(after, name)
                    after = got["seq"]
                    for sample in got["samples"]:
                        line = {"seq": after, "audio": got["audio"], "other": got["other"], "sample": sample}
                        conn.sendall(json.dumps(line).encode() + b"\n")
                    r, _, _ = select.select([conn], [], [], 1.0)
                    if r and not conn.recv(64):
                        break   # the client closed its end
            except OSError:
                pass
            finally:
                monitor.unwatch(name)
                log.info("local watcher %s left", name)

    stop = threading.Event()

    def accept():
        n = 0
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
            except OSError:
                if stop.is_set():
                    return
                time.sleep(1)
                continue
            n += 1
            log.info("local watcher %s%d joined", LOCAL_PREFIX, n)
            threading.Thread(target=client, args=(conn, f"{LOCAL_PREFIX}{n}"), daemon=True, name=f"netmon-local-{n}").start()

    thread = threading.Thread(target=accept, daemon=True, name="netmon-local")
    thread.start()
    return _LocalServer(srv, thread, stop)


class _LocalServer:
    """serve_local's socket. close() stops its accept thread before closing: a thread still waiting in
    accept() on a closed socket can wake on whatever socket reuses that file descriptor number, and
    answer that socket's connections with the feed (seen in the tests, Dec 21)."""

    def __init__(self, sock, thread, stop):
        self.sock, self.thread, self.stop = sock, thread, stop

    def fileno(self):
        return self.sock.fileno()

    def close(self):
        self.stop.set()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)   # wakes the accept() with an error
        except OSError:
            pass
        self.thread.join(5)
        self.sock.close()
