"""The Windows 95 look of the console windows (console95.py), for real windows drawn with tkinter: the same
gray face, bevelled edges, group boxes and navy progress blocks, in Windows' own frame and title bar.

Standard library only: the installer's Python has tkinter but nothing else. Every function here is called on
the thread that owns the window.
"""

from __future__ import annotations

from .console95 import BLACK, DARK, FACE, LIGHT, MUTED, NAVY, PRESSED, RED, TEAL


def colour(rgb: tuple) -> str:
    return "#%02x%02x%02x" % rgb


C = {"face": colour(FACE), "light": colour(LIGHT), "dark": colour(DARK), "muted": colour(MUTED), "ink": colour(BLACK),
     "navy": colour(NAVY), "red": colour(RED), "pressed": colour(PRESSED), "teal": colour(TEAL)}


APP_ID = "BrageStudio.LuccicaServer"  # who the windows belong to, for the taskbar: keep it stable


def own_taskbar_button() -> None:
    """Makes the windows a program of their own for Windows. Without it the taskbar files them under
    python.exe and shows Python's logo instead of the window's icon. Before the first window."""
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:  # noqa: BLE001  not Windows, or an older one
        pass


def sharp() -> None:
    """Sharp text on a screen set above 100 %, and the taskbar button (own_taskbar_button). Before the first
    window; refused when already decided, which is fine."""
    own_taskbar_button()
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001  not Windows, or an older one
        pass


class Look:
    """Fonts and sizes for one window (one Tk root): Consolas, as in the console, scaled with the screen."""

    def __init__(self, root):
        import tkinter.font as tkfont

        families = set(tkfont.families(root))
        mono = next((f for f in ("Consolas", "DejaVu Sans Mono", "Courier New") if f in families), "TkFixedFont")
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        self.font = (mono, 10)
        self.bold = (mono, 10, "bold")
        self.big = (mono, 12, "bold")

    def px(self, n: float) -> int:
        return round(n * self.scale)


def button(parent, look: Look, text: str, command, width: int = 12):
    """A Windows 95 push button: raised, gray, pressed in when clicked."""
    import tkinter as tk

    return tk.Button(parent, text=text, command=command, font=look.font, width=width, relief="raised", bd=2,
                     bg=C["face"], fg=C["ink"], activebackground=C["face"], activeforeground=C["ink"],
                     highlightthickness=1, highlightbackground=C["face"], highlightcolor=C["ink"], takefocus=True)


def group(parent, look: Look, title: str):
    """A group box: an etched frame with its title on the top edge."""
    import tkinter as tk

    return tk.LabelFrame(parent, text=f" {title} ", font=look.font, bg=C["face"], fg=C["ink"], relief="groove", bd=2,
                         padx=look.px(10), pady=look.px(6))


def label(parent, look: Look, text: str = "", bold: bool = False, fg: str | None = None, **kw):
    import tkinter as tk

    kw.setdefault("anchor", "w")
    kw.setdefault("justify", "left")
    return tk.Label(parent, text=text, font=look.bold if bold else look.font, bg=C["face"], fg=fg or C["ink"], **kw)


def field(parent, look: Look, value: str, width: int):
    """A value that can be selected and copied: a sunken, read-only box (not disabled: the text stays selectable)."""
    import tkinter as tk

    box = tk.Entry(parent, font=look.bold, width=width, relief="sunken", bd=2, highlightthickness=0,
                   readonlybackground=C["light"], fg=C["ink"], selectbackground=C["navy"], selectforeground=C["light"])
    box.insert(0, value)
    box.configure(state="readonly")
    box.bind("<FocusIn>", lambda e: e.widget.selection_range(0, "end"))
    return box


def copy_button(parent, look: Look, root, value: str):
    def copy():
        root.clipboard_clear()
        root.clipboard_append(value)
        root.update()  # hands the text to Windows now, so it is still there when this window is closed
        b.configure(text="Copied")
        root.after(1500, lambda: b.winfo_exists() and b.configure(text="Copy"))

    b = button(parent, look, "Copy", copy, width=8)
    return b


