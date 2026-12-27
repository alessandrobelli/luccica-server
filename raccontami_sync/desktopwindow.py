"""The server's own window when it runs without a console (background.py): a real window in the same Windows 95
style as the console one (serverwindow.py). The start-up block as group boxes, the address, token and code each
in a field with a Copy button; the server's log in an Activity list; a status bar with what it is doing, its
page and the clock.

It opens at the start when asked (RACCONTAMI_SHOW_WINDOW=1: the start menu's shortcut) and from the icon next to
the clock. Closing it only hides it: the server goes on, and the icon opens it again or stops the server.

Threads: log() is called from the workers and the event loop, and a tkinter call from there could block the loop
or end the process. So line() and block() only append to a list and return. The window has one thread of its
own, started the first time it is shown, with one Tk root for the life of the server (hidden, never made again);
that thread reads the list four times a second, and is the only one that touches tkinter.

The token goes into the window only, never into a log (app.py prints the block without it).
"""

from __future__ import annotations

import atexit
import collections
import os
import sys
import threading
import time
import webbrowser

from . import tk95
from .serverwindow import WORDS, mark
from .tray import languages_url

TICK = 250          # ms between looks at the list
KEEP = 2000         # log lines kept for a window opened later
COPY = ("Address", "Token", "Code")  # the values the app asks for: in fields, with a Copy button
WIDGETS = ("root", "look", "activity", "word", "text", "page_panel", "clock", "boxes", "hide_button")

current: DesktopWindow | None = None  # set by install(): app.log() writes to it too
_quiet = threading.local()           # app.log() is printing its own line: not "foreign" output


class quiet:
    """Around app.log()'s own print: the line is in the window already, not to be shown again as output."""

    def __enter__(self):
        _quiet.on = True

    def __exit__(self, *exc):
        _quiet.on = False


class Tap:
    """sys.stdout or sys.stderr, passed through; what others print (uvicorn, a library's warning) also goes to
    the Activity list, in gray."""

    def __init__(self, raw, window: DesktopWindow):
        self._raw, self._window, self._rest = raw, window, ""

    def write(self, text):
        if text and not getattr(_quiet, "on", False):
            lines = (self._rest + text).split("\n")
            self._rest = lines.pop()[-2000:]
            for line in lines:
                if line.strip():
                    self._window.foreign(line.rstrip())
        return self._raw.write(text) if self._raw is not None else len(text or "")

    def flush(self):
        if self._raw is not None:
            self._raw.flush()

    def __getattr__(self, name):
        return getattr(self._raw, name)


