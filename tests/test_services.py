import time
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

    def test_seeder_limits(self):
        now = 1_800_000_000
        def t(title, seeders):
            return {"title": title, "seeders": seeders, "leechers": 40, "size": 2e9, "freeleech": 1.0,
                    "bonus": 1.0, "pub": now - 3600, "url": "u"}
        items = [t("none", 0), t("one", 1), t("few", 4), t("many", 30)]
        names = lambda rules: sorted(i["title"] for i in services.rank(items, "best", 10e9, rules, now))
        self.assertEqual(names({}), ["few", "many", "one"])                         # default: at least 1
        self.assertEqual(names({"max_seeders": 5}), ["few", "one"])                 # crowded swarms out
        self.assertEqual(names({"min_seeders": 3, "max_seeders": 10}), ["few"])
        self.assertEqual(names({"min_seeders": 0}), ["few", "many", "one"])         # never below one

    def test_dates_and_hashes_are_read(self):
        body = feed('<item><title>x</title><pubDate>Sun, 20 Dec 2026 21:49:20 +0000</pubDate>'
                    '<enclosure url="https://services.org/dl/x"/><torznab:attr name="infohash" value="ABC"/></item>')
        i = services.parse_items(body)[0]
        self.assertEqual((int(i["pub"]), i["infohash"]), (1797803360, "abc"))

    def test_a_refusal_pauses_the_host_and_waits_longer_each_time(self):
        import io
        import urllib.error
        import urllib.request
        services.pauses.clear()
        services.MIN_GAP, gap = 0, services.MIN_GAP
        calls = []
        body = b'<?xml version="1.0"?><error code="429" description="Rate limit exceeded. Retry in 37 seconds." />'
        def refuse(req, timeout=0):
            calls.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {}, io.BytesIO(body))
        real = urllib.request.urlopen
        urllib.request.urlopen = refuse
        self.addCleanup(setattr, urllib.request, "urlopen", real)
        self.addCleanup(setattr, services, "MIN_GAP", gap)
        self.addCleanup(services.pauses.clear)
        with self.assertRaises(ValueError) as e:
            services.fetch(API, "indexer.example")
        self.assertIn("slow down", str(e.exception))
        self.assertEqual(services.pauses["indexer.example"]["step"], 42)  # what it asked, plus a margin
        with self.assertRaises(ValueError):
            services.fetch(API, "indexer.example")
        self.assertEqual(len(calls), 1)  # during the pause nothing is sent
        services.pauses["indexer.example"]["until"] = time.time() - 1
        with self.assertRaises(ValueError):
            services.fetch(API, "indexer.example")
        self.assertEqual(services.pauses["indexer.example"]["step"], 84)  # again soon after: twice as long

    def test_the_wait_is_read_from_the_message(self):
        self.assertEqual(services.retry_in(b"Rate limit exceeded. Retry in 3 seconds."), 3)
        self.assertEqual(services.retry_in(b"retry after 2 min"), 120)
        self.assertEqual(services.retry_in(b"Rate limit exceeded"), 0)

    def test_a_rate_message_in_a_normal_answer_also_pauses(self):
        self.assertTrue(services.too_many(b'{"error": "Rate limit exceeded"}'))
        self.assertFalse(services.too_many(b"d8:announce...rate exceeded"))
        self.assertFalse(services.too_many(b"<rss><item><title>Pirate rate</title></item></rss>"))

    def test_requests_to_one_host_are_spaced(self):
        services.last_call["spaced.example"] = time.time()
        start = time.time()
        services.MIN_GAP, gap = 0.3, services.MIN_GAP
        self.addCleanup(setattr, services, "MIN_GAP", gap)
        services.wait_turn("spaced.example")
        self.assertGreaterEqual(time.time() - start, 0.25)

    def test_refuses_other_hosts(self):
        with self.assertRaises(ValueError):
            services.fetch("https://example.com/x.torrent", "indexer.example")


if __name__ == "__main__":
    unittest.main()
