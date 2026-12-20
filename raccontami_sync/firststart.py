"""The start of the server installed as a Windows app package (its entry in the Start menu).

A package runs nothing of ours while it installs, so its first start does what the .exe installer does:
  1. asks where the server keeps its files (suggesting the fixed drive with the most free space) and
     remembers the answer;
  2. checks for an NVIDIA graphics card the server can use, and says plainly when there is none;
  3. lists what the setup downloads, with sizes and sources, and waits for "Download";
  4. runs the installer's own steps (install/install.py) in the setup window;
  5. starts the server as the .exe's shortcut does (background.py, with its window).
Later starts go straight to 5, unless an update brought new packages (3 and 4 again, for what changed).

Only the standard library and tkinter here: nothing else is installed before the setup.

  pythonw -m raccontami_sync.firststart [--home FOLDER]
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import envs, version

REPO = Path(__file__).resolve().parent.parent
SETUP_DONE = ".setup-done"  # in <home>/packages: what the last finished setup installed
MIN_MEMORY_MB = 7600        # an 8 GB card reports a little less (the installer's rule)
MIN_DRIVER = 570            # CUDA 12.8
SOURCES = ("download.pytorch.org (PyTorch), pypi.org (the other packages), huggingface.co (the models) "
           "and github.com (ffmpeg, the audio tool)")


# ---------------------------------------------------------------- where the files go

def home_file(env=os.environ) -> Path:
    """Where the chosen folder is remembered. In a package Windows keeps this in the package's own data,
    which goes when the package is uninstalled; the folder itself stays."""
    return Path(env.get("LOCALAPPDATA", Path.home())) / "Raccontami" / "home.txt"


def remembered(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


def remember(path: Path, folder: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(folder, encoding="utf-8")


def suggested_home(drives: list[tuple[str, int]]) -> str:
    """<drive>\\raccontami on the fixed drive with the most free space ([(root, free bytes)]); the first one
    on a tie, so C: wins only when it has the most room."""
    if not drives:
        return str(Path.home() / "raccontami")
    root = max(drives, key=lambda d: d[1])[0]
    return root.rstrip("\\/") + "\\raccontami"


EXE_UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{7791F22F-AA41-462E-8A3A-2EEC6F757AB3}_is1"


def _registered_exe_folder() -> str | None:
    """The folder the .exe installer (installer/raccontami.iss, AppId) registered in Windows' installed apps."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, EXE_UNINSTALL_KEY) as key:
            return str(winreg.QueryValueEx(key, "InstallLocation")[0])
    except (ImportError, OSError):
        return None


def exe_home(registered=_registered_exe_folder, default: Path = Path.home() / "raccontami") -> str | None:
    """The folder of a server the .exe installer set up, if it holds a server's data: offered first, so the
    stories, narrations, token and paired phones carry over. The .exe's own programs there (env, tts, tools)
    are left alone: this copy keeps its own under packages. Also its default folder, for an .exe that was
    uninstalled with its data kept."""
    found = registered()
    for folder in ([found.rstrip("\\/")] if found else []) + [str(default)]:
        if (Path(folder) / "server-data").is_dir():
            return folder
    return None


def fixed_drives() -> list[tuple[str, int]]:
    """The computer's fixed drives and their free bytes (Windows)."""
    if sys.platform != "win32":
        return []
    import ctypes
    import string

    k32 = ctypes.windll.kernel32
    mask = k32.GetLogicalDrives()
    out = []
    for i, letter in enumerate(string.ascii_uppercase):
        root = f"{letter}:\\"
        if mask >> i & 1 and k32.GetDriveTypeW(root) == 3:  # DRIVE_FIXED
            try:
                out.append((root, shutil.disk_usage(root).free))
            except OSError:
                pass
    return out


# ---------------------------------------------------------------- the graphics card

@dataclass
class Card:
    name: str
    memory_mb: int
    driver: str
    why_not: str  # empty when the server can use it


