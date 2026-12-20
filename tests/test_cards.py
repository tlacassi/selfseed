import json
import os
import tempfile
import unittest

import cards

DATA = {"transfer": {"up": 300, "down": 100}, "levels": [{"n": 4}]}


class Cards(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, cards.CARDS_DIR = folder.name, folder.name
        cards.cache.clear()
        real = cards.fetch
        self.addCleanup(setattr, cards, "fetch", real)
        cards.fetch = lambda url, token: DATA

    def write(self, name, text):
        with open(os.path.join(self.folder, name), "w") as f:
            f.write(text)

    def test_values_and_ratio_without_leaking_the_token(self):
        self.write("a.json", json.dumps({"title": "A", "url": "https://x.example/me", "token": "s3cret", "fields": [
            {"label": "Up", "value": "transfer.up", "format": "bytes"},
            {"label": "Ratio", "value": "transfer.up / transfer.down", "format": "ratio", "storage": True},
            {"label": "Level", "value": "levels.0.n", "format": "number"},
            {"label": "Missing", "value": "nope.nope"}]}))
        card = cards.load()[0]
        self.assertEqual([f["value"] for f in card["fields"]], [300, 3.0, 4, None])
        self.assertNotIn("s3cret", json.dumps(card))
        self.assertNotIn("x.example", json.dumps(card))

    def test_broken_file_does_not_hide_the_others(self):
        self.write("a.json", "{oops")
        self.write("b.json", "[]")
        self.write("c.json", json.dumps({"title": "C", "url": "https://x.example", "fields": []}))
        found = cards.load()
        self.assertEqual([bool(c.get("error")) for c in found], [True, True, False])

    def test_new_token_keeps_the_address(self):
        self.write("a.json", json.dumps({"title": "A", "url": "https://x.example", "token": "old", "fields": []}))
        cards.set_token("a.json", " new-key ")
        with open(os.path.join(self.folder, "a.json")) as f:
            self.assertEqual(json.load(f), {"title": "A", "url": "https://x.example", "token": "new-key", "fields": []})
        for card_id, token in (("../a.json", "k"), ("a.json", "two words"), ("a.json", "")):
            with self.assertRaises(ValueError):
                cards.set_token(card_id, token)

    def test_https_only(self):
        self.doCleanups()
        with self.assertRaises(ValueError):
            cards.fetch("http://x.example", "s3cret")


if __name__ == "__main__":
    unittest.main()
