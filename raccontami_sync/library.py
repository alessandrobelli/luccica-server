"""One lasting copy of each finished story, so another phone can fetch the shelf instead of syncing again.

  <library>/stories/<id>/story.json       the manifest: title, language, and the files by their hash
  <library>/stories/<id>/files/<sha256>   each file, named by the hash of its bytes
  <library>/gone.json                     marks for the stories that were deleted

The phone that has a story sends it: first the manifest, which answers what is missing, then those
files, then the manifest again. A story is replaced whole, by the newest change (as in positions.py).
Nothing here is ever deleted because a phone does not have it: only a mark says a story is gone.

A file comes from a finished upload (uploads.py) or from a job's folder, as a hard link where the drive
allows it. That is safe because neither is ever written again in place. The contract is in docs/api.md.
"""

from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import stat
import threading
import time
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

from .disk import free_bytes, full_as
from .jsonfile import read_json, write_json

MAX_MANIFEST = 1024 ** 2
MAX_DEPTH = 20
MAX_TITLE = 300
MAX_CODE = 10 * 1024 ** 2  # the code blocks of a book: read whole, to see that it is JSON
MAX_PICTURES = 200 * 1024 ** 2  # a book's pictures, as one ZIP archive
MAX_PICTURES_JSON = 10 * 1024 ** 2  # the list inside it
MAX_PICTURES_UNCOMPRESSED = 300 * 1024 ** 2
MAX_PICTURES_COUNT = 2000  # image files, beside the list
MAX_PICTURES_LIST = 4 * 1024 ** 2  # the archive's own list of its files: 2000 of them take a small part of it
PICTURES_JSON = "pictures.json"
MAX_NAME = 60
KINDS = ("audiobook", "narration", "text")
FILES = ("text", "sync", "audio", "cover", "code", "pictures")
PLACES = ("everywhere", "server")
_ID = re.compile(r"[0-9a-f]{8,32}")
_SHA = re.compile(r"[0-9a-f]{64}")
_LANG = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*")
_AUDIO_NAME = re.compile(r"[A-Za-z0-9_-]{1,60}\.[A-Za-z0-9]{1,5}")  # a phone makes a file with this name


class LibraryError(Exception):
    """[status] is the HTTP answer, [extra] goes beside its "detail"; the message is plain words for the phone
    (no "connection", "network", "refused" or "timeout": app 0.1.5 takes those for a server it cannot reach)."""

    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.extra = extra


def folder(env, data: Path) -> Path | None:
    """Where the library is: RACCONTAMI_LIBRARY, else in the data folder. None when it is turned off ("0")."""
    chosen = env.get("RACCONTAMI_LIBRARY", "").strip()
    return None if chosen == "0" else Path(chosen) if chosen else data / "library"


