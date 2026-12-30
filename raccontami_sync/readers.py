"""The people who use this server, each with a token of their own.

The first one, the primary reader, is whoever set the server up: their token is the server's token (token.txt or
RACCONTAMI_TOKEN), their stories, positions, notes and groups are where they always were, and only they manage the
server. Each other reader is a line in <data>/users.json and has a folder of their own:

  <data>/users.json          {"primaryName": "", "readers": [{"id", "name", "token", "createdAt"}]}
  <data>/users/<id>/         library/, positions.json, notes/, groups.json, made when they are first needed

users.json is read again whenever it has changed, so what the command line changes holds at once for a server that
is running. Whoever changes it holds the lock of <data>/users.lock, so two programs never undo each other's change. The command line also works while the server is stopped, and over SSH:

  python -m raccontami_sync.readers list
  python -m raccontami_sync.readers add Anna
  python -m raccontami_sync.readers pair Anna        what to type in the app, and the QR code
  python -m raccontami_sync.readers rename anna "Anna B."
  python -m raccontami_sync.readers rotate Anna      a new token; the old one stops working
  python -m raccontami_sync.readers remove Anna [--delete-data]

Only the standard library at the top, and no paths.py: it reads the settings when it is imported (see main()).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .jsonfile import give_to_owner, read_json, write_json, write_text

PRIMARY = "primary"  # the id of the reader the server belongs to
FILE, FOLDER, LOCK = "users.json", "users", "users.lock"
PAUSE, TRIES = 0.02, 50  # another program has the file open for a moment (Windows): how often it is tried again, in seconds
LOCK_TRIES = 500  # the same for a change another program is making: several can wait in line
SETTLED = 2_000_000_000  # nanoseconds: two changes closer than a drive's clock can tell apart look like one
MAX_NAME = 60
MAX_READERS = 100
HIDDEN_FROM = 12  # characters: see Readers.hide
ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")  # with fullmatch: a folder's name, so nothing else gets through
_TOKEN = re.compile(r"[\x21-\x7e]{16,128}")
# names Windows keeps for itself, with or without an ending: a folder cannot have them
_RESERVED = {PRIMARY, "con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(10))}


class ReaderError(Exception):
    """A request about a reader that cannot be done, in plain words. [status]: what the HTTP route answers."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Stores:
    """What is a reader's own. [library] is None when this server keeps none."""
    library: object
    positions: object
    notes: object
    groups: object


class Reader:
    """Who is asking. The stores are opened when they are first used."""

    def __init__(self, id: str, name: str, token: str, created_at: int, stores):  # noqa: A002
        self.id, self.name, self.token, self.created_at = id, name, token, created_at
        self._stores = stores  # () -> Stores

    @property
    def is_primary(self) -> bool:
        return self.id == PRIMARY

    @property
    def mark(self) -> str:
        """Who sent a job, as written in its folder. With the time, so that a new reader who gets the id of a removed
        one does not get their jobs."""
        return PRIMARY if self.is_primary else f"{self.id}@{self.created_at}"

    @property
    def library(self):
        return self._stores().library

    @property
    def positions(self):
        return self._stores().positions

    @property
    def notes(self):
        return self._stores().notes

    @property
    def groups(self):
        return self._stores().groups


