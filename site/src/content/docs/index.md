---
title: Build an app for the Raccontami server
description: What the Raccontami server does, and what an app needs to work with it.
---

The Raccontami server runs on a reader's own computer, one with a graphics card. It does the heavy
work for the [Raccontami](https://github.com/alessandrobelli/raccontami-server) reading app, and it has
an HTTP API any app can use. It is open source under the Apache 2.0 licence.

## What it does

- **Syncs an audiobook to its text.** Your app sends the audio file and the book's words; the server
  listens to the audio and answers with a [sync file](/raccontami-server/guides/sync-file/): when
  each word is spoken. An app can then highlight each word as it is read.
- **Narrates a text.** Your app sends the words of a text; the server reads it aloud with a voice and
  answers with the audio and its sync file. Long books come in parts, so listening can start early.
- **Keeps reading positions.** Your app says which word the reader is at; another device asks for it
  and continues there.

## What your app needs

The server is on the reader's home network, not on the internet. Your app needs three things from
the reader, all shown in the server's window (or, for a server started without one, under
**Connect the phone** in the menu of its icon next to the clock):

1. **The address**, such as `https://192.168.1.20:8765`. Your app can also
   [search the network](/raccontami-server/guides/connecting/#finding-the-server) for it.
2. **The code** of the server's certificate, 20 digits in groups of four. The server makes its own
   certificate, so your app checks it by this code and then
   [pins it](/raccontami-server/guides/connecting/#the-certificate).
3. **The token**: the server's password, sent with every request as
   `Authorization: Bearer <token>`.

## Where to go next

- [Connecting](/raccontami-server/guides/connecting/): the address, the certificate, the token and errors.
- [A first narration](/raccontami-server/guides/first-narration/): a short Python script, from
  connecting to the finished audio.
- [Words and tokens](/raccontami-server/guides/words/): how to split a text so the sync file fits it.
- [What stays stable](/raccontami-server/guides/stability/): which routes and fields you can rely on.
- The [API reference](/raccontami-server/reference/): every route, with its requests and answers.

A running server also serves its own description at `/openapi.json`, for its version (with the token).

## Getting a server

The [README](https://github.com/alessandrobelli/raccontami-server#install) explains how to install
one on Windows, on Linux or in Docker. It needs a computer with an NVIDIA graphics card of 8 GB or
more.