class Library:
    def __init__(self, root: Path, clock=lambda: int(time.time() * 1000)):
        self.root = root
        self.clock = clock  # the server's time, in milliseconds since 1970
        self.lock = threading.Lock()  # for the manifests and marks; files are hashed and copied outside it
        self._folders = root / "stories"
        self._folders.mkdir(parents=True, exist_ok=True)
        marks = read_json(root / "gone.json")
        self._gone: dict[str, dict] = {k: m for k, m in marks.items() if isinstance(m, dict) and _count(m.get("at"))} \
            if isinstance(marks, dict) else {}
        self._stories: dict[str, dict] = {}
        for d in self._folders.iterdir():
            try:
                story = _checked(d.name, read_json(d / "story.json"))
            except LibraryError:
                continue  # damaged: the phone sends it again, and cleanup() leaves its files alone
            mark = self._gone.get(d.name)
            if mark and mark["at"] >= story["updatedAt"]:  # the server stopped in the middle of deleting it
                shutil.rmtree(d, ignore_errors=True)
                continue
            self._gone.pop(d.name, None)  # it was put back after the mark
            self._stories[d.name] = story

    # ---- reading

    def stories(self) -> list[dict]:
        with self.lock:
            return list(self._stories.values())

    def folders(self) -> list[tuple[dict, Path]]:
        """Each story with the folder its files are in, to measure what it takes."""
        with self.lock:
            return [(s, self._folders / s["id"]) for s in self._stories.values()]

    def marks(self) -> list[dict]:
        with self.lock:
            return list(self._gone.values())

    def get(self, story_id: str) -> dict:
        with self.lock:
            if story_id in self._stories:
                return self._stories[story_id]
            if story_id in self._gone:
                raise _is_gone(self._gone[story_id])
        raise LibraryError(404, "The server's library does not have this story.")

    def has(self, story_id: str, sha256: str) -> bool:
        return self._path(story_id, sha256).is_file()

    def file(self, story_id: str, sha256: str) -> Path:
        path = self._path(story_id, sha256)
        if not path.is_file():
            raise LibraryError(404, "The server's library does not have this file: the story may have changed.")
        return path

    def summary(self) -> dict:
        stories = self.stories()
        return {"stories": len(stories), "bytes": sum(f["bytes"] for s in stories for f in s["files"].values()),
                "freeBytes": free_bytes(self.root)}

    # ---- changing

    def attach(self, story_id: str, sha256: str, source: Path | None) -> dict:
        """Takes the file at [source] into the story, if its bytes have the hash [sha256]. [source] stays. A file
        the story has under that name but with other bytes (a power cut) is replaced, when [source] is there.
        None: there is no source any more, and the story has the file or not."""
        path = self._path(story_id, sha256)
        with _disk():
            there = source is not None and source.is_file()
            if not path.is_file() or (there and _hash(path) != sha256):
                if not there:
                    raise LibraryError(404, "The server does not have this file: send it.")
                if _hash(source) != sha256:
                    raise LibraryError(422, "The file did not arrive as it was sent: send it again.")
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(f"{secrets.token_hex(6)}.tmp")  # its own name: the same file may come twice at once
                try:
                    try:
                        os.link(source, tmp)
                    except OSError:  # another drive, or a file system without hard links
                        shutil.copyfile(source, tmp)
                    _flush(tmp)
                    os.replace(tmp, path)  # never a write into the old file: it may be a job's audio too
                finally:
                    tmp.unlink(missing_ok=True)
            return {"sha256": sha256, "bytes": path.stat().st_size}

    def put(self, story_id: str, body) -> dict:
        """Keeps the manifest if it is newer than the one known and every file it names is here. What is in its files is
        checked while nobody waits for the library (large pictures take seconds); then the manifest is looked at again,
        since another one may have come meanwhile."""
        given, sound = _checked(story_id, body), set()
        while True:
            answer = self._put(story_id, dict(given), sound)
            if "check" not in answer:
                return answer
            what, sha256 = answer["check"]
            if what == "code":
                self._check_code(story_id, sha256)
            else:
                self._check_pictures(story_id, sha256, given["textKey"])
            sound.add((what, sha256))

    def _put(self, story_id: str, story: dict, sound: set) -> dict:
        """put(), or {"check": (name, sha256)} for a file that has to be checked first and is not in [sound]."""
        with self.lock:
            mark, known = self._gone.get(story_id), self._stories.get(story_id)
            sent = story["updatedAt"]
            if known and sent >= known["updatedAt"] and {**known, "updatedAt": sent} == story:
                story["updatedAt"] = known["updatedAt"]  # the same again: its time is not moved on
            else:
                # a fast clock would win until the others caught up. But never less than the newest change or
                # delete known + 1: a clock that was set back, or the same tick, must not lose the newest change
                newest = max(known["updatedAt"] if known else 0, mark["at"] if mark else 0)
                story["updatedAt"] = min(sent, max(self.clock(), newest + 1))
            if mark and mark["at"] >= story["updatedAt"]:
                raise _is_gone(mark)
            if known and known["updatedAt"] >= story["updatedAt"] and known != story:
                return {"kept": "server", "story": known}
            if lacking := self._lacking(story_id, story["files"]):  # also of the same one again: a file may be damaged by now
                raise _not_here(lacking)
            code = story["files"].get("code")
            if code and ("code", code["sha256"]) not in sound \
                    and code["sha256"] != (known["files"].get("code", {}).get("sha256") if known else None):
                return {"check": ("code", code["sha256"])}
            pictures = story["files"].get("pictures")
            if pictures and ("pictures", pictures["sha256"]) not in sound and (
                pictures["sha256"] != (known["files"].get("pictures", {}).get("sha256") if known else None)
                or (known is not None and known["textKey"] != story["textKey"])
            ):
                return {"check": ("pictures", pictures["sha256"])}
            if known == story:  # its answer was lost on the way
                return {"kept": "yours", "story": known}
            with _disk():
                write_json(self._folders / story_id / "story.json", story)
                self._stories[story_id] = story
                if mark:
                    del self._gone[story_id]
                    write_json(self.root / "gone.json", self._gone)
            # only what the old manifest named: a file that is new here may belong to a manifest on its way
            for old in _hashes(known) - _hashes(story):
                _unlink(self._path(story_id, old))
            return {"kept": "yours", "story": story}

    def remove(self, story_id: str, where: str, at: int | None, device: str, device_name: str = "") -> dict:
        """Deletes a story and leaves a mark, unless it was changed after [at]. Returns the mark. Without [at]
        it is now, by the server's clock: the server's page has none to trust (a browser's may be behind)."""
        if where not in PLACES or (at is not None and at <= 0) or not 0 < len(device) <= MAX_NAME or len(device_name) > MAX_NAME:
            raise LibraryError(400, "A delete says where (everywhere or server), when (at) and on which device.")
        with self.lock:
            known, mark = self._stories.get(story_id), self._gone.get(story_id)
            if known is None and mark is None:
                raise LibraryError(404, "The server's library does not have this story.")
            # not later than now, but not earlier than the story: a clock that was set back must not leave the story "changed after"
            latest = max(self.clock(), known["updatedAt"] if known else 0)
            at = latest if at is None else min(at, latest)
            if known and known["updatedAt"] > at:
                raise LibraryError(409, "The story was changed after it was deleted, so it stays.", story=known)
            if known is None and (mark["at"] >= at or where == "server"):  # already off this server: that changes nothing
                if where == "server" or mark["where"] == "everywhere":
                    return mark
                at = mark["at"]  # everywhere is not swallowed by a mark for the server: it is that mark, said wider
            mark = {"id": story_id, "at": at, "where": where, "device": device, "deviceName": device_name,
                    "title": (known or mark)["title"]}
            with _disk():
                write_json(self.root / "gone.json", {**self._gone, story_id: mark})  # first: a stop from here on ends in "gone"
            self._gone[story_id] = mark
            self._stories.pop(story_id, None)
            shutil.rmtree(self._folders / story_id, ignore_errors=True)  # a file being downloaded is left to cleanup()
            return mark

    def cleanup(self, max_age_s: float, now: float | None = None) -> int:
        """Deletes files no story names that are older than [max_age_s]: sent without a manifest after them, or still
        open when their story changed. Returns how many. A linked file has the age of the job's: at worst it is
        asked for again."""
        now = time.time() if now is None else now
        deleted = 0
        with self.lock:
            for d in self._folders.iterdir():
                known = self._stories.get(d.name)
                if known is None and (d / "story.json").exists() and d.name not in self._gone:
                    continue  # its manifest cannot be read: these may be the only copies
                for f in (d / "files").glob("*"):
                    if f.name not in _hashes(known) and now - f.stat().st_mtime > max_age_s:
                        deleted += _unlink(f)
        return deleted

    def _lacking(self, story_id: str, files: dict) -> list[str]:
        """The files of a manifest that are not here, or are not as big as it says (cut short by a power cut)."""
        lacking = []
        for name, f in files.items():
            try:
                whole = self._path(story_id, f["sha256"]).stat().st_size == f["bytes"]
            except OSError:
                whole = False
            if not whole:
                lacking.append(name)
        return sorted(lacking)

    def _check_code(self, story_id: str, sha256: str) -> None:
        """A story's code file is a JSON object in UTF-8: another phone could do nothing with anything else. Only seen
        here, with the manifest: when a file comes, nobody says yet what it is. Bytes with another hash were damaged
        on the drive, so they are asked for again."""
        with _disk():
            content = self._path(story_id, sha256).read_bytes()
        if hashlib.sha256(content).hexdigest() != sha256:
            raise _not_here(["code"])
        if _json_object(content) is None:
            raise _does_not_fit("the code file is not a JSON object")

    def _check_pictures(self, story_id: str, sha256: str, text_key: str) -> None:
        """A story's pictures are a ZIP archive with flat files and a pictures.json that lists them, made for this
        text. Another phone unpacks it, so nothing in it may name a place outside its folder, or unpack without end.
        As with the code, bytes with another hash were damaged on the drive and are asked for again."""
        path = self._path(story_id, sha256)
        with _disk():
            if _hash(path) != sha256:
                raise _not_here(["pictures"])
            if fault := _pictures_fault(path, text_key):
                raise _does_not_fit(f"the pictures archive is invalid: {fault}")

    def _path(self, story_id: str, sha256: str) -> Path:
        # both become part of a path: nothing but their own pattern gets through
        if not _ID.fullmatch(story_id) or not _SHA.fullmatch(sha256):
            raise LibraryError(404, "The server's library has no such story or file.")
        return self._folders / story_id / "files" / sha256


