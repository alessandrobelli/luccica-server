"""Run from the repository root with:  python -m unittest discover tests"""

import json
import tempfile
import unittest
from pathlib import Path

from raccontami_sync import groups
from raccontami_sync.groups import Groups, TooMany, merge, valid
from test_unfinished import APP_UNREACHABLE_MARKS
from test_uploads import MISSING, run_in_a_home

NOW = 1_000_000
EMPTY = {"updatedAt": 0, "groups": [], "deleted": []}


def group(at: int = 1000, group_id: str = "g1", books=("a", "b"), **more) -> dict:
    return {"id": group_id, "name": "Saga", "bookIds": list(books), "createdAt": at, "updatedAt": at, **more}


def mark(at: int, group_id: str = "g1") -> dict:
    return {"id": group_id, "at": at}


class GroupsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "groups.json"
        self.groups = Groups(self.file, clock=lambda: NOW)

    def put(self, *sent: dict, deleted=()) -> dict:
        return self.groups.put(*valid({"groups": list(sent), "deleted": list(deleted)}))

    def books(self, kept: dict) -> dict:
        return {g["id"]: g["bookIds"] for g in kept["groups"]}


class MergeTest(GroupsCase):
    def test_there_are_no_groups_at_first(self):
        self.assertEqual(EMPTY, self.groups.get())

    def test_groups_from_two_devices_are_both_kept(self):
        self.put(group(1000, "g1"))
        self.assertEqual(["g1", "g2"], list(self.books(self.put(group(2000, "g2", ("c", "d"))))))

    def test_a_newer_rename_wins(self):
        self.put(group(1000))
        self.assertEqual("Nuovo", self.put(group(1000, name="Nuovo", updatedAt=2000))["groups"][0]["name"])

    def test_an_older_rename_loses(self):
        self.put(group(1000, name="Nuovo", updatedAt=2000))
        self.assertEqual("Nuovo", self.put(group(1000, name="Vecchio"))["groups"][0]["name"])

    def test_a_newer_change_of_books_wins(self):
        self.put(group(1000))
        self.assertEqual({"g1": ["a", "c"]}, self.books(self.put(group(1000, books=("a", "c"), updatedAt=2000))))

    def test_a_group_missing_from_a_put_is_not_deleted(self):
        self.put(group())
        self.assertEqual(1, len(self.put()["groups"]))

    def test_a_delete_after_the_change_wins(self):
        self.put(group(1000))
        self.assertEqual(([], [mark(1000)]), (lambda k: (k["groups"], k["deleted"]))(self.put(deleted=[mark(1000)])))

    def test_a_group_changed_after_the_delete_comes_back_without_its_mark(self):
        self.put(deleted=[mark(2000)])
        kept = self.put(group(1000, updatedAt=3000))
        self.assertEqual((["g1"], []), ([g["id"] for g in kept["groups"]], kept["deleted"]))

    def test_an_older_copy_does_not_bring_a_deleted_group_back(self):
        self.put(deleted=[mark(2000)])
        self.assertEqual([], self.put(group(1000))["groups"])

    def test_a_book_in_two_groups_stays_in_the_newer(self):
        self.put(group(1000, "old", ("a", "b", "c")))
        self.assertEqual({"old": ["a", "b"], "new": ["c", "d"]}, self.books(self.put(group(2000, "new", ("c", "d")))))

    def test_a_group_left_with_one_book_is_dropped(self):
        self.put(group(1000, "old", ("a", "b")))
        self.assertEqual({"new": ["b", "c"]}, self.books(self.put(group(2000, "new", ("b", "c")))))

    def test_a_dropped_group_takes_no_book_from_an_older_one(self):
        kept = self.put(group(3000, "new", ("a", "b")), group(2000, "middle", ("b", "c")), group(1000, "old", ("c", "d")))
        self.assertEqual({"old": ["c", "d"], "new": ["a", "b"]}, self.books(kept))

    def test_two_groups_end_the_same_in_either_order(self):
        one, two = group(1000, "g1", ("a", "b", "c")), group(2000, "g2", ("c", "d"))
        self.assertEqual(merge(merge(EMPTY, [one], [], NOW), [two], [], NOW), merge(merge(EMPTY, [two], [], NOW), [one], [], NOW))

    def test_sending_the_answer_back_changes_nothing(self):
        first = self.put(group(1000), deleted=[mark(2000, "g2")])
        self.assertEqual(first, self.put(*first["groups"], deleted=first["deleted"]))

    def test_books_the_library_does_not_have_are_kept(self):
        self.assertEqual({"g1": ["never-sent", "nor-this"]}, self.books(self.put(group(books=("never-sent", "nor-this")))))

    def test_times_ahead_of_the_servers_clock_become_the_servers_time(self):
        kept = self.put(group(NOW * 9), deleted=[mark(NOW * 9, "g2")])
        self.assertEqual((NOW, NOW, NOW), (kept["groups"][0]["createdAt"], kept["groups"][0]["updatedAt"], kept["deleted"][0]["at"]))

    def test_the_time_is_that_of_the_newest_group_or_mark(self):
        self.assertEqual(5000, self.put(group(1000), deleted=[mark(5000, "g2")])["updatedAt"])

    def test_groups_are_still_there_after_a_restart(self):
        kept = self.put(group())
        self.assertEqual(kept, Groups(self.file).get())

    def test_a_damaged_file_counts_as_no_groups(self):
        self.put(group())
        self.file.write_text("{cut sho", encoding="utf-8")
        self.assertEqual(EMPTY, self.groups.get())

    def test_more_groups_than_the_limit_after_merging_are_refused(self):
        many = [group(1000, f"g{k}", (f"a{k}", f"b{k}")) for k in range(groups.MAX_GROUPS)]
        known = merge(EMPTY, many, [], NOW)
        with self.assertRaises(TooMany):
            merge(known, [group(1000, "one-more", ("x", "y"))], [], NOW)


