"""Run from the repository root with:  python -m unittest discover tests

The server's real window (raccontami_sync/desktopwindow.py): what reaches it, and that log lines coming from many
threads while it opens and hides never break it. The window tests are skipped where there is no desktop."""

import io
import threading
import time
import unittest
from unittest import mock

import quiet_desktop  # noqa: F401  keeps the windows these tests open off the user's desktop
from raccontami_sync import desktopwindow


class SinkTest(unittest.TestCase):
    def test_a_log_line_waits_for_the_window(self):
        w = desktopwindow.DesktopWindow()
        w.line("13:02:11", "Raccontami server 0.4.0 is running")
        self.assertEqual("Raccontami server 0.4.0 is running", w.pending(0)[0][2])

    def test_lines_already_drawn_are_not_given_again(self):
        w = desktopwindow.DesktopWindow()
        w.line("13:02:11", "one")
        w.line("13:02:12", "two")
        self.assertEqual(["two"], [x[2] for x in w.pending(1)])

    def test_only_the_last_lines_are_kept(self):
        w = desktopwindow.DesktopWindow()
        for i in range(desktopwindow.KEEP + 10):
            w.line("13:02:11", str(i))
        self.assertEqual(desktopwindow.KEEP, len(w.pending(0)))

    def test_the_start_up_block_is_kept_for_the_window(self):
        w = desktopwindow.DesktopWindow()
        w.block("Raccontami Server 0.4.0", [("THIS SERVER", [("Name", "Desktop", "")])])
        self.assertEqual("Desktop", w.sections[0][1][0][1])


class TapTest(unittest.TestCase):
    def setUp(self):
        self.window = desktopwindow.DesktopWindow()
        self.raw = io.StringIO()
        self.tap = desktopwindow.Tap(self.raw, self.window)

    def test_what_others_print_reaches_the_window(self):
        self.tap.write("INFO:     Uvicorn running on https://0.0.0.0:8765\n")
        self.assertEqual("foreign", self.window.pending(0)[0][3])

    def test_it_still_reaches_the_console_log(self):
        self.tap.write("hello\n")
        self.assertEqual("hello\n", self.raw.getvalue())

    def test_a_line_in_two_writes_is_one_line(self):
        self.tap.write("hel")
        self.tap.write("lo\n")
        self.assertEqual(["hello"], [x[2] for x in self.window.pending(0)])

    def test_the_servers_own_lines_are_not_shown_twice(self):
        with desktopwindow.quiet():
            self.tap.write("13:02:11  Raccontami server 0.4.0 is running\n")
        self.assertEqual([], self.window.pending(0))


class OpenPageTest(unittest.TestCase):
    """What the two buttons open; the browser itself is never started."""

    def opened(self, press, page="https://localhost:8799/"):
        w = desktopwindow.DesktopWindow()
        w.status = lambda: (("idle", ""), page)
        with mock.patch.object(desktopwindow.webbrowser, "open") as browser:
            press(w)
        return [call.args[0] for call in browser.call_args_list]

    def test_open_the_page_opens_its_top(self):
        self.assertEqual(["https://localhost:8799/"], self.opened(desktopwindow.DesktopWindow._open_page))

    def test_add_a_language_opens_the_languages(self):
        self.assertEqual(["https://localhost:8799/#languages"], self.opened(desktopwindow.DesktopWindow._open_languages))

    def test_without_a_page_yet_nothing_is_opened(self):
        self.assertEqual([], self.opened(desktopwindow.DesktopWindow._open_languages, page=""))


class InstallTest(unittest.TestCase):
    def test_a_server_in_a_console_gets_no_real_window(self):
        self.assertIsNone(desktopwindow.install(env={}))


def _can_open() -> bool:
    try:
        import tkinter as tk
        root = tk.Tk()
        root.destroy()
        return True
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(_can_open(), "no desktop to open a window on")
class WindowTest(unittest.TestCase):
    def setUp(self):
        self.window = desktopwindow.DesktopWindow()
        self.window.has_icon = True
        self.window.block("Raccontami Server test", [
            ("CONNECT THE PHONE   in the app: Settings → Server",
             [("Address", "https://192.168.1.4:8799", "Type this address in the app."),
              ("Token", "a-test-token-not-a-real-one", "The server's password."),
              ("Code", "0000 1111 2222 3333 4444", "")]),
            ("THIS SERVER", [("Name", "Test", "")])])

    def tearDown(self):
        self.window.stop()

    def test_log_lines_from_many_threads_while_it_opens_and_hides(self):
        self.window.show()

        def flood(n):
            for i in range(400):
                self.window.line(time.strftime("%H:%M:%S"), f"thread {n}: line {i}" + (" failed" if i % 50 == 0 else ""))

        threads = [threading.Thread(target=flood, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for _ in range(6):
            self.window.hide()
            time.sleep(0.15)
            self.window.show()
            time.sleep(0.15)
        for t in threads:
            t.join()
        time.sleep(0.6)
        self.assertIsNone(self.window.ui_error)

    def test_it_closes_and_lets_go_of_its_thread(self):
        self.window.show()
        time.sleep(0.5)
        self.window.stop()
        self.assertFalse(self.window.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
