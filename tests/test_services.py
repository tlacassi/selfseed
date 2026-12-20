import unittest

import services


def item(name, seeders, peers):
    return (f'<item><title>{name}</title><enclosure url="https://services.org/dl/{name}"/>'
            f'<torznab:attr name="seeders" value="{seeders}"/>'
            f'<torznab:attr name="peers" value="{peers}"/></item>')


def feed(*items):
    return ('<rss xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>'
            + "".join(items) + "</channel></rss>").encode()


API = "https://indexer.example/api/torznab"
SERVICE = {"id": "ex", "name": "Example", "url": API, "key": "secret"}


class Services(unittest.TestCase):
    def test_keys_stay_private_and_never_follow_a_new_host(self):
        self.assertNotIn("secret", str(services.public(SERVICE)))
        self.assertEqual(services.clean({"name": "Example", "url": API}, SERVICE)["key"], "secret")
        with self.assertRaises(ValueError):
            services.clean({"name": "x", "url": "https://other.example/api"}, SERVICE)
        with self.assertRaises(ValueError):
            services.clean({"name": "x", "url": "http://indexer.example/api", "key": "k"})

    def test_a_web_page_is_explained(self):
        with self.assertRaises(ValueError) as e:
            services.parse_items(b"<!DOCTYPE html><html><head></head></html>")
        self.assertIn("web page", str(e.exception))

    def test_sorted_by_popularity_across_pages(self):
        pages = [feed(*(item(f"p{n}", 1, 1) for n in range(100))), feed(item("star", 40, 60))]
        services.fetch, real = lambda url, host: pages.pop(0), services.fetch
        self.addCleanup(setattr, services, "fetch", real)
        found = services.find(SERVICE, force=True)
        items = services.rank(found, "popular", 1e12)
        self.assertEqual((items[0]["title"], items[0]["leechers"], len(found)), ("star", 20, 101))
        self.assertNotIn("url", items[0])

    def test_optimised_weighs_gain_against_cost(self):
        now = 1_800_000_000
        def t(title, seeders, leechers, size=2e9, freeleech=1.0, hours=30):
            return {"title": title, "seeders": seeders, "leechers": leechers, "size": size,
                    "freeleech": freeleech, "bonus": 1.0, "pub": now - hours * 3600, "url": "u"}
        items = [t("crowd", 500, 100), t("demand", 2, 30), t("nobody to download from", 0, 9),
                 t("huge", 1, 99, size=100e9), t("tiny", 1, 99, size=5e7), t("free crowd", 500, 100, freeleech=0.0),
                 t("old and rare", 1, 4, hours=24 * 30), t("fresh", 2, 30, hours=2)]
        ranked = services.rank(items, "best", 10e9, now=now)
        self.assertEqual([i["title"] for i in ranked], ["fresh", "demand", "old and rare", "free crowd"])
        self.assertIsNone(ranked[3]["expected"])  # freeleech costs nothing
        self.assertIn("rare", ranked[2]["kinds"])
        self.assertIn("new", ranked[0]["kinds"])
        # A site-wide freeleech makes every download free.
        free = services.rank(items, "best", 10e9, {"freeleech_all": True}, now=now)
        self.assertTrue(all(i["cost"] == 0 for i in free))
        self.assertNotIn("url", ranked[0])
        self.assertNotIn("infohash", ranked[0])

    def test_dates_and_hashes_are_read(self):
        body = feed('<item><title>x</title><pubDate>Sun, 20 Dec 2026 21:49:20 +0000</pubDate>'
                    '<enclosure url="https://services.org/dl/x"/><torznab:attr name="infohash" value="ABC"/></item>')
        i = services.parse_items(body)[0]
        self.assertEqual((int(i["pub"]), i["infohash"]), (1797803360, "abc"))

    def test_refuses_other_hosts(self):
        with self.assertRaises(ValueError):
            services.fetch("https://example.com/x.torrent", "indexer.example")


if __name__ == "__main__":
    unittest.main()
