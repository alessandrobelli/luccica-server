---
title: Jobs
description: How a sync or a narration goes from sent to done, and how to follow it.
---

A sync and a narration are both **jobs**: sending one answers at once, the work goes on in the background
for minutes or hours, and your app asks how it is going.

## Sending

| To | Send |
|---|---|
| Sync an audiobook | `POST /v1/jobs`, a multipart form: `audio` (the file, up to 4 GB) and `meta` (`{"lang": "en", "tokens": [...]}`). Big file: [in pieces](#sending-an-audiobook-in-pieces) |
| Narrate a text | `POST /v1/narrations` with JSON: `{"lang": "en", "tokens": [...], "paragraphs": [...]}` |

`GET /v1/health` lists the languages: `languages` for a sync, `narration` for a narration. See
[Words and tokens](/luccica-server/guides/words/) for `tokens` and `paragraphs`.

Both answer with the job:

```json
{"id": "n3f1c...", "kind": "narrate", "state": "queued", "stage": "queued", "progress": 0.0,
 "etaSeconds": null, "error": null, "partial": null}
```

Sending the same thing again answers with the [same job](/luccica-server/guides/words/#a-jobs-id-comes-from-what-you-send),
or starts it again if it failed.

## Following

Ask `GET /v1/jobs/{id}` every 5 seconds or so.

| `state` | Meaning |
|---|---|
| `queued` | Waiting its turn. Syncs and narrations have a line each. |
| `running` | `stage` says what it is doing, `progress` goes from 0 to 1, `etaSeconds` is an estimate once there is one. |
| `held` | On hold until somebody continues it: who put it on hold, or the person who runs the server. |
| `done` | Finished: get the result. |
| `failed` | `error` says why, in a sentence for the reader. |

- Treat a state you do not know as waiting: new ones may come.
- A narration keeps its finished pieces when the server stops, and goes on from there later.
- `404`: the server no longer knows the job. Send it again, and show your own words: this `detail` names a
  button of the Lùccica app.

## Getting the result

Once `done` (before that, `409`):

- `GET /v1/jobs/{id}/result`: the [sync file](/luccica-server/guides/sync-file/).
- `GET /v1/jobs/{id}/audio`: a narration's audio (AAC in an `.m4a`, `audio/mp4`).

## Listening before the end

A long narration publishes the beginning of the book while it works. `partial` in the job names the latest
part:

```json
"partial": {"release": 2, "audioSeconds": 1200.0, "toToken": 5321}
```

Add `?part=2` to `/audio` and `/result`. Each part is the whole beginning of the book up to `toToken`, with
the timings of the finished narration, so you can swap in a newer one without the reader losing their
place. An older part may be gone (`404`): ask for the one `partial` names.

## Sending an audiobook in pieces

A send that stops goes on from where it stopped:

1. `POST /v1/uploads` with `{"size": <bytes>, "name": "book.m4b"}` → `{"id", "size", "received": 0}`. The
   name only tells the kind of audio.
2. `PUT /v1/uploads/{id}?offset=N` with the next bytes, up to 16 MB, starting at `N = received`. Each answer
   gives the new `received`. A piece that starts elsewhere is `409`.
3. After a lost connection, `GET /v1/uploads/{id}` gives `received`: carry on from there.
4. `POST /v1/uploads/{id}/job` with the same JSON as `meta` → the job, with the same id `POST /v1/jobs`
   would give.

`404` on an upload: it is unknown, or was deleted after a week unfinished. Start a new one. Older servers
answer `404` or `405` to `POST /v1/uploads`: use `POST /v1/jobs`.

## New text, same audio

When a book's text changed but its audiobook did not, `POST /v1/jobs/{id}/retext` with `{"lang", "tokens"}`,
where `{id}` is the earlier sync, answers with a new sync job. It reuses the audio and the transcript, so
it takes minutes. The very same words answer with job `{id}` itself.

Words that are in the text but not in the audiobook, such as a block of code, go in `silent`, a list of token
indexes, here and in `meta`: they get no time and are not reported as missing. It needs `syncSilent` in
`capabilities` of `GET /v1/health`; an older server ignores it.

On any answer but `200`, send the audiobook again the usual way:

- `404`: the server does not know job `{id}`, or is too old for this request (also `405`).
- `409`: that job is not transcribed yet, is a narration, or is in another language.

## Deleting

`DELETE /v1/jobs/{id}` deletes a job and its files. A running narration stops within seconds; a running sync
cannot be stopped (`409`) and ends by itself, usually within minutes.