def clean_name(value) -> str:
    """A name as it is shown: one line, without the characters that cannot be seen, at most 60 long. An "ë" typed as one
    character or as an e and two dots is the same name."""
    if not isinstance(value, str):
        raise ReaderError(400, "name must be a text.")
    value = unicodedata.normalize("NFC", value)
    seen = "".join(" " if c.isspace() else c for c in value if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join(seen.split())[:MAX_NAME].strip()


def slug(name: str) -> str:
    """A folder's name for [name]: "Zoë B." is "zoe-b". One without a Latin letter or a digit is "reader"."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    found = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:32].strip("-")
    return found or "reader"


def primary_token(env, data: Path) -> str:
    """The server's own token: RACCONTAMI_TOKEN, else <data>/token.txt, made at the first start. ValueError, in plain
    words, for one that no app could send, or that would let anybody in."""
    if given := env.get("RACCONTAMI_TOKEN", "").strip():
        return _sendable(given, "RACCONTAMI_TOKEN")
    f = data / "token.txt"
    if not f.exists():
        data.mkdir(parents=True, exist_ok=True)
        with _one_program(data):  # the server and the command line may both be the first
            if not f.exists():
                write_text(f, secrets.token_urlsafe(24), private=True)
    try:
        token = f.read_text(encoding="utf-8").strip()
    except UnicodeDecodeError:
        token = "\ufffd"
    if not token:
        raise ValueError(f"{f} is empty: write a token in it, or delete it and the server makes a new one.")
    return _sendable(token, str(f))


def _sendable(token: str, where: str) -> str:
    if not token.isascii() or not token.isprintable():
        raise ValueError(f"The token in {where} can only have plain letters, digits and signs (ASCII): the apps cannot send another one.")
    return token


@contextlib.contextmanager
def _one_program(data: Path):
    """Only one at a time, among all the programs that change the readers of [data]. Waits for the others, not for ever.
    The system lets go of the lock when a program ends, however it ends. Not to be taken twice by one thread."""
    file = data / LOCK
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(file, flags, 0o600)
    except OSError:
        raise ReaderError(503, f"{LOCK} in the server's data folder cannot be opened safely. Check that it is a plain file.")
    with os.fdopen(fd, "r+b") as f:
        give_to_owner(file, f.fileno())
        for left in range(LOCK_TRIES, -1, -1):
            try:
                _lock(f)
                break
            except (BlockingIOError, PermissionError):  # somebody else has it
                if not left:
                    raise ReaderError(503, "Another program is changing the readers of this server. Try again in a moment.")
                time.sleep(PAUSE)
        try:
            yield
        finally:
            _unlock(f)


if os.name == "nt":
    import msvcrt

    def _lock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(f) -> None:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(f) -> None:
        fcntl.flock(f, fcntl.LOCK_UN)


class Readers:
    """Every reader of the server in [data]. [primary]: () -> Stores, the first reader's, which the app opens itself;
    [env] says whether readers have a library (RACCONTAMI_LIBRARY=0 turns it off for everybody)."""

    def __init__(self, data: Path, token: str, primary=None, env=None, log=lambda msg: None):
        self.data, self.token, self.log = Path(data), token, log
        self.file = self.data / FILE
        self.env = os.environ if env is None else env
        self._primary = primary or (lambda: self._open(self.data))
        self._lock = threading.RLock()
        # the file as it was when it was last read: its time, size and number; None when there was none, () to read it again
        self._seen = None
        self._name, self._extra = "", []
        self._damaged = False
        self._unreadable_since: float | None = None
        self._unreadable_logged = False
        self._stores: dict[str, Stores] = {}  # by Reader.mark

    # ---- who is who

    def all(self) -> list[Reader]:
        """The primary reader first, then the others in the order they were added."""
        with self._lock:
            self._refresh()
            return [Reader(PRIMARY, self._name, self.token, 0, self._primary)] + [self._reader(r) for r in self._extra]

    def who(self, authorization: bytes) -> Reader | None:
        """The reader an Authorization header belongs to. Every token is compared, in full, whether or not one before
        it fits: the time taken does not say how close a wrong one was."""
        found = None
        for reader in self.all():
            if secrets.compare_digest(authorization, f"Bearer {reader.token}".encode()):
                found = reader
        return found

    def hide(self, text: str) -> str:
        """[text] without anybody's token, for a log. A very short one, chosen by hand, stays: it could be part of any word.
        Without the lock and without reading the file: a line is also logged while either is in use."""
        for token in (self.token, *(r["token"] for r in self._extra)):
            if len(token) >= HIDDEN_FROM:
                text = text.replace(token, "[token]")
        return text

    def get(self, reader_id: str) -> Reader:
        found = next((r for r in self.all() if r.id == reader_id), None)
        if found is None:
            raise ReaderError(404, "There is no such reader.")
        return found

    def find(self, id_or_name: str) -> Reader:
        """For the command line: a reader by id or by name, however it is written (names are used once). An id stays when
        its reader is renamed, so it can be somebody else's name by now: then nobody is guessed."""
        wanted = id_or_name.strip()
        everyone, name = self.all(), clean_name(wanted).casefold()
        found = [r for r in everyone if r.id == wanted]
        found += [r for r in everyone if r.name and r.name.casefold() == name and r not in found]
        if not found:
            raise ReaderError(404, f"There is no reader {wanted!r}. The command list shows them.")
        if len(found) > 1:
            by_id = next((r for r in found if r.id == wanted), None)
            others = [r for r in found if r is not by_id]
            if by_id is not None and len(others) == 1:
                by_name = others[0]
                raise ReaderError(409, f"{wanted!r} is the id of {by_id.name or 'the first reader'} and the name of the reader with "
                                       f"the id {by_name.id}. Write {by_name.id} for the second"
                                       + (f", and the name {by_id.name!r} for the first." if by_id.name else "."))
            raise ReaderError(409, f"{wanted!r} matches more than one reader ({', '.join(r.id for r in found)}). Write the id you want.")
        return found[0]

    # ---- changing them

    @contextlib.contextmanager
    def _changing(self):
        """Around every change: nobody else, in this program or another, changes the readers meanwhile, and those known
        here are the ones in the file."""
        self.data.mkdir(parents=True, exist_ok=True)
        with _one_program(self.data), self._lock:
            for left in range(TRIES, -1, -1):
                if self._refresh():
                    break
                if not left:
                    raise ReaderError(503, f"{FILE} in the server's data folder cannot be read now. Try again in a moment.")
                time.sleep(PAUSE)
            yield

    def add(self, name) -> Reader:
        with self._changing():
            name = self._free_name(name)
            if len(self._extra) >= MAX_READERS:
                raise ReaderError(409, f"A server has at most {MAX_READERS} readers.")
            entry = {"id": self._free_id(name), "name": name, "token": self._new_token(), "createdAt": int(time.time() * 1000)}
            self._save(self._name, self._extra + [entry])
            return self._reader(entry)

    def rename(self, reader_id: str, name) -> Reader:
        """Also the primary reader, whose name may be empty: they are then not named to the apps."""
        with self._changing():
            reader = self.get(reader_id)
            if reader.is_primary:
                self._save("" if clean_name(name) == "" else self._free_name(name, but=PRIMARY), self._extra)
            else:
                name = self._free_name(name, but=reader_id)
                self._save(self._name, [{**r, "name": name} if r["id"] == reader_id else r for r in self._extra])
            return self.get(reader_id)

    def rotate(self, reader_id: str) -> Reader:
        """A new token; the old one stops working at once."""
        with self._changing():
            if self.get(reader_id).is_primary:
                raise ReaderError(400, "The first reader's token is the server's own: it is changed in token.txt, or in "
                                       "RACCONTAMI_TOKEN, with the server stopped.")
            token = self._new_token()
            self._save(self._name, [{**r, "token": token} if r["id"] == reader_id else r for r in self._extra])
            return self.get(reader_id)

    def remove(self, reader_id: str, delete_data: bool = False) -> bool:
        """Their token stops working at once. Their folder stays unless [delete_data]; returns whether it is gone."""
        with self._changing():
            reader = self.get(reader_id)
            if reader.is_primary:
                raise ReaderError(400, "The first reader cannot be removed: the server is theirs.")
            self._save(self._name, [r for r in self._extra if r["id"] != reader_id])
            self._stores.pop(reader.mark, None)
            folder = self.folder(reader_id)
            # looked at here: a folder that is there keeps its id from a new reader until it is gone (_free_id)
            doomed = delete_data and folder.is_dir() and not folder.is_symlink()
        if doomed:  # a large library takes a while: nobody else's request waits for it
            shutil.rmtree(folder, ignore_errors=True)
        return not folder.exists()

    def folder(self, reader_id: str) -> Path:
        """An extra reader's folder. The id is checked here again: this is what becomes a path."""
        if not _is_id(reader_id):
            raise ReaderError(404, "There is no such reader.")
        return self.data / FOLDER / reader_id

    # ---- inside

    def _reader(self, entry: dict) -> Reader:
        reader = Reader(entry["id"], entry["name"], entry["token"], entry["createdAt"], lambda: self._stores_of(reader))
        return reader

    def _stores_of(self, reader: Reader) -> Stores:
        with self._lock:
            self._refresh()
            if reader.mark not in self._marks():  # removed while this request was on its way: their folder is not made again
                raise ReaderError(401, "This reader's token is no longer valid.")
            if reader.mark not in self._stores:
                self._stores[reader.mark] = self._open(self.folder(reader.id))
            return self._stores[reader.mark]

    def _open(self, folder: Path) -> Stores:
        from .groups import Groups
        from .library import Library, folder as library_folder
        from .notes import Notes
        from .positions import Positions

        folder.mkdir(parents=True, exist_ok=True)
        library = None
        if library_folder(self.env, self.data) is not None:
            try:
                library = Library(folder / "library")
            except OSError as e:  # their syncs and positions still work
                self.log(f"the library in {folder} cannot be used ({e})")
        return Stores(library, Positions(folder / "positions.json"), Notes(folder / "notes"), Groups(folder / "groups.json"))

    def _marks(self) -> set[str]:
        return {self._reader(r).mark for r in self._extra}

    def _refresh(self) -> bool:
        """Reads users.json again when it is not the one read last. False when it is there and cannot be read now (another
        program has it open): the readers known until now stay, and it is read at the next look."""
        try:
            s = self.file.stat()
            now = (s.st_mtime_ns, s.st_size, s.st_ino)
            if now == self._seen:
                return True
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self._seen, self._damaged = None, False
            self._unreadable_since, self._unreadable_logged = None, False
            self._know("", [])
            return True
        except OSError:
            now_mono = time.monotonic()
            if self._unreadable_since is None:
                self._unreadable_since = now_mono
            elif not self._unreadable_logged and now_mono - self._unreadable_since >= 3.0:
                self._unreadable_logged = True
                self.log(f"{self.file} cannot be read: the readers stay as they were. Check its rights or what holds it open.")
            return False
        except ValueError:
            data = None
        self._unreadable_since, self._unreadable_logged = None, False
        # one written a moment ago is read again at the next look: a second change in the same instant can have the same
        # time, the same size and even the number of the file it replaced
        self._seen = now if time.time_ns() - s.st_mtime_ns > SETTLED else ()
        if not isinstance(data, dict):  # those known until now stay, and it is not written over
            if not self._damaged:
                self.log(f"{self.file} cannot be read: the readers stay as they were. Repair it, or delete it to start again.")
            self._damaged = True
            return True
        self._damaged = False
        self._know(*self._checked(data))
        return True

    def _know(self, primary_name: str, extra: list[dict]) -> None:
        self._name, self._extra = primary_name, extra
        still = self._marks()
        for mark in [m for m in self._stores if m not in still]:
            del self._stores[mark]

    def _checked(self, data: dict) -> tuple[str, list[dict]]:
        """The file's readers without those that could not be told apart, or whose id is no folder's name: the file can be
        edited by hand."""
        def text(value) -> str:
            return clean_name(value) if isinstance(value, str) else ""

        given = data.get("readers")
        out, ids, tokens = [], set(), {self.token}
        for r in given if isinstance(given, list) else []:
            if not isinstance(r, dict) or not _is_id(r.get("id")) or r["id"] in ids or not text(r.get("name")):
                continue
            token, created = r.get("token"), r.get("createdAt")
            if not isinstance(token, str) or not _TOKEN.fullmatch(token) or token in tokens:
                continue
            ids.add(r["id"])
            tokens.add(token)
            out.append({"id": r["id"], "name": text(r["name"]), "token": token,
                        "createdAt": created if isinstance(created, int) and not isinstance(created, bool) else 0})
        return text(data.get("primaryName")), out

    def _save(self, primary_name: str, extra: list[dict]) -> None:
        """Only inside _changing()."""
        if self._damaged:
            raise ReaderError(409, f"{FILE} in the server's data folder cannot be read. Repair it, or delete it to start again.")
        for left in range(TRIES, -1, -1):
            try:
                write_json(self.file, {"primaryName": primary_name, "readers": extra}, private=True)
                break
            except PermissionError:  # Windows: somebody is reading it at this moment
                if not left:
                    raise ReaderError(503, f"{FILE} in the server's data folder cannot be written: another program has it open, "
                                           "or the server may not write there.")
                time.sleep(PAUSE)
        self._know(primary_name, extra)  # what was written, also if it cannot be read back at this moment
        self._seen = ()
        self._refresh()

    def _free_name(self, name, but: str | None = None) -> str:
        """[name] tidied, for a reader who is new or is [but]. Two readers with one name could not be told apart."""
        everyone = self.all()
        name = clean_name(name)
        if not name:
            raise ReaderError(400, "Give the reader a name.")
        if any(r.id != but and r.name.casefold() == name.casefold() for r in everyone):
            raise ReaderError(409, f"There is already a reader called \"{name}\".")
        return name

    def _free_id(self, name: str) -> str:
        """An id nobody has, nor a folder left behind by somebody removed: their books are not the new reader's."""
        base, taken = slug(name), {r["id"] for r in self._extra} | _RESERVED
        n, found = 1, base
        while found in taken or (self.data / FOLDER / found).exists():
            n += 1
            found = f"{base}-{n}"
        return found

    def _new_token(self) -> str:
        taken = {self.token, *(r["token"] for r in self._extra)}
        while (token := secrets.token_urlsafe(24)) in taken:
            pass
        return token


def _is_id(value) -> bool:
    return isinstance(value, str) and ID.fullmatch(value) is not None and value not in _RESERVED


# ---- the jobs: a sync or a narration is the same job whoever sends it, so its folder says who did

SENT_BY = "readers.json"  # in a job's folder; without it the job is the primary reader's, as every one from before


def senders(job: Path) -> list[str]:
    """The marks (Reader.mark) of those who sent the job in folder [job]."""
    found = read_json(job / SENT_BY)
    return [m for m in found if isinstance(m, str)] if isinstance(found, list) else [PRIMARY]


def write_senders(job: Path, marks: list[str]) -> None:
    write_json(job / SENT_BY, marks)


# ---- the command line

def _connect(reader: Reader, data: Path, env, argv) -> tuple[list[tuple[str, str, str]], str | None]:
    """What [reader] types in the app, as rows, and the text of their pairing code or None. The certificate's code
    is worked out from its file, since the server that would know it may be stopped."""
    from . import address, connect_window
    from .serve import wants_tls

    env = dict(env)
    if wants_tls(env):
        from . import tls

        try:
            fp = tls.fingerprint(tls.ensure_certificate(data)[0])  # made now if the server never started: it keeps it
            env.update(RACCONTAMI_TLS_CODE=tls.digit_code(fp), RACCONTAMI_TLS_PIN=fp)
        except ImportError:  # no "cryptography": the server would start without the encrypted link too
            pass
    url = address.phone_url(argv, env)
    rows = connect_window.facts(url, reader.token, None, env.get("RACCONTAMI_TLS_CODE"), address.own_port(argv, env),
                                public=address.public_url(env) is not None)
    if fp := env.get("RACCONTAMI_TLS_PIN"):  # as browsers write it, to compare when one warns about the server's page
        rows.append(("SHA-256", ":".join(fp[i:i + 2] for i in range(0, 64, 2)).upper(), "The certificate's fingerprint, as a browser shows it."))
    if wrong := address.warning(env):
        rows.append(("Warning", wrong, ""))
    return rows, address.pair(url, reader.token, env)


def _say_pair(reader: Reader, data: Path, env, argv) -> None:
    from . import pairing

    rows, text = _connect(reader, data, env, argv)
    print(f"For {reader.name or 'the first reader'}, in the app: Settings → Server.")
    for name, value, note in rows:
        print(f"\n  {name:<9} {value}" + (f"\n  {'':<9} {note}" if note else ""))
    if text is None:
        return
    print(f"\n  {'QR text':<9} {text}")
    picture = pairing.terminal(text, colours=sys.stdout.isatty(), encoding=sys.stdout.encoding)
    if picture:
        print("\n" + picture + "\nScan it with the app. It holds the token: do not share a picture of it.")
    else:
        print("\nThe QR code needs the package segno: run the installer again, or type the address and the token.")


def _say_list(readers: Readers) -> None:
    rows = [("ID", "NAME", "STORIES", "ADDED")]
    for r in readers.all():
        library = (readers.data / "library" if r.is_primary else readers.folder(r.id) / "library") / "stories"
        if r.is_primary and readers.env.get("RACCONTAMI_LIBRARY", "").strip() not in ("", "0"):
            library = Path(readers.env["RACCONTAMI_LIBRARY"].strip()) / "stories"
        # counted without opening the library, which a server may be using
        stories = sum(1 for _ in library.glob("*/story.json")) if library.is_dir() else 0
        rows.append((r.id, r.name or "(the first reader, no name)", str(stories),
                     time.strftime("%Y-%m-%d", time.localtime(r.created_at / 1000)) if r.created_at else ""))
    widths = [max(len(row[k]) for row in rows) for k in range(3)]
    for row in rows:
        print("  ".join([*(row[k].ljust(widths[k]) for k in range(3)), row[3]]).rstrip())


def _arguments() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m raccontami_sync.readers",
                                description="The readers of this server: each has a token, stories, positions, notes and groups of their own.")
    does = p.add_subparsers(dest="do", required=True, metavar="COMMAND")
    does.add_parser("list", help="every reader")
    add = does.add_parser("add", help="add a reader, and show how they connect")
    add.add_argument("name")
    rename = does.add_parser("rename", help="give a reader another name")
    rename.add_argument("reader", help=f"id or name; {PRIMARY} is the first reader")
    rename.add_argument("name")
    pair = does.add_parser("pair", help="what a reader types in the app, and the QR code")
    pair.add_argument("reader", nargs="?", help="id or name (the first reader without one)")
    rotate = does.add_parser("rotate", help="give a reader a new token; the old one stops working")
    rotate.add_argument("reader", help="id or name")
    remove = does.add_parser("remove", help="remove a reader: their token stops working")
    remove.add_argument("reader", help="id or name")
    remove.add_argument("--delete-data", action="store_true", help="also delete their library, positions, notes and groups")
    for shows in (add, pair, rotate):
        shows.add_argument("--port", type=int, help="the port the server listens on, when settings.txt does not say it")
    return p


