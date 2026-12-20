import io
import os
import tempfile
import unittest
import urllib.error

os.environ["STATE_DIR"] = tempfile.mkdtemp()

import app
import rekey
import services


def torrent(*announces):
    """A tiny .torrent: announce plus announce-list."""
    def s(x):
        return b"%d:%s" % (len(x), x.encode())
    tiers = b"".join(b"l" + s(a) + b"e" for a in announces[1:])
    return b"d8:announce" + s(announces[0]) + b"13:announce-listl" + tiers + b"e4:infod4:name1:xee"


OLD = "https://tk.example/announce?passkey=AAAA"
NEW = "https://tk.example/announce?passkey=BBBB"
OLD2 = "https://other.example/OLDKEY/announce"
NEW2 = "https://other.example/NEWKEY/announce"


class Reading(unittest.TestCase):
    def test_addresses_are_read_from_a_torrent_file(self):
        self.assertEqual(rekey.announce_urls(torrent(NEW, NEW2, "udp://x.example:80")), [NEW, NEW2, "udp://x.example:80"])
        with self.assertRaises(ValueError):
            rekey.announce_urls(b"<html>nope</html>")

    def test_bencode_basics(self):
        self.assertEqual(rekey.bdecode(b"d1:ai1e1:bl3:abcee")[0], {b"a": 1, b"b": [b"abc"]})


class Planning(unittest.TestCase):
    def test_only_known_hosts_change_and_layouts_are_matched(self):
        current = {"h1": [OLD, OLD2, "https://elsewhere.example/announce?passkey=ZZ"], "h2": [NEW], "h3": [OLD]}
        changes, already = rekey.plan(current, [NEW, NEW2])
        self.assertEqual({(c["hash"], c["old"], c["new"]) for c in changes},
                         {("h1", OLD, NEW), ("h1", OLD2, NEW2), ("h3", OLD, NEW)})
        self.assertEqual(already, {"h2"})
        info = rekey.summary(changes, already, 3)
        self.assertEqual((info["torrents"], info["trackers"], info["already"]), (2, 3, 1))
        self.assertNotIn("AAAA", str(info))  # no key in what the page receives
        self.assertNotIn("BBBB", str(info))

    def test_nothing_to_do_when_everything_is_switched(self):
        self.assertEqual(rekey.plan({"h": [NEW]}, [NEW]), ([], {"h"}))


class Applying(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.trackers = {"h1": [OLD], "h2": [OLD, NEW]}
        self.torrents = [{"hash": h} for h in self.trackers]
        self.new_file = torrent(NEW)

        def qbit(path, data=None, content_type=None):
            self.calls.append((path, data))
            if path == "torrents/info":
                return self.torrents
            if path.startswith("torrents/trackers"):
                h = path.split("hash=")[1]
                return [{"url": u} for u in self.trackers[h]] + [{"url": "** [DHT] **"}]
            if path == "torrents/editTracker":
                if data["newUrl"] in self.trackers[data["hash"]]:
                    raise urllib.error.HTTPError("u", 409, "Conflict", {}, io.BytesIO())
                self.trackers[data["hash"]] = [data["newUrl"] if u == data["origUrl"] else u for u in self.trackers[data["hash"]]]
            if path == "torrents/removeTrackers":
                self.trackers[data["hash"]].remove(data["urls"])
            return ""
        real = (app.qbit, services.find, services.download)
        app.qbit = qbit
        services.find = lambda s, force=False: [{"id": "i", "size": 5, "url": "u"}, {"id": "j", "size": 9, "url": "u"}]
        services.download = lambda s, item: self.new_file
        app.save("services.json", [{"id": "svc", "name": "S", "url": "https://tk.example/api", "key": "k"}])
        app.save(app.BACKUP, [])
        self.addCleanup(lambda: (setattr(app, "qbit", real[0]), setattr(services, "find", real[1]), setattr(services, "download", real[2])))

    def test_switch_then_undo(self):
        self.assertEqual(app.rekey_apply("svc"), 2)
        self.assertEqual(self.trackers, {"h1": [NEW], "h2": [NEW]})  # h2 already had the new one: old removed
        self.assertTrue(any(c[0] == "torrents/reannounce" and c[1]["hashes"] == "h1|h2" for c in self.calls))
        mode = os.stat(os.path.join(app.STATE_DIR, app.BACKUP)).st_mode & 0o777
        self.assertEqual(mode, 0o600)  # the backup holds keys
        with self.assertRaises(ValueError):
            app.rekey_apply("svc")  # nothing left to change
        self.assertEqual(app.rekey_undo(), 2)
        self.assertEqual(self.trackers["h1"], [OLD])
        with self.assertRaises(ValueError):
            app.rekey_undo()

    def test_the_sample_is_the_smallest_torrent(self):
        asked = []
        services.download = lambda s, item: asked.append(item["id"]) or self.new_file
        app.rekey_plan("svc")
        self.assertEqual(asked, ["i"])


if __name__ == "__main__":
    unittest.main()