def cards(smi_output: str) -> list[Card]:
    """The NVIDIA cards in nvidia-smi's CSV (index, name, memory.total, driver_version), with the reason each
    one cannot be used, as the .exe installer judges them."""
    out = []
    for line in smi_output.splitlines():
        fields = [f.strip() for f in line.split(",")]
        if len(fields) < 4:
            continue
        name, driver = fields[1], fields[3]
        memory = int(fields[2]) if fields[2].isdigit() else 0
        major = int(driver.split(".")[0]) if driver.split(".")[0].isdigit() else 0
        why = ""
        if memory < MIN_MEMORY_MB:
            why = f"{round(memory / 1024)} GB of memory; the server needs 8 GB"
        elif 0 < major < MIN_DRIVER:
            why = f"driver {driver}; the server needs {MIN_DRIVER} or newer (update it from nvidia.com)"
        out.append(Card(name, memory, driver, why))
    return out


def query_cards() -> str | None:
    """nvidia-smi's answer, or None when there is no NVIDIA driver."""
    smi = Path(os.environ.get("SystemRoot", "C:\\Windows")) / "System32" / "nvidia-smi.exe"
    exe = str(smi) if smi.exists() else shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        done = subprocess.run([exe, "--query-gpu=index,name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def gpu_problem(smi_output: str | None) -> str | None:
    """What to tell the reader when no card can be used, or None when one can."""
    if smi_output is None:
        return ("This computer has no NVIDIA graphics card (or its driver is not installed). The server makes word "
                "timings and narrations on an NVIDIA card with 8 GB of memory, so it cannot run here.")
    found = cards(smi_output)
    if any(not c.why_not for c in found):
        return None
    if not found:
        return "No NVIDIA graphics card answered. The server needs one with 8 GB of memory."
    lines = "\n".join(f"  {c.name}: {c.why_not}" for c in found)
    return f"The server cannot use the graphics card of this computer:\n\n{lines}"


# ---------------------------------------------------------------- the setup

def install_module():
    """install/install.py, the installer's steps (it is not inside the raccontami_sync package)."""
    spec = importlib.util.spec_from_file_location("install_steps", REPO / "install" / "install.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["install_steps"] = module  # its dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


def setup_print(langs, pins=()) -> str:
    """What a finished setup is for: this version, its locks, the languages and the other pinned downloads
    (ffmpeg's hash). When it changes (an update with new packages, other languages) the setup runs again,
    for what changed."""
    h = hashlib.sha256(f"{version.VERSION}|{','.join(sorted(langs))}|{'|'.join(pins)}".encode("utf-8"))
    for lock in sorted(REPO.glob("requirements*-lock-windows.txt")):
        h.update(lock.read_bytes())
    return h.hexdigest()


def setup_done(home: str, langs, pins=(), read=remembered) -> bool:
    return read(Path(home) / envs.PACKAGES / SETUP_DONE) == setup_print(langs, pins)


def downloads(labels: list[str]) -> list[str]:
    """The lines of the list shown before anything downloads: the setup's own steps."""
    return [f"\u2022 {label}" for label in labels]


# ---------------------------------------------------------------- the windows

def _window(title: str, text: str, rows: list[str] | None = None, folder: str | None = None,
            yes: str = "OK", no: str | None = "Cancel") -> tuple[bool, str | None]:
    """A small Terminal 95 window: a text, an optional list, an optional folder with Change..., and buttons.
    Returns (yes pressed, the folder)."""
    import tkinter as tk
    from tkinter import filedialog

    from . import tk95

    tk95.sharp()
    root = tk.Tk()
    root.title(title)
    look = tk95.Look(root)
    root.configure(bg=tk95.C["face"])
    tk95.icon(root)
    answer = {"yes": False, "folder": folder}
    body = tk.Frame(root, bg=tk95.C["face"], padx=look.px(14), pady=look.px(12))
    body.pack(fill="both", expand=True)
    tk95.label(body, look, text, wraplength=look.px(520), justify="left").pack(anchor="w")
    if rows:
        box = tk95.group(body, look, "What the setup downloads")
        box.pack(fill="x", pady=(look.px(10), 0))
        for row in rows:
            tk95.label(box, look, row, wraplength=look.px(500), justify="left").pack(anchor="w")
    if folder is not None:
        line = tk.Frame(body, bg=tk95.C["face"])
        line.pack(fill="x", pady=(look.px(10), 0))
        shown = tk.StringVar(value=folder)
        entry = tk.Entry(line, textvariable=shown, font=look.font, width=48, relief="sunken", bd=2)
        entry.pack(side="left", fill="x", expand=True)

        def change():
            picked = filedialog.askdirectory(parent=root, initialdir=shown.get(), title="Where the server keeps its files")
            if picked:
                shown.set(str(Path(picked) / "raccontami") if Path(picked).name.lower() != "raccontami" else str(Path(picked)))

        tk95.button(line, look, "Change...", change).pack(side="left", padx=(look.px(6), 0))
    buttons = tk.Frame(body, bg=tk95.C["face"])
    buttons.pack(anchor="e", pady=(look.px(14), 0))

    def done(pressed: bool):
        answer["yes"] = pressed
        if folder is not None:
            answer["folder"] = shown.get().strip()
        root.destroy()

    tk95.button(buttons, look, yes, lambda: done(True)).pack(side="left")
    if no:
        tk95.button(buttons, look, no, lambda: done(False)).pack(side="left", padx=(look.px(6), 0))
    root.protocol("WM_DELETE_WINDOW", lambda: done(False))
    tk95.centre(root)
    tk95.to_front(root)
    root.mainloop()
    return answer["yes"], answer["folder"]


def ask_home(suggested: str, from_exe: bool = False) -> str | None:
    why = ("The suggestion is the folder of the server installed with the .exe from GitHub: keep it, and your "
           "stories, narrations and paired phones carry over (this copy downloads its own programs into it)."
           if from_exe else "The suggestion is the drive with the most free space.")
    pressed, folder = _window(
        "Lùccica server",
        "Where should the server keep its files? They take about 35 GB: the programs it downloads, the models, "
        f"and your stories. {why} They stay there if the server is uninstalled.", folder=suggested)
    return folder if pressed and folder else None


def download_text(home: str, read=remembered) -> str:
    """The words above the list: the whole download the first time; after an update, only what changed
    is listed, so the first time's size would be wrong."""
    if read(Path(home) / envs.PACKAGES / SETUP_DONE) is None:
        return ("Before the server can work it needs some parts that are too big to come with it. They are "
                f"downloaded once, from {SOURCES}, each at a fixed version that is checked before it is used. "
                "This takes a while (about 35 GB the first time); the server starts by itself when it is done.")
    return ("This version of the server needs the parts below. What is already downloaded and has not changed "
            f"is kept, so this is much less than the first time. They come from {SOURCES}, each at a fixed "
            "version that is checked before it is used; the server starts by itself when it is done.")


def ask_download(home: str, labels: list[str]) -> bool:
    pressed, _ = _window("Lùccica server: setup", download_text(home), rows=downloads(labels),
                         yes="Download", no="Not now")
    return pressed


def tell(text: str) -> None:
    _window("Lùccica server", text, no=None)


# ---------------------------------------------------------------- the start

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="raccontami_sync.firststart")
    p.add_argument("--home", help="the folder for the server's files (asked for on the first start otherwise)")
    a = p.parse_args(argv)
    home = a.home or remembered(home_file())
    if not home:
        found = exe_home()
        home = ask_home(found or suggested_home(fixed_drives()), from_exe=bool(found))
        if not home:
            return 1
    remember(home_file(), home)
    os.environ["RACCONTAMI_HOME"] = home
    install = install_module()
    # the languages as the setup will see them: set on the computer, in settings.txt, or English and Italian
    langs = install.resolve_languages("", install._read(str(Path(home) / "settings.txt")), os.environ)
    pins = [install.FFMPEG_SHA256]
    if not setup_done(home, langs, pins):
        problem = gpu_problem(query_cards())
        if problem:
            tell(problem)
            return 1
        steps = install.plan(home, str(REPO), sys.executable, False, False, langs=langs, packaged=True)
        if not ask_download(home, [s.label for s in steps]):
            return 1
        if install.main(["--home", home, "--window"]) != 0:
            return 1
        remember(Path(home) / envs.PACKAGES / SETUP_DONE, setup_print(langs, pins))
    from . import background

    return background.main(["--home", home, "--window"])


if __name__ == "__main__":
    sys.exit(main())
