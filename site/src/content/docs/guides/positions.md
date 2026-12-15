---
title: Reading positions
description: Where a reader stopped, so another device continues there.
---

The server keeps, for each book, the word a reader last reached, so that a second phone or a tablet
continues where the first stopped. The position is a token index, not a time in the audio: it is
the same whether the reader listens to an audiobook, a narration or nothing.

## The book's key

The server does not need the book. Your app names it with a **key**: 16 to 64 lower-case hex
digits, the same on every device for the same book. A hash of the book's text is a good key: the
Raccontami app uses the first 32 hex digits of the SHA-256 of the text it keeps for the book. Devices
share a position only when they compute the same key, so count on sharing positions between copies of
your own app, not with another app that prepares the text its own way.

## Saying where the reader is

```http
PUT /v1/positions/<key>
{"token": 1234, "at": 1765650000000, "device": "pixel-8-a1b2", "name": "Anna's phone"}
```

- `token`: the token index the reader is at.
- `at`: when they were there, in milliseconds since 1970. Send the time of reading, not the time of
  sending: a position saved offline and sent later must not win over a newer one.
- `device`: an id of the device, up to 60 characters.
- `name`: optional, up to 60 characters, to show on other devices ("Continue from Anna's phone").

The server keeps the position only when it is newer (`at`) than the one it has. Either way it
answers with the newest position it knows, which may be another device's: compare `device` with
your own to tell. An `at` ahead of the server's clock is kept as the server's time, so that a device whose
clock is fast does not win over the others for hours.

## Asking where the reader is

`GET /v1/positions/<key>` answers with the newest position, or `404` when the server has none for
this book yet. A `404` here is normal, not an error to show.

Beside the newest position, the answer lists in `places` the last place of each device, newest first
(at most 10), so your app can offer "where the phone was" after a quick look on the tablet.

`GET /v1/positions` answers with every book at once, by key, for a screen that lists them:

```json
{"books": {"<key>": {"token": 1234, "at": 1765650000000, "device": "pixel-8-a1b2", "name": "Anna's phone",
                     "places": [{"token": 1234, "at": 1765650000000, "device": "pixel-8-a1b2", "name": "Anna's phone"}]}}}
```

The list and `places` came after server 0.5.0.

The server keeps the positions of the 2,000 most recently read books.
