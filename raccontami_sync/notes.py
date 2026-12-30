"""The notes a reader makes in each book, so that another phone or tablet has them too.

A book is named by the key of its reading position (positions.py): a hash of its text. Each book has
one small file, <data>/notes/<key>.json, with its notes and a mark for each note that was deleted
(the note's id and when, no text).

Devices send what they have and get back the two sets merged, note by note: two devices that each
added notes while apart keep them all, and of two versions of the same note the newer change wins. A
note that is merely missing is not a delete, so a new phone or a reinstalled server, which start
empty, erase nothing. Only a mark deletes a note, unless the note was changed after it (an undo).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from .jsonfile import read_json, write_json
from .positions import KEY

ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
COLORS = ("green", "blue", "pink", "orange")
MAX_TITLE = 300
MAX_LANG = 20
MAX_CHAPTER = 300
MAX_TEXT = 20_000  # a quote, or what the reader wrote
MAX_NOTES = 10_000  # per book
MAX_DELETED = 20_000  # per book
MAX_BYTES = 16 * 1024 ** 2  # a book's file
SETTLED = 2_000_000_000  # nanoseconds: two changes closer than a drive's clock can tell apart look like one


class TooLarge(Exception):
    """What a book would keep is over a limit: nothing is changed."""


class Notes:
    def __init__(self, folder: Path, clock=lambda: int(time.time() * 1000)):
        self.folder = folder
        self.clock = clock  # the server's time, in milliseconds since 1970
        self.lock = threading.Lock()
        self._listed: dict[str, tuple[tuple[int, int], dict | None]] = {}  # key -> its file's time and size, its line in all()

    def all(self) -> list[dict]:
        """The books that have notes or marks, the last changed first. A book is read again only when its file has changed."""
        with self.lock:
            try:
                with os.scandir(self.folder) as entries:
                    files = [(e.name[:-5], e.stat()) for e in entries if e.name.endswith(".json") and KEY.fullmatch(e.name[:-5])]
            except OSError:  # no notes yet
                files = []
            now, listed = time.time_ns(), {}
            for key, s in files:
                stamp = (s.st_mtime_ns, s.st_size)
                known = self._listed.get(key)
                if known and known[0] == stamp:
                    listed[key] = known
                else:
                    line = _line(self._read(key))
                    if line is not None:
                        listed[key] = (stamp if now - s.st_mtime_ns > SETTLED else (), line)
            self._listed = listed
            books = [dict(line) for _stamp, line in listed.values() if line is not None]
        return sorted(books, key=lambda b: (-b["updatedAt"], b["key"]))

    def get(self, key: str) -> dict | None:
        if not KEY.fullmatch(key):
            return None
        with self.lock:
            return self._read(key)

    def put(self, key: str, title: str, lang: str, notes: list[dict], deleted: list[dict]) -> dict:
        """Merges what a device sent with what is kept, and returns the result. [key] and the rest as valid() gives them."""
        with self.lock:
            known = self._read(key)
            book = merge(known, key, title, lang, notes, deleted, self.clock())
            if book != known:
                self.folder.mkdir(parents=True, exist_ok=True)
                self._listed.pop(key, None)
                write_json(self._file(key), book)
            return book

    def delete(self, key: str) -> bool:
        """Forgets a book's notes and marks. False when there were none."""
        if not KEY.fullmatch(key):
            return False
        with self.lock:
            self._listed.pop(key, None)
            try:
                self._file(key).unlink()
            except FileNotFoundError:
                return False
            return True

    def _file(self, key: str) -> Path:
        return self.folder / f"{key}.json"

    def _read(self, key: str) -> dict | None:
        """A book's file; None when there is none or it cannot be read (the phones send their notes again)."""
        data = read_json(self._file(key))
        if not isinstance(data, dict):
            return None
        checked = valid(key, data)
        updated = data.get("updatedAt")
        if checked is None or not _time(updated):
            return None
        title, lang, notes, deleted = checked
        return {"key": key, "title": title, "lang": lang, "updatedAt": updated, "notes": notes, "deleted": deleted}


def _line(book: dict | None) -> dict | None:
    """A book in the list of all."""
    return None if book is None else {"key": book["key"], "title": book["title"], "lang": book["lang"],
                                      "count": len(book["notes"]), "updatedAt": book["updatedAt"]}


