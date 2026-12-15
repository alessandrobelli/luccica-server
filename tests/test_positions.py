import json
import tempfile
import unittest
from pathlib import Path

from raccontami_sync.positions import Positions, valid

BOOK = "0123456789abcdef0123456789abcdef"


class PositionsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.file = Path(self.dir.name) / "positions.json"
        self.positions = Positions(self.file)

    def tearDown(self):
        self.dir.cleanup()

    def test_an_unknown_book_has_no_position(self):
        self.assertIsNone(self.positions.get(BOOK))

    def test_a_position_that_was_put_is_given_back(self):
        self.positions.put(BOOK, 120, 1000, "phone", "Phone")
        self.assertEqual(120, self.positions.get(BOOK)["token"])

    def test_a_newer_position_replaces_the_older(self):
        self.positions.put(BOOK, 120, 1000, "phone")
        self.positions.put(BOOK, 300, 2000, "tablet")
        self.assertEqual("tablet", self.positions.get(BOOK)["device"])

    def test_an_older_position_does_not_replace_the_newer(self):
        self.positions.put(BOOK, 300, 2000, "tablet")
        self.positions.put(BOOK, 120, 1000, "phone")
        self.assertEqual(300, self.positions.get(BOOK)["token"])

    def test_putting_an_older_position_answers_with_the_newer(self):
        self.positions.put(BOOK, 300, 2000, "tablet")
        self.assertEqual(300, self.positions.put(BOOK, 120, 1000, "phone")["token"])

    def test_positions_are_still_there_after_a_restart(self):
        self.positions.put(BOOK, 120, 1000, "phone")
        self.assertEqual(120, Positions(self.file).get(BOOK)["token"])

    def test_the_last_place_of_each_device_is_kept(self):
        self.positions.put(BOOK, 120, 1000, "phone", "Phone")
        self.positions.put(BOOK, 300, 2000, "tablet", "Tablet")
        self.assertEqual([("tablet", 300), ("phone", 120)], [(p["device"], p["token"]) for p in self.positions.get(BOOK)["places"]])

    def test_a_device_has_one_place_in_a_book(self):
        self.positions.put(BOOK, 120, 1000, "phone")
        self.positions.put(BOOK, 300, 2000, "phone")
        self.assertEqual([300], [p["token"] for p in self.positions.get(BOOK)["places"]])

    def test_a_place_older_than_another_devices_is_still_kept_among_the_places(self):
        self.positions.put(BOOK, 300, 2000, "tablet")
        self.positions.put(BOOK, 120, 1000, "phone")
        self.assertEqual([300, 120], [p["token"] for p in self.positions.get(BOOK)["places"]])

    def test_a_device_does_not_go_back_to_its_own_older_place(self):
        self.positions.put(BOOK, 300, 2000, "phone")
        self.positions.put(BOOK, 120, 1000, "phone")
        self.assertEqual([300], [p["token"] for p in self.positions.get(BOOK)["places"]])

    def test_a_book_keeps_the_places_of_ten_devices_at_most(self):
        for n in range(1, 13):
            self.positions.put(BOOK, n, n * 1000, f"device{n}")
        self.assertEqual(list(range(12, 2, -1)), [p["token"] for p in self.positions.get(BOOK)["places"]])

    def test_a_time_ahead_of_the_servers_clock_becomes_the_servers_time(self):
        positions = Positions(self.file, clock=lambda: 5000)
        self.assertEqual(5000, positions.put(BOOK, 120, 9_000_000, "phone")["at"])

    def test_a_fast_clock_does_not_hold_back_the_device_that_reads_next(self):
        now = [5000]
        positions = Positions(self.file, clock=lambda: now[0])
        positions.put(BOOK, 120, 9_000_000, "phone")
        now[0] = 6000
        self.assertEqual("tablet", positions.put(BOOK, 300, 6000, "tablet")["device"])

    def test_the_list_has_every_book(self):
        self.positions.put(BOOK, 120, 1000, "phone")
        self.positions.put("f" * 32, 7, 1000, "phone")
        self.assertEqual({BOOK: 120, "f" * 32: 7}, {k: p["token"] for k, p in self.positions.all().items()})

    def test_a_file_from_before_places_were_kept_lists_its_one_device(self):
        self.file.write_text(json.dumps({BOOK: {"token": 120, "at": 1000, "device": "phone", "name": "Phone"}}), encoding="utf-8")
        self.assertEqual([{"token": 120, "at": 1000, "device": "phone", "name": "Phone"}], Positions(self.file).get(BOOK)["places"])

    def test_the_place_from_an_older_file_stays_when_another_device_reads_on(self):
        self.file.write_text(json.dumps({BOOK: {"token": 120, "at": 1000, "device": "phone", "name": "Phone"}}), encoding="utf-8")
        positions = Positions(self.file)
        positions.put(BOOK, 300, 2000, "tablet")
        self.assertEqual([300, 120], [p["token"] for p in positions.get(BOOK)["places"]])

    def test_a_damaged_file_counts_as_empty(self):
        self.file.write_text("{not json", encoding="utf-8")
        self.assertIsNone(Positions(self.file).get(BOOK))


class ValidTest(unittest.TestCase):
    def test_a_well_formed_position_is_accepted(self):
        self.assertEqual((5, 1000, "phone", "Phone"), valid(BOOK, {"token": 5, "at": 1000, "device": "phone", "name": "Phone"}))

    def test_a_key_that_is_not_a_hash_is_refused(self):
        self.assertIsNone(valid("../../etc", {"token": 5, "at": 1000, "device": "phone"}))

    def test_a_negative_word_is_refused(self):
        self.assertIsNone(valid(BOOK, {"token": -1, "at": 1000, "device": "phone"}))

    def test_a_position_without_a_device_is_refused(self):
        self.assertIsNone(valid(BOOK, {"token": 5, "at": 1000}))

    def test_true_is_not_a_number(self):
        self.assertIsNone(valid(BOOK, {"token": True, "at": 1000, "device": "phone"}))


if __name__ == "__main__":
    unittest.main()
