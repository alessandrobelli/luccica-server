"""Run from the repository root with:  python -m unittest discover tests"""

import importlib.util
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from raccontami_sync import serve

REPO = Path(__file__).resolve().parents[1]
MISSING = [name for name in ("fastapi", "torch", "whisper", "uvicorn", "cryptography") if importlib.util.find_spec(name) is None]


class Loop:
    def __init__(self):
        self.shown = []

    def default_exception_handler(self, context):
        self.shown.append(context)


LOST = "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)"


class QuietDropsTest(unittest.TestCase):
    def test_a_phone_that_hung_up_is_not_shown(self):
        loop = Loop()
        serve.quiet_drops(loop, {"message": LOST, "exception": ConnectionResetError(10054, "forcibly closed")})
        self.assertEqual([], loop.shown)

    def test_another_error_while_a_connection_ends_is_shown(self):
        loop = Loop()
        serve.quiet_drops(loop, {"message": LOST, "exception": ValueError("something else")})
        self.assertEqual(1, len(loop.shown))

    def test_a_reset_anywhere_else_is_shown(self):
        loop = Loop()
        serve.quiet_drops(loop, {"message": "Task exception was never retrieved", "exception": ConnectionResetError()})
        self.assertEqual(1, len(loop.shown))

    def test_an_error_without_an_exception_is_shown(self):
        loop = Loop()
        serve.quiet_drops(loop, {"message": "something went wrong"})
        self.assertEqual(1, len(loop.shown))


# The real start (python -m raccontami_sync.serve) with a stand-in for the icon, and a "Stop the server" that waits for
# a file that says "<clicks> <wedge, late or ->" (not for stdin: on Windows a thread that reads a pipe there blocks the
# loading of torch). What it prints is what the tests look at.
_SERVER = """
import ctypes, gc, os, pathlib, runpy, signal, sys, threading, time, types
from raccontami_sync import tray

class Icon:
    def stop(self):
        print("ICON STOPPED", flush=True)

    def announce(self, text):
        pass

tray.start = lambda *a, **k: Icon()
raise_signal = signal.raise_signal

def told(sig):
    print("SIGNAL RAISED", flush=True)
    raise_signal(sig)

signal.raise_signal = told

class Late:  # a library that hangs while Python takes itself apart
    def __del__(self, nap=ctypes.windll.kernel32.Sleep if os.name == "nt" else ctypes.CDLL(None).usleep,
                long=30_000 if os.name == "nt" else 30_000_000):
        nap(long)

def click():
    order = pathlib.Path(os.environ["STOP_ORDER"])
    while not order.exists():
        time.sleep(0.05)
    clicks, wedge = order.read_text().split()
    from uvicorn.server import Server
    from raccontami_sync import app
    server = next(o for o in gc.get_objects() if isinstance(o, Server))
    open_now = list(server.server_state.connections)
    print("CONNECTIONS", len(open_now), flush=True)
    print("UNFINISHED", sum(bool(c.cycle and not c.cycle.response_complete) for c in open_now), flush=True)
    if wedge == "wedge":  # a library's thread that never comes back
        threading.Thread(target=time.sleep, args=(60,), daemon=False).start()
    if wedge == "late":
        sys.modules["late"] = types.ModuleType("late")
        sys.modules["late"].late = Late()
    for n in range(int(clicks)):
        app.stop_server()
        time.sleep(0.3)

threading.Thread(target=click, daemon=True).start()
runpy.run_module("raccontami_sync.serve", run_name="__main__", alter_sys=True)
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class StopTest(unittest.TestCase):
    """"Stop the server" with phones that do not answer: a locked phone neither reads nor says goodbye."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="raccontami-stop-", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        job = home / "data" / "jobs" / "n0123456789abcdef"
        job.mkdir(parents=True)
        (job / "status.json").write_text(json.dumps({"state": "done", "stage": "done", "progress": 1.0, "error": None,
                                                     "kind": "narrate"}), encoding="utf-8")
        (job / "result.json").write_text("{}", encoding="utf-8")
        with open(job / "audio.m4a", "wb") as f:
            f.truncate(64 * 1024 ** 2)  # more than the buffers between the two programs hold
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        env = {k: v for k, v in os.environ.items() if not k.startswith("RACCONTAMI_")}
        env.update(RACCONTAMI_HOME=str(home), RACCONTAMI_DATA=str(home / "data"), RACCONTAMI_MODELS=str(home / "models"),
                   RACCONTAMI_TOKEN="test", RACCONTAMI_HOST="127.0.0.1", RACCONTAMI_PORT=str(self.port),
                   PYTHONIOENCODING="utf-8", RACCONTAMI_HEADLESS="0",  # with its icon, also on a computer without a desktop
                   STOP_ORDER=str(home / "order.txt"))
        self.order = home / "order.txt"
        self.said = home / "said.txt"
        with open(self.said, "wb") as out:
            self.server = subprocess.Popen([sys.executable, "-c", _SERVER], cwd=REPO, env=env, stdin=subprocess.DEVNULL,
                                           stdout=out, stderr=subprocess.STDOUT,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.addCleanup(self._end)
        until = time.monotonic() + 45
        while True:
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
                return
            except OSError:
                if self.server.poll() is not None or time.monotonic() > until:
                    self.fail(f"the server did not start:\n{self._output()}")
                time.sleep(0.2)

    def _end(self):
        if self.server.poll() is None:
            self.server.kill()
        self.server.wait()

    def _output(self) -> str:
        return self.said.read_text(encoding="utf-8", errors="replace")

    def ask(self, path: str) -> ssl.SSLSocket:
        """A phone that asks for [path], reads the beginning of the answer and then goes silent, still connected."""
        raw = socket.socket()
        self.addCleanup(raw.close)
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16 * 1024)
        raw.settimeout(20)
        raw.connect(("127.0.0.1", self.port))
        context = ssl.create_default_context()
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        phone = context.wrap_socket(raw)
        self.addCleanup(phone.close)
        phone.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer test\r\n\r\n".encode())
        self.assertIn(b" 200 ", phone.recv(1024))
        return phone

    def stop(self, clicks: int = 1, wedge: str = "-") -> tuple[float, str]:
        """How long the server took to end after the (first) click, and all it printed."""
        started = time.monotonic()
        part = self.order.with_suffix(".part")
        part.write_text(f"{clicks} {wedge}")
        part.replace(self.order)  # there at once and whole
        try:
            self.server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.fail(f"the server still runs 15 s after the click:\n{self._output()}")
        return time.monotonic() - started, self._output()

    def assert_clean(self, said: str):
        self.assertEqual(0, self.server.returncode, said)
        self.assertIn("ICON STOPPED", said)
        for wrong in ("Traceback", "SIGNAL RAISED", "did not end by itself"):
            self.assertNotIn(wrong, said)

    def test_idle_phones_do_not_hold_it_up(self):
        self.ask("/v1/hello")
        time.sleep(5.5)  # uvicorn has let go of this one already (keep-alive, 5 s) and waits for its goodbye
        self.ask("/v1/hello")
        took, said = self.stop()
        self.assertIn("CONNECTIONS 2\nUNFINISHED 0", said.replace("\r", ""))
        self.assert_clean(said)
        self.assertLess(took, 4)

    def test_a_download_that_stalled_does_not_hold_it_up(self):
        self.ask("/v1/jobs/n0123456789abcdef/audio")
        took, said = self.stop()
        self.assertIn("UNFINISHED 1", said)
        self.assert_clean(said)
        self.assertLess(took, 5)

    def test_a_second_click_changes_nothing_for_the_worse(self):
        self.ask("/v1/jobs/n0123456789abcdef/audio")
        took, said = self.stop(clicks=2)
        self.assertIn("UNFINISHED 1", said)
        self.assert_clean(said)
        self.assertLess(took, 5)

    def test_a_thread_that_never_ends_is_left_behind(self):
        took, said = self.stop(wedge="wedge")
        self.assertIn("ICON STOPPED", said)
        self.assertIn("did not end by itself", said)
        self.assertLess(took, 9)


    def test_a_library_that_hangs_at_the_very_end_does_not_hold_it_up(self):
        took, said = self.stop(wedge="late")
        self.assert_clean(said)
        self.assertLess(took, 5)


