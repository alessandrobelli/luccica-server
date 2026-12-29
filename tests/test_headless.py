"""A server without a desktop (headless.py), its public address (address.py), and what installs it on a rented computer."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from raccontami_sync import address, connect_window, headless, pairing
from test_uploads import MISSING, REPO

PIN = "ab" * 32
TLS = {"RACCONTAMI_TLS_CODE": "1234 5678 9012 3456 7890", "RACCONTAMI_TLS_PIN": PIN}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class WantedTest(unittest.TestCase):
    def test_the_setting_asks_for_it_anywhere(self):
        self.assertEqual([True, True], [headless.wanted({"RACCONTAMI_HEADLESS": "1"}, p, True) for p in ("win32", "linux")])

    def test_the_setting_refuses_it_anywhere(self):
        self.assertFalse(headless.wanted({"RACCONTAMI_HEADLESS": "0"}, "linux", False))

    def test_windows_without_a_console_keeps_its_icon(self):
        self.assertFalse(headless.wanted({}, "win32", False))

    def test_linux_without_a_display_is_headless(self):
        self.assertTrue(headless.wanted({}, "linux", True))

    def test_linux_at_a_desktop_is_not(self):
        self.assertEqual([False, False], [headless.wanted({d: ":0"}, "linux", True) for d in ("DISPLAY", "WAYLAND_DISPLAY")])

    def test_a_service_on_a_computer_with_a_desktop_is(self):
        self.assertTrue(headless.wanted({"DISPLAY": ":0"}, "linux", False))

    def test_a_mac_at_its_keyboard_is_not(self):
        self.assertFalse(headless.wanted({}, "darwin", True))


class TokenShownTest(unittest.TestCase):
    def test_only_where_somebody_reads_it(self):
        self.assertEqual([True, False, False], [headless.shows_token(mock.Mock(isatty=lambda: True)),
                                                headless.shows_token(mock.Mock(isatty=lambda: False)),
                                                headless.shows_token(mock.Mock(isatty=mock.Mock(side_effect=ValueError)))])


class PublicUrlTest(unittest.TestCase):
    def of(self, url):
        return address.public_url({"RACCONTAMI_PUBLIC_URL": url})

    def test_it_is_tidied(self):
        given = [" https://books.example.com/ ", "HTTPS://Books.Example.com", "https://203.0.113.10:8765", "http://192.168.1.20:8765/"]
        self.assertEqual(["https://books.example.com", "https://books.example.com", "https://203.0.113.10:8765", "http://192.168.1.20:8765"],
                         [self.of(u) for u in given])

    def test_without_one_there_is_none(self):
        self.assertEqual([None, None], [self.of(""), address.public_url({})])

    def test_what_a_phone_could_not_use_is_refused(self):
        for bad in ("books.example.com", "ftp://x", "https://", "https://x/books", "https://x:0", "https://x:70000", "https://x:", "https://a b",
                    "https://me:pw@x", "https://x?y=1", "https://[::1]:8765", "https://a..b", "https://-x", "https://x.\nhttps://y",
                    "https://x\n/", "http\u017f://x", "https://boo\u212as.example", "https://x:\u0668", "https://" + "x" * 193):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "RACCONTAMI_PUBLIC_URL"):
                self.of(bad)

    def test_an_address_as_long_as_the_app_takes_is_taken(self):
        self.assertEqual(200, len(self.of("https://" + "x" * 192)))

    def test_every_address_it_takes_fits_in_a_pairing_code(self):
        for url in ("https://books.example.com", "https://mybox.tail1234.ts.net:8765", "https://203.0.113.10:8765", "http://x"):
            self.assertIsNotNone(pairing.payload(self.of(url), "token", PIN))

    def test_the_phone_gets_it_instead_of_the_address_on_the_network(self):
        with mock.patch.object(address, "lan_address", return_value="192.168.1.20"):
            self.assertEqual(["https://x.example", "https://192.168.1.20:9000", "http://192.168.1.20:8765"], [
                address.phone_url([], {"RACCONTAMI_PUBLIC_URL": "https://x.example", **TLS}),
                address.phone_url([], {"RACCONTAMI_PORT": "9000", **TLS}), address.phone_url([], {})])

    def test_without_a_network_there_is_no_address(self):
        with mock.patch.object(address, "lan_address", return_value=None):
            self.assertIsNone(address.phone_url([], {}))


class PairTest(unittest.TestCase):
    """The four ways a public address and the server's own encryption can go together."""

    HTTPS, HTTP = "https://203.0.113.10:8765", "http://203.0.113.10:8765"

    def test_its_own_certificate_has_a_code_with_the_pin(self):
        self.assertEqual(f"luccica://pair?v=1&a={self.HTTPS}&t=tok&p={PIN}", address.pair(self.HTTPS, "tok", TLS))

    def test_behind_a_proxy_that_encrypts_there_is_no_code(self):
        self.assertIsNone(address.pair(self.HTTPS, "tok", {}))

    def test_a_plain_address_of_an_encrypted_server_has_no_code(self):
        self.assertIsNone(address.pair(self.HTTP, "tok", TLS))

    def test_a_plain_server_has_a_code_without_a_pin(self):
        self.assertEqual(f"luccica://pair?v=1&a={self.HTTP}&t=tok", address.pair(self.HTTP, "tok", {}))

    def warned(self, url, env):
        return address.warning({"RACCONTAMI_PUBLIC_URL": url, **env})

    def test_an_encrypted_address_needs_no_warning(self):
        self.assertEqual([None, None], [self.warned(self.HTTPS, TLS), self.warned(self.HTTPS, {})])

    def test_a_plain_address_is_warned_about(self):
        self.assertEqual([True, True], ["only answers to https" in self.warned(self.HTTP, TLS), "can read the token" in self.warned(self.HTTP, {})])

    def test_a_server_without_a_public_address_is_not_warned(self):
        self.assertIsNone(address.warning({}))


