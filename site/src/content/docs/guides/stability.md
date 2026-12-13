---
title: What stays stable
description: Which parts of the API you can rely on, and how the server changes.
---

The Raccontami app is the server's first client, and readers keep old versions of it for a long
time. The server is changed so that those keep working, and the same care covers your app.

## Stable

Every route in the [API reference](/raccontami-server/reference/) except those tagged **Server
page**: connecting, syncing, narrating, jobs, reading positions and phone models. Their routes,
fields and meanings stay. What changes is added:

- **New fields** in answers. Ignore the fields you do not know.
- **New optional fields** in requests. Leaving them out keeps the old behaviour.
- **New values**, such as a new job `state`. Treat one you do not know as the nearest you do
  (a new state as waiting).

There is no version handshake: your app does not send its version, and needs nothing from the
server's (`version` in `/v1/hello` and `/v1/health` is for showing). To use a newer feature, check
for the field that brings it, such as `voices` in `/v1/health`.

## Not stable

The routes tagged **Server page** (the list of all jobs, hold and continue, the graphics card share,
languages) are for the page the server shows in a browser. They may change with any version.

## The spec

The [reference](/raccontami-server/reference/) is made from the server's own OpenAPI description:
[`docs/openapi.json`](https://github.com/alessandrobelli/raccontami-server/blob/main/docs/openapi.json)
in the repository, which you can feed to a code generator. A running server serves the same at
`/openapi.json`, for its version.

## Changing the server

When you change a route, keep the rules above, then run `python tools/export_openapi.py` with the
server's Python environment and commit `docs/openapi.json`; `tests/test_openapi.py` fails until you
do. [`docs/api.md`](https://github.com/alessandrobelli/raccontami-server/blob/main/docs/api.md)
holds the notes about what older versions of the Raccontami app expect.
