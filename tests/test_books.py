"""Run from the repository root with:  python -m unittest discover tests"""

import os
import tempfile
import unittest
from pathlib import Path

from raccontami_sync import books


class BooksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def folder(self, name: str, **files) -> Path:
        """A folder with files of the given sizes; a Path instead of a size is linked."""
        d = self.root / name
        d.mkdir()
        for file, content in files.items():
            if isinstance(content, Path):
                os.link(content, d / file)
            else:
                (d / file).write_bytes(b"x" * content)
        return d

    def job(self, name: str, title="Book", kind="sync", **files) -> tuple:
        return name, kind, {"title": title, "lang": "it", "device": "Pixel"}, self.folder(name, **files)

    def story(self, name: str, title="Book", **files) -> tuple:
        return {"id": name, "title": title, "lang": "it", "kind": "audiobook", "deviceName": "Tablet", "updatedAt": 5000}, self.folder(name, **files)

    def test_a_finished_job_is_a_book_with_all_its_files(self):
        self.assertEqual(130, books.shelf([], [self.job("j1", audio=100, result=30)])[0]["bytes"])

    def test_a_story_and_the_job_it_came_from_are_one_book(self):
        job = self.job("j1", audio=100, result=30)
        found = books.shelf([self.story("s1", audio=job[3] / "audio", text=5)], [job])
        self.assertEqual([(["s1"], ["j1"])], [(b["stories"], b["jobs"]) for b in found])

    def test_audio_that_two_folders_share_is_counted_once(self):
        job = self.job("j1", audio=100, result=30)
        self.assertEqual(135, books.shelf([self.story("s1", audio=job[3] / "audio", text=5)], [job])[0]["bytes"])

    def test_the_same_audio_with_a_new_text_is_one_book(self):
        old = self.job("j1", audio=100, result=30)
        self.assertEqual([["j1", "j2"]], [b["jobs"] for b in books.shelf([], [old, self.job("j2", audio=old[3] / "audio", result=31)])])

    def test_two_books_found_to_be_one_by_a_third_are_joined(self):
        a, b = self.job("j1", audio=100), self.job("j2", audio=200)
        both = self.job("j3", one=a[3] / "audio", two=b[3] / "audio")
        self.assertEqual([300], [x["bytes"] for x in books.shelf([], [a, b, both])])

    def test_the_library_says_what_the_book_is_called(self):
        job = self.job("j1", title="old name", audio=100)
        self.assertEqual("New name", books.shelf([self.story("s1", "New name", audio=job[3] / "audio")], [job])[0]["title"])

    def test_the_title_comes_from_the_job_that_has_one(self):
        old = self.job("j1", title=None, audio=100)
        self.assertEqual("Book", books.shelf([], [old, self.job("j2", audio=old[3] / "audio")])[0]["title"])

    def test_the_largest_book_is_first(self):
        found = books.shelf([], [self.job("j1", audio=100), self.job("j2", audio=300), self.job("j3", audio=200)])
        self.assertEqual([300, 200, 100], [b["bytes"] for b in found])

    def finished_at(self, job: tuple, seconds: int) -> tuple:
        status = job[3] / "status.json"
        status.write_text("{}")
        os.utime(status, (seconds, seconds))
        return job

    def test_a_job_is_as_new_as_its_status_file(self):
        self.assertEqual(7000, books.shelf([], [self.finished_at(self.job("j1", audio=1), 7000)])[0]["at"])

    def test_a_story_is_as_new_as_its_last_change(self):
        self.assertEqual(5, books.shelf([self.story("s1", audio=1)], [])[0]["at"])  # updatedAt is in milliseconds

    def test_a_book_is_as_new_as_the_newest_of_its_folders(self):
        job = self.finished_at(self.job("j1", audio=100), 7000)
        self.assertEqual(7000, books.shelf([self.story("s1", audio=job[3] / "audio")], [job])[0]["at"])

    def test_a_job_without_a_status_file_has_the_time_of_its_story(self):
        job = self.job("j1", audio=100)
        self.assertEqual(5, books.shelf([self.story("s1", audio=job[3] / "audio")], [job])[0]["at"])

    def test_a_job_without_a_status_file_has_no_time(self):
        self.assertIsNone(books.shelf([], [self.job("j1", audio=1)])[0]["at"])

    def test_a_folder_deleted_meanwhile_is_a_book_without_size(self):
        self.assertEqual(0, books.shelf([], [("j1", "sync", {}, self.root / "gone")])[0]["bytes"])


if __name__ == "__main__":
    unittest.main()
