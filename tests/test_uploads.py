"""Run from the repository root with:  python -m unittest discover tests"""

import errno
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from raccontami_sync.disk import DISK_FULL
from raccontami_sync.uploads import UploadError, Uploads

FULL = "The server's disk is full. Free space on its drive, then try again."
REPO = Path(__file__).resolve().parents[1]


def no_space(*args, **kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


def writes_half_then_stops(real_open):
    """open() as the disk gives it when it fills up in the middle of a piece: half of it is written."""
    class Half:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.f.close()

        def write(self, data):
            self.f.write(data[: len(data) // 2])
            self.f.flush()
            raise OSError(errno.ENOSPC, "No space left on device")

    def fake(path, mode="r", *args, **kwargs):
        f = real_open(path, mode, *args, **kwargs)
        return Half(f) if mode == "ab" else f

    return fake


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

    def test_an_upload_that_is_open_elsewhere_is_left_for_the_cleanup(self):
        uid = self.up.start(4, "book.m4b")["id"]
        real = Path.unlink

        def busy(path, *args, **kwargs):  # Windows does not delete a file that is open
            if path.suffix == ".part":
                raise PermissionError(13, "in use")
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", autospec=True, side_effect=busy):
            self.up.remove(uid)  # must not raise
        self.assertEqual(0, self.up.view(uid)["received"])  # still known: the cleanup takes it later

    def test_the_same_last_piece_twice_at_once_is_written_once(self):
        uid = self.up.start(4, "book.m4b")["id"]
        barrier = threading.Barrier(2, timeout=1)
        info = self.up._info

        def meet(u):  # both requests have looked at the count before either has written
            data = info(u)
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                pass
            return data

        def send():
            try:
                self.up.append(uid, 0, b"abcd")
            except UploadError:
                pass

        with mock.patch.object(self.up, "_info", side_effect=meet):
            threads = [threading.Thread(target=send) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(4, self.up._paths(uid)[1].stat().st_size)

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

    def test_a_file_larger_than_the_free_space_is_507(self):
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=5)), self.assertRaises(UploadError) as e:
            self.up.start(10, "book.m4b")
        self.assertEqual((507, FULL), (e.exception.status, str(e.exception)))

    def test_a_file_that_just_fits_the_free_space_is_taken(self):
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=10)):
            self.assertEqual(0, self.up.start(10, "book.m4b")["received"])

    def test_an_upload_goes_on_when_the_free_space_cannot_be_asked(self):
        with mock.patch("shutil.disk_usage", side_effect=OSError(errno.EIO, "the drive")):
            self.assertEqual(0, self.up.start(10, "book.m4b")["received"])

    def test_a_file_refused_for_the_free_space_leaves_nothing_behind(self):
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=5)), self.assertRaises(UploadError):
            self.up.start(10, "book.m4b")
        self.assertEqual([], list(self.up.root.iterdir()))

    def test_a_disk_that_fills_up_while_an_upload_starts_is_507(self):
        with mock.patch.object(Path, "write_text", autospec=True, side_effect=no_space), self.assertRaises(UploadError) as e:
            self.up.start(10, "book.m4b")
        self.assertEqual((507, FULL), (e.exception.status, str(e.exception)))

    def test_a_disk_that_fills_up_while_an_upload_starts_leaves_nothing_behind(self):
        with mock.patch.object(Path, "write_text", autospec=True, side_effect=no_space), self.assertRaises(UploadError):
            self.up.start(10, "book.m4b")
        self.assertEqual([], list(self.up.root.iterdir()))

    def test_a_disk_that_fills_up_while_a_piece_is_written_is_507(self):
        uid = self.up.start(10, "book.m4b")["id"]
        with mock.patch("raccontami_sync.uploads.open", writes_half_then_stops(open), create=True), self.assertRaises(UploadError) as e:
            self.up.append(uid, 0, b"abcdef")
        self.assertEqual((507, FULL), (e.exception.status, str(e.exception)))

    def test_a_piece_that_did_not_fit_is_cut_off_so_the_count_stays_right(self):
        uid = self.up.start(10, "book.m4b")["id"]
        self.up.append(uid, 0, b"ab")
        with mock.patch("raccontami_sync.uploads.open", writes_half_then_stops(open), create=True), self.assertRaises(UploadError):
            self.up.append(uid, 2, b"cdefgh")
        self.assertEqual(2, self.up.view(uid)["received"])

    def test_an_upload_goes_on_once_there_is_space(self):
        uid = self.up.start(10, "book.m4b")["id"]
        with mock.patch("raccontami_sync.uploads.open", writes_half_then_stops(open), create=True), self.assertRaises(UploadError):
            self.up.append(uid, 0, b"abcdef")
        self.assertEqual(6, self.up.append(uid, 0, b"abcdef")["received"])

    def test_another_error_while_a_piece_is_written_is_not_507(self):
        uid = self.up.start(10, "book.m4b")["id"]
        with mock.patch("raccontami_sync.uploads.open", side_effect=OSError(errno.EIO, "the drive"), create=True), \
                self.assertRaises(OSError) as e:
            self.up.append(uid, 0, b"abcdef")
        self.assertNotIsInstance(e.exception, UploadError)

    @unittest.skipUnless(sys.platform == "win32", "Windows names a full disk by its own numbers")
    def test_windows_names_a_full_disk_by_its_own_numbers_too(self):
        uid = self.up.start(10, "book.m4b")["id"]
        for winerror in (112, 39):  # ERROR_DISK_FULL, ERROR_HANDLE_DISK_FULL
            with self.subTest(winerror=winerror):
                full = OSError(None, "There is not enough space on the disk", None, winerror)
                with mock.patch("raccontami_sync.uploads.open", side_effect=full, create=True), self.assertRaises(UploadError) as e:
                    self.up.append(uid, 0, b"abcdef")
                self.assertEqual(507, e.exception.status)

    def test_the_words_for_a_full_disk_hold_nothing_the_app_takes_for_an_unreachable_server(self):
        from test_unfinished import APP_UNREACHABLE_MARKS

        self.assertEqual([], [mark for mark in APP_UNREACHABLE_MARKS if mark in DISK_FULL.lower()])


