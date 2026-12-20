"""Keeps the windows the tests open off the user's desktop (Windows), without changing what the tests do.

The tests open the server's real windows (tkinter): the server window, the setup window. They are real windows
with a real message loop, so a person working on the same PC sees them flash by. Here every tkinter root is created
on a second Windows desktop of the same session (CreateDesktop), a separate virtual screen: the window is shown,
mapped, raised, hidden and closed exactly as before, but it is never on the desktop the user looks at, has no
taskbar button and takes no focus.

    import quiet_desktop          # at the top of a test module that opens a window; the first import does the work

Set RACCONTAMI_TEST_VISIBLE=1 to see the windows again (to look at one by eye). Does nothing off Windows, so the
Linux checks on GitHub are not changed. Nothing here touches the program itself: only the tests import it.

For a person or a worker who needs a picture of a real window without it showing up on the desktop:

    python tests\\quiet_desktop.py run python -m some.entry.point    start any program on the second desktop
    python tests\\quiet_desktop.py shots C:\\folder                   (from another console) one PNG per open window

or, in a script that opens a window itself:  import quiet_desktop; ...open it...; quiet_desktop.screenshots(folder).
A message box the program opens is a window on that desktop too (the picture shows it); a browser or Explorer that
the program starts through the shell (webbrowser.open, os.startfile) is not on that desktop: mock those calls.
"""

from __future__ import annotations

import ctypes
import os
import struct
import subprocess
import sys
import threading
import time
import warnings
import zlib
from ctypes import wintypes as wt
from pathlib import Path

NAME = "raccontami-tests"  # the second desktop's name
SWITCH = "RACCONTAMI_TEST_VISIBLE"
GENERIC_ALL = 0x10000000

_desktop = None  # the handle, once made or opened
_installed = False
failures: list[str] = []  # roots that had to open on the user's desktop after all (the thread already had a window there)
_lock = threading.Lock()


def wanted(env=None, platform: str | None = None) -> bool:
    env = os.environ if env is None else env
    return (sys.platform if platform is None else platform) == "win32" and env.get(SWITCH, "") in ("", "0")


def _user32():
    u = ctypes.windll.user32
    u.CreateDesktopW.argtypes = [wt.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p]
    u.CreateDesktopW.restype = ctypes.c_void_p
    u.OpenDesktopW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.BOOL, wt.DWORD]
    u.OpenDesktopW.restype = ctypes.c_void_p
    u.SetThreadDesktop.argtypes = [ctypes.c_void_p]
    u.SetThreadDesktop.restype = wt.BOOL
    u.GetThreadDesktop.argtypes = [wt.DWORD]
    u.GetThreadDesktop.restype = ctypes.c_void_p
    u.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
    u.GetUserObjectInformationW.restype = wt.BOOL
    return u


def desktop_name(handle) -> str:
    """The name of a desktop ("Default" is the one the user looks at)."""
    buf = ctypes.create_unicode_buffer(256)
    need = wt.DWORD()
    _user32().GetUserObjectInformationW(handle, 2, buf, ctypes.sizeof(buf), ctypes.byref(need))  # UOI_NAME
    return buf.value


def current_desktop_name() -> str:
    return desktop_name(_user32().GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId()))


def _get(create: bool):
    global _desktop
    u = _user32()
    with _lock:
        if _desktop is None:
            _desktop = u.OpenDesktopW(NAME, 0, False, GENERIC_ALL)
            if not _desktop and create:
                _desktop = u.CreateDesktopW(NAME, None, None, 0, GENERIC_ALL, None)
    return _desktop


def enter() -> bool:
    """Puts the calling thread on the second desktop (made on first use). False when it could not: the thread has a
    window on the user's desktop already, or Windows refused a second desktop."""
    desk = _get(create=True)
    if not desk:
        return False
    u = _user32()
    if u.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId()) == desk:
        return True
    return bool(u.SetThreadDesktop(desk))


def install() -> bool:
    """Every tkinter root made from now on, on any thread, is made on the second desktop. A root that cannot be
    (its thread already has a window on the user's desktop) opens there as before, with a warning and a note in
    [failures]."""
    global _installed
    if _installed or not wanted():
        return _installed
    import tkinter

    original = tkinter.Tk.__init__

    def init(self, *args, **kwargs):
        if not enter():
            failures.append(threading.current_thread().name)
            warnings.warn("quiet_desktop: a window opens on the user's desktop (its thread has a window there already)",
                          RuntimeWarning, stacklevel=2)
        original(self, *args, **kwargs)

    tkinter.Tk.__init__ = init
    _installed = True
    return True


# ---- looking at a desktop, and pictures of its windows

def windows(desktop=None) -> list[tuple[int, str, str]]:
    """The windows that are open (visible, top level) on a desktop now: (handle, class, title). By default the
    second one. Their own threads are not touched."""
    desktop = desktop or _get(create=False)
    if not desktop:
        return []
    u = _user32()
    found = []
    proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def each(hwnd, _):
        if u.IsWindowVisible(hwnd):
            title, cls = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(hwnd, title, 256)
            u.GetClassNameW(hwnd, cls, 256)
            found.append((hwnd, cls.value, title.value))
        return True

    u.EnumDesktopWindows.argtypes = [ctypes.c_void_p, proc, wt.LPARAM]
    u.EnumDesktopWindows(desktop, proc(each), 0)
    return found


def user_windows() -> list[tuple[int, str, str]]:
    """The same for the desktop the user looks at ("Default")."""
    u = _user32()
    desk = u.OpenDesktopW("Default", 0, False, 0x0001)  # DESKTOP_READOBJECTS
    return windows(desk) if desk else []


