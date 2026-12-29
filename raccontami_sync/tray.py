"""The server's icon next to the clock (Windows).

It says what the server is doing, opens the server's page, puts all the work on hold or continues
it, and stops the server without leaving a narration marked as failed. It is an extra: on Linux, in
Docker, without the two small packages it needs (pystray, Pillow), without a desktop, or with
RACCONTAMI_TRAY=0, the server runs exactly as before and says in one line why there is no icon.

This file knows nothing about jobs: app.py hands it a few functions (see start()).
"""

from __future__ import annotations

import os
import sys
import threading
import webbrowser

from .address import languages_url, own_port, own_url
from .version import REPORT

OFF = ("0", "off", "no", "false")
COLOURS = {"working": (29, 79, 191), "hold": (138, 109, 20), "idle": (107, 116, 132)}


def _show_connect(rows, server: str, log, pair: str | None = None) -> None:
    """The window with what the app asks for (connect_window.py); a plain box with the same text
    when that window cannot be shown."""
    from . import connect_window

    try:
        connect_window.show(rows, server, icon=image("working"), pair=pair)
    except Exception as e:  # noqa: BLE001  no tkinter in this Python, or no desktop
        log(f"  icon: the Connect window could not be shown ({type(e).__name__}: {e}); a plain box instead")
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, connect_window.as_text(rows), "Lùccica server", 0x40 | 0x10000)


def why_not(platform=None, env=None) -> str | None:
    """None when an icon can be tried here; otherwise the reason there is none, for the log."""
    platform, env = sys.platform if platform is None else platform, os.environ if env is None else env
    if env.get("RACCONTAMI_TRAY", "1").strip().lower() in OFF:
        return "switched off (RACCONTAMI_TRAY)"
    if platform != "win32":
        return "it is for Windows; use the server's page"
    return None


def image(kind: str):
    """A page with lines of text and one lit word, on the colour of what the server is doing."""
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, size - 3, size - 3), radius=14, fill=COLOURS.get(kind, COLOURS["idle"]) + (255,))
    for y, (x0, x1) in zip((18, 30, 42), ((14, 50), (14, 44), (14, 38))):
        d.rounded_rectangle((x0, y, x1, y + 5), radius=2, fill=(255, 255, 255, 235))
    d.rounded_rectangle((26, 28, 44, 37), radius=3, fill=(251, 226, 122, 255))  # the word being read
    return img


def click_opens(has_window: bool) -> tuple[bool, bool]:
    """Which item a click on the icon runs: (the window, the page). pystray runs the first item marked as the
    default, visible or not, so the window's item is the default only when there is a window."""
    return has_window, not has_window


