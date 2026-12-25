"""Run from the repository root with:  python -m unittest discover tests"""

import json
import tempfile
import unittest
from pathlib import Path

from raccontami_sync import notes
from raccontami_sync.notes import Notes, TooLarge, merge, valid
from test_unfinished import APP_UNREACHABLE_MARKS
from test_uploads import MISSING, run_in_a_home

BOOK = "0123456789abcdef0123456789abcdef"
OTHER = "fedcba9876543210fedcba9876543210"
NOW = 1_000_000


def note(at: int = 1000, note_id: str = "n1", **more) -> dict:
    return {"id": note_id, "first": 3, "last": 5, "quote": "tre quattro cinque", "chapter": "Uno", "color": "green", "note": "",
            "createdAt": at, "editedAt": at, **more}


def mark(at: int, note_id: str = "n1") -> dict:
    return {"id": note_id, "at": at}


class NotesCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "notes"
        self.notes = Notes(self.folder, clock=lambda: NOW)

    def put(self, *sent: dict, deleted=(), title: str = "Un libro", lang: str = "it", key: str = BOOK) -> dict:
        return self.notes.put(key, *valid(key, {"title": title, "lang": lang, "notes": list(sent), "deleted": list(deleted)}))

    def texts(self, book: dict) -> list[str]:
        return [n["note"] for n in book["notes"]]


class MergeTest(NotesCase):
    def test_notes_added_on_two_devices_are_both_kept(self):
        self.put(note(1000, "n1"))
        self.assertEqual(["n1", "n2"], [n["id"] for n in self.put(note(2000, "n2"))["notes"]])

    def test_a_note_that_is_missing_is_not_deleted(self):
        self.put(note())
        self.assertEqual(1, len(self.put()["notes"]))

    def test_the_newer_edit_wins(self):
        self.put(note(1000, note="first"))
        self.assertEqual(["second"], self.texts(self.put(note(1000, note="second", editedAt=2000))))

    def test_an_older_edit_loses(self):
        self.put(note(1000, note="second", editedAt=2000))
        self.assertEqual(["second"], self.texts(self.put(note(1000, note="first"))))

    def test_of_the_same_edit_time_the_one_created_later_wins(self):
        self.put(note(1000, note="late", createdAt=900))
        self.assertEqual(["late"], self.texts(self.put(note(1000, note="early", createdAt=800))))

    def test_two_versions_of_the_same_time_give_the_same_result_in_either_order(self):
        one, two = note(note="one"), note(note="two")
        self.put(one)
        first = self.put(two)
        self.put(two, key=OTHER)
        self.assertEqual(first["notes"], self.put(one, key=OTHER)["notes"])

    def test_a_delete_after_the_edit_wins(self):
        self.put(note(1000))
        self.assertEqual([], self.put(deleted=[mark(2000)])["notes"])

    def test_a_delete_at_the_time_of_the_edit_wins(self):
        self.put(note(1000))
        self.assertEqual([], self.put(deleted=[mark(1000)])["notes"])

    def test_a_deleted_note_leaves_its_mark(self):
        self.put(note(1000))
        self.assertEqual([mark(2000)], self.put(deleted=[mark(2000)])["deleted"])

    def test_an_older_copy_does_not_bring_a_deleted_note_back(self):
        self.put(deleted=[mark(2000)])
        self.assertEqual([], self.put(note(1000))["notes"])

    def test_a_note_changed_after_the_delete_comes_back(self):
        self.put(deleted=[mark(2000)])
        self.assertEqual(1, len(self.put(note(1000, editedAt=3000))["notes"]))

    def test_a_note_that_came_back_loses_its_mark(self):
        self.put(deleted=[mark(2000)])
        self.assertEqual([], self.put(note(3000))["deleted"])

    def test_an_older_delete_does_not_take_a_newer_note(self):
        self.put(note(3000))
        self.assertEqual(1, len(self.put(deleted=[mark(2000)])["notes"]))

    def test_the_latest_mark_of_a_note_is_kept(self):
        self.put(deleted=[mark(3000)])
        self.assertEqual([mark(3000)], self.put(deleted=[mark(2000)])["deleted"])

    def test_a_note_and_its_delete_sent_together_are_a_delete(self):
        self.assertEqual([], self.put(note(1000), deleted=[mark(2000)])["notes"])

    def test_a_time_ahead_of_the_servers_clock_becomes_the_servers_time(self):
        kept = self.put(note(NOW * 9))["notes"][0]
        self.assertEqual((NOW, NOW), (kept["createdAt"], kept["editedAt"]))

    def test_a_delete_from_a_fast_clock_is_at_the_servers_time(self):
        self.assertEqual([mark(NOW)], self.put(deleted=[mark(NOW * 9)])["deleted"])

    def test_an_empty_title_keeps_the_one_known(self):
        self.put(note(), title="Un libro")
        self.assertEqual("Un libro", self.put(title="", lang="")["title"])

    def test_a_new_title_replaces_the_old(self):
        self.put(note(), title="Vecchio")
        self.assertEqual("Nuovo", self.put(title="Nuovo")["title"])

    def test_the_time_of_a_book_is_that_of_its_newest_note_or_mark(self):
        self.assertEqual(5000, self.put(note(1000), deleted=[mark(5000, "n2")])["updatedAt"])

    def test_a_book_with_nothing_in_it_has_time_zero(self):
        self.assertEqual(0, self.put()["updatedAt"])

    def test_sending_the_answer_back_changes_nothing(self):
        first = self.put(note(1000), deleted=[mark(2000, "n2")])
        self.assertEqual(first, self.put(*first["notes"], deleted=first["deleted"]))

    def test_more_notes_than_the_limit_after_merging_are_refused(self):
        many = [note(1000, f"n{k}") for k in range(notes.MAX_NOTES)]
        known = merge(None, BOOK, "", "", many, [], NOW)
        with self.assertRaises(TooLarge):
            merge(known, BOOK, "", "", [note(1000, "one-more")], [], NOW)

    def test_a_book_larger_than_the_limit_is_refused(self):
        with self.assertRaises(TooLarge):
            merge(None, BOOK, "", "", [note(1000, f"n{k}", quote="x" * notes.MAX_TEXT) for k in range(900)], [], NOW)


