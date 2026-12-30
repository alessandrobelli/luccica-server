"""Checks a request before any of its body is read.

FastAPI reads the whole body (an audiobook upload, or the text of a book) before it
runs a route's dependencies, so a token check done there comes only after the last
byte: anyone who could reach the port could fill the disk or the memory without a
token. This sits in front and answers first:

  401  the token is missing or nobody's (every path except the open ones)
  413  the body is larger than the path allows, by its Content-Length or, for a body
       sent without one, as soon as more than that has arrived
  429  this address has sent many different wrong tokens: guessing one stays hopeless also
       when somebody chose a short one (Guesses)

And every answer that passes here gets the headers that keep a browser from guessing its kind,
telling other sites about it, or keeping a copy.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import secrets
import time
from collections import OrderedDict


class _TooLarge(Exception):
    pass


TOO_MANY = "Too many different wrong tokens came from this address. Wait a minute, then try again."


async def _reply(send, status: int, detail: str, *headers: tuple[bytes, bytes]) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(_careful({"type": "http.response.start", "status": status,
                         "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *headers]}))
    await send({"type": "http.response.body", "body": body})


def _careful(start: dict) -> dict:
    """The start of an answer with the headers every one has. One that says itself how it may be kept is left so. A file
    that is sent in ranges may be kept by the one who asked, if they ask again whether it is still the same; the rest
    (tokens, notes, where somebody is in a book) is never kept."""
    headers = list(start.get("headers", []))
    names = {name.lower() for name, _ in headers}
    if b"cache-control" not in names:
        headers.append((b"cache-control", b"private, no-cache" if b"accept-ranges" in names else b"no-store"))
    for name, value in ((b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")):
        if name not in names:
            headers.append((name, value))
    return {**start, "headers": headers}


class Guesses:
    """Slows down whoever tries tokens. Each address may be wrong [burst] times, and once more every [every] seconds;
    past that it is not told whether a token is right. What a real app does never counts: no token at all, or the same
    old one again and again. And a token that was right from this address goes on working there: behind a proxy
    everybody may have one address, and a stranger must not lock the readers out.

    Used by the server's loop only, so without a lock. It remembers [most] addresses at most."""

    def __init__(self, burst: int = 30, every: float = 2.0, most: int = 2000, clock=time.monotonic, log=lambda msg: None):
        self.burst, self.every, self.most, self.clock, self.log = burst, every, most, clock, log
        self._wrong: OrderedDict[str, dict] = OrderedDict()  # address -> {"left", "at", "last", "told"}, the last used last
        self._right: OrderedDict[tuple[str, bytes], None] = OrderedDict()

    def allows(self, address: str, given: bytes, right: bool) -> bool:
        """Notes a token that came from [address], and says whether the answer may tell if it is right."""
        mark = hashlib.sha256(given).digest()
        seen, now = self._wrong.get(address), self.clock()
        if seen is not None:
            seen["left"] = min(float(self.burst), seen["left"] + (now - seen["at"]) / self.every)
            seen["at"] = now
        blocked = seen is not None and seen["left"] < 1
        if right:
            if blocked and (address, mark) not in self._right:
                return False
            self._right[address, mark] = None
            self._right.move_to_end((address, mark))
            if len(self._right) > self.most:
                self._right.popitem(last=False)
            return True
        if blocked:
            if now - seen["told"] > 3600:
                seen["told"] = now
                self.log(f"many wrong tokens came from {address}: it has to wait between one try and the next")
            return False
        if seen is None:
            self._forget(now)
            seen = self._wrong[address] = {"left": float(self.burst), "at": now, "last": (), "told": float("-inf")}
        self._wrong.move_to_end(address)
        if mark not in seen["last"]:
            seen["left"] -= 1
            seen["last"] = (*seen["last"], mark)[-16:]  # several old devices in one house
        return True

    def _forget(self, now: float) -> None:
        """Makes room for one more: those that could be wrong [burst] times again by now, and the oldest of too many."""
        while self._wrong:
            oldest = next(iter(self._wrong.values()))
            if len(self._wrong) < self.most and now - oldest["at"] < self.burst * self.every:
                return
            self._wrong.popitem(last=False)


def _address(scope) -> str:
    """Who is asking, as the server saw it: the address at the other end. What a request says of itself (X-Forwarded-For)
    is not looked at; uvicorn does, for a proxy on this computer only. An IPv6 user has a whole /64 of addresses."""
    host = (scope.get("client") or ("",))[0] or ""
    if ":" in host:
        try:
            ip = ipaddress.IPv6Address(host.partition("%")[0])
        except ValueError:
            return host
        return str(ip.ipv4_mapped or ipaddress.IPv6Network((ip, 64), strict=False))
    return host


def _length(values: list[bytes]) -> int | None:
    """The size a request says it has; -1 for one that is no size, or two that differ."""
    if len(set(values)) > 1 or any(not v.isdigit() or len(v) > 18 for v in values):
        return -1
    return int(values[0]) if values else None


class Gate:
    """ASGI middleware. [open_paths] need no token; [limits] maps a path to its largest
    body in bytes (a path ending in "/" stands for everything under it), any other path
    gets [default_limit]. [token]: the only one there is, or a function that says whether an Authorization header
    (bytes) is somebody's: readers come and go while the server runs (readers.py). [guesses]: who has been wrong too often."""

    def __init__(self, app, token, open_paths: tuple[str, ...], default_limit: int, limits: dict[str, int],
                 guesses: Guesses | None = None):
        self.app = app
        # bytes, so a header with odd characters is simply a wrong token, not an error
        self.known = token if callable(token) else lambda given: secrets.compare_digest(given, f"Bearer {token}".encode())
        self.open_paths = open_paths
        self.default_limit = default_limit
        self.limits = limits
        self.guesses = guesses or Guesses()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] in self.open_paths:
            await self.app(scope, receive, lambda m: send(_careful(m) if m["type"] == "http.response.start" else m))
            return
        headers: dict[bytes, list[bytes]] = {}
        for name, value in scope.get("headers", []):
            headers.setdefault(name.lower(), []).append(value)
        tokens = headers.get(b"authorization", [])
        given = tokens[0] if len(tokens) == 1 else b""  # of two, the app would read another one than this
        known = bool(given) and self.known(given)
        if given and not self.guesses.allows(_address(scope), given, known):
            await _reply(send, 429, TOO_MANY, (b"retry-after", str(max(1, round(self.guesses.every))).encode()))
            return
        if not known:
            await _reply(send, 401, "bad token")
            return
        path = scope["path"]
        under = next((size for start, size in self.limits.items() if start.endswith("/") and path.startswith(start)),
                     self.default_limit)
        limit = self.limits.get(path, under)
        declared = _length(headers.get(b"content-length", []))
        if declared is not None and not 0 <= declared <= limit:
            await _reply(send, 413, "too large")
            return

        seen = 0
        started = refused = False

        async def counted():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise _TooLarge()
            return message

        async def watched(message):
            nonlocal started, refused
            if seen > limit and not started:  # whoever read the body took the _TooLarge for a mistake in it (FastAPI's 400)
                if not refused:
                    refused = True
                    await _reply(send, 413, "too large")
                return
            if message["type"] == "http.response.start":
                started = True
                message = _careful(message)
            await send(message)

        try:
            await self.app(scope, counted, watched)
        except _TooLarge:
            if not started and not refused:
                await _reply(send, 413, "too large")
