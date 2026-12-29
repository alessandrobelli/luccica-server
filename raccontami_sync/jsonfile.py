"""Small JSON files that record a job's state (status.json, release.json).

They are read again when the server starts, so a file cut short by a power cut
must never stop the server: writes go to a temporary file that is then renamed,
and a file that cannot be read counts as missing.
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path


def write_json(path: Path, data, private: bool = False) -> None:
    """Replaces [path] in one step: the old content stays until the new one is complete. [private]: see write_text."""
    write_text(path, json.dumps(data, ensure_ascii=False), private)


def write_text(path: Path, text: str, private: bool = False) -> None:
    """The same for a text. The temporary file has a name of its own, so two writers never share one. [private]: it
    holds tokens, so only its owner may read it, from its first byte on (on Windows the folder's own rights apply)."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{secrets.token_hex(4)}.tmp")
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if private else 0o666), "w", encoding="utf-8") as f:
            if private:
                give_to_owner(tmp, f.fileno())
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass  # why it was not written says more
        raise


def give_to_owner(file: Path, fd: int | None = None) -> None:
    """Made by root (sudo readers.sh), a file only its owner may read or write would be closed to the server, which
    runs as somebody else: it goes to whoever the folder belongs to. Nothing to do for anybody else, or on Windows."""
    if os.name != "nt" and os.geteuid() == 0:
        try:
            folder = file.parent.stat()
            if fd is not None:
                os.fchown(fd, folder.st_uid, folder.st_gid)
            else:
                os.chown(file, folder.st_uid, folder.st_gid)
        except OSError:
            pass  # a container whose root may not: the server runs as the same one there


def read_json(path: Path):
    """The file's content, or None when it is missing, empty or damaged."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
