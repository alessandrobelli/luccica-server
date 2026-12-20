"""Run from the repository root with:  python -m unittest discover tests

The tests' windows stay off the user's desktop (tests/quiet_desktop.py). The window checks need Windows and tkinter."""

import sys
import tempfile
import threading
import time
import unittest
import zlib

import quiet_desktop

ON_WINDOWS = sys.platform == "win32"


class WantedTest(unittest.TestCase):
    def test_windows_is_quiet_by_default(self):
        self.assertTrue(quiet_desktop.wanted({}, "win32"))

    def test_other_systems_are_left_alone(self):
        self.assertFalse(quiet_desktop.wanted({}, "linux"))

    def test_the_switch_shows_the_windows_again(self):
        self.assertFalse(quiet_desktop.wanted({quiet_desktop.SWITCH: "1"}, "win32"))

    def test_the_switch_set_to_zero_changes_nothing(self):
        self.assertTrue(quiet_desktop.wanted({quiet_desktop.SWITCH: "0"}, "win32"))


class PngTest(unittest.TestCase):
    def test_the_picture_reads_back_as_the_same_pixels(self):
        data = quiet_desktop._png(2, 1, bytes([255, 0, 0, 0, 0, 255]))
        pos = 8
        while data[pos + 4:pos + 8] != b"IDAT":
            pos += 12 + int.from_bytes(data[pos:pos + 4], "big")
        size = int.from_bytes(data[pos:pos + 4], "big")
        self.assertEqual(b"\x00\xff\x00\x00\x00\x00\xff", zlib.decompress(data[pos + 8:pos + 8 + size]))


def _can_open() -> bool:
    try:
        import tkinter as tk
        root = tk.Tk()
        root.destroy()
        return True
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(ON_WINDOWS and quiet_desktop.wanted() and _can_open(), "needs Windows, tkinter and the quiet desktop")
class WindowTest(unittest.TestCase):
    TITLE = "quiet-desktop-test-window"

    def setUp(self):  # the window lives on a thread of its own with its own message loop, as the server's windows do
        self.stop, self.ready = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._window, daemon=True)
        self.thread.start()
        self.assertTrue(self.ready.wait(10))
        for _ in range(100):  # up on the desktop
            if self.TITLE in [title for _, _, title in quiet_desktop.windows()]:
                break
            time.sleep(0.05)

    def _window(self):
        import gc
        import tkinter as tk
        root = tk.Tk()
        root.title(self.TITLE)
        tk.Label(root, text="hello", width=40, height=6).pack()

        def poll():
            if self.stop.is_set():
                root.destroy()
            else:
                root.after(20, poll)

        root.after(0, poll)
        root.update()
        self.ready.set()
        root.mainloop()
        del root
        gc.collect()  # here, on the thread that made it: tkinter objects freed on another thread abort the process

    def tearDown(self):
        self.stop.set()
        self.thread.join(10)
    def test_the_window_is_on_the_second_desktop(self):
        self.assertIn(self.TITLE, [title for _, _, title in quiet_desktop.windows()])

    def test_the_window_is_not_on_the_users_desktop(self):
        self.assertNotIn(self.TITLE, [title for _, _, title in quiet_desktop.user_windows()])

    def test_every_window_opened_so_far_found_a_place_there(self):
        self.assertEqual([], quiet_desktop.failures)

    def picture(self) -> bytes:
        with tempfile.TemporaryDirectory() as folder:
            shots = [p for p in quiet_desktop.screenshots(folder) if self.TITLE in p.name]
            return shots[0].read_bytes() if shots else b""
    def test_a_picture_of_it_can_be_taken(self):
        data = self.picture()
        width, height = (int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")) if data else (0, 0)
        self.assertGreater(width * height, 100 * 50)

    def test_the_picture_shows_the_window_not_a_blank(self):
        data = self.picture()
        pos = 8
        while data and data[pos + 4:pos + 8] != b"IDAT":
            pos += 12 + int.from_bytes(data[pos:pos + 4], "big")
        raw = zlib.decompress(data[pos + 8:pos + 8 + int.from_bytes(data[pos:pos + 4], "big")]) if data else b""
        self.assertGreater(len(set(raw)), 8)  # title bar, face, text: many different bytes


if __name__ == "__main__":
    unittest.main()