def _hash(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _hashes(story: dict | None) -> set[str]:
    return {f["sha256"] for f in story["files"].values()} if story else set()


def _flush(path: Path) -> None:
    """Writes a file through to the drive before it gets its name, so a power cut does not leave a name with
    nothing behind it. Opened to write, which Windows needs for it; a system that refuses leaves it as it is."""
    try:
        with open(path, "r+b") as f:
            os.fsync(f.fileno())
    except OSError:
        pass


def _too_deep(value, limit: int) -> bool:
    """Whether [value] is nested deeper than [limit] levels. Without recursion: that is what it protects."""
    stack = [(value, 1)]
    while stack:
        v, depth = stack.pop()
        if isinstance(v, (dict, list)):
            if depth > limit:
                return True
            stack.extend((c, depth + 1) for c in (v.values() if isinstance(v, dict) else v))
    return False


class _InSmallReads(io.BufferedReader):
    """An archive that is never read in one large piece. Python reads a ZIP file's own list of its files whole, however
    long the file says it is, and makes an object of every line: 200 MB of nothing but that list would take gigabytes of
    memory and minutes of the processor before the first file could be counted. The files in it are read 1 MB at a time."""

    def read(self, size: int = -1) -> bytes:
        if size is not None and 0 <= size <= MAX_PICTURES_LIST:
            return super().read(size)
        rest = super().read(MAX_PICTURES_LIST + 1)  # asked for all there is, or more than there should be
        if len(rest) > MAX_PICTURES_LIST:
            raise zipfile.BadZipFile("its list of files is too long")
        return rest


def _pictures_fault(path: Path, text_key: str) -> str | None:
    """Why the file at [path] is not a book's pictures, in words; None when it is."""
    unreadable = "it is not a ZIP file that can be read"
    try:
        with _InSmallReads(io.FileIO(path)) as file, zipfile.ZipFile(file) as archive:
            return _archive_fault(archive, text_key)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, ValueError):  # RuntimeError: a password, among others
        return unreadable
    except OSError as e:
        if e.errno != errno.EINVAL:  # EINVAL: the archive points to a place before its own start
            raise
        return unreadable


