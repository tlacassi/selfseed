import unittest

import services


def item(name, seeders, peers):
    return (f'<item><title>{name}</title><enclosure url="https://services.org/dl/{name}"/>'
            f'<torznab:attr name="seeders" value="{seeders}"/>'
            f'<torznab:attr name="peers" value="{peers}"/></item>')


def feed(*items):
    return ('<rss xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>'
            + "".join(items) + "</channel></rss>").encode()


API = "https://indexeur.example/api/torznab"
SERVICE = {"id": "ex", "name": "Exemple", "url": API, "key": "cle"}


class Services(unittest.TestCase):
    def test_keys_stay_private_and_never_follow_a_new_host(self):
        self.assertNotIn("cle", str(services.public(SERVICE)))
        self.assertEqual(services.clean({"name": "Exemple", "url": API}, SERVICE)["key"], "cle")
        with self.assertRaises(ValueError):
            services.clean({"name": "x", "url": "https://autre.example/api"}, SERVICE)
        with self.assertRaises(ValueError):
            services.clean({"name": "x", "url": "http://indexeur.example/api", "key": "k"})

    def test_sorted_by_popularity_across_pages(self):
        pages = [feed(*(item(f"p{n}", 1, 1) for n in range(100))), feed(item("vedette", 40, 60))]
        services.fetch, real = lambda url, host: pages.pop(0), services.fetch
        self.addCleanup(setattr, services, "fetch", real)
        found = services.find(SERVICE, force=True)
        items = services.rank(found, "popular", 1e12)
        self.assertEqual((items[0]["title"], items[0]["leechers"], len(found)), ("vedette", 20, 101))
        self.assertNotIn("url", items[0])

    def test_optimised_prefers_demand_over_crowd(self):
        def t(title, seeders, leechers, size=2e9, freeleech=1.0):
            return {"title": title, "seeders": seeders, "leechers": leechers, "size": size,
                    "freeleech": freeleech, "bonus": 1.0, "url": "u"}
        items = [t("foule", 500, 100), t("demande", 2, 30), t("seul", 0, 1),
                 t("enorme", 0, 99, size=100e9), t("minuscule", 0, 99, size=5e7), t("gratuit", 500, 100, freeleech=0.0)]
        self.assertEqual([i["title"] for i in services.rank(items, "best", 10e9)], ["demande", "gratuit", "foule"])

    def test_refuses_other_hosts(self):
        with self.assertRaises(ValueError):
            services.fetch("https://example.com/x.torrent", "indexeur.example")


if __name__ == "__main__":
    unittest.main()
