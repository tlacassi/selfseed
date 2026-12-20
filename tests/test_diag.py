import os
import tempfile
import unittest

os.environ["STATE_DIR"] = tempfile.mkdtemp()

import diag


def tor(**kw):
    base = {"state": "stalledUP", "progress": 1.0, "tags": "", "num_complete": 5, "num_incomplete": 5,
            "num_seeds": 1, "num_leechs": 2, "upspeed": 1000, "dlspeed": 0, "availability": 2,
            "seeding_time": 0, "uploaded": 0, "size": 10**9}
    return {**base, **kw}


def tracker(status, msg="", host="tracker.example"):
    return {"url": "https://" + host + "/announce", "host": host, "status": status, "msg": msg}


def levels(t, trackers=None):
    return [i["level"] for i in diag.torrent_issues(t, trackers if trackers is not None else [tracker(2)])]


class Redaction(unittest.TestCase):
    def test_keys_addresses_and_hashes_disappear(self):
        text = ("GET https://tracker.example/api?apikey=SECRET123&x=1 from 192.168.1.5:51413 "
                "Bearer abcdef passkey=zzz " + "a" * 40)
        out = diag.redact(text)
        for leaked in ("SECRET123", "192.168", "abcdef", "zzz", "a" * 40, "/api"):
            self.assertNotIn(leaked, out)
        self.assertIn("tracker.example", out)


class Issues(unittest.TestCase):
    def test_healthy_torrent_has_no_problem(self):
        self.assertEqual(levels(tor()), [])

    def test_tracker_refusal_is_an_error_with_the_reason(self):
        found = diag.torrent_issues(tor(), [tracker(4, "Forbidden")])
        self.assertEqual(found[0]["level"], "error")
        self.assertIn("Forbidden", found[0]["text"])
        self.assertIn("tracker.example", found[0]["text"])

    def test_nobody_to_upload_to(self):
        self.assertEqual(levels(tor(num_incomplete=0, num_leechs=0, upspeed=0)), ["warn"])

    def test_crowded_swarm_and_unreachable_leechers(self):
        self.assertEqual(levels(tor(num_complete=40, num_incomplete=2, num_leechs=0, upspeed=0)), ["warn", "warn"])

    def test_stuck_download(self):
        self.assertEqual(levels(tor(progress=0.5, state="stalledDL", num_seeds=0)), ["error"])
        self.assertEqual(levels(tor(progress=0.5, state="downloading", num_seeds=3, dlspeed=500, availability=0.8)), ["warn"])

    def test_waiting_for_quota_and_paused(self):
        self.assertEqual(levels(tor(tags="quota", state="pausedDL", progress=0.1)), ["info"])
        self.assertEqual(levels(tor(state="pausedUP")), ["warn"])

    def test_unreached_trackers_and_dht_pseudo_trackers(self):
        self.assertEqual(levels(tor(), [tracker(1)]), ["warn"])
        dht = {"url": "** [DHT] **", "host": "?", "status": 2, "msg": ""}
        self.assertEqual(levels(tor(), [dht]), [])

    def test_very_low_upload_per_day(self):
        self.assertEqual(levels(tor(seeding_time=10 * 86400, uploaded=0)), ["warn"])
        self.assertEqual(levels(tor(seeding_time=10 * 86400, uploaded=10**9)), [])

    def test_errors_come_first(self):
        found = diag.torrent_issues(tor(num_incomplete=0, num_leechs=0), [tracker(4, "no")])
        self.assertEqual([i["level"] for i in found], ["error", "warn"])


class Timestamps(unittest.TestCase):
    def test_seconds_and_milliseconds_give_the_same_date(self):
        self.assertEqual(diag.seconds(1_766_000_000), diag.seconds(1_766_000_000_000))


class Journal(unittest.TestCase):
    def test_repeats_count_up_and_secrets_are_hidden(self):
        diag.events.clear()
        diag.record("error", "failed https://x.org/a?apikey=ABC")
        diag.record("error", "failed https://x.org/a?apikey=ABC")
        self.assertEqual(len(diag.events), 1)
        self.assertEqual(diag.events[0]["n"], 2)
        self.assertNotIn("ABC", diag.events[0]["msg"])

    def test_survives_a_restart(self):
        diag.events.clear()
        diag.record("info", "one")
        diag.record("info", "two")
        diag.events.clear()
        diag.load_events()
        self.assertEqual([e["msg"] for e in diag.events][:2], ["two", "one"])


class Health(unittest.TestCase):
    def test_qbittorrent_down_stops_the_checks(self):
        self.assertEqual([c["level"] for c in diag.health(None, {}, {}, 0, 1, 0, [], "")], ["error"])

    def test_card_errors_and_low_disk_warn(self):
        got = diag.health("v4", {"connection_status": "connected"}, {}, 1, 1, 0, [{"title": "C", "error": "x"}], "")
        self.assertEqual(sorted(c["level"] for c in got), ["info", "info", "ok", "ok", "warn", "warn"])


if __name__ == "__main__":
    unittest.main()
