"""The books on this computer and the space each takes, for the server's page.

A book can be here more than once: as a finished job, as another job with the same audio and a new text
(retext.py), and in the library (library.py). Those share the audio as hard links, one file with several
names: it takes its space once, and gives it back only when the last name is gone. So folders that share
a file are one book here, with everything that has to be deleted to free it.
"""

from __future__ import annotations

import os
from pathlib import Path

KINDS = {"sync": "audiobook", "narrate": "narration"}


def _files(folder: Path) -> dict[tuple[int, int], int]:
    """The files below [folder] by what they are on the drive, not by name, with their sizes."""
    found = {}
    for root, _dirs, names in os.walk(folder):
        for name in names:
            try:
                s = os.stat(os.path.join(root, name))
            except OSError:
                continue  # deleted while it was counted
            found[(s.st_dev, s.st_ino)] = s.st_size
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
    books: list[dict] = []
    for about, story_ids, job_ids, folder, at in items:
        book = {**about, "stories": story_ids, "jobs": job_ids, "files": _files(folder), "at": at}
        for same in [b for b in books if b["files"].keys() & book["files"].keys()]:
            books.remove(same)
            book = {**{k: same[k] or book[k] for k in about},  # the library comes first: it has the newest name
                    "stories": same["stories"] + book["stories"], "jobs": same["jobs"] + book["jobs"],
                    "files": {**same["files"], **book["files"]},
                    "at": max((x for x in (same["at"], book["at"]) if x is not None), default=None)}
        books.append(book)
    for book in books:
        book["bytes"] = sum(book.pop("files").values())
    return sorted(books, key=lambda b: b["bytes"], reverse=True)
