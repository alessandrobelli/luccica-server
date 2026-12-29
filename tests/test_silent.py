"""Run from the repository root with:  python -m unittest discover tests

Words that are in the text but not in the audiobook (a block of code): a sync leaves them out, and the requests
that say which they are."""

import contextlib
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_unfinished import APP_UNREACHABLE_MARKS
from test_uploads import MISSING, run_in_a_home

SYNC_MISSING = [name for name in ("torch", "torchaudio", "rapidfuzz", "wordfreq") if importlib.util.find_spec(name) is None]


def words(first: int, last: int) -> list[str]:
    """Words that are each unlike the others, so that nothing is matched by chance."""
    return [hashlib.sha256(str(n).encode()).hexdigest().translate(str.maketrans("0123456789", "ghijklmnop"))[:8]
            for n in range(first, last)]


BEFORE, AFTER = words(0, 40), words(100, 140)
CODE = words(200, 260)


class FakeAligner:
    """Gives every word it is asked for an equal share of its audio, and notes which words those were."""

    def __init__(self):
        self.asked: list[str] = []

    def align(self, wav, asked):
        self.asked += asked
        step = len(wav) / 16000 / max(1, len(asked))
        return [(k * step, (k + 1) * step) for k in range(len(asked))]


@unittest.skipIf(SYNC_MISSING, f"a sync needs the server's Python environment (missing: {', '.join(SYNC_MISSING)})")
class SyncTest(unittest.TestCase):
    """pipeline.run with what was heard given, and without a speech model: two words a second."""

    def sync(self, tokens, heard, silent=()):
        import numpy as np

        from raccontami_sync import pipeline

        self.aligner = FakeAligner()
        models = mock.Mock(lock=contextlib.nullcontext(), gpu_share=lambda: 100)
        models.get_aligner.return_value = self.aligner
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(pipeline, "decode", return_value=np.zeros(len(heard) * 8000, dtype=np.float32)):
            transcript = Path(tmp) / "transcript.json"
            transcript.write_text(json.dumps([[w, k / 2, (k + 1) / 2] for k, w in enumerate(heard)]), encoding="utf-8")
            return pipeline.run(models, Path("book.mp3"), tokens, "en", lambda stage, done: None, transcript, silent)

    def book(self, code: int, silent: bool = True):
        """Forty words, [code] words of code nobody reads aloud, forty words."""
        block = range(40, 40 + code)
        return self.sync(BEFORE + CODE[:code] + AFTER, BEFORE + AFTER, block if silent else ())

    def timed(self, result):
        return [u[0] for u in result.units]

    def test_a_short_block_gets_no_time(self):
        self.assertEqual([*range(40), *range(45, 85)], self.timed(self.book(5)))

    def test_a_short_block_that_is_not_marked_gets_a_time(self):  # what the mark is for
        self.assertIn(42, self.timed(self.book(5, silent=False)))

    def test_a_long_block_gets_no_time(self):
        self.assertEqual([*range(40), *range(100, 140)], self.timed(self.book(60)))

    def test_a_long_block_is_no_gap(self):
        self.assertEqual([], self.book(60).text_gaps)

    def test_a_long_block_that_is_not_marked_is_a_gap(self):
        self.assertEqual([{"from": 40, "to": 99}], self.book(60, silent=False).text_gaps)

    def test_a_block_is_never_looked_for_in_the_audio(self):
        self.book(5)
        self.assertEqual(BEFORE + AFTER, self.aligner.asked)

    def test_the_words_around_a_block_have_the_times_they_have_without_it(self):
        plain = self.sync(BEFORE + AFTER, BEFORE + AFTER)
        self.assertEqual([u[2:] for u in plain.units], [u[2:] for u in self.book(60).units])

    def test_a_block_that_repeats_the_story_takes_none_of_its_times(self):
        result = self.sync(BEFORE + BEFORE + AFTER, BEFORE + AFTER, range(40, 80))
        self.assertEqual([*range(40), *range(80, 120)], self.timed(result))

    def test_words_nobody_reads_around_a_block_are_a_gap_on_each_side_of_it(self):
        unread = words(300, 320)
        tokens = BEFORE + unread[:10] + CODE[:5] + unread[10:] + AFTER
        self.assertEqual([{"from": 40, "to": 49}, {"from": 55, "to": 64}],
                         self.sync(tokens, BEFORE + AFTER, range(50, 55)).text_gaps)

    def test_a_block_that_is_read_aloud_is_audio_without_text(self):
        result = self.sync(BEFORE + CODE + AFTER, BEFORE + CODE + AFTER, range(40, 100))
        self.assertEqual([(20.0, 50.0)], [(g["t0"], g["t1"]) for g in result.audio_gaps])

    def test_a_correction_names_the_word_by_its_place_in_the_whole_text(self):
        # the scan has "wbat" once, the book and the narrator say "what" all the time
        tokens = BEFORE + CODE[:5] + AFTER[:20] + ["wbat"] + AFTER[20:] + ["what", "what", "what"]
        heard = BEFORE + AFTER[:20] + ["what"] + AFTER[20:] + ["what", "what", "what"]
        self.assertEqual([{"t": 65, "w": "what"}], self.sync(tokens, heard, range(40, 45)).corrections)

    def test_a_text_of_only_silent_words_has_no_times(self):
        self.assertEqual([], self.sync(CODE, BEFORE, range(60)).units)


