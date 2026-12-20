import unittest
from datetime import datetime

import app

GB = app.GB


def t(h, size, progress=1.0, days=0, ratio=0.0, added=0, tags=""):
    return {"hash": h, "size": size * GB, "completed": size * GB * progress, "progress": progress,
            "seeding_time": days * 86400, "ratio": ratio, "added_on": added, "tags": tags}


def run(torrents, **cfg):
    plan = app.plan_quota(torrents, {**app.DEFAULTS, "max_gb": 100, **cfg})
    return [[x["hash"] for x in group] for group in plan]


class Rules(unittest.TestCase):
    def test_slot_across_midnight(self):
        cfg = app.DEFAULTS
        for hour, inside in ((23, True), (3, True), (7, False), (12, False)):
            self.assertEqual(app.current_limits(cfg, datetime(2026, 1, 1, hour))[2] is not None, inside)

    def test_deletes_least_profitable_old_torrent(self):
        torrents = [t("good", 60, days=20, ratio=5), t("bad", 50, days=20, ratio=0.1)]
        self.assertEqual(run(torrents), [["bad"], [], []])

    def test_never_deletes_before_min_seed_time(self):
        torrents = [t("young", 80, days=2), t("new", 50, progress=0.1, added=9)]
        self.assertEqual(run(torrents), [[], ["new"], []])

    def test_unprofitable_needs_age_and_low_upload(self):
        def u(h, days, uploaded):
            return {"hash": h, "size": 10 * GB, "progress": 1, "seeding_time": days * 86400, "uploaded": uploaded * GB}
        torrents = [u("idle", 20, 0.1), u("earning", 20, 30), u("young", 2, 0)]
        self.assertEqual([t["hash"] for t in app.unprofitable(torrents, app.DEFAULTS)], ["idle"])
        fresh = [u("fresh", 0.5, 0)]
        self.assertEqual(app.unprofitable(fresh, {**app.DEFAULTS, "min_seed_days": 0}), [])

    def test_auto_delete_off(self):
        torrents = [t("old", 80, days=99), t("new", 50, progress=0.0, added=9)]
        self.assertEqual(run(torrents, auto_delete=False), [[], ["new"], []])

    def test_waiting_torrent_gets_room(self):
        torrents = [t("old", 80, days=30), t("wait", 40, progress=0.0, tags="quota")]
        self.assertEqual(run(torrents), [["old"], [], ["wait"]])

    def test_too_big_waiting_torrent_deletes_nothing(self):
        torrents = [t("old", 80, days=30), t("huge", 500, progress=0.0, tags="quota")]
        self.assertEqual(run(torrents), [[], [], []])

    def test_journal_notes_a_network_change_and_leechers_leaving(self):
        import diag
        import stats
        import tempfile
        stats.STATE_DIR = diag.STATE_DIR = tempfile.mkdtemp()
        diag.events.clear()
        app.seen.update(network=None, leech={})
        crowd = {"hash": "c" * 40, "name": "Big", "num_incomplete": 24}
        app.watch({"connection_status": "connected"}, [crowd])
        app.watch({"connection_status": "firewalled"}, [{**crowd, "num_incomplete": 1}])
        messages = [e["msg"] for e in diag.events]
        self.assertTrue(any("connected" in m and "firewalled" in m for m in messages))
        self.assertTrue(any("24" in m and "Big" in m for m in messages))
        app.watch({"connection_status": "firewalled"}, [{**crowd, "num_incomplete": 0}])
        self.assertEqual(len(diag.events), 2)  # a small drop is not worth a line


if __name__ == "__main__":
    unittest.main()
