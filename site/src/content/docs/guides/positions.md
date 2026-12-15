---
title: Reading positions
description: Where a reader stopped, so another device continues there.
---

For each book, the server keeps the word a reader last reached. It is a token index, not a time in the
audio, so it works with an audiobook, a narration or no audio at all.

## The book's key

Your app names the book with a **key**: 16 to 64 lower-case hex digits, the same on every device. A hash of
the text is a good one; the Raccontami app uses the first 32 hex digits of the SHA-256 of the text it keeps.
Another app that prepares the text its own way gets another key, so positions are shared only between
copies of your app.

## Saying where the reader is

```http
PUT /v1/positions/<key>
{"token": 1234, "at": 1765650000000, "device": "pixel-8-a1b2", "name": "Anna's phone"}
```

| Field | Meaning |
|---|---|
| `token` | The token index the reader is at. |
| `at` | When they were there, in milliseconds since 1970: the time of reading, not of sending. A time ahead of the server's clock is kept as the server's time. |
| `device` | An id of the device, up to 60 characters. |
| `name` | Optional, up to 60 characters, to show on other devices. |

The server keeps the newest `at` and always answers with the newest position it knows. Compare `device`
with your own to see whose it is.

## Asking where the reader is

- `GET /v1/positions/<key>`: the newest position. `404` means none yet, which is not an error to show.
  `places` lists the last place of each device, newest first, at most 10.
- `GET /v1/positions`: every book at once:

```json
{"books": {"<key>": {"token": 1234, "at": 1765650000000, "device": "pixel-8-a1b2", "name": "Anna's phone",
                     "places": [{"token": 1234, "at": 1765650000000, "device": "pixel-8-a1b2", "name": "Anna's phone"}]}}}
```

The list and `places` came after server 0.5.0. The server keeps the 2,000 most recently read books.
