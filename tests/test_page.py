"""Run from the repository root with:  python -m unittest discover tests

The texts of the server's page (raccontami_sync/page.html): each is there in every language of the page, and what
the server's window and icon open is a part the page has. And what keeps the page safe and whole: nothing from elsewhere,
nothing a strict Content-Security-Policy refuses, no deletion without its question."""

import re
import unittest
from pathlib import Path

from raccontami_sync import connect_window, tray

SCRIPT_START = "// Everything goes through the server's API"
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

    def test_every_marked_label_and_placeholder_has_its_text(self):
        self.assertEqual(set(), set(re.findall(r'data-t-(?:label|placeholder)="(\w+)"', PAGE)) - set(self.texts["en"]))

    def test_every_text_the_script_asks_for_is_there(self):
        self.assertEqual(set(), set(re.findall(r'\bt\("(\w+)"[,)]', PAGE)) - set(self.texts["en"]))

    def test_a_text_is_filled_in_with_the_same_values_in_every_language(self):
        def holes(code):
            return {key: set(re.findall(r"\{\d\}", text)) for key, text in self.texts[code].items()}
        self.assertEqual([holes("en")] * 2, [holes("it"), holes("tr")])


def colours(selector: str) -> dict[str, str]:
    """The colours a theme sets, by name."""
    block = re.search(r"^  " + re.escape(selector) + r" \{\n(.*?)^  \}", PAGE, re.S | re.M).group(1)
    return dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", block))


def contrast(one: str, other: str) -> float:
    """WCAG's contrast of two colours, from 1 to 21."""
    def light(colour):
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    dark, bright = sorted((light(one), light(other)))
    return (bright + 0.05) / (dark + 0.05)


class PageColoursTest(unittest.TestCase):
    THEMES = {":root": connect_window.LIGHT, ':root[data-theme="dark"]': connect_window.DARK}

    def test_the_page_has_the_colours_of_the_connect_window(self):
        for selector, window in self.THEMES.items():
            with self.subTest(selector):
                page = colours(selector)
                self.assertEqual(window, {name: page[name.replace("_", "-")] for name in window})

    def test_text_can_be_read_on_what_is_behind_it(self):
        pairs = [(text, behind) for text in ("text", "muted", "accent", "danger") for behind in ("page", "surface")]
        pairs += [("on-accent", "accent"), ("on-danger", "danger"), ("text", "mark"), ("text", "track"), ("accent", "tint")]
        for selector in self.THEMES:
            c = colours(selector)
            with self.subTest(selector):
                self.assertEqual([], [pair for pair in pairs if contrast(c[pair[0]], c[pair[1]]) < 4.5])


class PageSafetyTest(unittest.TestCase):
    """What a strict Content-Security-Policy refuses, and what would delete without asking."""

    def setUp(self):
        self.script = PAGE[PAGE.index(SCRIPT_START):]

    def test_nothing_is_loaded_from_elsewhere(self):
        self.assertEqual([], re.findall(r"""@import|url\(|<(?:script|img|iframe|source)[^>]*\ssrc=|<link(?![^>]*href="data:)[^>]*>""", PAGE))

    def test_no_handler_is_written_in_the_html(self):
        self.assertEqual([], re.findall(r"<[a-z][^>]*\son\w+\s*=", PAGE))

    def test_no_text_becomes_code_or_html(self):
        self.assertEqual([], re.findall(r"\beval\(|new Function|innerHTML|outerHTML|insertAdjacentHTML|document\.write|javascript:", PAGE))

    def test_the_browsers_own_questions_are_not_used(self):
        self.assertEqual([], re.findall(r"(?<!\w)(?:confirm|prompt|alert)\(", self.script))

    def test_every_question_is_waited_for(self):
        """ask() and sure() give a promise, which is true for whoever does not await it: it would delete without an answer."""
        asked = re.findall(r"(\w+) (?:ask|sure)\(", re.sub(r"//.*", "", self.script))
        self.assertEqual({"function", "return", "await"}, set(asked))

    def test_every_question_is_written_where_it_is_checked(self):  # !sure( or (ask( would slip past the test above
        self.assertEqual([], re.findall(r"[^\w\s](?:ask|sure)\(", re.sub(r"//.*", "", self.script)))

    def test_every_part_the_script_uses_is_on_the_page(self):
        self.assertEqual(set(), set(re.findall(r'\$\("(\w+)"\)', self.script)) - set(re.findall(r'\sid="(\w+)"', PAGE)))

    def test_every_link_at_the_top_goes_to_a_part_of_the_page(self):
        nav = re.search(r"<nav.*?</nav>", PAGE, re.S).group(0)
        wanted = re.findall(r'href="#(\w+)"', nav) + re.findall(r'data-part="(\w+)"', nav)
        self.assertEqual([], [name for name in wanted if f'id="{name}"' not in PAGE])


if __name__ == "__main__":
    unittest.main()
