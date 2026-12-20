import tempfile
import unittest
from datetime import datetime

import stats


class Stats(unittest.TestCase):
    def test_deltas_survive_a_restart(self):
        stats.STATE_DIR = tempfile.mkdtemp()
        noon = datetime(2026, 6, 15, 12, 0).timestamp()
        stats.record(100, 10, noon - 86400)
        stats.record(300, 10, noon - 120)
        stats.record(50, 5, noon)  # qBittorrent restarted
        r = stats.summary(noon)
        self.assertEqual((r["all"]["up"], r["all"]["down"]), (350, 15))
        self.assertEqual((r["today"]["up"], r["hour"]["up"]), (250, 250))
        self.assertEqual((len(r["hour"]["series"]), len(r["today"]["series"]), len(r["all"]["series"])), (60, 24, 2))

    def test_swarm_snapshots_are_kept_per_torrent_and_expire(self):
        stats.STATE_DIR = tempfile.mkdtemp()
        now = datetime(2026, 6, 15, 12, 0).timestamp()
        old = {"hash": "a" * 40, "num_complete": 30, "num_incomplete": 24, "num_seeds": 1, "num_leechs": 3, "upspeed": 900, "dlspeed": 0}
        stats.record_swarm([old], now - 2 * 3600)
        stats.record_swarm([{**old, "num_incomplete": 1, "num_leechs": 0, "upspeed": 0}, {**old, "hash": "b" * 40}], now)
        rows = stats.swarm_history("a" * 40, now=now)
        self.assertEqual([(r["leech"], r["up"]) for r in rows], [(24, 900), (1, 0)])
        self.assertEqual(len(stats.swarm_history("b" * 40, now=now)), 1)
        stats.record_swarm([], now + 40 * 86400)
        self.assertEqual(stats.swarm_history("a" * 40, hours=24 * 60, now=now + 40 * 86400), [])

    def test_old_minutes_become_hours_without_losing_bytes(self):
        stats.STATE_DIR = tempfile.mkdtemp()
        now = datetime(2026, 6, 15, 12, 0).timestamp()
        for minute in range(120):
            stats.record(minute * 10, minute, now - 10 * 86400 + minute * 60)
        stats.record(5000, 500, now - 60)
        before = stats.summary(now)["all"]
        stats.compact(now)
        stats.compact(now)  # twice changes nothing
        db = stats.connect()
        count = db.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
        db.close()
        self.assertLessEqual(count, 4)
        self.assertEqual((stats.summary(now)["all"]["up"], stats.summary(now)["all"]["down"]), (before["up"], before["down"]))

    def test_today_down_counts_since_midnight(self):
        stats.STATE_DIR = tempfile.mkdtemp()
        noon = datetime(2026, 6, 15, 12, 0).timestamp()
        stats.record(0, 100, noon - 86400)
        stats.record(0, 400, noon)
        self.assertEqual(stats.today_down(noon), 300)


if __name__ == "__main__":
    unittest.main()