class Tray:
    def __init__(self, name: str, port: int, summary, can, hold_all, continue_all, quit_server, log, folder=None,
                 connect=None, window=None, clean_up=None, pair=None):
        self.url = own_url(env={**os.environ, "RACCONTAMI_PORT": str(port)}, argv=[])
        self.name, self.summary, self.can = name, summary, can
        self.hold_all, self.continue_all, self.quit_server, self.log = hold_all, continue_all, quit_server, log
        self.folder = folder  # where the token and the log are
        self.connect = connect  # () -> what the app asks for, as connect_window.facts() gives it
        self.pair = pair  # the text of the Connect window's QR code (pairing.py), or None
        self.window = window  # () -> None: shows the server's window (desktopwindow.py), when there is one
        self.clean_up = clean_up  # () -> None: asks, then removes the downloads (cleanup.py; Windows app package only)
        self.done = threading.Event()
        self.icon = None
        self.kind = None
        self.to_say = None  # a message waiting for the icon to be there

    def announce(self, message: str) -> None:
        """A notification from the icon, now or as soon as it is shown."""
        self.to_say = message
        self._say()

    def _say(self):
        icon, message = self.icon, self.to_say
        if icon is None or not message or not icon.visible:
            return
        self.to_say = None
        try:
            if icon.HAS_NOTIFICATION:
                icon.notify(message, "Lùccica server")
        except Exception as e:  # noqa: BLE001  the menu and the page say the same
            self.log(f"  icon: could not show a notification ({type(e).__name__}: {e})")

    def _menu(self):
        import pystray
        from pystray import MenuItem as Item

        def act(work):
            def clicked(icon, item):
                message = work()
                if message and icon.HAS_NOTIFICATION:
                    icon.notify(message, "Lùccica server")
                self._refresh()
            return clicked

        show_window, show_page = click_opens(self.window is not None)
        return pystray.Menu(
            Item(lambda item: self.summary()[1], None, enabled=False),
            pystray.Menu.SEPARATOR,
            Item("Show the server's window", lambda icon, item: self.window(), default=show_window,
                 visible=self.window is not None),
            Item("Open the server's page", lambda icon, item: webbrowser.open(self.url), default=show_page),
            Item("Add or remove languages", lambda icon, item: webbrowser.open(languages_url(self.url))),
            # in a thread of its own: the window stays open as long as the reader needs it, and the icon goes on
            Item("Connect the phone (address, token, code)",
                 lambda icon, item: threading.Thread(target=_show_connect,
                                                     args=(self.connect(), self.name, self.log, self.pair),
                                                     daemon=True).start(),
                 visible=self.connect is not None),
            Item("Put everything on hold", act(self.hold_all), enabled=lambda item: self.can()["hold"]),
            Item("Continue what is on hold", act(self.continue_all), enabled=lambda item: self.can()["continue"]),
            pystray.Menu.SEPARATOR,
            Item("Report a problem (on GitHub)", lambda icon, item: webbrowser.open(REPORT)),
            # in a thread of its own: its questions wait for the reader
            Item("Remove the downloaded programs and models...",
                 lambda icon, item: threading.Thread(target=self.clean_up, daemon=True).start(),
                 visible=self.clean_up is not None),
            Item("Open the server's folder (token, log)", lambda icon, item: os.startfile(self.folder),  # noqa: S606
                 visible=self.folder is not None),
            Item("Stop the server", lambda icon, item: self.quit_server()),
        )

    def _refresh(self):
        kind, text = self.summary()
        if kind != self.kind:
            self.kind = kind
            self.icon.icon = image(kind)
        self.icon.title = f"Lùccica server ({self.name}): {text}"[:120]  # Windows cuts long tips
        self.icon.update_menu()

    def _run(self):
        try:
            import pystray

            kind, text = self.summary()
            self.kind = kind
            self.icon = pystray.Icon("raccontami-server", icon=image(kind), title="Lùccica server", menu=self._menu())

            def keep_current(icon):
                icon.visible = True
                self._say()
                while not self.done.wait(3):
                    try:
                        self._refresh()
                    except Exception as e:  # noqa: BLE001  a wrong tip is not worth the icon
                        self.log(f"  icon: could not be refreshed ({type(e).__name__}: {e})")

            self.icon.run(keep_current)  # on Windows this may run outside the main thread (pystray's documentation)
        except Exception as e:  # noqa: BLE001  no desktop, a service, a missing package: the server does not need it
            if not self.done.is_set():
                self.log(f"  icon next to the clock: none ({type(e).__name__}: {e}). The server's page does the same")

    def start(self):
        threading.Thread(target=self._run, name="tray", daemon=True).start()

    def stop(self):
        self.done.set()
        try:
            if self.icon is not None:
                self.icon.stop()
        except Exception:  # noqa: BLE001  the process is ending anyway
            pass


def start(name: str, summary, can, hold_all, continue_all, quit_server, log, port: int | None = None,
          folder=None, connect=None, window=None, clean_up=None, pair=None) -> Tray | None:
    """Shows the icon, or None when there is none (unavailable() says why). Never raises: the
    server starts either way.

    summary()      -> (kind, text): kind is "working", "hold" or "idle"; text is one short line
    can()          -> {"hold": bool, "continue": bool}
    hold_all()     -> a message for the reader, or None
    continue_all() -> the same
    quit_server()  -> stops the server, leaving unfinished work to be asked about at the next start
    """
    if unavailable():
        return None
    tray = Tray(name, own_port() if port is None else port, summary, can, hold_all, continue_all, quit_server, log,
                folder=folder, connect=connect, window=window, clean_up=clean_up, pair=pair)
    tray.start()
    return tray


def unavailable() -> str | None:
    """Why there is no icon, or None when there can be one: why_not(), or its packages missing."""
    reason = why_not()
    if reason is None:
        try:
            import PIL  # noqa: F401
            import pystray  # noqa: F401
        except ImportError:
            reason = 'the packages "pystray" and "Pillow" are not installed (run the installer again)'
    return reason
