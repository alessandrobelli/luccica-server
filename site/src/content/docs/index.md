---
title: Build an app for the Lùccica server
description: What the Lùccica server does, and what an app needs to work with it.
---

The Lùccica server runs on a reader's own computer, one with a graphics card, and has an HTTP API any
app can use. It is [open source](https://github.com/alessandrobelli/raccontami-server) (Apache 2.0).

| Your app sends | The server answers with |
|---|---|
| An audiobook and its words | A [sync file](/raccontami-server/guides/sync-file/): when each word is spoken |
| The words of a text | The text read aloud, and its sync file. Long books come in parts |
| The word the reader is at | The newest [position](/raccontami-server/guides/positions/), on any device |

## What your app needs

The server is on the reader's home network. Its window (or **Connect the phone**, in the menu of its icon
next to the clock) shows three things the reader gives your app:

1. **The address**, such as `https://192.168.1.20:8765`. Your app can also
   [search for it](/raccontami-server/guides/connecting/#finding-the-server).
2. **The code** of the server's own certificate, which your app checks and then
   [pins](/raccontami-server/guides/connecting/#the-certificate).
3. **The token**, sent with every request: `Authorization: Bearer <token>`.

From server 0.7.0 the same windows also show a QR code, the
[pairing code](/raccontami-server/guides/connecting/#the-pairing-code). It holds the address, the token and the
certificate's pin. In the Lùccica app (0.5.0 or later) the reader taps **Settings → Server → Scan the code**; your
app can scan it too, so the reader types nothing. Typing the three values still works.

## Start

1. [Get a server](https://github.com/alessandrobelli/raccontami-server#install): it needs an NVIDIA
   graphics card of 8 GB or more.
2. Run [A first narration](/raccontami-server/guides/first-narration/), a Python script that goes from
   connecting to the finished audio.
3. Look up routes in the [API reference](/raccontami-server/reference/). A running server also serves its
   own at `/openapi.json` (with the token).
