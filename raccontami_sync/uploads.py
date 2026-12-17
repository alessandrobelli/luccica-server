"""Audiobooks sent in pieces, so a send that stops (the phone lost its connection, was paused or
updated) goes on from where it stopped instead of from the start.

The phone opens an upload with the file's size, sends pieces each saying where it starts, and
asks how far the server got whenever it is unsure. The server only ever appends: a piece that
does not start where the file ends is refused with the count, so nothing is written twice or
out of order. A finished upload becomes a sync job (app.py); unfinished ones are cleaned up
after a week. Everything lives on disk, so the count survives a restart of the server.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from .disk import DISK_FULL, free_bytes, is_full

PIECE_LIMIT = 16 * 1024 ** 2  # the largest piece taken in one request
_ID = re.compile(r"^[0-9a-f]{24}$")


class UploadError(Exception):
    """[status] is the HTTP answer; the message is plain words for the phone (no "connection",
    "network", "refused" or "timeout": app 0.1.5 takes those for a server it cannot reach)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Uploads:
    def __init__(self, root: Path, max_size: int):
        self.root = root
        self.max_size = max_size
        self.writing = threading.Lock()  # a piece is checked and written as one: the same piece twice is not written twice
        root.mkdir(parents=True, exist_ok=True)

    def _paths(self, uid: str) -> tuple[Path, Path]:
        if not _ID.match(uid or ""):
            raise UploadError(404, "The server does not know this upload: send the story again.")
        return self.root / f"{uid}.json", self.root / f"{uid}.part"

    def _info(self, uid: str) -> dict:
        info, part = self._paths(uid)
        try:
            data = json.loads(info.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise UploadError(404, "The server does not know this upload: send the story again.")
        if not part.exists():
            raise UploadError(404, "The server does not know this upload: send the story again.")
        return data

    def start(self, size: int, name: str) -> dict:
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise UploadError(400, "size must be the file's size in bytes")
        if size > self.max_size:
            raise UploadError(413, "The audiobook is larger than the server takes.")
        free = free_bytes(self.root)
        if free is not None and size > free:  # else the phone sends for hours to a drive that cannot keep it
            raise UploadError(507, DISK_FULL)
        uid = secrets.token_hex(12)
        info, part = self._paths(uid)
        try:
            part.write_bytes(b"")
            info.write_text(json.dumps({"size": size, "name": str(name or "")[:200], "created": time.time()}), encoding="utf-8")
        except OSError as e:  # no half made upload: it would only take room until the week is over
            for half in (part, info):
                try:
                    half.unlink(missing_ok=True)
                except OSError:
                    pass  # cleanup() takes it with the others
            if is_full(e):
                raise UploadError(507, DISK_FULL) from e
            raise
        return self.view(uid)

    def view(self, uid: str) -> dict:
        data = self._info(uid)
        return {"id": uid, "size": data["size"], "received": self._paths(uid)[1].stat().st_size}

    def append(self, uid: str, offset: int, piece: bytes) -> dict:
        with self.writing:  # else a last piece that comes twice is written after the file is complete, and maybe linked
            data = self._info(uid)
            part = self._paths(uid)[1]
            received = part.stat().st_size
            if offset != received:
                raise UploadError(409, f"The server has {received} bytes of this upload: send from there.")
            if len(piece) > PIECE_LIMIT:
                raise UploadError(413, "The piece is larger than the server takes at once.")
            if received + len(piece) > data["size"]:
                raise UploadError(400, "The piece goes past the end of the file.")
            try:
                with open(part, "ab") as f:
                    f.write(piece)
            except OSError as e:  # part of the piece may be written: cut back, so [received] is what the phone was told
                try:
                    os.truncate(part, received)
                except OSError:
                    pass  # the phone asks for the count again at the next 409
                if is_full(e):
                    raise UploadError(507, DISK_FULL) from e
                raise
        return self.view(uid)

    def suffix(self, uid: str) -> str:
        """The kind of audio, from the file's name (".m4b"); ".mp3" when it has none."""
        return Path(self._info(uid)["name"] or "audio.mp3").suffix.lower() or ".mp3"

    def complete_file(self, uid: str) -> Path:
        """The whole file, once every byte has arrived."""
        v = self.view(uid)
        if v["received"] != v["size"]:
            raise UploadError(409, f"The server has {v['received']} of {v['size']} bytes: send the rest first.")
        return self._paths(uid)[1]

    def remove(self, uid: str) -> None:
        info, part = self._paths(uid)
        try:
            part.unlink(missing_ok=True)
        except OSError:  # open in another request (Windows): the upload stays known, and cleanup() takes it later
            return
        info.unlink(missing_ok=True)

    def cleanup(self, max_age_s: float, now: float | None = None) -> int:
        """Removes uploads started more than [max_age_s] ago and never finished. Returns how many."""
        now = time.time() if now is None else now
        gone = 0
        for info in self.root.glob("*.json"):
            try:
                created = json.loads(info.read_text(encoding="utf-8")).get("created", 0)
            except (OSError, ValueError):
                created = 0
            if now - created > max_age_s:
                self.remove(info.stem)
                gone += 1
        return gone
