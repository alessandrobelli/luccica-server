"""Run from the repository root with:  python -m unittest discover tests

What a stranger, a broken phone or a large library could do to the server: files and names made to do harm, the same
request twice at once, and answers that would keep everybody else waiting."""

import hashlib
import importlib.util
import io
import json
import os
import shutil
import struct
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from raccontami_sync import books, library, notes as notes_module, unfinished
from raccontami_sync.library import Library, LibraryError
from raccontami_sync.notes import Notes
from raccontami_sync.positions import Positions, valid as valid_position
from raccontami_sync.readers import Readers
from raccontami_sync.uploads import UploadError, Uploads, audio_suffix
from test_uploads import MISSING, run_in_a_home

KEY = "0123456789abcdef"
HALF = "\ud800"  # half of a character pair: JSON can say it, no file and no answer can hold it


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="luccica-hardening-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)


def age(folder: Path, seconds: float = 60) -> None:
    """Everything below [folder] was last changed a while ago."""
    then = time.time() - seconds
    for f in [folder, *folder.rglob("*")]:
        os.utime(f, (then, then))


# ---------------------------------------------------------------- names and texts

class NamesTest(Folder):
    def test_a_line_break_after_an_id_is_not_part_of_it(self):
        self.assertIsNone(valid_position(KEY + "\n", {"token": 1, "at": 1, "device": "d"}))

    def test_a_line_break_after_an_uploads_id_is_not_part_of_it(self):
        uploads = Uploads(self.dir, 100)
        uid = uploads.start(5, "a.mp3")["id"]
        with self.assertRaises(UploadError):
            uploads.view(uid + "\n")

    def test_a_file_name_gives_a_plain_ending_or_none(self):
        given = ["Book.M4B", "a.mp3:hidden", "a.mp3 ", "a.m/../x", "a.%2e", "a." + "x" * 200, "", "a", "a.mp3\n", "CON.mp3"]
        self.assertEqual([".m4b", ".mp3", ".mp3", ".mp3", ".mp3", ".mp3", ".mp3", ".mp3", ".mp3", ".mp3"], [audio_suffix(n) for n in given])

    def test_a_position_that_cannot_be_written_is_refused(self):
        self.assertEqual([None, None], [valid_position(KEY, {"token": 1, "at": 1, **bad}) for bad in ({"device": HALF}, {"device": "d", "name": HALF})])

    def test_a_position_that_could_not_be_written_does_not_stay_in_the_way(self):
        positions = Positions(self.dir / "positions.json")
        with self.assertRaises(UnicodeEncodeError):
            positions.put(KEY, 1, 1, HALF)
        positions.put("f" * 16, 2, 2, "phone")
        self.assertEqual(["f" * 16], list(Positions(self.dir / "positions.json").all()))

    def test_a_title_that_cannot_be_written_does_not_lose_the_job(self):
        unfinished.write_label(self.dir, "Book " + HALF, "phone")
        self.assertEqual("Book ?", unfinished.labels(self.dir)["primary"]["title"])


class LogTest(Folder):
    def test_no_token_stays_in_a_line(self):
        readers = Readers(self.dir, "the-servers-own-token", env={})
        anna = readers.add("Anna")
        self.assertEqual("a [token] b [token]", readers.hide(f"a the-servers-own-token b {anna.token}"))

    def test_a_short_word_is_not_taken_for_a_token(self):
        self.assertEqual("the latest", Readers(self.dir, "test", env={}).hide("the latest"))


# ---------------------------------------------------------------- the library

STORY = "abcdef0123456789"
TEXT = b"once upon a time"


def sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def pictures(files=None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("pictures.json", json.dumps({"version": 1, "textKey": sha(TEXT)[:32], "pictures": [{"file": "a.png"}]}))
        z.writestr("a.png", b"png")
        z.comment = b"made by an app"
    return out.getvalue()


class LibraryTest(Folder):
    def setUp(self):
        super().setUp()
        self.library = Library(self.dir / "library")

    def keep(self, name: str, content: bytes) -> dict:
        source = self.dir / f"source-{name}"  # each its own: the library may keep it as a hard link
        source.write_bytes(content)
        self.library.attach(STORY, sha(content), source)
        return {name: {"sha256": sha(content), "bytes": len(content)}}

    def manifest(self, files: dict, at: int = 1000) -> dict:
        return {"id": STORY, "updatedAt": at, "device": "d", "title": "T", "lang": "en", "kind": "text", "files": files}

    def fault(self, content: bytes) -> str | None:
        f = self.dir / "p.zip"
        f.write_bytes(content)
        return library._pictures_fault(f, sha(TEXT)[:32])

    def test_an_archive_with_a_comment_is_taken(self):
        self.assertIsNone(self.fault(pictures()))

    def test_an_archive_that_is_only_a_list_of_files_is_refused_before_the_list_is_read(self):
        line = struct.pack("<4sBBBBHHHHLLLHHHHHLL", b"PK\1\2", 20, 0, 20, 0, 0, 0, 0, 33, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0) + b"a"
        listed = line * (library.MAX_PICTURES_LIST // len(line) + 10)
        bomb = listed + struct.pack("<4s4H2LH", b"PK\5\6", 0, 0, 65535, 65535, len(listed), 0, 0)
        with mock.patch.object(zipfile, "ZipInfo", side_effect=AssertionError("the list was read")):
            self.assertEqual("it is not a ZIP file that can be read", self.fault(bomb))

    def test_nobody_waits_while_pictures_are_checked(self):
        files = {**self.keep("text", TEXT), **self.keep("pictures", pictures())}
        free = []

        def check(*_):
            free.append(self.library.lock.acquire(blocking=False))
            if free[-1]:
                self.library.lock.release()

        with mock.patch.object(self.library, "_check_pictures", side_effect=check):
            self.library.put(STORY, self.manifest(files))
        self.assertEqual([True], free)

    def test_a_newer_change_that_came_during_the_check_stays(self):
        files = {**self.keep("text", TEXT), **self.keep("pictures", pictures())}

        def check(*_):
            self.library.put(STORY, {**self.manifest({"text": files["text"]}, at=2000), "title": "newer"})

        with mock.patch.object(self.library, "_check_pictures", side_effect=check):
            answer = self.library.put(STORY, self.manifest(files))
        self.assertEqual(("server", "newer"), (answer["kept"], self.library.get(STORY)["title"]))

    def test_a_file_without_a_source_is_there_or_not(self):
        self.keep("text", TEXT)
        with self.assertRaises(LibraryError) as missing:
            self.library.attach(STORY, sha(b"other"), None)
        self.assertEqual((len(TEXT), 404), (self.library.attach(STORY, sha(TEXT), None)["bytes"], missing.exception.status))


# ---------------------------------------------------------------- what is asked for every few seconds

def note(n: int) -> dict:
    return {"id": f"n{n}", "first": 1, "last": 2, "quote": "q", "chapter": "", "color": "green", "note": "", "createdAt": n, "editedAt": n}


class NotesListTest(Folder):
    def setUp(self):
        super().setUp()
        self.notes = Notes(self.dir / "notes")
        self.notes.put(KEY, "Book", "en", [note(1)], [])
        age(self.dir / "notes")
        self.notes.all()

    def reads(self) -> int:
        with mock.patch.object(notes_module, "read_json", side_effect=notes_module.read_json) as read:
            self.notes.all()
        return read.call_count

    def test_a_book_that_did_not_change_is_not_read_again(self):
        self.assertEqual(0, self.reads())

    def test_a_note_sent_now_is_counted_now(self):
        self.notes.put(KEY, "Book", "en", [note(2)], [])
        self.assertEqual(2, self.notes.all()[0]["count"])

    def test_a_book_deleted_now_is_gone_now(self):
        self.notes.delete(KEY)
        self.assertEqual([], self.notes.all())

    def test_a_file_changed_by_somebody_else_is_read_again(self):
        file = self.dir / "notes" / f"{KEY}.json"
        file.write_text(file.read_text(encoding="utf-8").replace("Book", "Boot"), encoding="utf-8")
        self.assertEqual("Boot", self.notes.all()[0]["title"])

    def test_a_book_changed_a_moment_ago_is_read_again(self):  # a second change at once could look the same
        self.notes.put(KEY, "Book", "en", [note(2)], [])
        self.notes.all()
        self.assertEqual(1, self.reads())

    def test_changing_the_answer_does_not_change_what_is_kept(self):
        self.notes.all()[0]["title"] = "mine"
        self.assertEqual("Book", self.notes.all()[0]["title"])

    def test_a_failed_read_is_not_cached(self):
        self.notes._listed.clear()
        with mock.patch.object(notes_module, "read_json", return_value=None):
            self.assertEqual([], self.notes.all())
        self.assertEqual("Book", self.notes.all()[0]["title"])


class BooksTest(Folder):
    def job(self, name: str, content: bytes = b"sound") -> tuple:
        folder = self.dir / name
        folder.mkdir()
        (folder / "audio.mp3").write_bytes(content)
        return name, "sync", {"title": name, "lang": "en"}, folder

    def shelf(self, jobs) -> list[dict]:
        return books.shelf([], jobs)

    def test_a_folder_that_did_not_change_is_not_measured_again(self):
        jobs = [self.job("a")]
        self.shelf(jobs)
        with mock.patch.object(books.os, "stat", side_effect=AssertionError("measured again")):
            books._files(jobs[0][3])

    def test_a_new_file_counts_at_once(self):
        jobs = [self.job("a")]
        self.shelf(jobs)
        (self.dir / "a" / "result.json").write_bytes(b"12345")
        self.assertEqual(10, self.shelf(jobs)[0]["bytes"])

    def test_a_file_of_another_size_counts_at_once(self):
        jobs = [self.job("a")]
        self.shelf(jobs)
        (self.dir / "a" / "audio.mp3").write_bytes(b"longer sound")
        self.assertEqual(12, self.shelf(jobs)[0]["bytes"])

    def test_a_deleted_file_no_longer_counts(self):
        jobs = [self.job("a")]
        self.shelf(jobs)
        (self.dir / "a" / "audio.mp3").unlink()
        self.assertEqual(0, self.shelf(jobs)[0]["bytes"])

    def test_books_joined_by_a_third_are_one(self):
        jobs = [self.job("a", b"aaa"), self.job("b", b"bbbb"), self.job("x", b"alone"), self.job("c", b"c")]
        os.link(self.dir / "a" / "audio.mp3", self.dir / "c" / "one.mp3")
        os.link(self.dir / "b" / "audio.mp3", self.dir / "c" / "two.mp3")
        self.assertEqual([(["a", "b", "c"], 8), (["x"], 5)], [(sorted(b["jobs"]), b["bytes"]) for b in self.shelf(jobs)])


# ---------------------------------------------------------------- the form of an audiobook

@unittest.skipIf(importlib.util.find_spec("starlette") is None or importlib.util.find_spec("python_multipart") is None, "needs starlette")
class FormTest(unittest.TestCase):
    def status(self, fields: dict) -> int:
        from starlette.applications import Starlette
        from starlette.responses import Response
        from starlette.routing import Route
        from starlette.testclient import TestClient

        from raccontami_sync.jobform import read_job_form

        async def take(request):
            await read_job_form(request, 1000)
            return Response()

        app = Starlette(routes=[Route("/", take, methods=["POST"])])
        return TestClient(app).post("/", files={"audio": ("a.mp3", b"x")}, data=fields).status_code

    def test_the_form_of_the_app_is_taken(self):
        self.assertEqual(200, self.status({"meta": "{}"}))

    def test_a_form_of_very_many_fields_is_refused(self):  # each of them would stay in memory
        self.assertEqual(400, self.status({"meta": "{}", **{f"f{n}": "x" for n in range(50)}}))


# ---------------------------------------------------------------- the audio

HAS_FFMPEG = shutil.which("ffmpeg") is not None


@unittest.skipIf(MISSING or not HAS_FFMPEG, "needs the server's Python environment and ffmpeg")
class DecodeTest(Folder):
    def sound(self, name: str, *options: str) -> Path:
        import subprocess

        out = self.dir / name
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=12", *options, str(out)], check=True)
        return out

    def test_the_samples_are_the_ones_ffmpeg_gives(self):
        import subprocess

        from raccontami_sync import pipeline

        book = self.sound("a.m4a")
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(book), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], check=True,
                             capture_output=True).stdout
        with mock.patch.object(pipeline, "_PIECE", 1 << 16):  # in many pieces
            self.assertEqual(raw, pipeline.decode(book).tobytes())

    def test_a_playlist_does_not_open_the_files_it_names(self):
        import subprocess

        from raccontami_sync import pipeline

        other = self.sound("private.ts", "-c:a", "aac").as_posix()
        book = self.dir / "audio.m3u8"
        book.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:12\n#EXTINF:12,\n{other}\n#EXT-X-ENDLIST\n", encoding="utf-8")
        with self.assertRaises(subprocess.CalledProcessError):
            pipeline.decode(book)

    def test_a_file_that_is_no_audio_is_an_error_that_says_why(self):
        import subprocess

        from raccontami_sync import pipeline

        book = self.dir / "audio.mp3"
        book.write_bytes(b"not a sound" * 100)
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            pipeline.decode(book)
        self.assertNotEqual(b"", failed.exception.stderr)

    def test_an_audio_that_never_ends_is_stopped(self):
        import subprocess

        from raccontami_sync import pipeline

        with mock.patch.object(pipeline, "DECODE_TIMEOUT_S", 0.0), self.assertRaises(subprocess.TimeoutExpired):
            pipeline.decode(self.sound("a.wav"))


