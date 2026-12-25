---
title: Connecting
description: The server's address, its certificate and token, and the errors it answers with.
---

[A first narration](/luccica-server/guides/first-narration/) has a Python client that does all of this.

## The address

The server speaks **HTTPS** on port **8765**, with a certificate it made itself. The port can differ: the
Windows setup picks the next free one, and a reader can set `RACCONTAMI_PORT`. A server started with
`RACCONTAMI_TLS=0` speaks plain HTTP on the same port.

## Finding the server

`GET /v1/hello` needs no token:

```json
{"app": "raccontami", "name": "Studio PC", "version": "0.5.0"}
```

A server counts when this answers `200` with `"app": "raccontami"` (the app's name before it was renamed; it stays). The Lùccica app asks every address
of the phone's own private /24 networks on port 8765, 64 at a time with a timeout under a second, then
ports 8766 to 8770 if nothing answers.

This one question may go over a certificate you have not checked yet. Check it before sending anything else.

## The certificate

No public authority vouches for the certificate, and its name is `raccontami.local`, not the address (the
name is from before the rename, and it stays). Your app **pins** it instead:

1. Connect once without checking, and take the certificate the server presents.
2. Its **pin** is the SHA-256 of the whole certificate in DER form, in lower-case hex.
3. Its **code** is the first 16 hex digits of the pin as one decimal number of 20 digits, with leading
   zeros, in groups of four: `0458 4939 0331 2265 6608`.
4. The reader compares it with the **Code** in the server's window. The same: save the pin. Different:
   stop, something is pretending to be the server.
5. From then on, check the pin on every connection, **before** sending the token.

The certificate lasts for years. If it was deleted on the server, the pin no longer matches and the reader
compares the new code.

Libraries that pin a public key (such as OkHttp's `CertificatePinner`) need a custom trust check.

## The token

```http
Authorization: Bearer <token>
```

Send it with every request except `/v1/hello`. It is a password: anyone with it can use the server.

To check the address and the token, call `GET /v1/health`. It answers with the server's name, its graphics
card, its languages and its voices.

## The pairing code

From version 0.7.0, the server's window and its **Connect the phone** window show a QR code. It carries the
address, the token and, with HTTPS, the certificate's pin, in one line of text:

```
luccica://pair?v=1&a=https://192.168.1.20:8765&t=<token>&p=<pin>
```

In the Lùccica app (0.5.0 or later) the reader opens **Settings → Server** and taps **Scan the code**. Your app
can read the same code:

- Take only a text of exactly this form, and never log it: it holds the token.
- A pin from the code is checked like a pin the reader confirmed. There is no 20-digit code to compare, because
  the pin came from the server's own screen.
- A server started with `RACCONTAMI_TLS=0` gives an `http://` address and no `p`.

An older server shows no code, so keep the three fields: typing the values still works. The exact format is in
[`docs/api.md`, "Pairing code"](https://github.com/alessandrobelli/luccica-server/blob/main/docs/api.md#pairing-code).

## Errors

Every error is JSON with one field, a sentence to show the reader as it is:

```json
{"detail": "This server syncs Turkish but has no voice to read it aloud yet. The story can be synced with an audiobook instead."}
```

| Status | When |
|---|---|
| `400` | The request does not fit, or the server does not have the language. |
| `401` | The token is missing or wrong. |
| `404` | Unknown job, part or file; or no position or notes for the book yet. |
| `409` | Not now: a job that is not done yet, or a running sync asked to stop. |
| `413` | Too large: over 4 GB for an audiobook, 16 MB for a book's notes, 64 MB for anything else. |
| `422` | The body is not JSON, or a number in the address is not a number. |
| `507` | The server's drive is full. |

## Web pages cannot call it

The server sends no CORS headers, and browsers warn about its certificate. Build a native app, a desktop
program or a script.
