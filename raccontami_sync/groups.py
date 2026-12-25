"""The groups a reader makes on the shelf, so that another phone or tablet shows the same ones.

Everything is one small JSON file, <data>/groups.json: the groups, and a mark for each group that was
deleted. Devices send what they have and get back the two sets merged, group by group: of two
versions of a group the newer change wins, and a group merely missing is not a delete (as for the
notes, notes.py). A book is in one group at most: the group changed last keeps it, and a group left
with fewer than two books is no longer a group. The ids of the books mean nothing to the server,
which never drops one because its library does not have it.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from .jsonfile import read_json, write_json
from .notes import _id, _mark, _text, _time

MAX_NAME = 200
MAX_BOOK_ID = 64
MIN_BOOKS = 2
MAX_BOOKS = 500  # in a group
MAX_GROUPS = 500
MAX_DELETED = 2_000


class TooMany(Exception):
    """There would be more groups or marks than the server keeps: nothing is changed."""


class Groups:
    def __init__(self, file: Path, clock=lambda: int(time.time() * 1000)):
        self.file = file
        self.clock = clock  # the server's time, in milliseconds since 1970
        self.lock = threading.Lock()

    def get(self) -> dict:
        with self.lock:
            return self._read()

    def put(self, groups: list[dict], deleted: list[dict]) -> dict:
        """Merges what a device sent with what is kept, and returns the result. Both as valid() gives them."""
        with self.lock:
            known = self._read()
            merged = merge(known, groups, deleted, self.clock())
            if merged != known:
                write_json(self.file, merged)
            return merged

    def _read(self) -> dict:
        """The file; empty when there is none or it cannot be read (the phones send their groups again)."""
        data = read_json(self.file)
        checked = valid(data)
        if checked is None or not _time(data.get("updatedAt")):
            return {"updatedAt": 0, "groups": [], "deleted": []}
        groups, deleted = checked
        return {"updatedAt": data["updatedAt"], "groups": groups, "deleted": deleted}


def merge(known: dict, groups: list[dict], deleted: list[dict], now: int) -> dict:
    """[known] (as kept) with what a device sent. A time ahead of [now] in what was sent becomes [now]."""
    sent = [{**g, "createdAt": min(g["createdAt"], now), "updatedAt": min(g["updatedAt"], now)} for g in groups]
    marks = [{**d, "at": min(d["at"], now)} for d in deleted]
    newest: dict[str, dict] = {}
    for g in known["groups"] + sent:
        if g["id"] not in newest or _rank(g) > _rank(newest[g["id"]]):
            newest[g["id"]] = g
    gone: dict[str, int] = {}
    for d in known["deleted"] + marks:
        gone[d["id"]] = max(d["at"], gone.get(d["id"], 0))
    alive = {i: g for i, g in newest.items() if max(g["updatedAt"], g["createdAt"]) > gone.get(i, -1)}
    kept, claimed = [], set()
    for g in sorted(alive.values(), key=lambda g: (-g["updatedAt"], -g["createdAt"], g["id"])):
        books = [b for b in g["bookIds"] if b not in claimed]
        if len(books) >= MIN_BOOKS:  # a group that is no longer one claims nothing
            claimed.update(books)
            kept.append({**g, "bookIds": books})
    kept.sort(key=lambda g: (g["createdAt"], g["id"]))
    removed = sorted(({"id": i, "at": at} for i, at in gone.items() if i not in alive), key=lambda d: (d["at"], d["id"]))
    if len(kept) > MAX_GROUPS or len(removed) > MAX_DELETED:
        raise TooMany
    times = [max(g["updatedAt"], g["createdAt"]) for g in kept] + [d["at"] for d in removed]
    return {"updatedAt": max(times, default=0), "groups": kept, "deleted": removed}


def _rank(group: dict) -> tuple:
    """Which of two versions of a group is kept, whichever arrived first."""
    return group["updatedAt"], group["createdAt"], json.dumps(group, ensure_ascii=False, sort_keys=True)


def valid(body) -> tuple[list[dict], list[dict]] | None:
    """(groups, deleted) from a request, or None when it does not fit. Only the fields of a group are kept."""
    if not isinstance(body, dict):
        return None
    groups, deleted = body.get("groups", []), body.get("deleted", [])
    if not isinstance(groups, list) or len(groups) > MAX_GROUPS or not isinstance(deleted, list) or len(deleted) > MAX_DELETED:
        return None
    groups, deleted = [_group(g) for g in groups], [_mark(d) for d in deleted]
    if None in groups or None in deleted:
        return None
    return groups, deleted


def _group(g) -> dict | None:
    if not isinstance(g, dict):
        return None
    group = {"id": g.get("id"), "name": g.get("name", ""), "bookIds": g.get("bookIds"),
             "createdAt": g.get("createdAt"), "updatedAt": g.get("updatedAt", g.get("createdAt"))}
    books = group["bookIds"]
    fits = (_id(group["id"]) and _text(group["name"], MAX_NAME)
            and isinstance(books, list) and MIN_BOOKS <= len(books) <= MAX_BOOKS
            and all(b != "" and _text(b, MAX_BOOK_ID) for b in books) and len(set(books)) == len(books)
            and _time(group["createdAt"]) and _time(group["updatedAt"]))
    return group if fits else None
