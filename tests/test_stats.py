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
        stats.record(50, 5, noon)  # qBittorrent a redémarré
        r = stats.summary(noon)
        self.assertEqual((r["all"]["up"], r["all"]["down"]), (350, 15))
        self.assertEqual((r["today"]["up"], r["hour"]["up"]), (250, 250))
        self.assertEqual((len(r["hour"]["series"]), len(r["today"]["series"]), len(r["all"]["series"])), (60, 24, 2))


if __name__ == "__main__":
    unittest.main()
