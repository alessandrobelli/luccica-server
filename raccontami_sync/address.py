"""The addresses of this server: its page on this computer, and what a phone types.

A phone on the same Wi-Fi uses this computer's address on the network, which the server works out by
itself. From anywhere else (a rented computer, a domain name, Tailscale) it cannot know the address:
RACCONTAMI_PUBLIC_URL in settings.txt says it, and is then shown everywhere instead.

Only the standard library: also used by the readers' command line (readers.py), with the server stopped.
"""

from __future__ import annotations

import os
import re
import sys

from . import pairing

PUBLIC = "RACCONTAMI_PUBLIC_URL"
_PARTS = re.compile(r"^(https?)://([A-Za-z0-9](?:[A-Za-z0-9.\-]*[A-Za-z0-9])?)(?::(\d{1,5}))?\Z", re.I | re.ASCII)
MAX = 200  # characters: the app takes no longer address from a pairing code


def own_port(argv=None, env=None) -> int:
    """The port this server listens on: asked of what started it, since the app itself is not told."""
    argv, env = sys.argv if argv is None else argv, os.environ if env is None else env
    for i, arg in enumerate(argv):
        if arg == "--port" and i + 1 < len(argv) and argv[i + 1].isdigit():
            return int(argv[i + 1])
        if arg.startswith("--port=") and arg[7:].isdigit():
            return int(arg[7:])
    value = env.get("RACCONTAMI_PORT", "")
    return int(value) if value.isdigit() else 8765


def own_url(argv=None, env=None) -> str:
    """This server's page on this computer: https when serve.py started it with the encrypted link."""
    env = os.environ if env is None else env
    scheme = "https" if env.get("RACCONTAMI_TLS_CODE") else "http"
    return f"{scheme}://localhost:{own_port(argv, env)}/"


def languages_url(page: str) -> str:
    """The part of the server's page where languages are added and removed (page.html opens it by this name)."""
    return page + "#languages"


def lan_address() -> str | None:
    """This computer's address on the network it reaches others through: what a phone on the same
    Wi-Fi types. Nothing is sent: the system is only asked which address it would use."""
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # an address reserved for examples (RFC 5737)
            return s.getsockname()[0]
    except OSError:
        return None


def public_url(env=None) -> str | None:
    """RACCONTAMI_PUBLIC_URL without a slash at its end, or None when it is not set. ValueError, in plain words, when a
    phone could not use it: the same addresses as in a pairing code (pairing.py), so no path and no IPv6."""
    env = os.environ if env is None else env
    given = (env.get(PUBLIC) or "").strip().rstrip("/")
    if not given:
        return None
    m = _PARTS.match(given)
    if not m or len(given) > MAX or ".." in m[2] or (m[3] and not 0 < int(m[3]) < 65536):
        raise ValueError(f"{PUBLIC}={given!r}: write https:// or http://, the server's name or address, and the port if there is "
                         "one, such as https://books.example.com or https://203.0.113.10:8765")
    return f"{m[1].lower()}://{m[2].lower()}" + (f":{int(m[3])}" if m[3] else "")


def phone_url(argv=None, env=None) -> str | None:
    """What a phone types: the public address when one is set, else this computer's on its network; None without either."""
    public = public_url(env)
    if public:
        return public
    lan = lan_address()
    return own_url(argv, env).replace("localhost", lan).rstrip("/") if lan else None


def warning(env=None) -> str | None:
    """What is wrong with the public address as the server is set up now, for the person who runs it; None when nothing is."""
    env = os.environ if env is None else env
    public = public_url(env)
    if public is None or not public.startswith("http://"):
        return None
    if env.get("RACCONTAMI_TLS_CODE"):
        return (f"{PUBLIC} starts with http://, but this server only answers to https://. Write https:// there, or "
                "set RACCONTAMI_TLS=0.")
    return (f"{PUBLIC} starts with http://: on the internet anybody on the way can read the token and the books. Use "
            "https:// there.")


def pair(url: str | None, token: str | None, env=None) -> str | None:
    """The pairing code's text for this server (pairing.py), or None when a phone could not use one: also behind a proxy
    that does the encryption (https:// outside, RACCONTAMI_TLS=0 here), which needs no code of ours to be trusted."""
    env = os.environ if env is None else env
    if url and url.startswith("http://") and env.get("RACCONTAMI_TLS_CODE"):
        return None  # the address says plain, the server speaks encrypted: the phone would get no answer
    return pairing.payload(url, token, env.get("RACCONTAMI_TLS_PIN"))