class ValidTest(unittest.TestCase):
    def test_a_group_without_a_name_or_a_change_gets_them(self):
        kept, _ = valid({"groups": [{"id": "g1", "bookIds": ["a", "b"], "createdAt": 7}]})
        self.assertEqual(("", 7), (kept[0]["name"], kept[0]["updatedAt"]))

    def test_a_group_that_does_not_fit_is_refused(self):
        bad = {
            "an id that is a path": {"id": "../x"}, "no id": {"id": ""}, "a long name": {"name": "x" * 201},
            "half a character": {"name": "\ud800"}, "one book": {"bookIds": ["a"]},
            "too many books": {"bookIds": [str(k) for k in range(501)]}, "the same book twice": {"bookIds": ["a", "a"]},
            "an empty book id": {"bookIds": ["a", ""]}, "a long book id": {"bookIds": ["a", "x" * 65]},
            "a book id that is a number": {"bookIds": ["a", 1]}, "a book id that is a list": {"bookIds": ["a", []]},
            "books not a list": {"bookIds": "ab"}, "no createdAt": {"createdAt": None},
            "a createdAt that is a bool": {"createdAt": True}, "an updatedAt below 0": {"updatedAt": -1},
        }
        for why, change in bad.items():
            with self.subTest(why):
                self.assertIsNone(valid({"groups": [group(**change)], "deleted": []}))

    def test_a_body_that_does_not_fit_is_refused(self):
        bad = {
            "not an object": [], "groups not a list": {"groups": {}}, "deleted not a list": {"deleted": 1},
            "a mark at 0": {"deleted": [mark(0)]}, "too many groups": {"groups": [group()] * (groups.MAX_GROUPS + 1)},
            "too many marks": {"deleted": [mark(1)] * (groups.MAX_DELETED + 1)},
        }
        for why, body in bad.items():
            with self.subTest(why):
                self.assertIsNone(valid(body))


# the requests, tried in a Python of its own (run_in_a_home)
_ROUTES = """
import errno, json
from unittest import mock
from starlette.testclient import TestClient
from raccontami_sync import app as server

phone = TestClient(server.app, raise_server_exceptions=False, headers={"Authorization": "Bearer test"})
stranger = TestClient(server.app, raise_server_exceptions=False)
SENT = {"groups": [{"id": "g1", "name": "Saga", "bookIds": ["a", "b"], "createdAt": 1000}], "deleted": []}


def answer(r):
    return [r.status_code, r.json()]


out = {"health": phone.get("/v1/health").json()["capabilities"],
       "empty": answer(phone.get("/v1/groups")),
       "bad": answer(phone.put("/v1/groups", json={"groups": [{}], "deleted": []})),
       "no_token": [stranger.get("/v1/groups").status_code, stranger.put("/v1/groups", json=SENT).status_code]}
with mock.patch("raccontami_sync.groups.write_json", side_effect=OSError(errno.ENOSPC, "full")):
    out["full"] = answer(phone.put("/v1/groups", json=SENT))
out["put"] = answer(phone.put("/v1/groups", json=SENT))
out["get"] = answer(phone.get("/v1/groups"))
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_ROUTES)

    def test_health_says_the_server_takes_groups(self):
        self.assertIn("groups", self.out["health"])

    def test_there_are_no_groups_at_first(self):
        self.assertEqual([200, EMPTY], self.out["empty"])

    def test_a_body_that_does_not_fit_is_400(self):
        self.assertEqual(400, self.out["bad"][0])

    def test_both_routes_need_the_token(self):
        self.assertEqual([401, 401], self.out["no_token"])

    def test_a_full_drive_is_507(self):
        self.assertEqual(507, self.out["full"][0])

    def test_a_put_answers_with_the_merged_groups(self):
        self.assertEqual([200, 1000, ["g1"]], [self.out["put"][0], self.out["put"][1]["updatedAt"],
                                               [g["id"] for g in self.out["put"][1]["groups"]]])

    def test_a_get_gives_what_the_put_answered(self):
        self.assertEqual(self.out["put"], self.out["get"])

    def test_no_error_holds_a_word_the_app_takes_for_an_unreachable_server(self):
        said = json.dumps([self.out["bad"], self.out["full"]]).lower()
        self.assertEqual([], [m for m in APP_UNREACHABLE_MARKS if m in said])


if __name__ == "__main__":
    unittest.main()
