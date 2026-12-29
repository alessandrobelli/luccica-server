"""Run from the repository root with:  python -m unittest discover tests"""

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from raccontami_sync.jsonfile import read_json, write_json


class JsonFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.file = self.dir / "status.json"

    def test_what_is_written_is_read_back(self):
        write_json(self.file, {"state": "running", "progress": 0.4})
        self.assertEqual({"state": "running", "progress": 0.4}, read_json(self.file))

    def test_writing_leaves_no_temporary_file(self):
        write_json(self.file, {"state": "done"})
        self.assertEqual(["status.json"], [f.name for f in self.dir.iterdir()])

    def test_two_writers_never_share_a_temporary_file(self):
        with mock.patch("os.replace") as replaced:
            for _ in range(2):
                write_json(self.file, {})
        self.assertEqual(2, len({call.args[0] for call in replaced.call_args_list}))

    def test_a_write_that_fails_leaves_the_old_content_and_nothing_else(self):
        write_json(self.file, {"state": "running"})
        with mock.patch("os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            write_json(self.file, {"state": "done"})
        self.assertEqual(({"state": "running"}, ["status.json"]), (read_json(self.file), [f.name for f in self.dir.iterdir()]))

    @unittest.skipIf(os.name == "nt", "Windows has no such rights: the folder's own apply")
    def test_a_private_file_is_its_owners_only_from_the_first_byte(self):
        seen = []
        real = os.replace
        with mock.patch("os.replace", side_effect=lambda a, b: (seen.append(stat.S_IMODE(os.stat(a).st_mode)), real(a, b))):
            write_json(self.file, {"token": "x"}, private=True)
        self.assertEqual([0o600, 0o600], [*seen, stat.S_IMODE(self.file.stat().st_mode)])

    def test_a_missing_file_reads_as_none(self):
        self.assertIsNone(read_json(self.file))

    def test_an_empty_file_reads_as_none(self):
        self.file.write_text("", encoding="utf-8")
        self.assertIsNone(read_json(self.file))

    def test_a_file_cut_short_reads_as_none(self):
        self.file.write_text('{"state": "runn', encoding="utf-8")
        self.assertIsNone(read_json(self.file))


if __name__ == "__main__":
    unittest.main()