def _png(width: int, height: int, rgb: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def _grab(hwnd) -> tuple[int, int, bytes] | None:
    """The window's pixels as asked of the window itself (PrintWindow): nothing else on the screen is in them.
    The calling thread must be on the window's desktop."""
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    rect = wt.RECT()
    if not u.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    vp = ctypes.c_void_p
    u.GetDC.restype = vp
    u.GetDC.argtypes = [wt.HWND]
    u.ReleaseDC.argtypes = [wt.HWND, vp]
    g.CreateCompatibleDC.restype = vp
    g.CreateCompatibleDC.argtypes = [vp]
    g.CreateCompatibleBitmap.restype = vp
    g.CreateCompatibleBitmap.argtypes = [vp, ctypes.c_int, ctypes.c_int]
    g.SelectObject.argtypes = [vp, vp]
    g.SelectObject.restype = vp
    g.DeleteObject.argtypes = [vp]
    g.DeleteDC.argtypes = [vp]
    u.PrintWindow.argtypes = [wt.HWND, vp, wt.UINT]
    screen = u.GetDC(None)
    dc = g.CreateCompatibleDC(screen)
    bmp = g.CreateCompatibleBitmap(screen, w, h)
    old = g.SelectObject(dc, bmp)
    ok = u.PrintWindow(hwnd, dc, 0x2)  # PW_RENDERFULLCONTENT (not in Microsoft's page, but honoured by Windows 8.1+)
    pixels = None
    if ok:
        class Info(ctypes.Structure):
            _fields_ = [("size", wt.DWORD), ("w", ctypes.c_long), ("h", ctypes.c_long), ("planes", wt.WORD),
                        ("bits", wt.WORD), ("compression", wt.DWORD), ("image", wt.DWORD), ("x", ctypes.c_long),
                        ("y", ctypes.c_long), ("used", wt.DWORD), ("important", wt.DWORD)]

        info = Info(ctypes.sizeof(Info), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)  # top-down
        raw = ctypes.create_string_buffer(w * h * 4)
        g.GetDIBits.argtypes = [vp, vp, wt.UINT, wt.UINT, vp, vp, wt.UINT]
        g.GetDIBits(dc, bmp, 0, h, raw, ctypes.byref(info), 0)
        b = bytes(raw)
        rgb = bytearray(w * h * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = b[2::4], b[1::4], b[0::4]  # BGRA to RGB
        pixels = bytes(rgb)
    g.SelectObject(dc, old)
    g.DeleteObject(bmp)
    g.DeleteDC(dc)
    u.ReleaseDC(None, screen)
    return (w, h, pixels) if pixels is not None else None


def screenshots(folder, prefix: str = "window") -> list[Path]:
    """A PNG of every window that is open (shown, not hidden) on the second desktop, one file each, named from its
    title. Call it while the window is open, from any thread (it uses a thread of its own on that desktop). Returns
    the files; empty when no window is open there. The window answers from its own thread, which must be running
    its message loop (a window in mainloop() is; a root on the calling thread needs update() meanwhile). Needs no packages. What the window draws itself is in the
    picture, with Windows' own title bar, as the user would see it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []

    def work():
        if not enter():
            return
        for n, (hwnd, _cls, title) in enumerate(windows()):
            shot = None
            for _ in range(5):  # a window busy drawing answers a moment later
                shot = _grab(hwnd)
                if shot:
                    break
                time.sleep(0.2)
            if shot:
                safe = "".join(ch if ch.isalnum() else "-" for ch in title).strip("-") or "untitled"
                path = folder / f"{prefix}-{n}-{safe}.png"
                path.write_bytes(_png(*shot))
                out.append(path)

    t = threading.Thread(target=work, name="window-pictures")
    t.start()
    t.join(30)
    return out


# ---- a whole program on the second desktop

def run(argv: list[str]) -> int:
    """Starts [argv] with the second desktop as its desktop and waits for it: its windows (and message boxes) open
    there, and everything it starts itself does too."""
    if not _get(create=True):
        raise OSError("Windows refused a second desktop")

    class Startup(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                    ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                    ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                    ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", ctypes.c_void_p), ("hStdOutput", ctypes.c_void_p),
                    ("hStdError", ctypes.c_void_p)]

    class Process(ctypes.Structure):
        _fields_ = [("hProcess", ctypes.c_void_p), ("hThread", ctypes.c_void_p), ("pid", wt.DWORD), ("tid", wt.DWORD)]

    k = ctypes.windll.kernel32
    k.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL, wt.DWORD, ctypes.c_void_p,
                                 wt.LPCWSTR, ctypes.POINTER(Startup), ctypes.POINTER(Process)]
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, wt.DWORD]
    k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.DWORD)]
    startup = Startup()
    startup.cb = ctypes.sizeof(Startup)
    startup.lpDesktop = f"WinSta0\\{NAME}"
    info = Process()
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
    if not k.CreateProcessW(None, line, None, None, True, 0x4000, None, None, ctypes.byref(startup), ctypes.byref(info)):  # below normal
        raise ctypes.WinError()
    k.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
    code = wt.DWORD()
    k.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    k.CloseHandle(info.hProcess)
    k.CloseHandle(info.hThread)
    return code.value


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "run":
        return run(argv[1:])
    if len(argv) == 2 and argv[0] == "shots":
        files = screenshots(argv[1])
        for f in files:
            print(f)
        if not files:
            print("no window is open on the second desktop", file=sys.stderr)
        return 0 if files else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
else:
    install()
