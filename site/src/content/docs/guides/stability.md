---
title: What stays stable
description: Which parts of the API you can rely on, and how the server changes.
---

Readers keep old versions of their apps, so the API only grows.

**Stable:** every route in the [API reference](/luccica-server/reference/) except those tagged **Server
page**, which belong to the server's own page and may change with any version.

What can be added, and what to do:

- **Fields in answers:** ignore the ones you do not know.
- **Optional fields in requests:** leaving them out keeps the old behaviour.
- **Values**, such as a job `state`: treat a new one as the nearest you know (a new state as waiting).

**The one exception:** the `format` of a [sync file](/luccica-server/guides/sync-file/). Servers from 0.7.0
write `luccica-sync`; before, it was `raccontami-sync`, and sync files made then keep that tag. Accept both in
your app. One that takes only the old tag refuses every new sync file.

There is no version handshake. To use a newer feature, check for the field that brings it, such as `voices`
in `/v1/health`, not for `version`. For features without a field of their own (`libraryCode`, `syncSilent`,
`notes`, `groups`, `libraryPictures`, `voiceChoice`, `multiUser`), check `capabilities` in `/v1/health`.

## The spec

The reference is made from
[`docs/openapi.json`](https://github.com/alessandrobelli/luccica-server/blob/main/docs/openapi.json),
which you can feed to a code generator. A running server serves its own at `/openapi.json`.

## Changing the server

After changing a route, run `python tools/export_openapi.py` with the server's Python environment and commit
`docs/openapi.json`; `tests/test_openapi.py` fails until you do. What older versions of the Lùccica app
expect is in [`docs/api.md`](https://github.com/alessandrobelli/luccica-server/blob/main/docs/api.md).
