import glob
import re
import unittest

import i18n


class Translations(unittest.TestCase):
    def test_every_string_has_a_french_version(self):
        used = set()
        for path in glob.glob("app/*.html") + glob.glob("app/*.js"):
            used |= set(re.findall(r"\{\{(.+?)\}\}", open(path, encoding="utf-8").read()))
        for path in glob.glob("app/*.py"):
            if not path.endswith("i18n.py"):
                used |= set(re.findall(r'\b(?:t|tr)\("(.*?)"\)', open(path, encoding="utf-8").read()))
        self.assertEqual(sorted(used - set(i18n.FR)), [])
        self.assertEqual(sorted(set(i18n.FR) - used), [])

    def test_quotes_cannot_break_scripts(self):
        for english, french in i18n.FR.items():
            self.assertNotIn("'", english + french)


if __name__ == "__main__":
    unittest.main()
