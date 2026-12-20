"""Run from the repository root with:  python -m unittest discover tests

The installer's setup window (raccontami_sync/console95.py): what it reads in a step's output, and that every
line it draws fits the console."""

import subprocess
import sys
import time
import unittest
from pathlib import Path

from raccontami_sync import console95

TORCH_URL = "https://download-r2.pytorch.org/whl/cu128/torch-2.11.0%2Bcu128-cp312-cp312-win_amd64.whl (2.9 GB)"


class ReadTest(unittest.TestCase):
    def test_pip_raw_progress_is_a_fraction(self):
        self.assertEqual(0.25, console95.read("Progress 250 of 1000").fraction)

    def test_pip_raw_progress_is_not_logged(self):
        self.assertFalse(console95.read("Progress 250 of 1000").log)

    def test_a_download_names_the_package_and_its_size(self):
        self.assertEqual("Downloading torch 2.11.0+cu128 (2.9 GB)", console95.read("Downloading " + TORCH_URL).detail)

    def test_a_download_starts_its_bar_at_zero(self):
        self.assertEqual(0.0, console95.read("Downloading " + TORCH_URL).fraction)

    def test_metadata_lines_are_not_shown(self):
        self.assertIsNone(console95.read("  Downloading sympy-1.14.0-py3-none-any.whl.metadata (12 kB)"))

    def test_collecting_names_the_package_without_its_version_rule(self):
        self.assertEqual("Looking up sympy", console95.read("Collecting sympy>=1.13.3 (from torch==2.11.0)").detail)

    def test_installing_counts_the_packages(self):
        self.assertEqual("Installing 3 packages (this takes a while)",
                         console95.read("Installing collected packages: mpmath, sympy, torch").detail)

    def test_installing_has_no_known_end(self):
        self.assertIsNone(console95.read("Installing collected packages: mpmath, sympy, torch").fraction)

    def test_a_tqdm_bar_is_a_fraction(self):
        self.assertEqual(0.6, console95.read("Fetching 10 files:  60%|██████    | 6/10 [00:00<00:00, 21.13it/s]").fraction)

    def test_a_tqdm_bar_keeps_its_description(self):
        self.assertEqual("Fetching 10 files", console95.read("Fetching 10 files:  60%|██████    | 6/10 [00:00<00:00]").detail)

    def test_an_unfinished_tqdm_bar_is_not_logged(self):
        self.assertFalse(console95.read("Fetching 10 files:  60%|██████    | 6/10 [00:00<00:00]").log)

    def test_a_finished_tqdm_bar_is_logged(self):
        self.assertTrue(console95.read("Fetching 10 files: 100%|██████████| 10/10 [00:01<00:00]").log)

    def test_the_model_download_says_which_model(self):
        self.assertEqual("Model 2 of 5: facebook/wav2vec2-base-960h",
                         console95.read("model 2 of 5: facebook/wav2vec2-base-960h").detail)

    def test_an_unknown_line_is_only_logged(self):
        self.assertIsNone(console95.read("UserWarning: something about symlinks"))

    def test_colours_in_a_line_are_ignored(self):
        self.assertEqual(0.5, console95.read("\x1b[32mProgress 1 of 2\x1b[0m").fraction)

    def test_text_glued_after_a_tqdm_bar_is_kept_for_the_log(self):  # a warning printed on the bar's line
        line = "Fetching 10 files:   0%|          | 0/10 [00:00<?, ?it/s]UserWarning: no symlinks"
        self.assertEqual("UserWarning: no symlinks", console95.read(line).extra)


class SplitTest(unittest.TestCase):
    def test_carriage_returns_and_newlines_both_end_a_line(self):
        self.assertEqual((["a", "b", "c"], b"d"), console95.split_lines(b"a\rb\r\nc\nd"))


class ElapsedTest(unittest.TestCase):
    def test_seconds(self):
        self.assertEqual("45 s", console95.elapsed(45))

    def test_minutes(self):
        self.assertEqual("3 min 05 s", console95.elapsed(185))

    def test_hours(self):
        self.assertEqual("1 h 02 min", console95.elapsed(3720))


def _state(steps=12, at=3, fraction=0.4):
    s = console95.State(["Installing to C:\\Users\\Niccol\u00f2\\raccontami", "Languages: English, Italian"],
                        [f"Step number {i}" for i in range(steps)], "C:\\Users\\Niccol\u00f2\\raccontami\\setup-log.txt", started=0.0)
    for i in range(at):
        s.status[i] = "done"
    s.status[at] = "run"
    s.current, s.step_started, s.detail, s.fraction = at, 0.0, "Downloading torch 2.11.0+cu128 (2.9 GB)", fraction
    return s


