"""The sync file's format tag: written as luccica-sync, read under its old name raccontami-sync too.

Apps up to 0.4.1 do not look at the tag; a sync file already on the server's drive keeps the old one
and is served as it is."""

import importlib.util
import json
import unittest

from test_uploads import run_in_a_home


def sync_file(tag: str) -> dict:
    return {"format": tag, "version": 3, "language": "en", "duration": 1.0, "engine": {}, "units": [],
            "audioGaps": [], "textGaps": [], "corrections": [], "stats": {}}


@unittest.skipIf(importlib.util.find_spec("pydantic") is None, "the API reference's models need pydantic")
class TagsTest(unittest.TestCase):
    """The API reference's model of a sync file (apidoc.SyncFile) takes the tags in formats.SYNC_READ."""

    def setUp(self):
        from pydantic import ValidationError

        from raccontami_sync import apidoc

        self.model, self.refused = apidoc.SyncFile, ValidationError

    def test_the_new_tag_is_read(self):
        self.assertEqual("luccica-sync", self.model.model_validate(sync_file("luccica-sync")).format)

    def test_the_old_tag_is_still_read(self):
        self.assertEqual("raccontami-sync", self.model.model_validate(sync_file("raccontami-sync")).format)

    def test_another_tag_is_refused(self):
        with self.assertRaises(self.refused):
            self.model.model_validate(sync_file("luccica-theme"))


NEEDS = ("torch", "torchaudio", "numpy")
MISSING = [name for name in NEEDS if importlib.util.find_spec(name) is None]


@unittest.skipIf(MISSING, f"the sync code needs the server's Python environment (missing: {', '.join(MISSING)})")
class WrittenTest(unittest.TestCase):
    def test_a_new_sync_file_has_the_new_tag(self):
        from raccontami_sync.pipeline import Result

        made = Result(language="en", duration=1.0, engine={"voice": "test"}).to_json()
        self.assertEqual("luccica-sync", made["format"])


# a finished job from before the rename, on the drive: its sync file is served as it was written
_STORED = """
import json
from raccontami_sync import app

d = app.JOBS / "oldjob"
d.mkdir(parents=True)
(d / "result.json").write_text(json.dumps({"format": "raccontami-sync", "version": 3, "units": []}), encoding="utf-8")
j = app.JobState("oldjob", "sync")
j.state = "done"
app.jobs["oldjob"] = j
print("RESULT " + json.dumps({"served": json.loads(app.job_result("oldjob").body), "kept": json.loads((d / "result.json").read_text(encoding="utf-8"))}))
"""

APP_MISSING = [name for name in ("fastapi", "torch", "whisper") if importlib.util.find_spec(name) is None]


@unittest.skipIf(APP_MISSING, f"the app needs the server's Python environment (missing: {', '.join(APP_MISSING)})")
class StoredTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_STORED)

    def test_an_old_sync_file_is_served_with_its_old_tag(self):
        self.assertEqual("raccontami-sync", self.out["served"]["format"])

    def test_an_old_sync_file_on_the_drive_is_not_rewritten(self):
        self.assertEqual("raccontami-sync", self.out["kept"]["format"])


if __name__ == "__main__":
    unittest.main()