def _archive_fault(archive: zipfile.ZipFile, text_key: str) -> str | None:
    entries = archive.infolist()
    if len(entries) > MAX_PICTURES_COUNT + 1:
        return "it has too many files"
    names: set[str] = set()
    for entry in entries:
        name = entry.filename
        # orig_filename: Python cuts a name at a zero byte and, on Windows, turns "\\" into "/"
        if name != entry.orig_filename or name in ("", ".") or ".." in name or any(c in name for c in "/\\:\0"):
            return "a file has a name that is not allowed"
        if name in names:
            return "two files have the same name"
        if stat.S_ISLNK(entry.external_attr >> 16):
            return "it holds a link"
        if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):  # others unpack without a limit
            return "a file is packed in a way that is not allowed"
        names.add(name)
    if sum(entry.file_size for entry in entries) > MAX_PICTURES_UNCOMPRESSED:
        return "it is too large unpacked"
    if PICTURES_JSON not in names:
        return "it has no pictures.json"
    if archive.getinfo(PICTURES_JSON).file_size > MAX_PICTURES_JSON:
        return "its pictures.json is too large"

    listed = b""
    for entry in entries:  # every file is unpacked, to see that its size and checksum are the ones it says
        said, entry.file_size = entry.file_size, entry.file_size + 1  # one byte more shows a size that is too small
        read, pieces = 0, []
        with archive.open(entry) as f:
            while piece := f.read(1 << 20):
                read += len(piece)
                if entry.filename == PICTURES_JSON:
                    pieces.append(piece)
        if read != said:
            return "a file is not of the size it says"
        if entry.filename == PICTURES_JSON:
            listed = b"".join(pieces)

    found = _json_object(listed)
    if found is None:
        return "its pictures.json is not a JSON object"
    if not _count(found.get("version")) or found["version"] < 1:
        return "its pictures.json has no version"
    if found.get("textKey") != text_key:
        return "it was made for another text"
    pictures = found.get("pictures")
    if not isinstance(pictures, list) or not all(
            isinstance(p, dict) and isinstance(p.get("file"), str) and p["file"] in names and p["file"] != PICTURES_JSON
            for p in pictures):
        return "it lists a picture that it does not hold"
    return None