class SettingsTest(unittest.TestCase):
    """A typing mistake in the settings ends the start with a sentence, before the app is loaded."""

    def start(self, token_file: str | None = None, **settings) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory(prefix="raccontami-settings-") as tmp:
            env = {k: v for k, v in os.environ.items() if not k.startswith("RACCONTAMI_")}
            env.update(RACCONTAMI_HOME=tmp, RACCONTAMI_HEADLESS="1", PYTHONIOENCODING="utf-8", **settings)
            if token_file is not None:
                (Path(tmp) / "server-data").mkdir()
                (Path(tmp) / "server-data" / "token.txt").write_text(token_file, encoding="utf-8")
            return subprocess.run([sys.executable, "-m", "raccontami_sync.serve"], cwd=REPO, env=env, capture_output=True, text=True,
                                  encoding="utf-8", timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def assert_told(self, words: str, done: subprocess.CompletedProcess):
        self.assertEqual((1, True, 1), (done.returncode, words in done.stderr, len(done.stderr.splitlines())), done.stderr)

    def test_a_device_there_is_not(self):
        self.assert_told("use one of auto, cuda, mps, cpu", self.start(RACCONTAMI_DEVICE="gpu"))

    def test_an_empty_token_file(self):
        self.assert_told("token.txt is empty", self.start(token_file=""))

    def test_a_token_that_cannot_be_sent(self):
        self.assert_told("RACCONTAMI_TOKEN", self.start(RACCONTAMI_TOKEN="caffè"))


class RequestExitTest(unittest.TestCase):
    def test_a_server_started_by_uvicorn_itself_is_not_ours_to_stop(self):
        self.assertFalse(serve.request_exit())


if __name__ == "__main__":
    unittest.main()
