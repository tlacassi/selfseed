import unittest

import services
import suggest

NOW = 1_800_000_000
RULES = {**services.RULES, "min_expected": 1.0}


def item(n, seeders=2, leechers=20, size=2e9, freeleech=1.0, infohash=""):
    return {"id": n, "title": n, "seeders": seeders, "leechers": leechers, "size": size, "freeleech": freeleech,
            "bonus": 1.0, "pub": NOW - 3600 * 30, "infohash": infohash, "url": "https://x/" + n}


class Suggestions(unittest.TestCase):
    def setUp(self):
        suggest.catalog.clear()
        suggest.cursor.clear()
        self.pages = {}
        real = (services.find, services.page)
        services.find = lambda s, force=False: self.pages.get("new", [])
        services.page = lambda s, offset: self.pages.get(offset, [])
        self.addCleanup(lambda: (setattr(services, "find", real[0]), setattr(services, "page", real[1])))

    def scan(self, now=NOW):
        return suggest.scan([{"id": "svc", "name": "Svc"}], now)

    def best(self, budget=1e12, guard=False, owned=(), hidden=(), room=1e12):
        return [i["title"] for i in suggest.best(RULES, set(owned), set(), set(hidden), budget, room, guard, NOW)]

    def test_new_and_older_pages_end_up_in_the_list(self):
        first = services.PAGES * 100
        self.pages = {"new": [item("new")], first: [item("older", seeders=1, leechers=5)], first + 100: []}
        self.scan()
        self.assertEqual(sorted(self.best()), ["new", "older"])
        self.assertEqual(suggest.cursor["svc"], services.PAGES)  # the end was reached: start again

    def test_the_deep_cursor_moves_back_in_time(self):
        self.pages = {o: [item(f"p{o}")] * 100 for o in range(0, 10000, 100)}
        self.scan()
        self.assertEqual(suggest.cursor["svc"], services.PAGES + suggest.DEEP_PAGES)
        self.scan()
        self.assertEqual(suggest.cursor["svc"], services.PAGES + 2 * suggest.DEEP_PAGES)

    def test_pages_read_before_a_refusal_are_kept(self):
        first = services.PAGES * 100
        def page(s, offset):
            if offset > first:
                raise ValueError("slow down")
            return [item("deep")] * 100
        services.page = page
        self.pages = {"new": [item("new")]}
        self.assertEqual(len(self.scan()), 1)
        self.assertEqual(sorted(self.best()), ["deep", "new"])
        self.assertEqual(suggest.cursor["svc"], services.PAGES + 1)  # the next scan goes on from there

    def test_already_owned_hidden_over_budget_and_guard(self):
        self.pages = {"new": [item("mine", infohash="aa"), item("hidden"), item("big", size=12e9),
                              item("free", freeleech=0.0), item("ok")]}
        self.scan()
        self.assertEqual(sorted(self.best(owned={"aa"}, hidden={"svc:hidden"}, budget=5e9)), ["free", "ok"])
        self.assertEqual(self.best(guard=True), ["free"])
        self.assertNotIn("big", self.best(room=5e9))

    def test_gone_or_empty_torrents_leave_the_catalogue(self):
        self.pages = {"new": [item("a"), item("b")]}
        self.scan()
        self.pages = {"new": [item("a", leechers=0)]}
        self.scan(NOW + 3600)
        self.assertEqual(self.best(), ["b"])
        self.pages = {}
        self.scan(NOW + 100 * 3600)
        self.assertEqual(self.best(), [])

    def test_a_failing_service_is_reported_not_raised(self):
        def boom(s, force=False):
            raise ValueError("Invalid API Key")
        services.find = boom
        self.assertEqual(self.scan(), ["Svc: Invalid API Key"])
        self.assertIn("Invalid API Key", suggest.state["error"])


if __name__ == "__main__":
    unittest.main()
