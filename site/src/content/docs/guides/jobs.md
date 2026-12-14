---
title: Jobs
description: How a sync or a narration goes from sent to done, and how to follow it.
---

A sync and a narration are both **jobs**. Sending one answers at once with the job; the work goes
on in the background, for minutes or hours. Your app follows it with `GET /v1/jobs/{id}`.

## Sending

- **Sync an audiobook:** `POST /v1/jobs`, a multipart form with `audio` (the file) and `meta` (a
  JSON text: `{"lang": "en", "tokens": [...]}`). Up to 4 GB. For a big file, prefer
  [sending in pieces](#sending-an-audiobook-in-pieces).
- **Narrate a text:** `POST /v1/narrations` with JSON: `{"lang": "en", "tokens": [...], "paragraphs": [...]}`.

Use a language the server has: `languages` in `GET /v1/health` for a sync, `narration` for a
narration. Any other is `400` with a sentence to show the reader.

Both answer with the job:

```json
{"id": "n3f1c...", "kind": "narrate", "state": "queued", "stage": "queued", "progress": 0.0,
 "etaSeconds": null, "error": null, "partial": null}
```

The id is a hash of what you sent, so sending the same thing again answers with the same job (see
[Words and tokens](/raccontami-server/guides/words/#a-jobs-id-comes-from-what-you-send)). After a
failure, sending it again starts it again.

## Sending an audiobook in pieces

An audiobook can be gigabytes, and a phone loses its connection. Sent in pieces, a send that stops
goes on from where it stopped instead of starting over:

1. `POST /v1/uploads` with JSON `{"size": <bytes>, "name": "book.m4b"}`. The answer is
   `{"id", "size", "received": 0}`. The name only tells the server what kind of audio it is. A file
   larger than the server takes is `413`.
2. `PUT /v1/uploads/{id}?offset=N` with the next bytes as the body, up to 16 MB at a time, starting
   at `N = received`. Each answer gives the new `received`.
3. After a lost connection, `GET /v1/uploads/{id}` says how much arrived: carry on from `received`.
   A piece that does not start there is `409`.
4. Once every byte is there, `POST /v1/uploads/{id}/job` with the same JSON as `meta` above. It
   answers with the job, exactly as `POST /v1/jobs` would, with the same id for the same book. The
   upload is then gone.

`404` on an upload means the server does not know it (an unfinished upload is deleted after a week):
start a new one. A server older than this answers `404` or `405` to `POST /v1/uploads`: send with
`POST /v1/jobs` instead.

## Following

Ask `GET /v1/jobs/{id}` every few seconds; the Raccontami app asks every 5.

| `state` | Meaning |
|---|---|
| `queued` | Waiting its turn. Syncs and narrations have a line each. |
| `running` | Being worked on: `stage` says what it is doing, `progress` goes from 0 to 1, `etaSeconds` is an estimate once there is one. |
| `held` | The person at the server put it on hold. Nothing works on it until they continue it. |
| `done` | Finished: get the result. |
| `failed` | `error` says why, in a sentence for the reader. |

Treat a state you do not know as waiting: new ones may come.

A narration interrupted by a stop of the server, or of the computer, keeps every finished piece and
later goes on from there. Depending on how the server is started, it continues by itself or waits as
`held` until the person at the server continues it.

`404` for a job means the server no longer knows it: it was deleted there, or the server now uses
another data folder. Send it again. (The detail of this one speaks of the Raccontami app's Retry
button; show your own words.)

## Getting the result

- `GET /v1/jobs/{id}/result`: the [sync file](/raccontami-server/guides/sync-file/), once `done`.
- `GET /v1/jobs/{id}/audio`: for a narration, the audio (AAC in an `.m4a`, `audio/mp4`), once `done`.

Before that, both are `409`.

## New text, same audio

When the book's text changes and its audiobook does not (for example, the reader imported the PDF
again), there is no need to send the audio again.
`POST /v1/jobs/{id}/retext` with `{"lang", "tokens"}` (the same fields as `meta`), where `{id}` is
the earlier sync of that audiobook, answers with a new sync job. The server reuses the audio and the
transcript it already has and only matches and times the new words: minutes instead of a full sync.
Follow it and get its result like any other job.

- The very same words as job `{id}` answer with job `{id}` itself, so nothing is redone.
- `404`: the server no longer knows job `{id}`. `409`: that job cannot lend its audio (it is not
  transcribed yet, it is a narration, or it is in another language); the detail says which.

On any answer but `200`, send the audiobook again the usual way. A server older than this answers
`404` or `405` too, so this fallback also covers it.

## Listening before the end

A long narration publishes the beginning of the book while it works. The job's `partial` says the
latest part:

```json
"partial": {"release": 2, "audioSeconds": 1200.0, "toToken": 5321}
```

Download it with `?part=2` on both `/audio` and `/result`. Each part is the whole beginning of the
book up to token `toToken`, and its timings are those of the finished narration, so your app can
swap a part for a newer one, or for the finished audio, without the reader losing their place. An
older part may already be gone (`404`): ask for the one `partial` names.

## Deleting

`DELETE /v1/jobs/{id}` deletes a job and its files, for example when the reader deletes the story.
A narration that is running stops within seconds. A sync that is running cannot be stopped (`409`):
it ends by itself, usually within minutes.
