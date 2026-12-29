"""Whether the server runs without a desktop: on a rented computer, in Docker, as a service, over SSH.

Then nothing with a window is even loaded (the app gets this file in place of tray.py, desktopwindow.py and
serverwindow.py): no icon, no tkinter, no browser. What there is to say goes to the output as plain text and to
server.log, and the readers are managed on the server's page or with python -m raccontami_sync.readers.

RACCONTAMI_HEADLESS=1 asks for it, 0 refuses it. Without the setting: never on Windows, where a server without a
console still has its icon and its window; elsewhere when there is no display or nobody at the keyboard.
"""

from __future__ import annotations

import contextlib
import os
import sys

OFF = ("0", "off", "no", "false")


def _keyboard() -> bool:
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except ValueError:  # closed
        return False


def wanted(env=None, platform=None, keyboard=None) -> bool:
    """[platform] as sys.platform says it; [keyboard]: whether somebody can type an answer (stdin is a terminal)."""
    env, platform = os.environ if env is None else env, sys.platform if platform is None else platform
    given = env.get("RACCONTAMI_HEADLESS", "").strip().lower()
    if given:
        return given not in OFF
    if platform == "win32":
        return False
    display = platform == "darwin" or env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")
    return not display or not (_keyboard() if keyboard is None else keyboard)


def shows_token(out=None) -> bool:
    """Whether the token may be printed: only where somebody reads it now. The output of a service or a container is
    kept in a log, and logs get shared when asking for help."""
    out = sys.stdout if out is None else out
    try:
        return out is not None and out.isatty()
    except ValueError:
        return False


# ---- what app.py asks of tray.py, desktopwindow.py and serverwindow.py, where there is none of them

current = None  # no window
REASON = "this server runs without a desktop (RACCONTAMI_HEADLESS); use its page"


def quiet():
    return contextlib.nullcontext()


def why_not() -> str:
    return REASON


unavailable = why_not


def start(*_args, **_kwargs) -> None:
    return None
