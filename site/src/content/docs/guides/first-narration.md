---
title: A first narration
description: A Python script that connects to a server, narrates a text and saves the audio with its sync file.
---

This script uses only Python's standard library (3.9 or newer). It connects to a server, checks its
certificate with the reader, sends a text to narrate, waits, and saves the audio and the
[sync file](/raccontami-server/guides/sync-file/). Put the server's address and token at the top,
then run `python narrate.py story.txt`.

```python
"""Narrates a text file with a Raccontami server: narration.m4a and narration.json."""

import contextlib
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import sys
import time

HOST, PORT = "192.168.1.20", 8765  # the address in the server's window
TOKEN = "<the token in the server's window>"
LANG = "en"


def unchecked_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # the server's own certificate: its pin is checked instead
    return context


def presented_pin(host: str, port: int) -> str:
    with socket.create_connection((host, port), timeout=5) as raw:
        with unchecked_context().wrap_socket(raw) as tls:
            return hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()


def code(pin: str) -> str:
    digits = f"{int(pin[:16], 16):020d}"
    return " ".join(digits[i:i + 4] for i in range(0, 20, 4))


def detail(data: bytes) -> str:
    """The sentence of an error answer: {"detail": ...}, or the start of a body that is not JSON."""
    try:
        return json.loads(data)["detail"]
    except (ValueError, KeyError, TypeError):
        return data[:200].decode("utf-8", "replace")


class Server:
    def __init__(self, host: str, port: int, pin: str, token: str):
        self.host, self.port, self.pin, self.token = host, port, pin, token

    def request(self, method: str, path: str, body=None) -> bytes:
        with self._send(method, path, body) as answer:
            return answer.read()

    def json(self, method: str, path: str, body=None):
        return json.loads(self.request(method, path, body))

    def download(self, path: str, file: str) -> None:
        """Saves an answer to [file] as it arrives: a narration can be hundreds of MB."""
        with self._send("GET", path) as answer, open(file, "wb") as out:
            shutil.copyfileobj(answer, out, 1 << 20)

    @contextlib.contextmanager
    def _send(self, method: str, path: str, body=None):
        conn = http.client.HTTPSConnection(self.host, self.port, context=unchecked_context(), timeout=60)
        try:
            conn.connect()
            # before anything is sent: the token goes only to the server whose code was confirmed
            if hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest() != self.pin:
                raise ConnectionError("this is not the server whose code was confirmed")
            headers = {"Authorization": f"Bearer {self.token}"}
            if body is not None:
                body = json.dumps(body).encode()
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=body, headers=headers)
            answer = conn.getresponse()
            if answer.status != 200:
                raise RuntimeError(f"{answer.status}: {detail(answer.read())}")
            yield answer
        finally:
            conn.close()


def split_book(raw: str) -> tuple[list[str], list[int]]:
    """Tokens and the first token of each paragraph, split the way the Raccontami app does."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    tokens, paragraphs = [], []
    for block in re.split(r"\n\s*\n", text):
        words = block.split()
        if words:
            paragraphs.append(len(tokens))
            tokens += words
    return tokens, paragraphs


def main(path: str) -> None:
    pin = presented_pin(HOST, PORT)
    print("The server's code:", code(pin))
    if input("Is it the Code in the server's window? (y/n) ").strip().lower() != "y":
        sys.exit("Not the reader's server: stopped before sending anything.")
    server = Server(HOST, PORT, pin, TOKEN)

    health = server.json("GET", "/v1/health")
    print(f"Connected to {health['name']} ({health['gpu']})")
    if LANG not in health["narration"]:
        sys.exit(f"This server has no voice for {LANG}: it narrates {', '.join(health['narration']) or 'nothing'}.")

    with open(path, encoding="utf-8") as f:
        tokens, paragraphs = split_book(f.read())
    job = server.json("POST", "/v1/narrations", {"lang": LANG, "tokens": tokens, "paragraphs": paragraphs,
                                                 "title": os.path.basename(path), "device": "narrate.py"})
    while job["state"] not in ("done", "failed"):
        eta = f", about {job['etaSeconds'] // 60} min left" if job.get("etaSeconds") else ""
        print(f"{job['state']}: {job['progress']:.0%}{eta}")
        time.sleep(5)
        job = server.json("GET", f"/v1/jobs/{job['id']}")
    if job["state"] == "failed":
        sys.exit(job["error"])

    server.download(f"/v1/jobs/{job['id']}/audio", "narration.m4a")
    sync = server.json("GET", f"/v1/jobs/{job['id']}/result")
    with open("narration.json", "w", encoding="utf-8") as f:
        json.dump(sync, f, ensure_ascii=False)
    print("Saved narration.m4a and narration.json. The first words:")
    for first, last, start, end in sync["units"][:8]:
        print(f"{start:7.2f} s  {' '.join(tokens[int(first):int(last) + 1])}")


if __name__ == "__main__":
    main(sys.argv[1])
```

Running it twice with the same text gives the same job: the second run finds it done and only
downloads it.

## Next steps

- **Listen before the end.** For a long text, download the latest part while the job runs: see
  [Listening before the end](/raccontami-server/guides/jobs/#listening-before-the-end).
- **Sync an audiobook instead.** `POST /v1/jobs` takes the audio file and the tokens as a multipart
  form; the rest is the same. See [Jobs](/raccontami-server/guides/jobs/).
- **Keep the pin.** A real app asks for the code once, when the reader adds the server, and saves
  the pin with the address and the token.