class FrameTest(unittest.TestCase):
    def _widths(self, cols, rows, **kw):
        lines = console95.frame(_state(**kw), cols, rows, now=100.0)
        return {len(console95.visible(line)) for line in lines[:-1]}, len(lines)

    def test_every_line_is_as_wide_as_the_console(self):
        self.assertEqual({120}, self._widths(120, 30)[0])

    def test_as_many_lines_as_the_console_has(self):
        self.assertEqual(30, self._widths(120, 30)[1])

    def test_the_last_line_leaves_its_last_cell_free(self):  # writing it would scroll the screen
        self.assertEqual(119, len(console95.visible(console95.frame(_state(), 120, 30, now=100.0)[-1])))

    def test_a_small_console_still_gets_full_lines(self):
        self.assertEqual({50}, self._widths(50, 14, steps=20, at=15)[0])

    def test_a_small_console_gets_no_more_lines_than_it_has(self):
        self.assertEqual(14, self._widths(50, 14, steps=20, at=15)[1])

    def test_without_a_known_end_the_bar_still_fits(self):
        self.assertEqual({100}, self._widths(100, 40, fraction=None)[0])


class StepRowsTest(unittest.TestCase):
    def test_with_two_lines_the_running_step_stays_in_view(self):
        rows = console95._step_rows(_state(steps=12, at=6), 2, 60, now=100.0)
        self.assertTrue(any("Step number 6" in console95.visible(r.text()) for r in rows))


class StepLinesTest(unittest.TestCase):
    """Which steps the list shows when they don't all fit (27 with every language)."""

    def test_steps_that_fit_are_all_shown(self):
        self.assertEqual([("step", i) for i in range(5)], console95.step_lines(5, 2, 10))

    def test_at_the_start_the_rest_is_counted_at_the_end(self):
        self.assertEqual(("more", 18), console95.step_lines(27, 0, 10)[-1])

    def test_in_the_middle_the_running_step_is_shown(self):
        self.assertIn(("step", 13), console95.step_lines(27, 13, 10))

    def test_in_the_middle_the_steps_before_are_counted_at_the_top(self):
        self.assertEqual("earlier", console95.step_lines(27, 13, 10)[0][0])

    def test_as_many_lines_as_there_is_room_for(self):
        self.assertEqual(10, len(console95.step_lines(27, 13, 10)))