class FactsTest(unittest.TestCase):
    def row(self, name, *given, **more):
        return next(r for r in connect_window.facts(*given, **more) if r[0] == name)

    def test_behind_a_proxy_no_code_is_needed(self):
        _name, value, note = self.row("Code", "https://books.example.com", "tok", None, None, public=True)
        self.assertEqual(("not needed", True), (value, "proxy" in note))

    def test_a_public_address_with_its_own_certificate_has_its_code(self):
        self.assertEqual("1234", self.row("Code", "https://203.0.113.10:8765", "tok", None, "1234", public=True)[1])

    def test_a_public_address_is_typed_not_searched(self):
        self.assertIn("Type this address", self.row("Address", "https://books.example.com", "tok", None, None, public=True)[2])


class TerminalCodeTest(unittest.TestCase):
    ROWS = [[False, True], [True, True], [False, False]]

    def drawn(self, **how):
        with mock.patch.object(pairing, "modules", return_value=self.ROWS):
            return pairing.terminal("x", **how)

    def test_two_rows_go_on_one_line_light_on_dark(self):
        self.assertEqual("▀ \n██", self.drawn(colours=False))

    def test_the_colours_are_set_where_there_are_some(self):
        self.assertTrue(all(line.startswith("\x1b[97;40m") and line.endswith("\x1b[0m") for line in self.drawn().split("\n")))

    def test_a_terminal_without_blocks_gets_plain_characters(self):
        self.assertEqual("##  \n    \n####", self.drawn(encoding="ascii"))

    def test_without_segno_there_is_none(self):
        with mock.patch.object(pairing, "modules", return_value=None):
            self.assertIsNone(pairing.terminal("x"))


