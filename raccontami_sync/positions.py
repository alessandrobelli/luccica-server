"""Where the reader is in each book, so another phone or tablet can continue there.

A device tells the server "in book K I am at word N, as of time T"; another device asks for
book K and gets the newest answer. The book is named by a key the app computes from its text,
so the same book on two devices has the same key without the server knowing the book.
The position is a word of the text, not a time in the audio: each device finds the moment in
its own audio, and a story without audio works too.

Beside the newest place, a book keeps the last place of each device ("places", newest first), so a
quick look on the tablet does not lose where the phone was.

Everything is one small JSON file in the data folder, written whole each time.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from .jsonfile import read_json, write_json

KEY = re.compile(r"^[0-9a-f]{16,64}\Z")  # not "$", which lets a line break follow
MAX_BOOKS = 2000  # the oldest are dropped beyond this
MAX_DEVICES = 10  # places kept per book; the oldest are dropped beyond this
MAX_NAME = 60


class Positions:
    def __init__(self, file: Path, clock=lambda: int(time.time() * 1000)):
        self.file = file
        self.clock = clock  # the server's time, in milliseconds since 1970
        self.lock = threading.Lock()
        data = read_json(file)
        self.books: dict[str, dict] = data if isinstance(data, dict) else {}

    def get(self, key: str) -> dict | None:
        with self.lock:
            known = self.books.get(key)
            return None if known is None else _with_places(known)

    def all(self) -> dict[str, dict]:
        """Every book, for a device that shows them together."""
        with self.lock:
            return {key: _with_places(known) for key, known in self.books.items()}

    def put(self, key: str, token: int, at: int, device: str, name: str = "") -> dict:
        """Keeps the position if it is newer than the one known; returns the one kept.
        An older one is still kept as the last place of its own device."""
        at = min(at, self.clock())  # a device whose clock is ahead would win until the others' time caught up
        with self.lock:
            known = self.books.get(key)
            places = _with_places(known)["places"] if known else []
            mine = next((p for p in places if p["device"] == device), None)
            if mine is None or at > mine["at"]:
                place = {"token": token, "at": at, "device": device, "name": name}
                places = sorted([place] + [p for p in places if p is not mine], key=lambda p: p["at"], reverse=True)[:MAX_DEVICES]
                newest = place if known is None or at > known.get("at", 0) else {k: known[k] for k in place}
                books = {**self.books, key: {**newest, "places": places}}
                if len(books) > MAX_BOOKS:
                    for old in sorted(books, key=lambda k: books[k].get("at", 0))[:len(books) - MAX_BOOKS]:
                        del books[old]
                write_json(self.file, books)
                self.books = books  # only once it is written: what cannot be written must not stay in the way of the next ones
            return _with_places(self.books[key])


def _with_places(book: dict) -> dict:
    """A book's entry with its places: one written before they were kept has only its newest."""
    if "places" in book:
        return book
    return {**book, "places": [{"token": book["token"], "at": book["at"], "device": book["device"], "name": book.get("name", "")}]}


def valid(key: str, body) -> tuple[int, int, str, str] | None:
    """(token, at, device, name) from a request, or None when it is not a position."""
    if not KEY.match(key) or not isinstance(body, dict):
        return None
    token, at, device, name = body.get("token"), body.get("at"), body.get("device"), body.get("name", "")
    numbers = all(isinstance(n, int) and not isinstance(n, bool) for n in (token, at))
    if not numbers or token < 0 or at <= 0:
        return None
    if not isinstance(device, str) or not 0 < len(device) <= MAX_NAME or not isinstance(name, str) or len(name) > MAX_NAME:
        return None
    try:
        (device + name).encode("utf-8")
    except UnicodeEncodeError:  # half of a character pair: it could be neither written nor sent
        return None
    return token, at, device, name
