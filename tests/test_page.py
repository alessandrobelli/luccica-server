"""Run from the repository root with:  python -m unittest discover tests

The texts of the server's page (raccontami_sync/page.html): each is there in every language of the page, and what
the server's window and icon open is a part the page has."""

import re
import unittest
from pathlib import Path

from raccontami_sync import tray

PAGE = (Path(__file__).resolve().parent.parent / "raccontami_sync" / "page.html").read_text(encoding="utf-8")


def texts() -> dict[str, dict[str, str]]:
    """TEXTS as the page has it: language -> key -> text."""
    block = re.search(r"^const TEXTS = \{\n(.*?)^\};", PAGE, re.S | re.M).group(1)
    return {code: dict(re.findall(r'(?:^|[,{]\s*|\s)(\w+): "((?:[^"\\]|\\.)*)"', body))
            for code, body in re.findall(r"^  (\w\w): \{\n(.*?)^  \},", block, re.S | re.M)}


class PageTextsTest(unittest.TestCase):
    def setUp(self):
        self.texts = texts()

    def test_every_text_is_in_every_language(self):
        missing = {code: set(self.texts["en"]) ^ set(self.texts[code]) for code in ("it", "tr")}
        self.assertEqual({"it": set(), "tr": set()}, missing)

    def test_every_marked_element_has_its_text(self):
        self.assertEqual(set(), set(re.findall(r'data-t="(\w+)"', PAGE)) - set(self.texts["en"]))

    def test_the_languages_are_named_as_in_the_phone_app(self):  # voiceSectionTitle in the app's i18n files
        names = {"en": "Voices for new stories", "it": "Voci per le nuove storie", "tr": "Yeni hikâyelerin sesleri"}
        self.assertEqual([], [code for code, name in names.items() if name not in self.texts[code]["langNote"]])

    def test_what_the_window_and_the_icon_open_is_on_the_page(self):
        self.assertIn(f'id="{tray.languages_url("").lstrip("#")}"', PAGE)


if __name__ == "__main__":
    unittest.main()
