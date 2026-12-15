# Server API

The contract between the server and the Raccontami app, with what older app versions expect. Writing your own
app? Use the [documentation site](https://alessandrobelli.github.io/raccontami-server/); its reference is made
from `docs/openapi.json` (`tools/export_openapi.py`).

Every request except `/v1/hello` needs `Authorization: Bearer <token>`. JSON in and out unless noted.

## Transport

HTTPS on port 8765 with a certificate the server made itself (`tls-cert.pem` in the data folder). The client
pins the SHA-256 of the certificate (DER) after the reader compares its code: the first 64 bits as a decimal
number of 20 digits, in groups of four (`0458 4939 0331 2265 6608`; `tls.digit_code`). `RACCONTAMI_TLS=0` gives
plain HTTP on the same port. An app from before the encrypted link cannot reach a server that uses it.

There is no version handshake: the app does not send its version or act on the server's, and ignores fields it
does not know.

Errors are `{"detail": "<text>"}`. The app shows:

- `401` as "The server refused the token", any other status as "Server error <status>: <detail>";
- for file downloads (`/audio`, `/v1/models/…`), its own text with the status;
- nothing for a `404` from `GET /v1/positions/…`.

**Words to avoid in errors:** app 0.1.5 takes an error with "connection", "network", "refused", "timeout" and a
few more words for an unreachable server, and keeps waiting. Texts for the phone avoid them
(`unfinished.for_phone`, tested in `tests/test_unfinished.py`).

## Health

`GET /v1/hello` (no token) → `{"app": "raccontami", "name", "version"}`. The app's "Search local network" uses it.

`GET /v1/health` → `{"ok", "version", "name", "gpu", "queue", "languages": ["en","it"], "narration": {"it": "<voice label>", ...}, "voices": {"it": [{"id", "label", "gender"}], ...}, "freeBytes", "gpuShare", "latestUrl", "updatesBySelf", "reportUrl"}`.
The app's "Test and save" shows `name`, `gpu` and `queue`.

- `languages`: those the server syncs: `RACCONTAMI_LANGUAGES` (English and Italian when not set) plus any
  `RACCONTAMI_ALIGN_MODEL_<XX>`.
- `narration`: the voice of each language whose voice model is installed.
- `voices`: the further voices a narrator can be given, per language. Absent: one voice only.
- The rest is for the server's own page. `reportUrl` is its "Report a problem" link. In the Windows app
  package, which Windows updates, `latestUrl` is `null` and `updatesBySelf` is `true`: the page shows no version
  check.

A job in a language missing from these lists is `400`, with a `detail` for the phone to show. Older apps never
send stories in a language other than English and Italian: they sync them on the phone.

## Jobs (sync and narration)

A job's id is a hash of its inputs: sending the same thing twice returns the existing job.

`GET /v1/jobs/{id}` →
```json
{"id": "...", "kind": "sync|narrate", "state": "queued|running|held|done|failed",
 "stage": "decode|transcribe|match|align|narrate|encode|held|done", "progress": 0.42,
 "etaSeconds": 3600, "error": null,
 "partial": {"release": 2, "audioSeconds": 1200.0, "toToken": 5321}}
```

- `held`: kept on hold until continued from the server's page, or at its next start. Apps that do not know it
  can show it as waiting.
- `partial` (narrations only): the latest part that can be downloaded.
- `error`: the cause in plain words when the server knows it, otherwise a pointer to the server's page. The raw
  error is only in `GET /v1/jobs` and the log.
- `404`: the server does not know the job; the `detail` asks to send the story again.

`GET /v1/jobs/{id}/result[?part=N]` → the [sync file](#sync-file), or the part's.

`DELETE /v1/jobs/{id}` → stops a narration and deletes its files; also deletes a sync that is not running. A
running sync is `409`: it ends by itself.

### Sync an audiobook

`POST /v1/jobs`, multipart: `audio` = the file, `meta` = `{"lang": "en", "tokens": [...], "title"?, "device"?}`.
Tokens are the book's words split at whitespace, in order; the sync file refers to their indexes. `title` and
`device` are shown on the server's page and are not part of the id.

**In pieces** (apps from 0.2.0), so a send that stops goes on from where it stopped:

- `POST /v1/uploads` with `{"size": <bytes>, "name": "book.m4b"}` → `{"id", "size", "received": 0}`. `413` over the
  largest audiobook the server takes. The name gives only the kind of audio.
- `PUT /v1/uploads/{id}?offset=N`, the body the next bytes (up to 16 MB) → `{"id", "size", "received"}`. `409` when
  the piece does not start where the file ends, `400` past the end of the file.
- `GET /v1/uploads/{id}` → `{"id", "size", "received"}`. `404`: unknown, or deleted after a week unfinished.
- `POST /v1/uploads/{id}/job` with the same JSON as `meta` → the job, with the same id `POST /v1/jobs` gives. `409`
  until every byte has arrived. The upload is then gone.

**New text, same audio:** `POST /v1/jobs/{id}/retext` with the same fields as `meta` → a new sync job with the
audio and transcript of job `{id}`. The very words job `{id}` was made with return job `{id}` itself. `404`:
unknown job. `409`: it cannot give its audio (not transcribed yet, a narration, another language). On any answer
but 200 the phone uses `POST /v1/jobs`, which also covers older servers (`404` or `405`).

### Narrate a text

`POST /v1/narrations` with `{"lang": "en", "tokens": [...], "paragraphs": [first token index of each paragraph]}`
and optionally `title`, `device` and:

- `start`: the first token to read; the words before it are not narrated. Left out for 0, so a book sent before
  it existed keeps its job.
- `silent`: token indexes that are never spoken (the symbols that mark a narrator).
- `narrators`: `[[firstToken, "<narrator>"], ...]`, in increasing order, and `cast`: `{"<narrator>": "<voice id>"}`
  with ids from `voices` in `/v1/health`. Both or neither.

A language without a voice, or a body that does not fit, is `400`.

`GET /v1/jobs/{id}/audio[?part=N]` → `audio/mp4` (AAC): the finished narration, or part N while it runs. Parts
grow (the beginning of the book up to `partial.toToken`); their timings match the final file.

## Sync file

```json
{"format": "raccontami-sync", "version": 3, "language": "it", "duration": 812.4,
 "engine": {"anchors": "whisper-<model, turbo by default>", "align": "<model>"}  /* narrations: {"tts": "<voice>", "align": "<model>"} */,
 "units": [[firstToken, lastToken, startSeconds, endSeconds], ...],
 "audioGaps": [{"t0", "t1", "excerpt"}], "textGaps": [{"from", "to"}],
 "corrections": [{"t": token, "w": "spoken word"}],
 "partial": {"release": 2, "toToken": 5321}  /* only in a part */,
 "stats": {...}}
```

## Reading positions

The book is named by a key the app computes from its text (a hex hash, 16 to 64 characters). A position is a
token number, not a time in the audio: `{"token", "at", "device", "name", "places"}`. `places` is the last place of
each device, newest first and at most 10, each `{"token", "at", "device", "name"}`.

- `PUT /v1/positions/<key>` with `{"token": 1234, "at": <epoch ms>, "device": "<id>", "name": "<shown name>"}` → the
  newest position known, which may be another device's. One that is not the newest is still kept in `places`. An
  `at` ahead of the server's clock is kept as the server's time, so the answer may carry another `at`.
- `GET /v1/positions/<key>` → the newest position, or `404` when there is none.
- `GET /v1/positions` → `{"books": {"<key>": <position>, ...}}`, for the app's shelf.

Servers up to 0.5.0 send no `places` and answer the list with `404` or `405`; the app then asks book by book.

## Phone models

`GET /v1/models` → file names; `GET /v1/models/{name}` → the file (`<model>.int8.onnx`, `<model>.vocab.json`, made
by `tools/export_phone_model.py`). The app asks only when the `models-v1` GitHub release fails, and checks the
SHA-256 against the published one either way.

## The server's own page

The app does not need these.

`GET /` → the page (no token: it asks for the token itself).

`GET /v1/jobs` → every job, with the raw `error`, plus `about` (what it is, in words), `holding` (a hold was asked
for and the voice is stopping), `can`: `{"hold": bool, "continue": bool, "delete": bool}`, and `details`: `title`,
`device`, `language`, `words`, `sent` and `lastWorked` (seconds since 1970) and, for narrations, `beginning`,
`audioSecondsAbout`, `narrators`, `voices`, `piecesDone`, `piecesTotal` and `audioReadySeconds`.

`POST /v1/jobs/{id}/hold` → stops a waiting job or a running narration and keeps what it made. A running sync is
`409`. The answer may still say `running` for a few seconds.

`POST /v1/jobs/{id}/continue` → puts a held job, or a narration that failed with finished pieces, back in line.
`409` when there is nothing to continue.

`POST /v1/hold` and `POST /v1/continue` → `{"message"}`: the same for every job at once. `message` says when a sync
could not be held, else it is null. Failed narrations are only continued one by one.

`POST /v1/gpu-share` with `{"share": 50}` → `{"share"}`: how much of the graphics card the work may take, in % from
10 to 100, until the server stops (then `RACCONTAMI_GPU_SHARE` again).

`GET /v1/languages` → `{"languages": [{"code", "name", "installed", "tested", "makesNarrator", "voice", "narrator", "add", "bytes"}, ...], "shared", "adding": {"code", "step", "error"}, "narrator"}`:
every language the server knows.

- `add`: `"here"` when the page can add it, `"installer"` when it needs a voice model only the installer adds.
- `bytes`: the space its files take.
- `shared`: the models are in a Hugging Face folder other programs share, so removing a language keeps them (a
  narrator made here and a voice model's environment are still deleted).
- `adding`: the language being added; `step` is `model`, `narrator` or `done`, `error` is in plain words.
- `narrator` (top level): the default narrator description.

`POST /v1/languages/{code}/add` with optional `{"narrator": "<description>"}` → `{"adding": code}`, then works in the
background (follow it with `GET /v1/languages`). `404`: unknown language. `400`: already installed. `409`: it needs
a voice model that is not installed, another language is being added, or work runs when a narrator must be made.

`POST /v1/languages/{code}/remove`:

- with `{"dryRun": true}` → `{"bytes", "shared", "unusedVoices": {"<voice>": {"label", "bytes"}}}`: what it would
  free, and the voice models no remaining language needs;
- without, and optionally `"voices": ["<voice>", ...]` from `unusedVoices` → `{"removed", "freedBytes", "shared"}`.

`400`: the last language, or one not installed. `409`: a language is being added, this one has unfinished work,
or any work runs when voice models are to be deleted.
