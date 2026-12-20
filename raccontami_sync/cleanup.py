"""Frees the space a Windows app package's setup took (tens of GB), from the icon's "Remove the downloaded
programs and models": the packages folder (raccontami_sync/envs.py, ffmpeg included), the phone models, and
the models the server downloaded into its own models folder. A Hugging Face or PyTorch folder shared with
other programs (HF_HOME, TORCH_HOME set on the computer) is kept. The stories, narrations and token go only
when the reader says so in a second question.

Two steps, because the server runs from the packages it removes:
  pythonw -m raccontami_sync.cleanup ask --home FOLDER      the questions; exit code 10: remove the downloads,
                                                            11: the stories too, 0: nothing
  pythonw -m raccontami_sync.cleanup remove --home FOLDER [--with-data]
                                                            waits until the server has stopped, then removes
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

from . import envs

DOWNLOADS, WITH_DATA = 10, 11


def _inside(path: Path, folder: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except ValueError:
        return False


def targets(home: Path, models: Path, homes: dict, data: Path, with_data: bool) -> tuple[list[Path], list[Path]]:
    """(what to remove, the shared model folders kept). [homes]: HF_HOME and TORCH_HOME (paths.model_homes)."""
    remove = [Path(home) / envs.PACKAGES, Path(home) / "onnx"]
    kept = []
    for folder in (Path(f) for f in homes.values()):
        (remove if _inside(folder, models) else kept).append(folder)
    if with_data:
        remove.append(Path(data))
    return [p for p in remove if p.exists()], [p for p in kept if p.exists()]


def size(paths) -> int:
    total = 0
    for p in paths:
        if p.is_file():
            total += p.stat().st_size
            continue
        for root, _, files in os.walk(p):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
    return total


def remove(paths) -> list[Path]:
    """Deletes [paths]; returns those still there afterwards (a file in use)."""
    for p in paths:
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    return [p for p in paths if p.exists()]


def gb(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{max(1, round(n / 1e6))} MB"


def _folders(home: str):
    """The server's folders as it sees them: settings.txt read first (it may name the models folder)."""
    os.environ["RACCONTAMI_HOME"] = home
    from . import settings

    settings.load()
    from .paths import DATA, MODELS, model_homes

    return Path(home), MODELS, model_homes(os.environ, MODELS), DATA


def ask(home: str) -> int:
    from .firststart import _window

    home_p, models, homes, data = _folders(home)
    gone, kept = targets(home_p, models, homes, data, False)
    shared = "".join(f" The models in {k} stay: other programs use that folder." for k in kept)
    yes, _ = _window(
        "Lùccica server: remove the downloads",
        f"Remove what the setup downloaded? {gb(size(gone))}: the programs the server runs with and the models.{shared} "
        "The server stops first. To use it again, start it from the Start menu: the setup downloads them again.",
        yes="Remove", no="Cancel")
    if not yes:
        return 0
    stories, _ = _window(
        "Lùccica server: your stories",
        f"Also delete your stories, narrations and the server's token ({gb(size([data]))})? Phones connected to this "
        f"server would have to be connected again. If you keep them, they stay in {data}.",
        yes="Delete them too", no="Keep them")
    return WITH_DATA if stories else DOWNLOADS


def wait_until_stopped(data: Path, seconds: float = 120) -> bool:
    """True once no server holds the data folder's lock (single.py)."""
    from . import single

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not data.exists():
            return True
        lock = single.take(data)
        if lock is not None:
            lock.close()
            return True
        time.sleep(1)
    return False


def remove_downloads(home: str, with_data: bool) -> int:
    from .firststart import tell

    home_p, models, homes, data = _folders(home)
    if not wait_until_stopped(data):
        tell("The server did not stop, so nothing was removed. Stop it from its icon next to the clock, then try again.")
        return 1
    time.sleep(2)  # the voice and the other programs the server started end just after it
    gone, _ = targets(home_p, models, homes, data, with_data)
    freed = size(gone)
    left = remove(gone)
    if left:
        tell("Some files could not be removed (a program still uses them):\n\n" + "\n".join(str(p) for p in left)
             + "\n\nClose it, or restart the computer, and choose the command again.")
        return 1
    tell(f"Removed {gb(freed)}." + ("" if with_data else f" Your stories stay in {data}.")
         + " To remove the app itself: Windows Settings, Apps, Installed apps.")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="raccontami_sync.cleanup")
    p.add_argument("step", choices=("ask", "remove"))
    p.add_argument("--home", required=True)
    p.add_argument("--with-data", action="store_true")
    a = p.parse_args(argv)
    return ask(a.home) if a.step == "ask" else remove_downloads(a.home, a.with_data)


if __name__ == "__main__":
    sys.exit(main())