class StoreTest(NotesCase):
    def test_an_unknown_book_has_no_notes(self):
        self.assertIsNone(self.notes.get(BOOK))

    def test_notes_are_still_there_after_a_restart(self):
        kept = self.put(note())
        self.assertEqual(kept, Notes(self.folder).get(BOOK))

    def test_a_damaged_file_counts_as_no_notes(self):
        self.put(note())
        (self.folder / f"{BOOK}.json").write_text("{cut sho", encoding="utf-8")
        self.assertIsNone(self.notes.get(BOOK))

    def test_a_file_changed_by_hand_does_not_stop_the_list(self):
        self.put(note())
        (self.folder / f"{OTHER}.json").write_text('{"notes": 7}', encoding="utf-8")
        self.assertEqual([BOOK], [b["key"] for b in self.notes.all()])

    def test_the_list_has_the_last_changed_first(self):
        self.put(note(1000))
        self.put(note(2000), key=OTHER)
        self.assertEqual([OTHER, BOOK], [b["key"] for b in self.notes.all()])

    def test_the_list_says_how_many_notes_a_book_has(self):
        self.put(note(1000, "n1"), note(1000, "n2"), deleted=[mark(1000, "n3")])
        self.assertEqual([{"key": BOOK, "title": "Un libro", "lang": "it", "count": 2, "updatedAt": 1000}], self.notes.all())

    def test_a_deleted_book_is_gone(self):
        self.put(note())
        self.notes.delete(BOOK)
        self.assertEqual([], self.notes.all())

    def test_deleting_an_unknown_book_says_so(self):
        self.assertFalse(self.notes.delete(BOOK))

    def test_a_key_that_is_a_path_reaches_no_file(self):
        (Path(self.tmp.name) / "outside.json").write_text("{}", encoding="utf-8")
        self.assertFalse(self.notes.delete("../outside"))


class ValidTest(unittest.TestCase):
    def test_a_note_without_its_optional_fields_gets_them(self):
        sent = {k: v for k, v in note(1000).items() if k not in ("chapter", "note", "editedAt")}
        _, _, kept, _ = valid(BOOK, {"notes": [sent], "deleted": []})
        self.assertEqual(("", "", 1000), (kept[0]["chapter"], kept[0]["note"], kept[0]["editedAt"]))

    def test_a_lost_place_is_minus_one(self):
        self.assertIsNotNone(valid(BOOK, {"notes": [note(first=-1, last=-1)]}))

    def test_a_note_that_does_not_fit_is_refused(self):
        bad = {
            "no id": {"id": None}, "an id that is a path": {"id": "../x"}, "an id with a line end": {"id": "n1\n"},
            "a long id": {"id": "x" * 65}, "a first below -1": {"first": -2}, "a last that is a text": {"last": "5"},
            "a first that is a bool": {"first": True}, "no quote": {"quote": None},
            "a long quote": {"quote": "x" * (notes.MAX_TEXT + 1)}, "a long chapter": {"chapter": "x" * 301},
            "a long note": {"note": "x" * (notes.MAX_TEXT + 1)}, "half a character": {"note": "\ud800"},
            "another colour": {"color": "yellow"}, "no createdAt": {"createdAt": None}, "a createdAt below 0": {"createdAt": -1},
            "an editedAt that is a bool": {"editedAt": True}, "an editedAt that is a fraction": {"editedAt": 1.5},
        }
        for why, change in bad.items():
            with self.subTest(why):
                self.assertIsNone(valid(BOOK, {"notes": [note(**change)], "deleted": []}))

    def test_a_body_that_does_not_fit_is_refused(self):
        bad = {
            "not an object": [], "notes not a list": {"notes": {}}, "deleted not a list": {"deleted": 1},
            "a note that is no object": {"notes": ["n1"]}, "a long title": {"title": "x" * 301},
            "a long language": {"lang": "x" * 21}, "a title that is a number": {"title": 1},
            "a mark without a time": {"deleted": [{"id": "n1"}]}, "a mark at 0": {"deleted": [mark(0)]},
            "a mark at a bool": {"deleted": [mark(True)]}, "too many notes": {"notes": [note()] * (notes.MAX_NOTES + 1)},
            "too many marks": {"deleted": [mark(1)] * (notes.MAX_DELETED + 1)},
        }
        for why, body in bad.items():
            with self.subTest(why):
                self.assertIsNone(valid(BOOK, body))

    def test_a_key_that_is_not_a_books_hash_is_refused(self):
        for bad in ("", "xyz", "0" * 15, "0" * 65, BOOK.upper(), BOOK + "\n"):
            with self.subTest(bad):
                self.assertIsNone(valid(bad, {"notes": [], "deleted": []}))