def main(argv=None) -> int:
    args = _arguments().parse_args(argv)
    for out in (sys.stdout, sys.stderr):  # a name or the code must not stop the command where the console is not UTF-8
        if hasattr(out, "reconfigure"):
            out.reconfigure(errors="replace")
    from . import settings

    settings.load()  # before paths.py is imported, as serve.py does
    from .paths import DATA

    port = ["--port", str(args.port)] if getattr(args, "port", None) else []
    try:
        readers = Readers(DATA, primary_token(os.environ, DATA), log=lambda msg: print(msg, file=sys.stderr))
        if args.do == "list":
            _say_list(readers)
        elif args.do == "add":
            reader = readers.add(args.name)
            print(f"Added {reader.name} (id {reader.id}).")
            _say_pair(reader, DATA, os.environ, port)
        elif args.do == "pair":
            _say_pair(readers.get(PRIMARY) if args.reader is None else readers.find(args.reader), DATA, os.environ, port)
        elif args.do == "rename":
            reader = readers.rename(readers.find(args.reader).id, args.name)
            print(f"{reader.id} is now called {reader.name}." if reader.name else f"{reader.id} has no name now.")
        elif args.do == "rotate":
            reader = readers.rotate(readers.find(args.reader).id)
            print(f"{reader.name} has a new token: the old one no longer works.")
            _say_pair(reader, DATA, os.environ, port)
        else:
            reader = readers.find(args.reader)
            gone = readers.remove(reader.id, args.delete_data)
            print(f"Removed {reader.name}: their token no longer works.")
            if not gone:
                print(("Part of their data could not be deleted, it is in use: " if args.delete_data else "Their data is still in ")
                      + str(readers.folder(reader.id)))
    except (ReaderError, ValueError) as e:  # ValueError: a public address that does not fit
        print(e, file=sys.stderr)
        return 1
    except OSError as e:
        print(f"The readers of {DATA} could not be read or written: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