def _contrast(a, b):
    def lum(rgb):
        lin = [(v / 255) / 12.92 if v / 255 <= 0.03928 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class LegibleStepsTest(unittest.TestCase):
    def test_every_text_colour_of_the_step_list_reads_on_the_window(self):  # WCAG 4.5:1, also for steps not started
        s = _state(steps=6, at=3)
        s.status[1] = "skip"
        colours = {fg for row in console95._step_rows(s, 6, 70, now=100.0) for (fg, bg, _), text in row.parts if text.strip()}
        self.assertTrue(all(_contrast(fg, console95.FACE) >= 4.5 for fg in colours))


class StalledBarTest(unittest.TestCase):
    def _lit(self, now):
        s = _state(fraction=0.5)
        s.changed = 0.0
        return console95.visible(console95._bar(s, 40, now).text()).count("█")

    def test_a_bar_that_has_not_moved_for_a_while_blinks_its_next_block(self):  # the step is alive, not stuck
        self.assertNotEqual(self._lit(10.0), self._lit(10.5))

    def test_a_bar_that_just_moved_does_not_blink(self):
        self.assertEqual(self._lit(1.0), self._lit(1.5))


class ViewTest(unittest.TestCase):
    """What both windows show (the console and the real one) comes from the same functions."""

    def test_a_finished_step_shows_a_tick_and_its_time(self):
        s = _state(at=3)
        s.seconds[0] = 65
        self.assertEqual(("√", "done", "1 min 05 s"), console95.step_view(s, 0, now=100.0))

    def test_a_step_already_there_says_so(self):
        s = _state(at=3)
        s.status[1] = "skip"
        self.assertEqual(("√", "skip", "already there"), console95.step_view(s, 1, now=100.0))

    def test_the_running_step_counts_its_own_time(self):
        self.assertEqual(("►", "run", "40 s"), console95.step_view(_state(at=3), 3, now=40.0))

    def test_a_step_not_started_has_no_mark(self):
        self.assertEqual((" ", "todo", ""), console95.step_view(_state(at=3), 5, now=40.0))

    def test_a_known_fraction_shows_a_percentage(self):
        self.assertEqual("40%", console95.progress_text(_state(fraction=0.4), now=1.0)[0])

    def test_an_unknown_end_says_working(self):
        self.assertTrue(console95.progress_text(_state(fraction=None), now=1.0)[0].startswith("Working"))

    def test_the_running_step_time_is_on_the_right(self):
        self.assertEqual("12 s", console95.progress_text(_state(), now=12.0)[1])

    def test_the_status_bar_counts_the_running_step(self):
        self.assertEqual("Step 4 of 12", console95.status_pieces(_state(at=3), now=1.0)[0])

    def test_blocks_fill_with_the_fraction(self):
        s = _state(fraction=0.5)
        s.changed = 1.0
        self.assertEqual(set(range(10)), console95.lit_blocks(s, 20, now=1.0))

    def test_without_a_known_end_three_blocks_slide(self):
        self.assertEqual(3, len(console95.lit_blocks(_state(fraction=None), 20, now=1.0)))


class FailureTextTest(unittest.TestCase):
    def test_it_names_the_step(self):
        self.assertIn("This step failed: Break", console95.failure_text("Break", ["ERROR: x"], "C:\\log.txt"))

    def test_it_shows_the_last_lines(self):
        self.assertIn("  ERROR: no such version", console95.failure_text("Break", ["ERROR: no such version"], "C:\\log.txt"))

    def test_it_names_the_log(self):
        self.assertIn("Everything it printed is in C:\\log.txt", console95.failure_text("Break", [], "C:\\log.txt"))

    def test_it_says_how_to_continue(self):
        self.assertIn("Run the installer again to continue", console95.failure_text("Break", [], "C:\\log.txt"))


def _alive(pid: int) -> bool:
    """Windows: whether a process still runs (os.kill would end it instead of asking)."""
    import ctypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


@unittest.skipUnless(sys.platform == "win32", "the process tree is stopped with Windows' taskkill")
class StopTest(unittest.TestCase):
    """Stop in the window ends the step and everything it started: a narrator left behind would be a GPU job
    nobody can see."""

    def setUp(self):
        import io
        import tempfile
        import threading
        self.folder = Path(tempfile.mkdtemp())
        self.pid_file = self.folder / "grandchild.pid"
        self.screen = console95.Screen(["info"], ["Long step"], self.folder / "log.txt", fancy=False, out=io.StringIO())
        self.screen.child_flags = subprocess.CREATE_NO_WINDOW  # as the real setup window starts its steps: no console flashes up
        code =("import subprocess, sys, time; "
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                f"open(r'{self.pid_file}', 'w').write(str(p.pid)); time.sleep(60)")
        self.result = []
        self.screen.__enter__()
        self.screen.begin(0)
        self.thread = threading.Thread(
            target=lambda: self.result.append(console95.run([sys.executable, "-c", code], None, self.screen)))
        self.thread.start()
        for _ in range(100):
            if self.pid_file.exists() and self.pid_file.read_text():
                break
            time.sleep(0.1)
        self.grandchild = int(self.pid_file.read_text())
        self.screen.cancel()
        self.thread.join(15)

    def tearDown(self):
        import shutil
        self.screen.close()
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_the_step_ends(self):
        self.assertFalse(self.thread.is_alive())

    def test_what_the_step_started_ends_too(self):
        time.sleep(0.5)
        self.assertFalse(_alive(self.grandchild))

    def test_the_screen_knows_it_was_stopped(self):
        self.assertTrue(self.screen.cancelled.is_set())


class ScreenTest(unittest.TestCase):
    def setUp(self):
        import io
        import tempfile
        self.folder = tempfile.mkdtemp()
        self.log = Path(self.folder) / "setup-log.txt"
        self.out = io.StringIO()
        self.screen = console95.Screen(["info"], ["A step"], self.log, fancy=False, out=self.out)

    def tearDown(self):
        import shutil
        self.screen.close()
        shutil.rmtree(self.folder, ignore_errors=True)

    def _feed(self, *lines):
        with self.screen:
            self.screen.begin(0)
            for line in lines:
                self.screen.feed(line)
            self.screen.end(0, "fail")
        return self.log.read_text(encoding="utf-8")

    def test_progress_lines_stay_out_of_the_log(self):
        self.assertNotIn("Progress 1 of 2", self._feed("Collecting torch", "Progress 1 of 2"))

    def test_other_lines_go_to_the_log(self):
        self.assertIn("ERROR: no such version", self._feed("Progress 1 of 2", "ERROR: no such version"))

    def test_the_last_lines_are_kept_for_a_failure(self):
        self._feed("Collecting voxcpm", "Progress 5 of 9", "ERROR: no such version")
        self.assertEqual(["Collecting voxcpm", "ERROR: no such version"], self.screen.last_lines())


if __name__ == "__main__":
    unittest.main()
