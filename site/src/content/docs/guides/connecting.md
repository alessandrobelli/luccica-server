---
title: Connecting
description: The server's address, its certificate and token, and the errors it answers with.
---

## The address

The server listens on every network of its computer, on port **8765**. When another program already
uses that port, the Windows setup picks the next free one; a reader can also choose another with
`RACCONTAMI_PORT`. The reader sees the address in the server's window, such as
`https://192.168.1.20:8765`.

The server speaks **HTTPS** with a certificate it made itself. A server started with
`RACCONTAMI_TLS=0` speaks plain HTTP on the same port instead, which readers are told to use only on a
network they trust or behind their own encrypted proxy. Expect HTTPS.

## Finding the server

`GET /v1/hello` needs no token and says only that this is a Raccontami server:

```json
{"app": "raccontami", "name": "Studio PC", "version": "0.5.0"}
```

The Raccontami app's **Search local network** asks every address of the phone's own private /24
networks (`10.x`, `172.16–31.x`, `192.168.x`) on port 8765, 64 addresses at a time with a timeout
under a second; only when nothing answers does it try ports 8766 to 8770. A server counts when
`/v1/hello` answers `200` with `"app": "raccontami"`.

Asking `/v1/hello` over HTTPS means accepting a certificate you have not checked yet. That is fine
for this one question, which carries no token. Keep the certificate you were shown, and check it
before anything else is sent (below).

## The certificate

The certificate is the server's own, so no public authority vouches for it; its name is
`raccontami.local`, not the address you connect to. Instead of checking it the usual way, your app
**pins** it:

1. Connect once without checking it, and take the certificate the server presents.
2. Its **pin** is the SHA-256 of the certificate in DER form (the bytes of the handshake), in
   lower-case hex.
3. Show the reader its **code**: the first 16 hex digits of the pin (64 bits) written as one decimal
   number of 20 digits, with leading zeros, in groups of four.
4. The reader compares it with the **Code** in the server's window. The same: save the pin.
   Different: something between the two is pretending to be the server; stop.
5. From then on, accept a connection only when the certificate's pin is the saved one, and check it
   **before** sending the token.

In Python:

```python
import hashlib
import socket
import ssl


def presented_pin(host: str, port: int) -> str:
    """The SHA-256 of the certificate the server presents, in hex, not checked."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # the pin is checked instead
    with socket.create_connection((host, port), timeout=5) as raw:
        with context.wrap_socket(raw) as tls:
            return hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()


def code(pin: str) -> str:
    """What the reader compares with the server's window: 20 digits in groups of four."""
    digits = f"{int(pin[:16], 16):020d}"
    return " ".join(digits[i:i + 4] for i in range(0, 20, 4))
```

The certificate lasts for years. It changes only when it is deleted from the server's data folder
(`tls-cert.pem`); the pin then no longer matches, and the reader has to compare the new code.

Most HTTP libraries can pin a certificate this way. Libraries that pin a public key instead (such
as OkHttp's `CertificatePinner`) need a custom trust check, because the server's code is the hash of
the whole certificate.

## The token

The token is the server's password. The reader copies it from the server's window into your app.
Send it with every request except `/v1/hello`:

```http
Authorization: Bearer <token>
```

A missing or wrong token is `401` with `{"detail": "bad token"}`, before anything of the request's
body is read. Keep the token as you would keep a password: anyone with it can use the server.

`GET /v1/health` is the check to run when the reader saves the address and the token. It answers
with the server's name, its graphics card, the languages it syncs and narrates, and the voices it has.

## A client in a few lines

Python's standard library is enough. This class checks the pin on every connection before it sends
the token:

```python
import hashlib
import http.client
import json
import ssl


def detail(data: bytes) -> str:
    """The sentence of an error answer: {"detail": ...}, or the start of a body that is not JSON."""
    try:
        return json.loads(data)["detail"]
    except (ValueError, KeyError, TypeError):
        return data[:200].decode("utf-8", "replace")


class Server:
    def __init__(self, host: str, port: int, pin: str, token: str):
        self.host, self.port, self.pin, self.token = host, port, pin, token

    def _connect(self) -> http.client.HTTPSConnection:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # the pin is checked instead, below
        conn = http.client.HTTPSConnection(self.host, self.port, context=context, timeout=60)
        conn.connect()
        if hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest() != self.pin:
            conn.close()
            raise ConnectionError("this is not the server whose code the reader confirmed")
        return conn

    def request(self, method: str, path: str, body=None) -> bytes:
        conn = self._connect()
        headers = {"Authorization": f"Bearer {self.token}"}
        if body is not None:
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        answer = conn.getresponse()
        data = answer.read()
        conn.close()
        if answer.status != 200:
            raise RuntimeError(f"{answer.status}: {detail(data)}")
        return data

    def json(self, method: str, path: str, body=None):
        return json.loads(self.request(method, path, body))


server = Server("192.168.1.20", 8765, pin="<the pin you saved>", token="<the token>")
print(server.json("GET", "/v1/health"))
```

## Errors

Every error is JSON with one field, `detail`:

```json
{"detail": "This server syncs Turkish but has no voice to read it aloud yet. The story can be synced with an audiobook instead."}
```

The detail is a sentence written to be shown to the reader as it is, without technical terms.

| Status | When |
|---|---|
| `400` | The request does not fit (the detail says how), or the server does not have the language. |
| `401` | The token is missing or wrong. |
| `404` | Unknown job, part or file; `GET /v1/positions/…` when the server has no position for the book yet. |
| `409` | Not now: a job that is not done yet, or a running sync asked to stop. |
| `413` | The request is too large: 4 GB for an audiobook, 64 MB for anything else. |
| `422` | The body is not JSON, or a number in the address is not a number. |

## Web pages cannot call it

The server sends no CORS headers, and a browser would not accept its certificate without a warning.
Build a native app, a desktop program or a script, not a web page served from elsewhere.
