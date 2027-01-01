"""Fills in Played Today (mucstream_favorites): every track that plays on this streamer, whoever started
it (the app, a browser, an assistant, another streamer's move), however briefly.

mpd says when it starts another track (its "idle" command), so nothing is polled and a skipped track
isn't missed. What the track is comes from upmpdcli, whose queue has the library's own description of it;
one that isn't in there (another app playing through AVTransport) goes by mpd's tags.
"""
import logging
import socket
import threading
import time
import xml.etree.ElementTree as ET

import mucstream_favorites as favorites
import mucstream_player as player

log = logging.getLogger("mucstream-control")

ADDRESS = ("127.0.0.1", 6600)
RETRY_SECONDS = 5
LONGEST_WAIT = 600   # then the date is looked at again: the clock may have been set


def describe(song):
    """The library entry for mpd's current [song] (its currentsong), or None if there is no telling."""
    uri = song.get("file", "")
    try:
        r = player.local()
        now = r.track() or {}
        if (now.get("res") or {}).get("url") == uri:
            return now
        for q in r.read_list(r.ids()):   # upmpdcli may still be on the track before
            if q["uri"] == uri and q["entry"]:
                return dict(q["entry"], res=dict(q["entry"].get("res") or {}, url=uri))
    except (player.PlayerError, OSError, ET.ParseError, ValueError) as e:
        log.info("played today: upmpdcli didn't say what plays (%s)", e)
    if ".dropboxusercontent.com/" in uri or not song.get("Title"):
        return None   # a temporary link, or nothing to call it by
    e = {"id": "", "title": song["Title"], "res": {"url": uri}}
    e.update({k: song[t] for k, t in (("artist", "Artist"), ("album", "Album")) if song.get(t)})
    return e


class Watcher:
    def __init__(self):
        self.paused_at = None   # when the music was paused (time.monotonic), while it is
        self.last = None   # (day, mpd's song id, link) of the last track noted: a pause isn't another play

    def paused(self):
        """Seconds the music has been paused, or None if it isn't (or mpd can't be asked)."""
        at = self.paused_at
        return None if at is None else time.monotonic() - at

    def look(self, status, song):
        if status.get("state") != "pause":
            self.paused_at = None
        elif self.paused_at is None:
            self.paused_at = time.monotonic()
        if status.get("state") != "play" or not song.get("file"):
            return
        now = (favorites.today(), status.get("songid"), song["file"])
        if now == self.last:
            return
        self.last = now
        entry = describe(song)
        if entry:
            try:
                favorites.played(entry)
            except player.PlayerError as e:   # nothing that can be played again
                log.info("played today: %s", e)

    def watch(self):
        """One connection to mpd, until it ends."""
        with socket.create_connection(ADDRESS, timeout=RETRY_SECONDS) as s:
            f = s.makefile("rwb")
            if not f.readline().startswith(b"OK MPD"):
                raise OSError("not mpd")

            def ask(command):
                f.write(command.encode() + b"\n")
                f.flush()
                return answer()

            def answer():
                out = {}
                while True:
                    line = f.readline().decode("utf-8", "replace").rstrip("\n")
                    if not line:
                        raise OSError("mpd closed the connection")
                    if line == "OK" or line.startswith("ACK"):
                        return out
                    k, _, v = line.partition(": ")
                    out.setdefault(k, v)

            while True:
                self.look(ask("status"), ask("currentsong"))
                f.write(b"idle player\n")
                f.flush()
                if not self.wait(s):   # a new day: what plays now also played today
                    f.write(b"noidle\n")
                    f.flush()
                s.settimeout(RETRY_SECONDS)
                answer()

    @staticmethod
    def wait(s):
        """Until mpd has something to say (True), or a new day or [LONGEST_WAIT] (False)."""
        s.settimeout(min(LONGEST_WAIT, favorites.day_left() + 1))
        try:
            s.recv(1, socket.MSG_PEEK)
            return True
        except TimeoutError:
            return False

    def run(self):
        while True:
            try:
                self.watch()
            except OSError:   # mpd is restarting, or not installed
                pass
            except Exception:
                log.exception("played today")
            self.paused_at = None
            time.sleep(RETRY_SECONDS)


WATCHER = Watcher()


def start():
    threading.Thread(target=WATCHER.run, daemon=True, name="played-today").start()