def status_panel(parent, look: Look, text: str = ""):
    """One part of a status bar: sunken, one line."""
    import tkinter as tk

    return tk.Label(parent, text=text, font=look.font, bg=C["face"], fg=C["ink"], relief="sunken", bd=1, anchor="w",
                    padx=look.px(4))


def icon(root, kind_rgb: tuple = (29, 79, 191)):
    """The server's icon (as next to the clock: a page with lines and one lit word), drawn without Pillow,
    for the window's corner and its taskbar button."""
    import tkinter as tk

    size = 32
    img = tk.PhotoImage(master=root, width=size, height=size)
    back = colour(kind_rgb)
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            inside = 1 <= x < size - 1 and 1 <= y < size - 1 and not ((x < 4 or x > size - 5) and (y < 4 or y > size - 5))
            c = back if inside else None
            for ly, (x0, x1) in zip((9, 15, 21), ((7, 25), (7, 22), (7, 19))):
                if ly <= y < ly + 3 and x0 <= x < x1:
                    c = "#ffffff"
            if 14 <= y < 19 and 13 <= x < 22:
                c = "#fbe27a"  # the word being read
            row.append(c)
        rows.append(row)
    for y, row in enumerate(rows):
        for x, c in enumerate(row):
            if c:
                img.put(c, (x, y))
    # the taskbar asks for more than the title bar: 48, 32 and 16, the closest is taken
    sizes = (img.zoom(3).subsample(2), img, img.subsample(2))
    root.iconphoto(True, *sizes)
    root._raccontami_icon = sizes  # kept on the window: tkinter does not keep them itself
    return img


def scrolled(parent, look: Look):
    """A column that scrolls when it is taller than its room: returns (outer, inner). Pack [outer]; put the
    widgets in [inner]. The scroll bar shows only when needed, and the wheel scrolls it while the mouse is over."""
    import tkinter as tk

    outer = tk.Frame(parent, bg=C["face"])
    canvas = tk.Canvas(outer, bg=C["face"], highlightthickness=0, bd=0, width=1, height=look.px(120))
    bar = tk.Scrollbar(outer, command=canvas.yview)
    canvas.configure(yscrollcommand=bar.set)
    canvas.pack(side="left", fill="both", expand=True)
    inner = tk.Frame(canvas, bg=C["face"])
    canvas.create_window(0, 0, window=inner, anchor="nw")

    def fit(_=None):
        canvas.configure(scrollregion=(0, 0, inner.winfo_reqwidth(), inner.winfo_reqheight()),
                         width=inner.winfo_reqwidth())
        if inner.winfo_reqheight() > canvas.winfo_height() > 1:
            bar.pack(side="right", fill="y", before=canvas)
        else:
            bar.pack_forget()
            canvas.yview_moveto(0)

    def wheel(e):  # only over the column (Enter/Leave also fire on its children, so they can't tell)
        w = outer.winfo_containing(e.x_root, e.y_root)
        while w is not None and w is not outer:
            w = w.master
        if w is outer and bar.winfo_ismapped():
            canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")

    inner.bind("<Configure>", fit)
    canvas.bind("<Configure>", fit)
    canvas.bind_all("<MouseWheel>", wheel, add="+")
    return outer, inner


def release(root, owner, names) -> None:
    """Destroys the window and drops every tkinter object [owner] keeps, on the window's own thread. Tcl objects
    freed later on another thread (when the program ends, say) abort the whole process."""
    import gc

    try:
        root.destroy()
    except Exception:  # noqa: BLE001  already destroyed
        pass
    for name in names:
        owner.__dict__.pop(name, None)
    gc.collect()


def centre(root, top_third: bool = True) -> None:
    root.update_idletasks()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    y = (root.winfo_screenheight() - h) // (3 if top_third else 2)
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{max(0, y)}")


def to_front(root) -> None:
    """In front once: it was asked for, it must not open behind other windows."""
    root.attributes("-topmost", True)
    root.after(400, lambda: root.attributes("-topmost", False))
    root.lift()
    root.focus_force()