class DesktopWindow:
    def __init__(self, title: str = "Lùccica server"):
        self.title = title
        self.lock = threading.Lock()
        self.lines: collections.deque = collections.deque(maxlen=KEEP)  # (number, stamp, msg, kind)
        self.count = 0                  # lines ever added; the window draws those it has not drawn yet
        self.sections: list = []
        self.block_title = title
        self.block_version = 0          # changes with each block()
        self.pair = None                # the text of the QR code in the Connect box (pairing.py)
        self.status = None              # () -> ((word, text), page url)
        self.page_url = ""              # the page's address, until status() says it
        self.quit_server = None         # () -> None: Stop the server
        self.has_icon = False           # with an icon next to the clock, closing hides; without, it asks to stop
        self.want = None                # "show" or "hide", for the window's thread
        self.thread: threading.Thread | None = None
        self.stopping = threading.Event()
        self.ui_error: Exception | None = None

    # ---- from any thread: append and return
    def line(self, stamp: str, msg: str) -> None:
        with self.lock:
            self.count += 1
            self.lines.append((self.count, stamp, msg, "log"))

    def foreign(self, text: str) -> None:
        with self.lock:
            self.count += 1
            self.lines.append((self.count, time.strftime("%H:%M:%S"), text, "foreign"))

    def block(self, title: str, sections, pair: str | None = None) -> None:
        with self.lock:
            self.block_title, self.sections, self.pair = title, list(sections), pair
            self.block_version += 1

    def show(self) -> None:
        """Opens the window (or brings it to the front)."""
        with self.lock:
            self.want = "show"
            start = self.thread is None
            if start:
                self.thread = threading.Thread(target=self._ui, name="server-window", daemon=True)
        if start:
            self.thread.start()

    def hide(self) -> None:
        with self.lock:
            self.want = "hide"

    def stop(self) -> None:
        """At the end of the server: the window's thread closes its window and lets go of tkinter itself."""
        self.stopping.set()
        thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)

    def pending(self, drawn: int) -> list:
        """The lines after number [drawn]."""
        with self.lock:
            return [x for x in self.lines if x[0] > drawn]

    # ---- the window's thread
    def _ui(self) -> None:
        try:
            import tkinter as tk

            tk95.sharp()
            root = tk.Tk()
        except Exception as e:  # noqa: BLE001  no desktop: the server goes on, the page and the icon still work
            self.ui_error = e
            return
        try:
            self._build(root)
            root.after(0, self._tick)
            root.mainloop()
        except Exception as e:  # noqa: BLE001  a broken window must never stop the server
            self.ui_error = e
        finally:
            tk95.release(root, self, WIDGETS)
            del root

    def _build(self, root) -> None:
        import tkinter as tk

        self.root = root
        look = self.look = tk95.Look(root)
        c, px = tk95.C, look.px
        root.title(self.block_title)
        root.configure(bg=c["face"])
        root.minsize(px(760), px(420))
        tk95.icon(root)
        root.protocol("WM_DELETE_WINDOW", self._close_clicked)

        foot = tk.Frame(root, bg=c["face"], padx=px(2), pady=px(2))
        foot.pack(fill="x", side="bottom")
        self.word = tk95.status_panel(foot, look, "Starting")
        self.word.configure(font=look.bold)
        self.text = tk95.status_panel(foot, look)
        self.page_panel = tk95.status_panel(foot, look)
        self.clock = tk95.status_panel(foot, look)
        self.word.pack(side="left", padx=(0, px(2)))
        self.text.pack(side="left", fill="x", expand=True, padx=(0, px(2)))
        self.page_panel.pack(side="left", padx=(0, px(2)))
        self.clock.pack(side="left")

        buttons = tk.Frame(root, bg=c["face"], padx=px(12), pady=px(8))
        buttons.pack(fill="x", side="bottom")
        tk95.button(buttons, look, "Stop the server", self._stop_clicked, width=16).pack(side="right")
        self.hide_button = tk95.button(buttons, look, "Hide", self._close_clicked, width=10)
        self.hide_button.pack(side="right", padx=(0, px(8)))
        tk95.button(buttons, look, "Open the page", self._open_page, width=16).pack(side="left")
        tk95.button(buttons, look, "Add a language", self._open_languages, width=16).pack(side="left", padx=(px(8), 0))

        body = tk.Frame(root, bg=c["face"], padx=px(12), pady=px(10))
        body.pack(fill="both", expand=True)
        column, self.boxes = tk95.scrolled(body, look)  # scrolls on a small screen
        column.pack(side="left", fill="y", padx=(0, px(10)))
        log_box = tk95.group(body, look, "Activity")
        log_box.pack(side="left", fill="both", expand=True)
        scroll = tk.Scrollbar(log_box)
        scroll.pack(side="right", fill="y")
        self.activity = tk.Text(log_box, font=look.font, wrap="word", relief="sunken", bd=2, bg=c["light"], fg=c["ink"],
                                width=60, height=24, selectbackground=c["navy"], selectforeground=c["light"],
                                highlightthickness=0, yscrollcommand=scroll.set, padx=px(4), pady=px(2))
        self.activity.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.activity.yview)
        self.activity.tag_configure("time", foreground=c["muted"])
        self.activity.tag_configure("mark", font=look.bold)
        self.activity.tag_configure("fail", foreground=c["red"])
        self.activity.tag_configure("foreign", foreground=c["muted"])
        indent = look.px(9 * 10)
        self.activity.tag_configure("line", lmargin2=indent)
        self.activity.configure(state="disabled")  # still selectable, and Ctrl+C copies
        self.drawn, self.drawn_block, self.drawn_title = 0, -1, None
        tk95.centre(root, top_third=False)

    def _tick(self) -> None:
        if self.stopping.is_set():
            self.root.destroy()
            return
        try:
            self._refresh()
        finally:
            self.root.after(TICK, self._tick)

    def _refresh(self) -> None:
        with self.lock:
            want, self.want = self.want, None
            version, title, sections, pair = self.block_version, self.block_title, self.sections, self.pair
        if want == "show":
            self.root.deiconify()
            tk95.to_front(self.root)
        elif want == "hide":
            self.root.withdraw()
        if version != self.drawn_block:
            self.drawn_block = version
            self._draw_sections(sections, pair)
            if self.drawn_title is None:
                self._fit_height()
            if title != self.drawn_title:
                self.drawn_title = title
                self.root.title(title)
        new = self.pending(self.drawn)
        if new:
            self._add_lines(new)
            self.drawn = new[-1][0]
        self._draw_status()

    def _add_lines(self, new) -> None:
        a = self.activity
        at_end = a.yview()[1] >= 0.999
        a.configure(state="normal")
        for _, stamp, msg, kind in new:
            if kind == "foreign":
                a.insert("end", f"{stamp}  ", ("time", "line"), "  " + msg + "\n", ("foreign", "line"))
                continue
            glyph, colour = mark(msg)
            fail = glyph == "×"
            a.insert("end", f"{stamp}  ", ("time", "line"), f"{glyph} ", ("mark", "line") + (("fail",) if fail else ()),
                     msg + "\n", ("line",) + (("fail",) if fail else ()))
        overflow = int(a.index("end-1c").split(".")[0]) - KEEP
        if overflow > 0:
            a.delete("1.0", f"{overflow + 1}.0")
        a.configure(state="disabled")
        if at_end:
            a.see("end")

    def _draw_status(self) -> None:
        word, text, page = "Starting", "", self.page_address()
        if self.status:
            try:
                (state, text), page = self.status()
                word = WORDS.get(state, state)
            except Exception:  # noqa: BLE001  the status bar never stops the window
                pass
        for panel, value in ((self.word, word), (self.text, text), (self.page_panel, f"Page {page}" if page else ""),
                             (self.clock, time.strftime("%H:%M"))):
            if panel.cget("text") != value:
                panel.configure(text=value)

    def _fit_height(self) -> None:
        """Once, when the start-up block first arrives: tall enough for it, never taller than a small screen."""
        root = self.root
        root.update_idletasks()
        canvas = self.boxes.master  # the scrolled column's canvas
        wanted = root.winfo_reqheight() - canvas.winfo_reqheight() + self.boxes.winfo_reqheight()
        screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
        px = self.look.px
        room = screen_h - px(80)  # the taskbar (48) and the window's own title bar (31) are not ours
        h = max(min(wanted, px(700), room - px(30)), root.winfo_reqheight())
        w = root.winfo_reqwidth()
        root.geometry(f"{w}x{h}+{max(0, (screen_w - w) // 2)}+{max(0, (room - h) // 2)}")

    def page_address(self) -> str:
        return self.page_url

    def _draw_sections(self, sections, pair: str | None = None) -> None:
        from . import pairing

        look, c, px = self.look, tk95.C, self.look.px
        for child in self.boxes.winfo_children():
            child.destroy()
        for heading, items in sections:
            if not items:
                continue
            name, _, sub = heading.partition("   ")
            box = tk95.group(self.boxes, look, name.strip().capitalize())
            box.pack(fill="x", pady=(0, px(8)))
            box.columnconfigure(1, weight=1)
            row = 0
            # the QR code the app scans, at the top of the box with the address and token: the column scrolls
            with_token = any(key == "Token" for key, _, _ in items)
            picture = pairing.picture(box, pair, module=px(5)) if pair and with_token else None
            if picture is not None:
                picture.grid(row=row, column=0, columnspan=3, sticky="w", pady=(px(2), px(4)))
                tk95.label(box, look, pairing.NOTE, fg=c["muted"], wraplength=px(420)).grid(
                    row=row + 1, column=0, columnspan=3, sticky="w", pady=(0, px(8)))
                row += 2
            if sub.strip():
                tk95.label(box, look, sub.strip()).grid(row=row, column=0, columnspan=3, sticky="w")
                row += 1
            for key, value, note in items:
                tk95.label(box, look, key).grid(row=row, column=0, sticky="nw", padx=(0, px(10)))
                if key in COPY and value and not value.startswith("in ") and value != "none":
                    tk95.field(box, look, value, width=max(20, min(36, len(value) + 1))).grid(row=row, column=1, sticky="w")
                    tk95.copy_button(box, look, self.root, value).grid(row=row, column=2, sticky="w", padx=(px(6), 0))
                else:
                    tk95.label(box, look, value, bold=True, wraplength=px(360)).grid(row=row, column=1, columnspan=2,
                                                                                    sticky="w")
                row += 1
                if note:
                    tk95.label(box, look, note, fg=c["muted"], wraplength=px(420)).grid(
                        row=row, column=1, columnspan=2, sticky="w", pady=(0, px(4)))
                    row += 1

    def _close_clicked(self) -> None:
        if self.has_icon:
            self.root.withdraw()  # the server goes on; the icon next to the clock opens the window again
            return
        self._stop_clicked()

    def _stop_clicked(self) -> None:
        from tkinter import messagebox

        if not messagebox.askyesno(
                "Stop the server?", "The server stops. A narration in progress is kept as it is and asked about "
                                    "at the next start.", icon="warning", default="no", parent=self.root):
            return
        if self.quit_server:
            threading.Thread(target=self.quit_server, daemon=True).start()

    def _open_page(self) -> None:
        page = self._page_now()
        if page:
            webbrowser.open(page)

    def _open_languages(self) -> None:
        page = self._page_now()
        if page:
            webbrowser.open(languages_url(page))

    def _page_now(self) -> str:
        page = self.page_address()
        if self.status:
            try:
                page = self.status()[1] or page
            except Exception:  # noqa: BLE001
                pass
        return page


def install(env=None) -> DesktopWindow | None:
    """The window for a server started without a console (background.py), on a desktop; before uvicorn starts,
    so that its messages reach the Activity list too. Nothing is shown yet."""
    global current
    env = os.environ if env is None else env
    if env.get("RACCONTAMI_WINDOWLESS") != "1" or env.get("RACCONTAMI_PLAIN") or sys.platform != "win32":
        return None
    window = DesktopWindow()
    sys.stdout, sys.stderr = Tap(sys.stdout, window), Tap(sys.stderr, window)
    atexit.register(window.stop)  # the window's thread lets go of tkinter before Python ends
    current = window
    return window
