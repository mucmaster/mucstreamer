"""Whole album/artist lists from the streamer's library index (GET /library)."""
import os
import sys
import tempfile
import unittest

SRC = os.environ.get("MUCSTREAM_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(SRC, "src", "mucstream"))
import mucstream_music as mm  # noqa: E402

HEAD = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">')


def container(oid, parent, title, cls, artist=""):
    a = f"<upnp:artist>{artist}</upnp:artist>" if artist else ""
    return (f'<container id="{oid}" parentID="{parent}" restricted="1"><dc:title>{title}</dc:title>'
            f'<upnp:class>{cls}</upnp:class>{a}</container>')


def track(i, album, artist):
    return (f'<item id="64${i}" parentID="64" restricted="1"><dc:title>Song {i}</dc:title>'
            f'<upnp:class>object.item.audioItem.musicTrack</upnp:class><upnp:artist>{artist}</upnp:artist>'
            f'<upnp:album>{album}</upnp:album><upnp:albumArtURI>http://192.0.2.61:8200/AlbumArt/{i}.jpg</upnp:albumArtURI>'
            f'<res protocolInfo="http-get:*:audio/x-flac:*">http://192.0.2.61:8200/MediaItems/{i}.flac</res></item>')


class Server:
    """Enough of MiniDLNA: Search by class, Browse of the root and Music, an update id."""
    def __init__(self):
        self.update = "1"
        self.albums = [("Wish You Were Here", "Pink Floyd"), ("abbey road", "The Beatles"), ("Blue", "Joni Mitchell")]
        self.searches = 0

    def rows(self, cls):
        if cls == "object.item.audioItem":
            return [track(i, a, ar) for i, (a, ar) in enumerate(self.albums)]
        if cls == "object.container.album.musicAlbum":
            # Search finds albums under each artist (MiniDLNA 1$6$artist$album), not 1$7.
            return [container(f"1$6${i}$0", f"1$6${i}", a, cls, ar) for i, (a, ar) in enumerate(self.albums)]
        return [container(f"1$6${i}", "1$6", ar, cls) for i, (_, ar) in enumerate(self.albums)]

    def __call__(self, url, action, args, timeout=0):
        a = dict(args)
        if action == "GetSystemUpdateID":
            return {"Id": self.update}
        if action == "Browse":
            alb = "object.container.album.musicAlbum"
            kids = {"0": [container("1", "0", "Music", "object.container")],
                    "1": [container("1$4", "1", "All Music", "object.container"),
                          container("1$6", "1", "Artist", "object.container"),
                          container("1$7", "1", "Album", "object.container")],
                    "1$7": [container(f"1$7${i}", "1$7", t, alb, ar)
                            for i, (t, ar) in sorted(enumerate(self.albums), key=lambda x: x[1][0].lower())],
                    "1$6": [container(f"1$6${i}", "1$6", ar, "object.container.person.musicArtist")
                            for i, (_, ar) in enumerate(self.albums)]}.get(a["ObjectID"], [])
            s, n = a["StartingIndex"], a["RequestedCount"]
            return {"Result": HEAD + "".join(kids[s:s + n]) + "</DIDL-Lite>", "TotalMatches": str(len(kids))}
        self.searches += 1
        rows = self.rows(a["SearchCriteria"].split('"')[1])
        s, n = a["StartingIndex"], a["RequestedCount"]
        return {"Result": HEAD + "".join(rows[s:s + n]) + "</DIDL-Lite>", "TotalMatches": str(len(rows))}


class LibraryLists(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.saved = mm.soap
        mm.soap = self.server
        self.dir = tempfile.TemporaryDirectory()
        self.saved_dir = mm.LIBRARY_DIR
        mm.LIBRARY_DIR = os.path.join(self.dir.name, "library")
        self.idx = mm.LibraryIndex("http://192.0.2.61:8200/rootDesc.xml", "uuid:nas")
        self.idx.control = lambda: "http://192.0.2.61:8200/ctl/ContentDir"

    def tearDown(self):
        mm.soap = self.saved
        mm.LIBRARY_DIR = self.saved_dir
        self.dir.cleanup()

    def test_albums_from_the_album_container_with_art(self):
        self.idx.build()
        out = self.idx.listing("albums")
        self.assertEqual(out["container"], "1$7")
        self.assertEqual([a["title"] for a in out["items"]], ["abbey road", "Blue", "Wish You Were Here"])
        # Whole albums (1$7$n), not one artist's part of one (1$6$n$0); search finds the same ones.
        self.assertTrue(all(a["id"].startswith("1$7$") for a in out["items"]))
        self.assertTrue(all(a["id"].startswith("1$7$") for a in self.idx.search("blue")["albums"]))
        self.assertTrue(all(a["art"].startswith("http://192.0.2.61:8200/AlbumArt/") for a in out["items"]))
        self.assertEqual(self.idx.summary()["lists"]["artists"]["container"], "1$6")

    def test_unchanged_version_sends_no_items(self):
        self.idx.build()
        v = self.idx.listing("albums")["version"]
        out = self.idx.listing("albums", v)
        self.assertTrue(out["unchanged"])
        self.assertNotIn("items", out)

    def test_version_follows_content(self):
        self.idx.build()
        v1 = self.idx.listing("albums")["version"]
        self.server.update = "2"         # the server says something changed, but the albums didn't
        self.idx.build()
        self.assertEqual(self.idx.listing("albums")["version"], v1)
        self.server.albums.append(("Kind of Blue", "Miles Davis"))
        self.server.update = "3"
        self.idx.build()
        self.assertNotEqual(self.idx.listing("albums")["version"], v1)

    def test_no_music_container_no_lists(self):
        self.idx.find_containers = lambda url: {}
        self.idx.build()
        self.assertIsNone(self.idx.listing("albums"))
        self.assertTrue(self.idx.search("blue")["ready"])


    def test_saved_catalogue_answers_after_restart(self):
        self.assertTrue(self.idx.build())
        self.assertTrue(self.idx.save())
        self.assertEqual(os.stat(mm.LIBRARY_DIR).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(self.idx.path()).st_mode & 0o777, 0o600)
        back = mm.LibraryIndex.load(self.idx.path())
        self.assertTrue(back.ready)
        self.assertEqual(back.listing("albums"), self.idx.listing("albums"))
        self.assertEqual(back.search("pink"), self.idx.search("pink"))
        self.assertEqual(back.update_id, "1")
        # Loaded with the server's update id: no rebuild if nothing changed meanwhile.
        back.control = self.idx.control
        back.built = self.idx.built
        searches = self.server.searches
        self.assertFalse(back.build())
        self.assertEqual(self.server.searches, searches)

    def test_written_only_when_the_catalogue_changes(self):
        self.idx.build()
        self.assertTrue(self.idx.save())
        mtime = os.stat(self.idx.path()).st_mtime_ns
        self.idx.built = 0          # a routine 6-hour rebuild that finds nothing new
        self.idx.build()
        self.assertFalse(self.idx.save())
        self.server.update = "7"    # the server's update id moved, the catalogue didn't
        self.assertTrue(self.idx.build())
        self.assertFalse(self.idx.save())
        self.assertEqual(os.stat(self.idx.path()).st_mtime_ns, mtime)
        self.server.albums.append(("Kind of Blue", "Miles Davis"))
        self.server.update = "2"
        self.idx.build()
        self.assertTrue(self.idx.save())
        self.assertEqual(len(mm.LibraryIndex.load(self.idx.path()).listing("albums")["items"]), 4)

    def test_rebuild_after_restart_keeps_answering_until_swapped(self):
        self.idx.build()
        self.idx.save()
        back = mm.LibraryIndex.load(self.idx.path())
        back.control = self.idx.control
        seen = []
        real = back.install
        def install(*a):
            seen.append(back.search("blue")["albums"])  # the old catalogue still answers mid-rebuild
            real(*a)
        back.install = install
        self.server.update = "2"
        self.assertTrue(back.build())
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0])

    def test_broken_file_is_ignored(self):
        os.makedirs(mm.LIBRARY_DIR)
        path = os.path.join(mm.LIBRARY_DIR, "bad.json.gz")
        with open(path, "wb") as f:
            f.write(b"not gzip")
        self.assertIsNone(mm.LibraryIndex.load(path))
        ix = mm.Indexer()
        ix.load_saved()
        self.assertEqual(ix.indexes, {})


if __name__ == "__main__":
    unittest.main()
