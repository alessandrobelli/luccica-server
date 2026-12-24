"""Run from the repository root with:  python -m unittest discover tests"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from raccontami_sync import retext


def finished_sync(root: Path, name: str = "a" * 20, lang: str = "en", transcript: bool = True) -> Path:
    d = root / name
    d.mkdir()
    (d / "audio.m4b").write_bytes(b"\x01" * 100)
    (d / "meta.json").write_text(json.dumps({"lang": lang, "tokens": ["old", "words"]}), encoding="utf-8")
    if transcript:
        (d / "transcript.json").write_text("[]", encoding="utf-8")
    return d


class Retext(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_new_job_has_the_old_audio(self):
        source = finished_sync(self.root)
        audio = retext.prepare(source, self.root / "new", "en", ["new", "words"])
        self.assertEqual(b"\x01" * 100, audio.read_bytes())

    def test_the_new_job_has_the_old_transcript(self):
        source = finished_sync(self.root)
        retext.prepare(source, self.root / "new", "en", ["new"])
        self.assertTrue((self.root / "new" / "transcript.json").exists())

    def test_the_new_job_has_the_new_words(self):
        source = finished_sync(self.root)
        retext.prepare(source, self.root / "new", "en", ["new", "words"])
        self.assertEqual(["new", "words"], json.loads((self.root / "new" / "meta.json").read_text(encoding="utf-8"))["tokens"])

    def test_the_audio_survives_deleting_the_old_job(self):
        source = finished_sync(self.root)
        retext.prepare(source, self.root / "new", "en", ["new"])
        for f in source.iterdir():
            f.unlink()
        self.assertEqual(100, (self.root / "new" / "audio.m4b").stat().st_size)

    def test_the_same_words_give_the_same_job(self):
        source = finished_sync(self.root)
        self.assertEqual(retext.job_id(source, "en", ["x"]), retext.job_id(source, "en", ["x"]))

    def test_other_words_give_another_job(self):
        source = finished_sync(self.root)
        self.assertNotEqual(retext.job_id(source, "en", ["x"]), retext.job_id(source, "en", ["y"]))

    def test_a_job_made_from_a_new_text_keeps_the_audio_of_the_first(self):
        first = finished_sync(self.root)
        second = self.root / "second"
        retext.prepare(first, second, "en", ["new"])
        self.assertEqual(retext.job_id(first, "en", ["z"]), retext.job_id(second, "en", ["z"]))

    def test_without_a_transcript_it_is_refused(self):
        source = finished_sync(self.root, transcript=False)
        with self.assertRaises(retext.Refused):
            retext.prepare(source, self.root / "new", "en", ["new"])

    def test_a_refused_job_leaves_no_folder(self):
        source = finished_sync(self.root, transcript=False)
        with self.assertRaises(retext.Refused):
            retext.prepare(source, self.root / "new", "en", ["new"])
        self.assertFalse((self.root / "new").exists())

    def test_another_language_is_refused(self):
        source = finished_sync(self.root, lang="it")
        with self.assertRaises(retext.Refused):
            retext.prepare(source, self.root / "new", "en", ["new"])

    def test_a_narration_is_refused(self):
        source = finished_sync(self.root, name="n" + "a" * 19)
        with self.assertRaises(retext.Refused):
            retext.prepare(source, self.root / "new", "en", ["new"])

    def test_the_same_words_in_the_same_language_are_the_same_text(self):
        source = finished_sync(self.root)
        self.assertTrue(retext.same_text(source, "en", ["old", "words"]))

    def test_other_words_are_another_text(self):
        source = finished_sync(self.root)
        self.assertFalse(retext.same_text(source, "en", ["new", "words"]))

    def test_another_language_is_another_text(self):
        source = finished_sync(self.root)
        self.assertFalse(retext.same_text(source, "it", ["old", "words"]))

    def test_a_sync_from_before_silent_words_has_the_id_it_had(self):
        # made here as it was then: a change of the id would do every book on the server again
        source = finished_sync(self.root)
        before = hashlib.sha256(("retext:" + "a" * 20).encode() + b'{"lang": "en", "tokens": ["x"]}').hexdigest()[:20]
        self.assertEqual([before] * 2, [retext.job_id(source, "en", ["x"]), retext.job_id(source, "en", ["x"], [])])

    def test_other_silent_words_give_another_job(self):
        source = finished_sync(self.root)
        self.assertEqual(3, len({retext.job_id(source, "en", ["x", "y"], silent) for silent in ([], [0], [1])}))

    def test_the_new_job_has_the_silent_words(self):
        source = finished_sync(self.root)
        retext.prepare(source, self.root / "new", "en", ["new", "words"], [1])
        self.assertEqual([1], json.loads((self.root / "new" / "meta.json").read_text(encoding="utf-8"))["silent"])

    def test_the_same_words_with_others_silent_are_another_text(self):
        source = finished_sync(self.root)
        self.assertFalse(retext.same_text(source, "en", ["old", "words"], [1]))

    def test_the_same_words_with_the_same_silent_are_the_same_text(self):
        retext.prepare(finished_sync(self.root), self.root / "new", "en", ["new", "words"], [1])
        self.assertTrue(retext.same_text(self.root / "new", "en", ["new", "words"], [1]))

    def test_words_that_are_no_longer_silent_are_another_text(self):
        retext.prepare(finished_sync(self.root), self.root / "new", "en", ["new", "words"], [1])
        self.assertFalse(retext.same_text(self.root / "new", "en", ["new", "words"]))

    def test_a_job_without_meta_is_never_the_same_text(self):
        source = finished_sync(self.root)
        (source / "meta.json").unlink()
        self.assertFalse(retext.same_text(source, "en", ["old", "words"]))

    def test_refusals_avoid_the_words_old_apps_take_for_an_unreachable_server(self):
        source = finished_sync(self.root, transcript=False)
        try:
            retext.prepare(source, self.root / "new", "en", ["new"])
        except retext.Refused as e:
            message = str(e).lower()
        self.assertFalse(any(w in message for w in ("connection", "network", "refused", "timeout")), message)


if __name__ == "__main__":
    unittest.main()