# The real start without a desktop, on the processor and without narration: it looks at itself once it answers, then it
# is stopped by a signal, as systemctl stop and docker stop do.
_SERVER = """
import json, os, signal, socket, sys, threading, time, urllib.request

def look():
    port = int(os.environ["RACCONTAMI_PORT"])
    while True:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            break
        except OSError:
            time.sleep(0.1)
    ask = urllib.request.Request(f"http://127.0.0.1:{port}/v1/health", headers={"Authorization": "Bearer secret-token"})
    health = json.loads(urllib.request.urlopen(ask).read())
    windows = [m for m in ("tkinter", "pystray", "webbrowser", "raccontami_sync.tray", "raccontami_sync.desktopwindow",
                           "raccontami_sync.serverwindow", "raccontami_sync.tk95") if m in sys.modules]
    print("RESULT " + json.dumps({"health": health, "windows": windows}), flush=True)
    signal.raise_signal(signal.SIGTERM)

threading.Thread(target=look, daemon=True).start()
from raccontami_sync import serve
serve.main()
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import socket

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with tempfile.TemporaryDirectory(prefix="raccontami-headless-", ignore_cleanup_errors=True) as tmp:
            env = {k: v for k, v in os.environ.items() if not k.startswith("RACCONTAMI_")}
            env.update(RACCONTAMI_HOME=tmp, RACCONTAMI_DATA=str(Path(tmp) / "data"), RACCONTAMI_MODELS=str(Path(tmp) / "models"),
                       RACCONTAMI_TOKEN="secret-token", RACCONTAMI_HOST="127.0.0.1", RACCONTAMI_PORT=str(port), PYTHONIOENCODING="utf-8")
            # as the installer writes them
            (Path(tmp) / "settings.txt").write_text("RACCONTAMI_HEADLESS=1\nRACCONTAMI_DEVICE=cpu\nRACCONTAMI_SKIP_NARRATION=1\nRACCONTAMI_TLS=0\n"
                                                    "RACCONTAMI_PUBLIC_URL=https://books.example.com/\n", encoding="utf-8")
            (Path(tmp) / "data").mkdir()
            # a language changed by hand, on a server that has no voice to read it
            (Path(tmp) / "data" / "voices.json").write_text('{"it": {"label": "Mine"}}', encoding="utf-8")
            done = subprocess.run([sys.executable, "-c", _SERVER], cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8",
                                  stdin=subprocess.DEVNULL, timeout=60, creationflags=NO_WINDOW)
            cls.said = done.stdout + done.stderr
            line = next((l for l in done.stdout.splitlines() if l.startswith("RESULT ")), None)
            if line is None:
                raise AssertionError(f"the server did not start:\n{cls.said}")
            cls.out = json.loads(line[len("RESULT "):])
            cls.log = (Path(tmp) / "data" / "server.log").read_text(encoding="utf-8")

    def test_nothing_with_a_window_is_loaded(self):
        self.assertEqual([], self.out["windows"])

    def test_it_says_the_public_address(self):
        self.assertIn("https://books.example.com\n", self.said)

    def test_it_says_that_no_code_is_needed_behind_a_proxy(self):
        self.assertIn("Code        not needed", self.said)

    def test_it_says_how_the_readers_are_managed(self):
        self.assertIn("python -m raccontami_sync.readers", self.said)

    def test_the_same_is_in_the_log(self):
        self.assertIn("https://books.example.com\n", self.log)

    def test_the_token_is_in_neither(self):
        self.assertNotIn("secret-token", self.said + self.log)

    def test_there_is_no_graphics_card_on_the_processor(self):
        self.assertIsNone(self.out["health"]["gpu"])

    def test_it_narrates_nothing(self):
        self.assertEqual(({}, {}), (self.out["health"]["narration"], self.out["health"]["voices"]))

    def test_it_still_syncs_and_keeps_the_library(self):
        self.assertEqual((["en", "it"], 0), (self.out["health"]["languages"], self.out["health"]["library"]["stories"]))

    def test_a_signal_ends_it_without_an_error(self):
        self.assertNotIn("Traceback", self.said)

    def test_it_does_not_hang_at_the_end(self):
        self.assertNotIn("did not end by itself", self.log)


class AddressAtTheStartTest(unittest.TestCase):
    def test_a_mistake_in_the_address_is_a_sentence_not_a_traceback(self):
        with tempfile.TemporaryDirectory(prefix="raccontami-headless-") as tmp:
            env = {**os.environ, "RACCONTAMI_HOME": tmp, "RACCONTAMI_PUBLIC_URL": "books.example.com", "RACCONTAMI_HEADLESS": "1",
                   "PYTHONIOENCODING": "utf-8"}
            done = subprocess.run([sys.executable, "-m", "raccontami_sync.serve"], cwd=REPO, env=env, capture_output=True, text=True,
                                  encoding="utf-8", stdin=subprocess.DEVNULL, timeout=60, creationflags=NO_WINDOW)
        self.assertEqual((1, True, False), (done.returncode, "RACCONTAMI_PUBLIC_URL" in done.stderr, "Traceback" in done.stderr))


def _bash() -> str | None:
    """Git's bash on Windows: the one on the PATH there is WSL's, which sees other files."""
    if os.name != "nt":
        return shutil.which("bash")
    git = shutil.which("git")
    folders = Path(git).resolve().parents if git else []  # git.exe is in cmd, bin or mingw64\\bin
    return next((str(f / "bin" / "bash.exe") for f in folders if (f / "usr" / "bin" / "bash.exe").is_file()), None)


BASH = _bash()


@unittest.skipUnless(BASH, "needs bash")
class InstallerTest(unittest.TestCase):
    """install-linux.sh with stand-ins for Python, pip, df and nvidia-smi: nothing is downloaded or installed."""

    PYTHON = """#!/usr/bin/env bash