def merge(known: dict | None, key: str, title: str, lang: str, notes: list[dict], deleted: list[dict], now: int) -> dict:
    """[known] (a book as kept, or None) with what a device sent. A time ahead of [now] in what was sent becomes
    [now]: a device whose clock is ahead would otherwise win until the others' time caught up."""
    sent = [{**n, "createdAt": min(n["createdAt"], now), "editedAt": min(n["editedAt"], now)} for n in notes]
    marks = [{**d, "at": min(d["at"], now)} for d in deleted]
    old = known or {"title": "", "lang": "", "notes": [], "deleted": []}
    newest: dict[str, dict] = {}
    for n in old["notes"] + sent:
        if n["id"] not in newest or _rank(n) > _rank(newest[n["id"]]):
            newest[n["id"]] = n
    gone: dict[str, int] = {}
    for d in old["deleted"] + marks:
        gone[d["id"]] = max(d["at"], gone.get(d["id"], 0))
    alive = {i: n for i, n in newest.items() if max(n["editedAt"], n["createdAt"]) > gone.get(i, -1)}
    kept = sorted(alive.values(), key=lambda n: (n["createdAt"], n["id"]))
    removed = sorted(({"id": i, "at": at} for i, at in gone.items() if i not in alive), key=lambda d: (d["at"], d["id"]))
    if len(kept) > MAX_NOTES or len(removed) > MAX_DELETED:
        raise TooLarge
    times = [max(n["editedAt"], n["createdAt"]) for n in kept] + [d["at"] for d in removed]
    book = {"key": key, "title": title or old["title"], "lang": lang or old["lang"], "updatedAt": max(times, default=0),
            "notes": kept, "deleted": removed}
    if len(json.dumps(book, ensure_ascii=False).encode("utf-8")) > MAX_BYTES:
        raise TooLarge
    return book


def _rank(note: dict) -> tuple:
    """Which of two versions of a note is kept. The text last: any order will do, as long as it does not depend
    on which of the two arrived first."""
    return note["editedAt"], note["createdAt"], json.dumps(note, ensure_ascii=False, sort_keys=True)


def valid(key: str, body) -> tuple[str, str, list[dict], list[dict]] | None:
    """(title, lang, notes, deleted) from a request, or None when it does not fit. Only the fields of a note are kept."""
    if not KEY.fullmatch(key) or not isinstance(body, dict):
        return None
    title, lang = body.get("title", ""), body.get("lang", "")
    notes, deleted = body.get("notes", []), body.get("deleted", [])
    if not _text(title, MAX_TITLE) or not _text(lang, MAX_LANG):
        return None
    if not isinstance(notes, list) or len(notes) > MAX_NOTES or not isinstance(deleted, list) or len(deleted) > MAX_DELETED:
        return None
    notes, deleted = [_note(n) for n in notes], [_mark(d) for d in deleted]
    if None in notes or None in deleted:
        return None
    return title, lang, notes, deleted


def _note(n) -> dict | None:
    if not isinstance(n, dict):
        return None
    note = {"id": n.get("id"), "first": n.get("first"), "last": n.get("last"), "quote": n.get("quote"),
            "chapter": n.get("chapter", ""), "color": n.get("color"), "note": n.get("note", ""),
            "createdAt": n.get("createdAt"), "editedAt": n.get("editedAt", n.get("createdAt"))}
    fits = (_id(note["id"])
            and all(_whole(note[k]) and note[k] >= -1 for k in ("first", "last"))
            and note["color"] in COLORS
            and _text(note["quote"], MAX_TEXT) and _text(note["chapter"], MAX_CHAPTER) and _text(note["note"], MAX_TEXT)
            and _time(note["createdAt"]) and _time(note["editedAt"]))
    return note if fits else None


def _mark(d) -> dict | None:
    if not isinstance(d, dict) or not _id(d.get("id")) or not _time(d.get("at")) or d["at"] == 0:
        return None
    return {"id": d["id"], "at": d["at"]}


def _id(value) -> bool:
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _time(value) -> bool:
    return _whole(value) and value >= 0


def _text(value, most: int) -> bool:
    """A string of at most [most] characters that can be written: half of a character pair cannot."""
    if not isinstance(value, str) or len(value) > most:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True
