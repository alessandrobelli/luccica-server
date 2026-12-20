"""Run from the repository root with:  python -m unittest discover tests

The setup window as a real window (raccontami_sync/setupwindow.py). Skipped where tkinter cannot open a window
(the Linux tests on GitHub have no desktop)."""

import tempfile
import threading
import time
import unittest
from pathlib import Path

import quiet_desktop  # noqa: F401  keeps the windows these tests open off the user's desktop
from raccontami_sync import setupwindow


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
        self.folder = Path(tempfile.mkdtemp())
        self.window = setupwindow.Window(["Installing to C:/x"], ["One", "Two"], self.folder / "log.txt", out=None,
                                         linger=0.2)
        self.window.__enter__()

    def tearDown(self):
        import shutil
        self.window.close()
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_the_window_opens(self):
        self.assertTrue(self.window.shown)

    def test_steps_run_in_it_without_errors(self):
        self.window.begin(0)
        self.window.feed("Progress 5 of 10")
        time.sleep(0.4)
        self.window.end(0, "done")
        self.window.finish()
        self.assertIsNone(self.window.ui_error)

    def test_a_failure_waits_until_the_window_is_closed(self):
        self.window.begin(0)
        self.window.end(0, "fail")
        done = threading.Event()
        threading.Thread(target=lambda: (self.window.failed("One"), done.set()), daemon=True).start()
        time.sleep(0.5)
        waited = not done.is_set()
        self.window.quit.set()  # as the reader closing it
        done.wait(5)
        self.assertTrue(waited and done.is_set())

    def test_the_steps_do_not_print_their_lines(self):  # the window shows them, the log keeps them
        self.assertFalse(self.window.echo)

    def test_stopped_marks_the_running_step(self):
        self.window.begin(1)
        self.window.stopped()
        self.assertEqual(self.window.state.status[1], "stop")

    def test_stop_ends_a_running_step(self):
        import sys
        from raccontami_sync import console95
        self.window.begin(0)
        result = []
        t = threading.Thread(target=lambda: result.append(
            console95.run([sys.executable, "-c", "import time; time.sleep(60)"], None, self.window)))
        t.start()
        time.sleep(1)
        self.window.cancel()
        t.join(15)
        self.assertTrue(result and result[0] != 0)  # it ended (not timed out), and not as a success

    def test_stopped_closes_the_window(self):
        self.window.begin(0)
        self.window.stopped()
        self.assertTrue(self.window.closed.wait(5))


@unittest.skipUnless(_can_open(), "no desktop to open a window on")
class ManyStepsTest(unittest.TestCase):
    def test_a_long_list_shows_ten_lines_at_most(self):
        folder = Path(tempfile.mkdtemp())
        window = setupwindow.Window([], [f"Step {i}" for i in range(27)], folder / "log.txt", linger=0.1)
        with window:
            window.begin(12)
            time.sleep(0.4)
            rows = len(window.rows)
            window.end(12, "done")
        self.assertEqual(rows, setupwindow.ROWS)


class CutTest(unittest.TestCase):
    def test_a_short_name_stays_whole(self):
        self.assertEqual(setupwindow.cut("Python environment", 64), "Python environment")

    def test_a_long_name_ends_in_an_ellipsis_within_the_width(self):
        self.assertEqual(setupwindow.cut("The models for " + "English, " * 20, 20), "The models for Engl…")


if __name__ == "__main__":
    unittest.main()
