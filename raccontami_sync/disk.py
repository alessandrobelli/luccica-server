"""A drive that is full, in one place for everything that writes the phone's files (uploads.py, library.py)."""

from __future__ import annotations

import errno
import shutil
from contextlib import contextmanager
from pathlib import Path

# no "connection", "network", "refused" or "timeout": app 0.1.5 takes those for a server it cannot reach
DISK_FULL = "The server's disk is full. Free space on its drive, then try again."

# Windows can name a full drive by its own numbers: Python turns ERROR_DISK_FULL (112) into ENOSPC, but not
# ERROR_HANDLE_DISK_FULL (39), which it leaves as EINVAL
_WINDOWS_FULL = (112, 39)


@contextmanager
def full_as(error):
    """Raises error(507, DISK_FULL) when the drive fills up in it. Any other OSError goes on as it is."""
    try:
        yield
    except OSError as e:
        if e.errno == errno.ENOSPC or getattr(e, "winerror", None) in _WINDOWS_FULL:
            raise error(507, DISK_FULL) from e
        raise


def free_bytes(folder: Path) -> int | None:
    """The free space on [folder]'s drive; None when it cannot be asked."""
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return None
