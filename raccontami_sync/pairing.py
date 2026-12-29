"""The pairing code: a QR code in the server's windows that the app scans instead of having the address, the token
and the certificate typed in (docs/api.md, "Pairing code").

Its text is one line:

    luccica://pair?v=1&a=https://192.168.1.20:8765&t=<token>&p=<pin>

v the version of this format, a the server's address, t the token, p the SHA-256 of the server's certificate (64
hex digits, lower case: what the app pins, see tls.py). Without the encrypted link the address is http:// and p is
left out. Values are percent-encoded. It is not an http address on purpose: a phone's own camera app would open
one in a browser, with the token in it.

The QR code holds the token, as the fields beside it do: whoever has a photo of the window can use the server.

segno draws the code (pure Python, BSD licence). An install updated without it (a git pull without the installer)
shows the fields only, as before.
"""

from __future__ import annotations

import re
from urllib.parse import quote

PREFIX = "luccica://pair?"
VERSION = 1
MAX_TOKEN = 128      # the server's own token is 32 characters; one set by RACCONTAMI_TOKEN may be longer
QUIET = 4            # light modules around the code, as the QR standard asks
NOTE = "Scan this with the app. Do not share a photo of this window: the code holds the token."

_ADDRESS = re.compile(r"^(https?)://[A-Za-z0-9.\-]+(?::\d{1,5})?$")
_PIN = re.compile(r"^[0-9a-f]{64}$")
_TOKEN = re.compile(r"^[\x21-\x7e]+$")  # printable ASCII; spaces inside are allowed below


def payload(url: str | None, token: str | None, pin: str | None) -> str | None:
    """The text of the code, or None when there is nothing to pair with: no address on the network, no token, or
    an encrypted server whose pin is not known."""
    if not url or not token:
        return None
    url = url.rstrip("/")
    m = _ADDRESS.match(url)
    if not m or len(token) > MAX_TOKEN or not _TOKEN.match(token.replace(" ", "!")):
        return None
    text = f"{PREFIX}v={VERSION}&a={quote(url, safe=':/')}&t={quote(token, safe='')}"
    if m[1] == "https":
        pin = (pin or "").lower()
        if not _PIN.match(pin):
            return None
        text += f"&p={pin}"
    return text


def modules(text: str) -> list[list[bool]] | None:
    """The code as rows of modules (True = dark), with the quiet zone; None without segno."""
    try:
        import segno
    except ImportError:
        return None
    qr = segno.make(text, error="m", micro=False)
    return [[bool(v) for v in row] for row in qr.matrix_iter(scale=1, border=QUIET)]


def terminal(text: str, colours: bool = True, encoding: str | None = "utf-8") -> str | None:
    """The code as lines of text for a terminal, two rows of modules a line; None without segno. [colours]: black on
    white whatever the terminal's own colours are. In an [encoding] without the half blocks, two characters a module."""
    rows = modules(text)
    if rows is None:
        return None
    try:
        "▀▄█".encode(encoding or "ascii")
    except (UnicodeEncodeError, LookupError):
        return "\n".join("".join("  " if dark else "##" for dark in row) for row in rows)
    if len(rows) % 2:
        rows = rows + [[False] * len(rows[0])]
    # the light modules are the ones drawn: without colours the usual dark terminal shows the code the right way round
    marks = {(False, False): "█", (False, True): "▀", (True, False): "▄", (True, True): " "}
    lines = ["".join(marks[pair] for pair in zip(top, bottom)) for top, bottom in zip(rows[::2], rows[1::2])]
    return "\n".join(f"\x1b[97;40m{line}\x1b[0m" for line in lines) if colours else "\n".join(lines)


def picture(parent, text: str, module: int):
    """A tkinter Canvas with the code, [module] pixels a module, dark on white whatever the window's colours; None
    without segno. Called on the window's own thread."""
    rows = modules(text)
    if rows is None:
        return None
    import tkinter as tk

    size = len(rows) * module
    canvas = tk.Canvas(parent, width=size, height=size, bg="#ffffff", highlightthickness=0, bd=0)
    for y, row in enumerate(rows):
        x = 0
        while x < len(row):  # one rectangle per run of dark modules: fewer items to draw
            if not row[x]:
                x += 1
                continue
            end = x
            while end < len(row) and row[end]:
                end += 1
            canvas.create_rectangle(x * module, y * module, end * module, (y + 1) * module, fill="#000000", width=0)
            x = end
    return canvas