# the requests, tried in a Python of its own (run_in_a_home)
_ROUTES = """
import errno, json
from unittest import mock
from starlette.testclient import TestClient
from raccontami_sync import app as server

phone = TestClient(server.app, raise_server_exceptions=False, headers={"Authorization": "Bearer test"})
stranger = TestClient(server.app, raise_server_exceptions=False)
BOOK = "0123456789abcdef0123456789abcdef"
NOTE = {"id": "n1", "first": 0, "last": 1, "quote": "Once upon", "color": "blue", "createdAt": 1000}
SENT = {"title": "Tales", "lang": "en", "notes": [NOTE], "deleted": []}


def answer(r):
    return [r.status_code, r.json()]


out = {"health": phone.get("/v1/health").json()["capabilities"],
       "empty": answer(phone.get("/v1/notes")),
       "unknown": answer(phone.get(f"/v1/notes/{BOOK}")),
       "bad_key": [phone.get("/v1/notes/xyz").status_code, phone.delete("/v1/notes/xyz").status_code,
                   phone.put("/v1/notes/xyz", json=SENT).status_code],
       "bad_body": answer(phone.put(f"/v1/notes/{BOOK}", json={"notes": [{}], "deleted": []})),
       "no_token": [stranger.get("/v1/notes").status_code, stranger.put(f"/v1/notes/{BOOK}", json=SENT).status_code,
                    stranger.delete(f"/v1/notes/{BOOK}").status_code],
       "large": phone.put(f"/v1/notes/{BOOK}", content=b" " * (16 * 1024 ** 2 + 1)).status_code}
with mock.patch("raccontami_sync.notes.write_json", side_effect=OSError(errno.ENOSPC, "full")):
    out["full"] = answer(phone.put(f"/v1/notes/{BOOK}", json=SENT))
out["put"] = answer(phone.put(f"/v1/notes/{BOOK}", json=SENT))
out["get"] = answer(phone.get(f"/v1/notes/{BOOK}"))
out["list"] = answer(phone.get("/v1/notes"))
out["delete"] = answer(phone.delete(f"/v1/notes/{BOOK}"))
out["again"] = answer(phone.delete(f"/v1/notes/{BOOK}"))
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_ROUTES)

    def test_health_says_the_server_takes_notes(self):
        self.assertIn("notes", self.out["health"])

    def test_the_list_is_empty_at_first(self):
        self.assertEqual([200, {"books": []}], self.out["empty"])

    def test_an_unknown_book_is_404(self):
        self.assertEqual(404, self.out["unknown"][0])

    def test_a_key_that_does_not_fit_is_400(self):
        self.assertEqual([400, 400, 400], self.out["bad_key"])

    def test_a_body_that_does_not_fit_is_400(self):
        self.assertEqual(400, self.out["bad_body"][0])

    def test_every_route_needs_the_token(self):
        self.assertEqual([401, 401, 401], self.out["no_token"])

    def test_a_body_over_16_mb_is_413(self):
        self.assertEqual(413, self.out["large"])

    def test_a_full_drive_is_507(self):
        self.assertEqual(507, self.out["full"][0])

    def test_a_put_answers_with_the_merged_book(self):
        self.assertEqual([200, ["n1"], 1000], [self.out["put"][0], [n["id"] for n in self.out["put"][1]["notes"]],
                                               self.out["put"][1]["updatedAt"]])

    def test_a_get_gives_what_the_put_answered(self):
        self.assertEqual(self.out["put"], self.out["get"])

    def test_the_list_has_the_book(self):
        self.assertEqual([200, {"books": [{"key": BOOK, "title": "Tales", "lang": "en", "count": 1, "updatedAt": 1000}]}],
                         self.out["list"])

    def test_a_delete_says_which_book(self):
        self.assertEqual([200, {"deleted": BOOK}], self.out["delete"])

    def test_a_second_delete_is_404(self):
        self.assertEqual(404, self.out["again"][0])

    def test_no_error_holds_a_word_the_app_takes_for_an_unreachable_server(self):
        said = json.dumps([v for v in self.out.values() if isinstance(v, list) and len(v) == 2]).lower()
        self.assertEqual([], [m for m in APP_UNREACHABLE_MARKS if m in said])


if __name__ == "__main__":
    unittest.main()