def _json_object(content: bytes) -> dict | None:
    """[content] read as a JSON object in UTF-8, or None when it is not one."""
    def no_number(name: str):
        raise ValueError(name)  # NaN and Infinity: Python reads them, JSON does not have them

    try:
        value = json.loads(content.decode("utf-8"), parse_constant=no_number)
    except (ValueError, RecursionError):  # not UTF-8, not JSON, or nested too deep to read
        return None
    return value if isinstance(value, dict) else None


def _unlink(path: Path) -> bool:
    """False when it stays: Windows does not delete a file that is open. cleanup() tries again."""
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError:
        return False


@contextmanager
def _disk():
    """A drive that is full, or gone, in words for the phone."""
    try:
        with full_as(LibraryError):
            yield
    except OSError as e:
        raise LibraryError(503, "The server could not use the folder it keeps stories in.") from e


def _is_gone(mark: dict) -> LibraryError:
    return LibraryError(410, "This story was deleted from the server's library.", gone=mark)


def _not_here(files: list[str]) -> LibraryError:
    return LibraryError(409, "The server does not have every file of this story yet.", missing=files)


def _does_not_fit(what: str) -> LibraryError:
    return LibraryError(400, f"The story's description does not fit: {what}.")


def _count(n) -> bool:
    return isinstance(n, int) and not isinstance(n, bool) and n >= 0


def _text(s, most: int) -> bool:
    return isinstance(s, str) and len(s) <= most


def _checked(story_id: str, body) -> dict:
    """The manifest as it is kept, or a 400 that says which part does not fit. Other phones build files and
    folders from it, and one bad manifest would spoil the list of all: nothing odd is let in."""
    if not _ID.fullmatch(story_id):
        raise _does_not_fit("id")
    if not isinstance(body, dict):
        raise _does_not_fit("it is not an object")
    if _too_deep(body, MAX_DEPTH):  # one such manifest would make every list of the library fail
        raise _does_not_fit("it is nested too deep")
    try:
        size = len(json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    except ValueError:  # NaN, or half of a character pair: it could be kept but never sent
        raise _does_not_fit("a value that cannot be written as JSON") from None
    fits = {
        "its length": size <= MAX_MANIFEST,
        "id": body.get("id") == story_id,
        "updatedAt": _count(body.get("updatedAt")) and body["updatedAt"] > 0,
        "device": _text(body.get("device"), MAX_NAME) and body["device"] != "",
        "deviceName": _text(body.get("deviceName", ""), MAX_NAME),
        "title": _text(body.get("title"), MAX_TITLE),
        "lang": isinstance(body.get("lang"), str) and _LANG.fullmatch(body["lang"]),
        "kind": body.get("kind") in KINDS,
        "createdAt": _count(body.get("createdAt", 0)),
        "durationMs": _count(body.get("durationMs", 0)),
        "files": isinstance(body.get("files"), dict) and all(
            name in FILES and isinstance(f, dict) and _count(f.get("bytes")) and isinstance(f.get("sha256"), str)
            and _SHA.fullmatch(f["sha256"]) for name, f in body["files"].items()),
    }
    for what, ok in fits.items():
        if not ok:
            raise _does_not_fit(what)
    files = body["files"]
    sound = {"sync", "audio"} & set(files)
    if "text" not in files or sound != (set() if body["kind"] == "text" else {"sync", "audio"}):
        raise _does_not_fit("the files its kind has")
    if "audio" in files and not (isinstance(files["audio"].get("name"), str) and _AUDIO_NAME.fullmatch(files["audio"]["name"])):
        raise _does_not_fit("the name of the audio file")
    if "code" in files and files["code"]["bytes"] > MAX_CODE:
        raise _does_not_fit("the code file is too large")
    if "pictures" in files and files["pictures"]["bytes"] > MAX_PICTURES:
        raise _does_not_fit("the pictures archive is too large")
    story = {k: v for k, v in body.items() if k != "position"}  # the server adds it to its answers
    story["textKey"] = files["text"]["sha256"][:32]  # how the app makes the key of a reading position
    if len(json.dumps(story, ensure_ascii=False).encode("utf-8")) > MAX_MANIFEST:  # as kept: it is read again at the next start
        raise _does_not_fit("its length")
    return story
