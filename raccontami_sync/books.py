"""The books on this computer and the space each takes, for the server's page.

A book can be here more than once: as a finished job, as another job with the same audio and a new text
(retext.py), and in the library (library.py). Those share the audio as hard links, one file with several
names: it takes its space once, and gives it back only when the last name is gone. So folders that share
a file are one book here, with everything that has to be deleted to free it.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

KINDS = {"sync": "audiobook", "narrate": "narration"}


KEPT = 10_000  # folders remembered at most
_measured: dict[str, tuple[tuple, dict]] = {}  # folder -> (what a look into it shows, its files by what they are on the drive)


def _look(folder: str) -> list[tuple[str, int, int]]:
    """Every file below [folder] as its folder lists it: path, size and time. On Windows this asks nothing of the files
    themselves, which is what takes the time."""
    found, folders = [], [folder]
    while folders:
        try:
            with os.scandir(folders.pop()) as entries:
                for e in entries:
                    if e.is_dir():
                        if not e.is_symlink() and not os.path.isjunction(e.path):  # what a link leads to is not in here
                            folders.append(e.path)
                    else:
                        with contextlib.suppress(OSError):  # deleted while it was counted
                            s = e.stat()
                            found.append((e.path, s.st_size, s.st_mtime_ns))
        except OSError:
            continue
    return found


def _files(folder: Path) -> dict[tuple[int, int], int]:
    """The files below [folder] by what they are on the drive, not by name, with their sizes. Each is asked again only
    when something in the folder has another name, size or time."""
    seen = _look(str(folder))
    known = _measured.get(str(folder))
    if known is not None and known[0] == tuple(seen):
        return known[1]
    found = {}
    for path, _size, _time in seen:
        try:
            s = os.stat(path)
        except OSError:
            continue  # deleted while it was counted
        found[(s.st_dev, s.st_ino)] = s.st_size
    if len(_measured) >= KEPT:
        _measured.clear()
    _measured[str(folder)] = (tuple(seen), found)
    return found


def _mtime(path: Path) -> int | None:
    try:
        return int(path.stat().st_mtime)
    except OSError:
        return None


def shelf(stories: list[tuple[dict, Path]], jobs: list[tuple[str, str, dict, Path]]) -> list[dict]:
    """Every book, largest first, with "at": when it was last changed, in seconds since 1970 (None if unknown).
    [stories]: manifest and folder of each in the library; [jobs]: id, kind, facts (unfinished.facts) and folder
    of each finished one."""
    items = [({"title": m["title"], "lang": m["lang"], "kind": m["kind"], "device": m.get("deviceName") or None},
              [m["id"]], [], d, m["updatedAt"] // 1000) for m, d in stories]
    items += [({"title": f.get("title"), "lang": f.get("lang"), "kind": KINDS.get(kind, kind), "device": f.get("device")},
               [], [job], d, _mtime(d / "status.json")) for job, kind, f, d in jobs]
    numbered: dict[int, dict] = {}  # the books by a number that grows
    owner: dict[tuple[int, int], int] = {}  # file -> the number of the book that has it
    for n, (about, story_ids, job_ids, folder, at) in enumerate(items):
        book = {**about, "stories": story_ids, "jobs": job_ids, "files": _files(folder), "at": at}
        for k in sorted({owner[f] for f in book["files"] if f in owner}):  # the one that came first, first
            same = numbered.pop(k)
            book = {**{k: same[k] or book[k] for k in about},  # the library comes first: it has the newest name
                    "stories": same["stories"] + book["stories"], "jobs": same["jobs"] + book["jobs"],
                    "files": {**same["files"], **book["files"]},
                    "at": max((x for x in (same["at"], book["at"]) if x is not None), default=None)}
        numbered[n] = book
        owner.update(dict.fromkeys(book["files"], n))
    books = list(numbered.values())
    for book in books:
        book["bytes"] = sum(book.pop("files").values())
    return sorted(books, key=lambda b: b["bytes"], reverse=True)