# the app takes FastAPI and PyTorch; without them (as in the GitHub check) the routes are not tried
MISSING = [name for name in ("fastapi", "torch", "whisper", "starlette.testclient") if importlib.util.find_spec(name.split(".")[0]) is None]

# the app is imported in a Python of its own, with an empty home of its own (as tools/export_openapi.py does):
# importing it creates a token, a jobs folder and settings
_ROUTES = """
import errno, json, sys
from unittest import mock
from starlette.testclient import TestClient
from raccontami_sync.app import app

client = TestClient(app, raise_server_exceptions=False)
auth = {"Authorization": "Bearer test"}
out = {}


def answer(r):
    return r.json() if r.headers["content-type"].startswith("application/json") else r.text


with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=5)):
    r = client.post("/v1/uploads", json={"size": 10, "name": "b.m4b"}, headers=auth)
out["start"] = [r.status_code, answer(r)]
uid = client.post("/v1/uploads", json={"size": 10, "name": "b.m4b"}, headers=auth).json()["id"]
full = OSError(errno.ENOSPC, "No space left on device")
with mock.patch("raccontami_sync.uploads.open", side_effect=full, create=True):
    r = client.put(f"/v1/uploads/{uid}?offset=0", content=b"abcdef", headers=auth)
out["piece"] = [r.status_code, answer(r)]
print("RESULT " + json.dumps(out))
"""


# a phone that hangs up in the middle of a body: the app is called as the server calls it, and the request's
# stream ends with "http.disconnect" after some bytes
_DROPS = """
import asyncio, json
from raccontami_sync.app import app

auth = [(b"authorization", b"Bearer test")]


async def drop(method, path, query, headers, first):
    chunks = iter([{"type": "http.request", "body": first, "more_body": True}])
    sent = []

    async def receive():
        return next(chunks, {"type": "http.disconnect"})

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "https", "path": path,
             "raw_path": path.encode(), "query_string": query, "root_path": "", "headers": auth + headers,
             "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8765)}
    try:
        await app(scope, receive, send)
        raised = None
    except BaseException as e:
        raised = type(e).__name__
    return {"raised": raised, "status": [m["status"] for m in sent if m["type"] == "http.response.start"]}


async def main():
    from raccontami_sync.app import uploads
    uid = uploads.start(10, "b.m4b")["id"]
    out = {"piece": await drop("PUT", f"/v1/uploads/{uid}", b"offset=0", [(b"content-length", b"6")], b"abc")}
    out["received"] = uploads.view(uid)["received"]
    form = [(b"content-type", b"multipart/form-data; boundary=xx"), (b"content-length", b"500")]
    out["job"] = await drop("POST", "/v1/jobs", b"", form, b'--xx\\r\\nContent-Disposition: form-data; name="audio"; filename="a.mp3"\\r\\n\\r\\nabc')
    print("RESULT " + json.dumps(out))


asyncio.run(main())
"""


def run_in_a_home(script: str) -> dict:
    """What [script] prints after "RESULT ", run in a Python of its own with an empty home (importing the app creates a token and folders)."""
    with tempfile.TemporaryDirectory(prefix="raccontami-uploads-") as tmp:
        env = {k: v for k, v in os.environ.items() if not k.startswith("RACCONTAMI_")}
        env.update(RACCONTAMI_HOME=tmp, RACCONTAMI_DATA=str(Path(tmp) / "data"), RACCONTAMI_MODELS=str(Path(tmp) / "models"),
                   RACCONTAMI_TOKEN="test", PYTHONIOENCODING="utf-8")
        Path(env["RACCONTAMI_DATA"]).mkdir()
        done = subprocess.run([sys.executable, "-c", script], cwd=REPO, env=env, capture_output=True, text=True,
                              encoding="utf-8", check=False)
    line = next((l for l in done.stdout.splitlines() if l.startswith("RESULT ")), None)
    if line is None:
        raise AssertionError(f"the routes could not be tried:\n{done.stdout}\n{done.stderr}")
    return json.loads(line[len("RESULT "):])


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class HangUpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_DROPS)

    def test_a_piece_cut_off_by_the_phone_raises_nothing(self):
        self.assertIsNone(self.out["piece"]["raised"])

    def test_a_piece_cut_off_by_the_phone_is_not_kept(self):
        self.assertEqual(0, self.out["received"])

    def test_a_piece_cut_off_by_the_phone_is_no_server_error(self):
        self.assertNotIn(500, self.out["piece"]["status"])

    def test_an_audiobook_cut_off_by_the_phone_raises_nothing(self):
        self.assertIsNone(self.out["job"]["raised"])


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.answers = run_in_a_home(_ROUTES)

    def test_a_file_that_does_not_fit_the_drive_is_507_with_words(self):
        self.assertEqual([507, {"detail": FULL}], self.answers["start"])

    def test_a_piece_that_does_not_fit_the_drive_is_507_with_words(self):
        self.assertEqual([507, {"detail": FULL}], self.answers["piece"])


if __name__ == "__main__":
    unittest.main()