if [ "$1 $2" = "-m venv" ]; then mkdir -p "$3/bin"; cp "$0" "$3/bin/python"; printf '#!/usr/bin/env bash\\necho "PIP $*"\\n' > "$3/bin/pip"; chmod +x "$3/bin/"*; exit; fi
if [ "$1" = -c ]; then exit 1; fi  # no PyTorch yet
echo "RUN $(basename "$1") skip=${RACCONTAMI_SKIP_NARRATION:-}"
"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="raccontami-install-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        (self.tmp / "bin").mkdir()
        self.program("python3.12", self.PYTHON)
        self.program("ffmpeg", "#!/usr/bin/env bash\n")
        self.program("df", "#!/usr/bin/env bash\necho head\necho \"disk 0 0 $((${FREE_GB:-100} * 1048576)) 0 /\"\n")

    def program(self, name: str, text: str):
        f = self.tmp / "bin" / name
        f.write_text(text, encoding="utf-8", newline="\n")
        f.chmod(0o755)

    def install(self, *options, **more):
        env = {k: v for k, v in os.environ.items() if not k.startswith("RACCONTAMI_") and k != "HF_HOME"}
        env.update(RACCONTAMI_HOME=self.home.as_posix(), **more)
        script = 'export PATH="$(cd "$1/bin" && pwd):$PATH"; shift; exec bash install/install-linux.sh "$@"'
        return subprocess.run([BASH, "-c", script, "-", self.tmp.as_posix(), *options], cwd=REPO, env=env, capture_output=True, text=True,
                              encoding="utf-8", creationflags=NO_WINDOW)

    def settings(self) -> dict:
        from raccontami_sync import settings

        return settings.parse((self.home / "settings.txt").read_text(encoding="utf-8"))

    def test_every_script_is_valid(self):
        scripts = [str(p.relative_to(REPO).as_posix()) for d in ("install", "docker") for p in (REPO / d).glob("*.sh")]
        wrong = {s: r.stderr for s in scripts
                 if (r := subprocess.run([BASH, "-n", s], cwd=REPO, capture_output=True, text=True, creationflags=NO_WINDOW)).returncode}
        self.assertEqual((True, {}), (len(scripts) >= 3, wrong))

    def test_help_installs_nothing(self):
        done = self.install("--help")
        self.assertEqual((0, True, False), (done.returncode, "--public-url" in done.stdout, self.home.exists()))

    def test_an_unknown_option_is_refused(self):
        self.assertEqual(2, self.install("--gpu").returncode)

    def test_an_address_that_does_not_fit_is_refused_before_anything_is_done(self):
        for url in ("books.example.com", "https://x/books", "", "https://x:0", "https://x:65536", "https://a..b",
                    "https://a.example\nhttps://b.example", "https://a.example\nRACCONTAMI_TLS=0"):
            self.assertEqual((2, False), (self.install("--public-url", url or "--").returncode, self.home.exists()))

    def test_an_address_with_the_last_port_there_is_is_taken(self):
        self.assertEqual(0, self.install("--cpu", "--public-url", "https://a.example:65535").returncode)

    def test_cpu_needs_no_graphics_card_and_no_voices(self):
        done = self.install("--cpu")
        self.assertEqual((0, True, False), (done.returncode, "whl/cpu" in done.stdout, "voxcpm" in done.stdout), done.stdout + done.stderr)

    def test_cpu_is_kept_in_the_settings(self):
        self.install("--cpu")
        self.assertEqual({"RACCONTAMI_DEVICE": "cpu", "RACCONTAMI_SKIP_NARRATION": "1"}, self.settings())

    def test_cpu_does_not_download_the_voice_models(self):
        self.assertIn("RUN prefetch.py skip=1", self.install("--cpu").stdout)

    def test_cpu_with_voices_installs_them(self):
        done = self.install("--cpu", "--with-voices")
        self.assertEqual((True, "0"), ("requirements-voxcpm.txt" in done.stdout, self.settings()["RACCONTAMI_SKIP_NARRATION"]))

    def test_cpu_fits_on_a_small_drive(self):
        self.assertEqual([0, 1, 1], [self.install("--cpu", FREE_GB="7").returncode, self.fresh("--cpu", FREE_GB="5"),
                                     self.fresh("--cpu", "--with-voices", FREE_GB="7")])

    def fresh(self, *options, **more) -> int:
        shutil.rmtree(self.home, ignore_errors=True)
        return self.install(*options, **more).returncode

    def test_a_second_run_stays_without_a_card_and_writes_nothing_twice(self):
        self.install("--cpu", "--headless", "--public-url", "https://a.example/")
        done = self.install("--public-url=https://b.example")
        text = (self.home / "settings.txt").read_text(encoding="utf-8")
        self.assertEqual((0, 1, 1), (done.returncode, text.count("\nRACCONTAMI_DEVICE="), text.count("\nRACCONTAMI_PUBLIC_URL=")), done.stderr)
        self.assertEqual({"RACCONTAMI_DEVICE": "cpu", "RACCONTAMI_SKIP_NARRATION": "1", "RACCONTAMI_HEADLESS": "1",
                          "RACCONTAMI_PUBLIC_URL": "https://b.example"}, self.settings())

    def test_a_server_that_narrates_on_the_processor_goes_on_narrating(self):
        self.home.mkdir()
        (self.home / "settings.txt").write_text("RACCONTAMI_DEVICE=cpu\n", encoding="utf-8")
        self.install()
        self.assertEqual("0", self.settings()["RACCONTAMI_SKIP_NARRATION"])

    def test_without_cpu_a_graphics_card_is_needed(self):
        self.program("nvidia-smi", "#!/usr/bin/env bash\nexit 9\n")
        self.assertIn("No NVIDIA GPU found", self.install().stderr)

    def test_with_a_graphics_card_everything_is_installed_as_before(self):
        self.program("nvidia-smi", "#!/usr/bin/env bash\necho 580.95\n")
        done = self.install()
        self.assertEqual((0, 3, True, {}), (done.returncode, done.stdout.count("whl/cu128"), "RUN prefetch.py skip=\n" in done.stdout,
                                            self.settings()), done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
