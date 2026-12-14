"""Run from the repository root with:  python -m unittest discover tests"""

import tempfile
import unittest
from pathlib import Path

from raccontami_sync.uploads import UploadError, Uploads


class UploadsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.up = Uploads(Path(self.tmp.name) / "uploads", max_size=1000)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_new_upload_has_nothing_yet(self):
        self.assertEqual(0, self.up.start(10, "book.m4b")["received"])

    def test_pieces_add_up(self):
        uid = self.up.start(10, "book.m4b")["id"]
        self.up.append(uid, 0, b"abcd")
        self.assertEqual(7, self.up.append(uid, 4, b"efg")["received"])

    def test_the_count_survives_a_restart(self):
        uid = self.up.start(10, "book.m4b")["id"]
        self.up.append(uid, 0, b"abcd")
        again = Uploads(Path(self.tmp.name) / "uploads", max_size=1000)
        self.assertEqual(4, again.view(uid)["received"])

    def test_a_piece_at_the_wrong_place_is_409(self):
        uid = self.up.start(10, "book.m4b")["id"]
        self.up.append(uid, 0, b"abcd")
        with self.assertRaises(UploadError) as e:
            self.up.append(uid, 2, b"xy")
        self.assertEqual(409, e.exception.status)

    def test_a_piece_past_the_size_is_400(self):
        uid = self.up.start(4, "book.m4b")["id"]
        with self.assertRaises(UploadError) as e:
            self.up.append(uid, 0, b"abcde")
        self.assertEqual(400, e.exception.status)

    def test_an_unknown_upload_is_404(self):
        with self.assertRaises(UploadError) as e:
            self.up.view("0" * 24)
        self.assertEqual(404, e.exception.status)

    def test_an_id_that_is_a_path_is_404(self):
        with self.assertRaises(UploadError) as e:
            self.up.view("../token")
        self.assertEqual(404, e.exception.status)

    def test_a_file_too_large_is_refused(self):
        with self.assertRaises(UploadError) as e:
            self.up.start(5000, "book.m4b")
        self.assertEqual(413, e.exception.status)

    def test_an_unfinished_upload_has_no_file_yet(self):
        uid = self.up.start(10, "book.m4b")["id"]
        self.up.append(uid, 0, b"abc")
        with self.assertRaises(UploadError) as e:
            self.up.complete_file(uid)
        self.assertEqual(409, e.exception.status)

    def test_a_finished_upload_gives_its_file(self):
        uid = self.up.start(3, "book.m4b")["id"]
        self.up.append(uid, 0, b"abc")
        self.assertEqual(b"abc", self.up.complete_file(uid).read_bytes())

    def test_the_file_keeps_its_kind_of_audio(self):
        uid = self.up.start(3, "Book.M4B")["id"]
        self.assertEqual(".m4b", self.up.suffix(uid))

    def test_old_unfinished_uploads_are_cleaned_up(self):
        uid = self.up.start(10, "book.m4b")["id"]
        self.up.cleanup(max_age_s=60, now=10 ** 12)
        with self.assertRaises(UploadError):
            self.up.view(uid)

    def test_recent_uploads_are_kept(self):
        uid = self.up.start(10, "book.m4b")["id"]
        self.up.cleanup(max_age_s=3600)
        self.assertEqual(0, self.up.view(uid)["received"])


if __name__ == "__main__":
    unittest.main()