# the requests, tried in a Python of its own (run_in_a_home). The app's lifespan does not run there, so nothing works
# on the jobs: they stay in line, and no model is loaded
_ROUTES = """
import json
from unittest import mock
from starlette.testclient import TestClient
from raccontami_sync import app as server

phone = TestClient(server.app, raise_server_exceptions=False, headers={"Authorization": "Bearer test"})
AUDIO = b"sound" * 100
TOKENS = ["Once", "upon", "x=1", "y=2", "time"]
LEFT_OUT = "left out"


def fields(silent, **more):
    return {"lang": "en", "tokens": TOKENS, **({} if silent == LEFT_OUT else {"silent": silent}), **more}


def post(silent):
    return phone.post("/v1/jobs", files={"audio": ("a.mp3", AUDIO)}, data={"meta": json.dumps(fields(silent))})


def in_pieces(silent):
    uid = phone.post("/v1/uploads", json={"size": len(AUDIO), "name": "a.mp3"}).json()["id"]
    phone.put(f"/v1/uploads/{uid}?offset=0", content=AUDIO)
    return phone.post(f"/v1/uploads/{uid}/job", json=fields(silent))


first = post(LEFT_OUT).json()["id"]
(server.JOBS / first / "transcript.json").write_text("[]", encoding="utf-8")


def retext(silent):
    return phone.post(f"/v1/jobs/{first}/retext", json=fields(silent))


def narrate(silent, **more):
    return phone.post("/v1/narrations", json=fields(silent, paragraphs=[0], **more))


def answer(r):
    return [r.status_code, r.json().get("id"), r.json().get("detail")]


def meta(r):
    return json.loads((server.JOBS / r.json()["id"] / "meta.json").read_text(encoding="utf-8"))


out = {}
BAD = [[5], [-1], [True], [1.0], ["2"], "2", 2, None, {"2": 1}]
voice = {"en": {"engine": "test", "label": "Test"}}
with mock.patch.object(server, "_gpu_name", return_value=None), mock.patch.object(server.narrate, "voices", return_value=voice):
    out["health"] = phone.get("/v1/health").json()
    for name, send in (("post", post), ("pieces", in_pieces), ("retext", retext), ("narrate", narrate)):
        out[name] = {"plain": answer(send(LEFT_OUT)), "empty": answer(send([])), "silent": answer(send([2, 3])),
                     "mixed": answer(send([3, 2, 3])), "other": answer(send([2])), "meta": meta(send([3, 2, 3])),
                     "bad": [answer(send(silent)) for silent in BAD]}
    out["all"] = answer(narrate([0, 1, 2, 3, 4]))
    out["all from the start on"] = answer(narrate([2, 3, 4], start=2))
    out["all but the last"] = answer(narrate([0, 1, 2, 3]))
    out["all but one before the start"] = answer(narrate([0, 2, 3, 4], start=1))
    out["only from the start on is not"] = answer(narrate([0, 1], start=2))

ran = {}


def run(models, audio, tokens, lang, progress, transcript_cache=None, silent=()):
    ran[audio.parent.name] = list(silent)
    raise RuntimeError("only looked at")


class Stop(BaseException):
    pass


waiting = [out["post"]["silent"][1], first]
line = mock.Mock()
line.get.side_effect = [*waiting, Stop()]
with mock.patch.object(server.pipeline, "run", run), mock.patch.object(server, "work", line), mock.patch("traceback.print_exc"):
    try:
        server._worker()
    except Stop:
        pass
out["ran"] = [ran.get(job) for job in waiting]
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class RoutesTest(unittest.TestCase):
    SYNCS = ("post", "pieces", "retext")

    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_ROUTES)
        # the id as it was made before there were silent words: it must not change, or every book is done again
        cls.before = hashlib.sha256(b"sound" * 100 + b'{"lang": "en", "tokens": ["Once", "upon", "x=1", "y=2", "time"]}').hexdigest()[:20]

    def test_health_says_what_the_server_can_do(self):
        self.assertEqual(["libraryCode", "syncSilent", "notes", "groups", "libraryPictures", "voiceChoice", "multiUser"], self.out["health"]["capabilities"])

    def test_a_sync_without_silent_words_has_the_id_it_had(self):
        for name in self.SYNCS:  # a retext with the very words is the first job itself
            with self.subTest(name):
                self.assertEqual([200, self.before, None], self.out[name]["plain"])

    def test_an_empty_list_is_the_same_as_none(self):
        for name in (*self.SYNCS, "narrate"):
            with self.subTest(name):
                self.assertEqual(self.out[name]["plain"], self.out[name]["empty"])

    def test_silent_words_give_another_job(self):
        for name in self.SYNCS:
            with self.subTest(name):
                self.assertEqual(3, len({self.out[name][k][1] for k in ("plain", "silent", "other")}))

    def test_in_one_request_or_in_pieces_is_the_same_job(self):
        self.assertEqual(self.out["post"]["silent"], self.out["pieces"]["silent"])

    def test_order_and_repeats_make_no_other_job(self):
        for name in self.SYNCS:
            with self.subTest(name):
                self.assertEqual(self.out[name]["silent"], self.out[name]["mixed"])

    def test_the_job_keeps_its_silent_words_in_order(self):
        for name in self.SYNCS:
            with self.subTest(name):
                self.assertEqual([2, 3], self.out[name]["meta"]["silent"])

    def test_the_sync_is_run_with_the_jobs_silent_words(self):
        self.assertEqual([[2, 3], []], self.out["ran"])

    def test_silent_words_that_do_not_fit_are_400(self):
        for name in (*self.SYNCS, "narrate"):
            with self.subTest(name):
                self.assertEqual([400] * 9, [status for status, _id, _detail in self.out[name]["bad"]])

    def test_a_text_with_nothing_to_narrate_is_400(self):
        self.assertEqual([400, 400], [self.out["all"][0], self.out["all from the start on"][0]])

    def test_a_text_with_one_word_to_narrate_is_taken(self):
        self.assertEqual([200] * 3, [self.out[k][0] for k in ("all but the last", "all but one before the start",
                                                              "only from the start on is not")])

    def test_no_refusal_holds_a_word_the_app_takes_for_an_unreachable_server(self):
        said = [detail for name in (*self.SYNCS, "narrate") for _status, _id, detail in self.out[name]["bad"]] + [self.out["all"][2]]
        self.assertEqual([], [(text, mark) for text in said for mark in APP_UNREACHABLE_MARKS if mark in text.lower()])


if __name__ == "__main__":
    unittest.main()