# ---------------------------------------------------------------- the app's own routes

_ROUTES = r"""
import asyncio, hashlib, json, sys, threading
from pathlib import Path
from unittest import mock
from starlette.testclient import TestClient
import raccontami_sync.app as server

def client(token="test"):
    return TestClient(server.app, raise_server_exceptions=False, headers={"Authorization": f"Bearer {token}"})

me, out = client(), {}
KEY, STORY = "0123456789abcdef", "abcdef0123456789"
JSON = {"content-type": "application/json"}
half = '"\\ud800"'

out["half"] = {
    "position": me.put(f"/v1/positions/{KEY}", content='{"token":1,"at":1,"device":%s}' % half, headers=JSON).status_code,
    "sync": me.post("/v1/jobs", files={"audio": ("a.mp3", b"x")}, data={"meta": '{"lang":"en","tokens":[%s]}' % half}).status_code,
    "narration": me.post("/v1/narrations", content='{"lang":"en","tokens":[%s],"paragraphs":[]}' % half, headers=JSON).status_code}
out["positions_after"] = [me.put(f"/v1/positions/{KEY}", json={"token": 1, "at": 1, "device": "d"}).status_code, me.get("/v1/positions").status_code]
out["odd_language"] = [me.post("/v1/narrations", json={"lang": bad, "tokens": ["a"], "paragraphs": []}).status_code for bad in ([], {}, 5, None)]

# no request makes Windows ask another computer for a file
asked = []
def spy(name):
    real = getattr(Path, name)
    def look(self, *a, **k):
        if "192.0.2.1" in str(self):
            asked.append(str(self))
            return self if name == "resolve" else False
        return real(self, *a, **k)
    return mock.patch.object(Path, name, look)
text = b"text"
sha = hashlib.sha256(text).hexdigest()
up = me.post("/v1/uploads", json={"size": 4}).json()["id"]
me.put(f"/v1/uploads/{up}?offset=0", content=text)
out["attached"] = me.post(f"/v1/library/{STORY}/files/{sha}", json={"upload": up}).status_code
unc = "%5C%5C192.0.2.1%5Cshare%5Cx"
with spy("is_file"), spy("exists"), spy("resolve"), spy("stat"):
    out["unc"] = [me.get(f"/v1/models/{unc}.vocab.json").status_code, me.get(f"/v1/voices/{unc}/sample").status_code,
                  me.post(f"/v1/library/{STORY}/files/{sha}", json={"upload": "\\\\192.0.2.1\\share\\x"}).status_code,
                  me.get(f"/v1/jobs/{unc}").status_code, me.get(f"/v1/library/{unc}/files/{sha}").status_code]
out["asked"] = asked
server.MODEL_DIR.mkdir(parents=True, exist_ok=True)
(server.MODEL_DIR / "en.vocab.json").write_text("{}")
(server.DATA / "secret.vocab.json").write_text("{}")
out["models"] = {n: me.get("/v1/models/" + n).status_code for n in ("en.vocab.json", "..%5Cdata%5Csecret.vocab.json", "..%2Fdata%2Fsecret.vocab.json", "en.vocab.json%0A")}

# an audiobook that could not become a job leaves nothing; what a stopped server left is deleted at the start
def left():
    return sorted(p.name for p in server.JOBS.glob("upload-*"))
with mock.patch.object(server, "_job_from_file", side_effect=OSError("full")):
    failed = me.post("/v1/jobs", files={"audio": ("a.mp3", b"x")}, data={"meta": json.dumps({"lang": "en", "tokens": ["a"]})}).status_code
out["left"] = [failed, left()]
odd = me.post("/v1/jobs", files={"audio": ("a.mp3:x", b"y")}, data={"meta": json.dumps({"lang": "en", "tokens": ["a"]})})
out["odd_ending"] = [odd.status_code, sorted(p.name for p in (server.JOBS / odd.json()["id"]).glob("audio*"))]
(server.JOBS / "upload-0123").write_bytes(b"half a book")
server._load_existing()
out["left_at_start"] = left()

# an upload finished twice at once, and once more
audio = b"sound " * 100_000
up = me.post("/v1/uploads", json={"size": len(audio), "name": "a.m4b"}).json()["id"]
me.put(f"/v1/uploads/{up}?offset=0", content=audio)
answers = []
def finish():
    r = client().post(f"/v1/uploads/{up}/job", json={"lang": "en", "tokens": ["one"]})
    answers.append([r.status_code, r.json().get("id")])
threads = [threading.Thread(target=finish) for _ in range(4)]
[t.start() for t in threads]; [t.join() for t in threads]
finish()
job = server.jobs[answers[0][1]]
out["twice"] = [len(answers), len({json.dumps(a) for a in answers}), answers[0][0], (job.dir / "audio.m4b").read_bytes() == audio]
out["other_words"] = me.post(f"/v1/uploads/{up}/job", json={"lang": "en", "tokens": ["two"]}).status_code
job.state = "failed"
out["after_a_failure"] = me.post(f"/v1/uploads/{up}/job", json={"lang": "en", "tokens": ["one"]}).status_code
job.state = "done"
up = me.post("/v1/uploads", json={"size": 40 << 20}).json()["id"]
out["large_piece"] = [me.put(f"/v1/uploads/{up}?offset=0", content=b"x" * n).status_code for n in ((16 << 20) + 1, 16 << 20)]

# sizes: the text of a book sent without saying how long it is
def endless():
    for _ in range(66):
        yield b" " * (1 << 20)
out["endless"] = me.post("/v1/narrations", content=endless(), headers=JSON).status_code

# a large answer is not made in the loop that serves everybody
result = {"version": 3, "units": [[0, 0, 0.5, 1.0]], "è": "ù"}
(job.dir / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
import fastapi.routing, fastapi.encoders
walked = []
real = fastapi.routing.jsonable_encoder
def count(value, *a, **k):
    walked.append(type(value).__name__)
    return real(value, *a, **k)
with mock.patch.object(fastapi.routing, "jsonable_encoder", count):
    r = me.get(f"/v1/jobs/{job.id}/result")
    out["result"] = [r.json() == result, r.headers["content-type"]]
    out["lists"] = [me.get(p).status_code for p in ("/v1/jobs", "/v1/books", "/v1/library", "/v1/notes", "/v1/positions", "/v1/groups")]
out["walked"] = walked

# headers
PATHS = ("/v1/health", "/v1/readers", "/v1/notes", "/v1/groups", "/v1/library", "/v1/positions", "/v1/jobs", "/v1/nothing", f"/v1/jobs/{job.id}/result")
out["kept"] = {p: me.get(p).headers.get("cache-control") for p in PATHS}
part = me.get(f"/v1/library/{STORY}/files/{sha}", headers={"Range": "bytes=1-"})
out["range"] = [part.status_code, part.content.decode(), part.headers["content-range"], part.headers["cache-control"]]
RANGES = ["bytes=0-0", "bytes=-1", "bytes=9-", "bytes=3-1", "bytes=a-b", "lines=1-", "bytes=0-1,2-3", "bytes=" + "0-," * 2000 + "0-", "bytes=-0", "bytes=99999999999999999999-"]
out["ranges"] = [me.get(f"/v1/library/{STORY}/files/{sha}", headers={"Range": r}).status_code for r in RANGES]
page = me.get("/")
out["page"] = {k: page.headers.get(k) for k in ("content-security-policy", "x-content-type-options", "referrer-policy", "cache-control")}
out["latest"] = server.LATEST

# the log
anna = me.post("/v1/readers", json={"name": "Anna"}).json()["pairing"]["token"]
server.log(f"it said {anna}\nFAKE 12:00:00 line\x1b[2J")
last = server.LOG.read_text(encoding="utf-8").splitlines()[-1]
out["log"] = [anna in last, "FAKE" in last, "\x1b" in last]
with mock.patch.object(server.narrate, "voices", side_effect=RuntimeError("Bearer " + anna)):
    broken = client(anna).get("/v1/voices")
out["error"] = [broken.status_code, anna in broken.text]

# a stranger guesses; whoever is connected goes on
from raccontami_sync.gate import Guesses  # noqa: F401
out["guesses"] = sorted({client(f"guess-{n}").get("/v1/health").status_code for n in range(60)})
out["still_in"] = me.get("/v1/health").status_code
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_ROUTES)

    def test_text_that_cannot_be_written_is_a_400(self):
        self.assertEqual({"position": 400, "sync": 400, "narration": 400}, self.out["half"])

    def test_and_the_positions_still_work_after_it(self):
        self.assertEqual([200, 200], self.out["positions_after"])

    def test_a_language_that_is_no_text_is_a_400(self):
        self.assertEqual([400] * 4, self.out["odd_language"])

    def test_no_request_asks_another_computer_for_a_file(self):
        self.assertEqual([[404, 404, 200, 404, 404], []], [self.out["unc"], self.out["asked"]])

    def test_only_the_model_files_are_model_files(self):
        self.assertEqual(["en.vocab.json"], [name for name, status in self.out["models"].items() if status == 200])

    def test_an_audiobook_that_became_no_job_is_not_left_on_the_drive(self):
        self.assertEqual([500, []], self.out["left"])

    def test_an_audiobook_cut_off_by_a_stop_is_deleted_at_the_start(self):
        self.assertEqual([], self.out["left_at_start"])

    def test_an_odd_ending_becomes_a_plain_one(self):
        self.assertEqual([200, ["audio.mp3"]], self.out["odd_ending"])

    def test_an_upload_finished_several_times_at_once_is_one_job_with_its_audio(self):
        self.assertEqual([5, 1, 200, True], self.out["twice"])

    def test_an_upload_that_is_gone_is_not_the_answer_for_other_words(self):
        self.assertEqual(404, self.out["other_words"])

    def test_after_a_failure_the_audiobook_is_asked_for_again(self):
        self.assertEqual(404, self.out["after_a_failure"])

    def test_a_piece_over_the_limit_is_413_and_one_at_it_is_taken(self):
        self.assertEqual([413, 200], self.out["large_piece"])

    def test_a_body_without_a_size_is_cut_off_with_413(self):
        self.assertEqual(413, self.out["endless"])

    def test_a_sync_file_is_sent_as_json(self):
        self.assertEqual([True, "application/json"], self.out["result"])

    def test_no_large_answer_is_walked_through_in_the_loop(self):
        self.assertEqual([[200] * 6, []], [self.out["lists"], self.out["walked"]])

    def test_no_answer_is_kept(self):
        self.assertEqual({"no-store"}, set(self.out["kept"].values()))

    def test_a_download_goes_on_from_where_it_stopped(self):
        self.assertEqual([206, "ext", "bytes 1-3/4", "private, no-cache"], self.out["range"])

    def test_no_range_is_an_error_of_the_server(self):
        self.assertEqual([], [status for status in self.out["ranges"] if status not in (200, 206, 400, 416)])

    def test_the_page_may_only_ask_this_server_and_for_the_newest_version(self):
        policy = dict(part.strip().split(" ", 1) for part in self.out["page"]["content-security-policy"].split(";"))
        self.assertEqual(("'none'", f"'self' {self.out['latest']}", "'none'", "'none'"),
                         tuple(policy[k] for k in ("default-src", "connect-src", "base-uri", "frame-ancestors")))

    def test_the_page_has_the_other_headers_too(self):
        self.assertEqual(["nosniff", "no-referrer", "no-cache"], [self.out["page"][k] for k in ("x-content-type-options", "referrer-policy", "cache-control")])

    def test_a_line_of_the_log_has_no_token_and_is_one_line(self):
        self.assertEqual([False, True, False], self.out["log"])

    def test_an_error_does_not_say_a_token(self):
        self.assertEqual([500, False], self.out["error"])

    def test_who_guesses_has_to_wait_and_who_is_connected_does_not(self):
        self.assertEqual([[401, 429], 200], [self.out["guesses"], self.out["still_in"]])


if __name__ == "__main__":
    unittest.main()
