# Server API

The contract between the Lùccica server and the Lùccica app (both called Raccontami before), with what older
app versions expect. Writing your own
app? Use the [documentation site](https://alessandrobelli.github.io/luccica-server/); its reference is made
from `docs/openapi.json` (`tools/export_openapi.py`).

Every request except `/v1/hello` needs `Authorization: Bearer <token>`. JSON in and out unless noted. Whose token it is
decides whose library, positions, notes, groups and jobs a request is about: see [Readers](#readers).

## Transport

HTTPS on port 8765 with a certificate the server made itself (`tls-cert.pem` in the data folder). The client
pins the SHA-256 of the certificate (DER) after the reader compares its code: the first 64 bits as a decimal
number of 20 digits, in groups of four (`0458 4939 0331 2265 6608`; `tls.digit_code`). `RACCONTAMI_TLS=0` gives
plain HTTP on the same port. An app from before the encrypted link cannot reach a server that uses it.

No public authority vouches for this certificate, so a browser that opens the server's page shows a warning; the
README's [The certificate warning](../README.md#the-certificate-warning) says how to check it. A client that pins needs
no authority, and nothing installed on the phone: the pin says which one certificate is right.

**Behind an HTTPS proxy** (Caddy, Tailscale Serve) the server runs with `RACCONTAMI_TLS=0` and
`RACCONTAMI_PUBLIC_URL=https://books.example.com`. The proxy's certificate is one the phone's system trusts: the client
checks it as any website's, with no pin and no code to compare, and there is no [pairing code](#pairing-code).

There is no version handshake: the app does not send its version or act on the server's, and ignores fields it
does not know.

Errors are `{"detail": "<text>"}`. The app shows:

- `401` as "The server refused the token", any other status as "Server error <status>: <detail>" (so also `403`, for what
  only the [first reader](#readers) may do: of what the app uses, continuing a job that the first reader put on hold);
- `429` the same way: more than 30 different wrong tokens came from one address, and it may try another one every 2
  seconds (`Retry-After`). No token, the same wrong token again, and a token that was right from that address before never
  count or wait, so an app with an old token still gets `401`;
- for file downloads (`/audio`, `/v1/models/…`), its own text with the status;
- nothing for a `404` from `GET /v1/positions/…`.

**Words to avoid in errors:** app 0.1.5 takes an error with "connection", "network", "refused", "timeout" and a
few more words for an unreachable server, and keeps waiting. Texts for the phone avoid them
(`unfinished.for_phone`, tested in `tests/test_unfinished.py`).

## Pairing code

The server's window and its **Connect the phone** window show a QR code (`raccontami_sync/pairing.py`). The app's
**Scan the code** reads it and fills in the address, the token and the pin in one go; the typed way stays. Nothing
else changes: no request is added, and an app without the scanner uses the fields as before. It needs server 0.7.0
or later, which shows the code, and app 0.5.0 or later, which reads it. The text is one line of ASCII:

```
luccica://pair?v=1&a=<address>&t=<token>&p=<pin>
```

| Key | Value |
|---|---|
| `v` | Version of this format, `1`. An app that meets a higher one asks to be updated. |
| `a` | The server's address: `https://` or `http://`, host, optional port; no path. `RACCONTAMI_PUBLIC_URL` when it is set, else the one on the home network. |
| `t` | The token of the reader who connects, 1 to 128 printable ASCII characters. |
| `p` | The SHA-256 of the certificate (DER), 64 hex digits, lower case: the pin. Present with `https://` only. |

Values are percent-encoded (`%20` for a space, `%26` for `&`); keys come in this order, each once. With
`RACCONTAMI_TLS=0` the address is `http://` and there is no `p`. The server shows no code when it does not know its
address on the network or, with the encrypted link, its pin; also behind an HTTPS proxy, where the address is `https://`
and the server has no pin of its own: the reader types the address and the token. The format is the same for every
[reader](#readers): the token is all that says who it is. The prefix is not an `http` address, so a phone's own
camera app does not open the token in a browser.

The app treats the scanned text as untrusted: anything that is not exactly this format is refused, and the token
is never logged. A scanned pin is enforced like a pin the reader confirmed, without the 20-digit comparison (it
came from the server's own screen): when the server presents another certificate, the app says so and saves
nothing new; it does not ask to trust it instead.

Examples (both sides test these two):

```
luccica://pair?v=1&a=https://192.168.1.20:8765&t=Zm9vYmFyYmF6cXV4cXV1eHh5enp5MTIz&p=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
luccica://pair?v=1&a=http://192.168.1.20:8765&t=my%20token%26more
```

The code holds the token: a photo of the window lets anyone on the same network use the server. The windows say so
under the code.

## Health

`GET /v1/hello` (no token) → `{"app": "raccontami", "name", "version"}`. The app's "Search local network" uses it.
`app` keeps the old name for good: every app version searches for it.

`GET /v1/health` → `{"ok", "version", "name", "capabilities": ["libraryCode", "syncSilent", "notes", "groups", "libraryPictures", "voiceChoice", "multiUser"], "reader"?, "gpu", "queue", "languages": ["en","it"], "narration": {"it": "<voice label>", ...}, "voices": {"it": [<voice>, ...], ...}, "library": {"version": 1, "stories", "bytes", "freeBytes", "maxFileBytes"}, "freeBytes", "gpuShare", "powerOff" (Windows and the first reader only: {"pending"}), "latestUrl", "updatesBySelf", "reportUrl"}`.
The app's "Test and save" shows `name`, `gpu` and `queue`.

- `capabilities`: what the server can do that no other field shows. Ignore names you do not know. Absent: an older
  server, with none of them.
  - `libraryCode`: a story in the library may have a `code` file (see Library). It says nothing about whether the
    server keeps a library: that is `library`. Without it a manifest with `code` is `400`.
  - `syncSilent`: a sync takes `silent` (see Sync an audiobook). Without it the field is ignored, and those words are
    looked for in the audio like any other.
  - `notes`: the server keeps the notes made in books (see Notes). Without it the `/v1/notes` routes are `404`.
  - `groups`: it keeps the groups on the shelf (see Book groups). Without it `/v1/groups` is `404`.
  - `libraryPictures`: a story in the library may have a `pictures` file (see Library). Without it a manifest with
    `pictures` is `400`.
  - `voiceChoice`: a voice has all the fields under Voices, a narration takes `voice`, and the `/v1/voices` routes are
    there. Without it a voice is `{"id", "label", "gender"}`, `voice` is ignored, and the routes are `404`.
  - `multiUser`: the server can have several [readers](#readers). Without it there is one token, and `/v1/readers` is `404`.
- `reader`: the name of the reader whose token it is, always a text. Absent when it is the first reader and has no name.
- `languages`: those the server syncs: `RACCONTAMI_LANGUAGES` (English and Italian when not set) plus any
  `RACCONTAMI_ALIGN_MODEL_<XX>`.
- `narration`: the voice of each language whose voice model is installed. `{}`, and `voices` too, on a server that does not
  narrate (`RACCONTAMI_SKIP_NARRATION=1`, or without the voices installed). `gpu` is null without a graphics card.
- `voices`: the voices a text or a narrator can be given, per language (see Voices). The default is **last** here, while
  `/v1/voices` has it first: go by `default`, not by the order. Apps up to 0.9.3 give the first narrator the default
  without naming it and the second one the first voice of this list, so with the default first both would sound the
  same. A language missing here has one voice only. Before `voiceChoice` the default was not among them.
- `library`: see Library. Absent: the server keeps none (an older one, or it is turned off).
- The rest is for the server's own page. `reportUrl` is its "Report a problem" link. In the Windows app
  package, which Windows updates, `latestUrl` is `null` and `updatesBySelf` is `true`: the page shows no version
  check.

A job in a language missing from these lists is `400`, with a `detail` for the phone to show. Older apps never
send stories in a language other than English and Italian: they sync them on the phone.

## Jobs (sync and narration)

A job's id is a hash of its inputs: sending the same thing twice returns the existing job, also when two
[readers](#readers) send it: the work is done once.

`GET /v1/jobs/{id}` →
```json
{"id": "...", "kind": "sync|narrate", "state": "queued|running|held|done|failed",
 "stage": "decode|transcribe|match|align|narrate|encode|held|done", "progress": 0.42,
 "etaSeconds": 3600, "error": null,
 "partial": {"release": 2, "audioSeconds": 1200.0, "toToken": 5321}}
```

- `held`: kept on hold until it is [continued](#hold-and-continue), or until the server's next start. Apps that do not know
  it can show it as waiting.
- `partial` (narrations only): the latest part that can be downloaded.
- `error`: the cause in plain words when the server knows it, otherwise a pointer to the server's page. The raw
  error is only in `GET /v1/jobs` and the log.
- `404`: the server does not know the job; the `detail` asks to send the story again.

`GET /v1/jobs/{id}/result[?part=N]` → the [sync file](#sync-file), or the part's.

`DELETE /v1/jobs/{id}` → stops a narration and deletes its files; also deletes a sync that is not running. A
running sync is `409`: it ends by itself. A job another reader has sent too stays for them; the first reader deletes it for
everybody with `?everyone=1`, as the server's page does (`403` for the others).

#### Hold and continue

`POST /v1/jobs/{id}/hold` → the job. Stops a waiting job or a running narration and keeps what it made. A narration that
runs says `running` until its voice has stopped, within seconds. `409`: a running sync (it ends by itself), or a job that
has ended.

`POST /v1/jobs/{id}/continue` → the job, back in line: a held one, or a narration that failed with finished pieces. `409`
when there is nothing to continue.

The [first reader](#readers) can do both to every job. The others can to the jobs they sent (`404` for another one), with
these limits:

- hold is `409` while another reader waits for the same book, or when the first reader chose to turn the computer off after
  it. `detail` says so;
- continue is `403` only when the first reader explicitly put the job on hold (`heldBy: "primary"`). A job held by no
  one (such as an automatic server start-up hold or a status file without `heldBy`) can be continued by whichever reader
  who sent it calls continue first. A hold of the first reader replaces an extra reader's or a no-one hold;
- a hold ends when another reader sends the same book, which must not wait for somebody else's pause.

`can` in [`GET /v1/jobs`](#the-servers-own-page) says which of the two would work now for who asks.

### Sync an audiobook

`POST /v1/jobs`, multipart: `audio` = the file, `meta` = `{"lang": "en", "tokens": [...], "silent"?, "title"?, "device"?}`.
Tokens are the book's words split at whitespace, in order; the sync file refers to their indexes. `title` and
`device` are shown on the server's page and are not part of the id.

`silent` (servers with `syncSilent`): token indexes that are in the text but not in the audiobook, such as a block of
code. They are never looked for in the audio, so they have no unit in the sync file, and no range in `textGaps`
holds one: a gap around them is given as two. The other tokens keep their indexes. Order and repeats do not matter.
It is part of the job's id, except when it is empty: left out or `[]` gives the id the same book had before the field
existed. An index outside `tokens`, or anything but a list of whole numbers, is `400`. If the audiobook does read
the block aloud, that stretch is an `audioGaps` entry when it is long enough.

**In pieces** (apps from 0.2.0), so a send that stops goes on from where it stopped:

- `POST /v1/uploads` with `{"size": <bytes>, "name": "book.m4b"}` → `{"id", "size", "received": 0}`. `413` over the
  largest audiobook the server takes. `507` when the file is larger than the free space on the server's drive: nothing
  is started. The name gives only the kind of audio.
- `PUT /v1/uploads/{id}?offset=N`, the body the next bytes (up to 16 MB) → `{"id", "size", "received"}`. `409` when
  the piece does not start where the file ends, `400` past the end of the file. `507`: the drive is full
  (nothing of the piece is kept, so `received` stays as it was: send the same piece again once there is space).
- `GET /v1/uploads/{id}` → `{"id", "size", "received"}`. `404`: unknown, or deleted after a week unfinished.
- `POST /v1/uploads/{id}/job` with the same JSON as `meta` → the job, with the same id `POST /v1/jobs` gives. `409`
  until every byte has arrived. The upload is then gone; the same request again (the answer was lost) returns the same job
  until the server restarts.

**New text, same audio:** `POST /v1/jobs/{id}/retext` with the same fields as `meta` → a new sync job with the
audio and transcript of job `{id}`. The very words job `{id}` was made with, and the same `silent`, return job `{id}`
itself. To add `silent` to a book already synced, use this: `POST /v1/jobs` would transcribe the audio again. `404`:
unknown job. `409`: it cannot give its audio (not transcribed yet, a narration, another language). On any answer
but 200 the phone uses `POST /v1/jobs`, which also covers older servers (`404` or `405`).

### Narrate a text

`POST /v1/narrations` with `{"lang": "en", "tokens": [...], "paragraphs": [first token index of each paragraph]}`
and optionally `title`, `device` and:

- `start`: the first token to read; the words before it are not narrated. Left out for 0, so a book sent before
  it existed keeps its job.
- `silent`: token indexes that are never spoken (the symbols that mark a narrator, a block of code). Paragraphs of only
  such tokens that follow each other take one pause of a second together, not one each; a scene break like `* * *`
  that is not in `silent` keeps its own. A narration made before this keeps its pauses. When every token from `start`
  on is in `silent` there is nothing to narrate: `400`.
- `narrators`: `[[firstToken, "<narrator>"], ...]`, in increasing order, and `cast`: `{"<narrator>": "<voice id>"}`
  with ids from `voices` in `/v1/health`. Both or neither.
- `voice` (servers with `voiceChoice`): the id of the voice that reads it, at most 60 characters: also what no
  narrator of `cast` reads. Left out or `""`: the language's default, and the id such a request always had. With a
  voice it is part of the job's id, so the same text in another voice is another narration, also when the voice named
  is the default. An id not in `voices` for that language is `400`.

A language without a voice, or a body that does not fit, is `400`.

`GET /v1/jobs/{id}/audio[?part=N]` → `audio/mp4` (AAC): the finished narration, or part N while it runs. Parts
grow (the beginning of the book up to `partial.toToken`); their timings match the final file.

## Voices

A server has these routes when `capabilities` holds `voiceChoice`. Voices are shared across every reader and are not
restricted to the first reader for now: any authenticated reader can design voices, change a language's default voice,
or delete a designed voice that no unfinished narration uses. A voice is a short clip that VoxCPM2 copies, in any
language it speaks; a language read by Qwen3-TTS has one voice and nothing to choose.

```json
{"id": "warm-female", "label": "Warm Alto (Female)", "gender": "f", "depth": 0.8, "style": 0.25, "pace": 0.4,
 "description": null, "default": false, "builtin": true, "custom": false, "rev": "4386f548"}
```

- `gender`: `m`, `f`, or `null` when nobody said (a clip the user put in the data folder).
- `depth`, `style`, `pace`: from 0 to 1, or `null` when nobody said.
  - `depth` stays in the gender's natural range. `m`: below 0.35 a light tenor, below 0.70 a baritone, from there a deep
    bass-baritone. `f`: a bright soprano, a mezzo, a warm alto (never a deep voice: it comes out distorted).
  - `style`: 0 a storyteller, 0.5 balanced, 1 a documentary commentator.
  - `pace`: 0 unhurried, 0.5 steady, 1 brisk.
- `description`: the words the voice was designed from; `null` for one made with the sliders, and for any other voice.
  Missing on older servers.
- `default`: the one voice that reads the language when a narration names none.
- `builtin`: it comes with the server. `custom`: it was designed here, and can be deleted.
- `rev`: eight characters (`0-9a-f`) that change when the voice's clip does. Keep a downloaded sample together with its
  `rev`, and fetch it again when the `rev` is another one. `""`: the clip cannot be read. Missing on older servers.

The order in `/v1/voices` is: the default, the built-in voices, the designed ones, the language's own clips. `/v1/health`
has the same order with the default moved to the end. The built-in ones are
`doc-male` (English's default), `doc-female`, `deep-male`, `normal-male`, `warm-female` and `normal-female` for every
language, and `it-default` for Italian. Another language's own narrator is `<lang>-default`, and so is the clip that
the user's `voices.json` gives a language.

- `GET /v1/voices` → `{"gpu": "NVIDIA GeForce RTX 5080", "languages": {"en": {"default": "doc-male", "engine": "voxcpm2",
  "canDesign": true, "designModel": "VoxCPM2", "designEstimateSeconds": 45, "voices": [<voice>, ...]}, ...}}`.
  With `engine` `qwen3`: `default` is `""`, `canDesign` false and `voices` empty. `canDesign` is false too on a server
  without a graphics card, where a design would not end in time; its voices can still be chosen.
  - `gpu`: the graphics card's name, `null` without one.
  - `designModel`: the name of the voice model that designs, to show. `null` without `canDesign`. A server whose answer has
    no `designModel` at all is older: a design there takes no `description`, and a job has none of the live fields below.
  - `designEstimateSeconds`: about how long a design takes here, from 15 to 290. At first by the graphics card, then by
    the median of the last 8 designs on it; `gpuShare` counts too. `null` without `canDesign`.
- `GET /v1/voices/{id}/sample[?lang=it]` → `audio/mp4` (AAC, 48 kHz mono), about ten seconds. `lang` says which voice is
  meant when two languages have one with the same id. `404`: no such voice. `500`: it could not be made.
- `POST /v1/voices/design` with `{"lang", "gender", "depth", "style", "pace", "label"?, "seed"?}` or
  `{"lang", "description", "gender"?, "depth"?, "style"?, "pace"?, "label"?, "seed"?}` → the new voice. `description` is the
  voice in words, at most 300 characters, best in English; brackets in it become commas. The words alone make the voice
  then: a gender or a slider sent with them is only written down. Without it, or with an empty one, the gender and the
  three sliders are required. The answer comes when the voice is made: one to three minutes on a fast graphics card (a take with a hiss is made again,
  and when none is clean ffmpeg's `afftdn` filter takes the noise out of the best one), at most 5 minutes, so wait that
  long for it. A phone may drop the request when its screen locks: use `design-jobs` below there. `lang` is the language
  of the sample it reads; every language gets the voice. `label` (at most 80 characters) is made from the other fields
  when left out. `400`: a field does not fit, the language has one voice only, or there is no graphics card. `409`: VoxCPM2 is not installed, a job
  is running, or another voice is being designed. `500`: it could not be made.
- `POST /v1/voices/design-jobs` with the same body → at once
  `{"id": "v0123456789abcdef", "state": "running", "voice": null, "error": null, "stage": null, "attempt": null,
  "maxAttempts": null, "estimateSeconds": 45, "elapsedSeconds": 0, "etaSeconds": 45}`; the voice is made in the background.
  The same `400` and `409`, before anything is started. `500`: it could not be started. An older server
  answers `405` (`404` without `voiceChoice`): use `POST /v1/voices/design` there.
- `GET /v1/voices/design-jobs/{id}` → the same object. `state` `running`: ask again in a few seconds. `done`: `voice` is
  the new voice. `failed`: `error` is a sentence to show. `404`: no such job. The server remembers the last 50 that ended,
  and none after a restart: look for the voice in `/v1/voices` then.
  - `stage`: `loading` (the voice model), `generating` (a take: `attempt` of at most `maxAttempts`, it stops at the first
    clean one), `cleaning` (the hiss of the best one, only when none was clean), `saving`. `null` before the first of them
    and once the job ended; `attempt` and `maxAttempts` are `null` in every stage but `generating`.
  - `estimateSeconds`: about how long it takes in all, as estimated at its start. `elapsedSeconds`: how long it has run, or ran.
  - `etaSeconds`: about how long it still takes; `0` when `done`. `null` when `failed`, and when it takes longer than
    estimated: show the elapsed time then.
- `PUT /v1/voices/default` with `{"lang", "voice"}` → `{"lang", "default", "label"}`: the voice of the narrations that name
  none, for every phone. `voice` `""` goes back to the built-in one. `400`: the language has nothing to choose, or not this
  voice. Narrations already sent, finished or waiting, keep the voice they were sent with; a book sent again without
  `voice` is narrated in the new one.
- `DELETE /v1/voices/{id}` → `{"deleted": "<id>"}`. A language that had it as its default goes back to the built-in one.
  `404`: no such voice. `400`: not a designed one. `409`: an unfinished narration is read with it, also one that named
  no voice and was sent while this was the default.

## Sync file

```json
{"format": "luccica-sync", "version": 3, "language": "it", "duration": 812.4,
 "engine": {"anchors": "whisper-<model, turbo by default>", "align": "<model>"}  /* narrations: {"tts": "<voice>", "align": "<model>"} */,
 "units": [[firstToken, lastToken, startSeconds, endSeconds], ...],
 "audioGaps": [{"t0", "t1", "excerpt"}], "textGaps": [{"from", "to"}],
 "corrections": [{"t": token, "w": "spoken word"}],
 "partial": {"release": 2, "toToken": 5321}  /* only in a part */,
 "stats": {...}}
```

**The format tag** (`raccontami_sync/formats.py`): servers from 0.7.0 write `luccica-sync`; earlier ones wrote
`raccontami-sync`. A sync file already on the server's drive keeps its old tag and is served as it is, never
rewritten, so a reader must take both. App 0.5.0 or later reads both. Apps up to 0.4.1 never look at the tag of a
sync file from the server, so they read a new one as before. A client that refuses a tag it does not know has to
take both. The app does not send its version (see Transport), so the server cannot pick the tag per app.

## Names after the rename

The server and the app were called Raccontami before. What changed in a file or an answer, and from when:

| What | Written | Read |
|---|---|---|
| Sync file, `format` | `luccica-sync`, from server 0.7.0 (`raccontami-sync` before) | Both. A sync file made before keeps its old tag. App 0.5.0 or later reads both; apps up to 0.4.1 do not look at the tag |
| Theme file, `format` (`docs/themes.md`) | `luccica-theme`, from app 0.5.0 (`raccontami-theme` before) | App 0.5.0 or later imports both. Apps up to 0.4.1 import only `raccontami-theme` and refuse the new tag |
| Pairing code | `luccica://pair?…`, from server 0.7.0 | App 0.5.0 or later. There was no code before |

These keep the old name on purpose, so that older apps, installed servers and old links go on working:

- `"app": "raccontami"` in the answer of `GET /v1/hello`: it is how an app finds a server.
- The settings, all `RACCONTAMI_…`.
- The name in the certificate, `raccontami.local`. A client pins the certificate and does not check the name.
- The default folder, `raccontami` in the user's own folder (`%USERPROFILE%\raccontami` on Windows), also on a
  new install.
- The Windows firewall rule, "Raccontami 8765" (with the port in use).
- The Linux service, `raccontami`.
- The Python package, `raccontami_sync`, and the folder the code is installed in, `raccontami-server`. The
  repository on GitHub is now `luccica-server`; addresses with the old name still lead there.
- The installer's old file name, `Raccontami-Server-Setup.exe`, a copy of `Luccica-Server-Setup.exe`.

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

## Library

One lasting copy of each finished story, so another phone can fetch the whole shelf without syncing or narrating
again. A server has it when `GET /v1/health` answers with `library`; without that field the routes below give `404`.

A story is a manifest and its files. `<id>` is the story's id from the phone that made it (8 to 32 lowercase hex
characters). Files are named by the SHA-256 of their bytes (64 lowercase hex characters) and are never changed.

```json
{"id": "3fa94c0b12de", "updatedAt": 1795600000000, "device": "<id>", "deviceName": "Pixel 9",
 "title": "Il barone rampante", "lang": "it", "createdAt": 1790000000000,
 "kind": "audiobook",  /* or "narration", "text" */
 "durationMs": 28800000, "textKey": "<the key of its reading position>",
 "files": {"text":  {"sha256": "...", "bytes": 412345},
           "sync":  {"sha256": "...", "bytes": 698211},
           "audio": {"sha256": "...", "bytes": 412000000, "name": "audio.mp3"},
           "cover": {"sha256": "...", "bytes": 84512},
           "code":  {"sha256": "...", "bytes": 5120},
           "pictures": {"sha256": "...", "bytes": 3145728}}}
```

`text` is required; `sync` and `audio` too, except for the kind `text`, which has neither; `cover`,
`code` and `pictures` are optional. `code` (servers with `libraryCode`) is the book's blocks of code: a JSON object in UTF-8, at most
10 MB (10,485,760 bytes). The server checks that and nothing more of it, when the manifest names it: `400` when it
does not fit. An app that does not know `code` leaves it out when it sends a change of the story, and the server then
deletes it like any file only the old manifest had. The same goes for `pictures`.

`pictures` (servers with `libraryPictures`) is the book's pictures: a ZIP archive, at most 200 MB (209,715,200 bytes),
of flat files, stored or deflated, with a `pictures.json`:

```json
{"version": 1, "textKey": "<the story's textKey>", "pictures": [{"file": "p1.png", "after": 41, "aspect": 1.5}]}
```

`version` is 1 or more, `textKey` the first 32 characters of the hash of the story's `text`, and every entry of
`pictures` has a `file` that is in the archive; its other fields are the app's. At most 2,000 files beside
`pictures.json`, 300 MB unpacked, and `pictures.json` at most 10 MB. A name holds no `/`, `\`, `:` or `..` and is
used once; links, passwords and other compressions are refused. The server looks into the archive when a manifest
names one the story did not have, or when the story's text changes: `400` when it does not fit, `409` with `missing: ["pictures"]` when its bytes are no
longer those of its hash.
`deviceName`, `createdAt` and `durationMs` are optional. The server sets `textKey` itself, from the hash of the text.
Other fields are kept and given back, so the app can add its own (at most 1 MB in all, counted as the server keeps it,
with `textKey`; nested at most 20 levels deep: more is `400`).

**The newest change wins**, by `updatedAt`. One ahead of the server's clock is kept as the server's time, so take over
the manifest in the answer. To change a story, send an `updatedAt` greater than the last one received, also when the
phone's clock is behind. A story missing from the server was not deleted for that reason alone: only a mark in `gone`
says so.

The time the server keeps is never earlier than the last change or delete it knows plus 1 ms, also when its own clock
was set back, so the newest change is not lost. A phone that sends the same manifest again does not move that time.

**A known limit:** a phone whose clock is ahead, and that sends an old manifest again after it lost the answer, can win
over a newer change another phone made meanwhile: the server cannot tell it from a new one. An app should send a
manifest again only when it has not changed since, and take over the manifest in each answer.

- `GET /v1/library` → `{"stories": [<manifest>, ...], "gone": [<mark>, ...], "bytes", "freeBytes"}`. A story also has
  `position` (see Reading positions) when the server has one for its text.
- `GET /v1/library/<id>` → the manifest, with `position`. `404` when unknown; `410` with `gone` when deleted.
- `PUT /v1/library/<id>` with a manifest:
  - `200` → `{"kept": "yours", "story"}`: it is the story now, and files only the old one had are deleted.
  - `200` → `{"kept": "server", "story"}`: the server's is as new or newer; take that one.
  - `409` → `{"detail", "missing": ["audio", "text"]}`: nothing changed; give it these files, then send it again. This
    also answers when a file the story has already is gone or cut short on the server's drive.
  - `410` → `{"detail", "gone"}`: deleted since. A manifest newer than the mark puts the story back.
  - `400`: it does not fit. `507`: the drive is full. `503`: the library's folder cannot be used now.
- `POST /v1/library/<id>/files/<sha256>` with `{"upload": "<id>"}` (a finished upload, see Sync an audiobook) or
  `{"job": "<id>"}` (the audio of a finished sync or narration: nothing has to be sent) → `{"sha256", "bytes"}`. Asking
  again gives the same answer. `404`: the upload, or the job's audio, is not there. `409`: the upload or the job is not
  finished. `422`: the bytes have another hash (the upload is then gone: send it again). `507`: the drive is full.
  A file the story has under that hash but with other bytes (damaged on the drive) is replaced by the new one, so
  asking again repairs it. A file that no manifest names within a week is deleted.
- `GET /v1/library/<id>/files/<sha256>` → the bytes. `Range: bytes=N-` gives `206` from byte N, to go on with a download
  that stopped. `404` after the story changed: read the manifest again. Check the SHA-256 of what came; if it is wrong,
  attach the file again (`POST` above) and download it again.
- `DELETE /v1/library/<id>?where=everywhere|server&device=<id>&at=<epoch ms>&deviceName=<name>` → `{"gone": <mark>}`.
  `everywhere`: other devices should offer to remove their copy. `server`: they keep it and do not send it again by
  themselves. `at` is when the delete was decided; left out, it is now by the server's clock (the server's page has no
  clock to trust). It counts as no earlier than the story's own last change, also when the server's clock was set back.
  `everywhere` after a `server` delete that has a later `at` still makes the mark `everywhere`, with that later `at`.
  A `server` delete never weakens an `everywhere` mark.
  `409` with `story` when the story changed after `at`. `404` when the server never had it. The job its
  audio came from is not deleted.

A mark: `{"id", "at", "where", "device", "deviceName", "title"}`.

## Notes

The notes a reader makes in a book, so their other devices have them. A server has it when `capabilities` holds
`notes`. A book is named by the same key as its reading position (16 to 64 hex characters).

```json
{"key": "<key>", "title": "Il barone rampante", "lang": "it", "updatedAt": 1795600000000,
 "notes": [{"id": "k3J9_x", "first": 120, "last": 131, "quote": "...", "chapter": "Capitolo 1", "color": "green",
            "note": "...", "createdAt": 1795500000000, "editedAt": 1795600000000}],
 "deleted": [{"id": "p0Qa", "at": 1795550000000}]}
```

A note: `id` is 1 to 64 letters, digits, `_` or `-`, made by the device; `first` and `last` are tokens, `-1` when the
place was lost; `color` is `green`, `blue`, `pink` or `orange`; `quote` and `note` are at most 20,000 characters,
`chapter` at most 300; `chapter` and `note` may be left out (empty), and `editedAt` (then `createdAt`). Times are
milliseconds since 1970. A mark in `deleted` has `at` above 0 and no text. Other fields are not kept.

- `GET /v1/notes` → `{"books": [{"key", "title", "lang", "count", "updatedAt"}, ...]}`, the last changed first. `count`
  is the number of notes; a book whose notes were all deleted stays with `0` while its marks are kept.
- `GET /v1/notes/<key>` → the book, as above. `404` when the server has nothing for it.
- `PUT /v1/notes/<key>` with `{"title", "lang", "notes": [...], "deleted": [...]}` (`title` and `lang` optional) → the
  book after merging: replace the device's copy with it. `400`: it does not fit, or the book would have more than
  10,000 notes, 20,000 marks or 16 MB. `413`: a body over 16 MB. `507`: the drive is full.
- `DELETE /v1/notes/<key>` → `{"deleted": "<key>"}`, for the server's page: the notes and the marks go, so a device
  that has the notes and sends them again brings them back. `404` when there is nothing.

**Merging is note by note.**

- A note that is missing from a `PUT` is not deleted: only a mark deletes.
- Of two versions of a note the one with the later `editedAt` is kept, then the later `createdAt`.
- A mark at or after the note's latest time (the later of `editedAt` and `createdAt`) deletes it. A note changed
  after the mark comes back, and the mark goes (an undo).
- A time ahead of the server's clock is kept as the server's time.
- An empty `title` or `lang` does not replace the one kept.
- `updatedAt` is the newest time among the notes and marks, `0` when there are neither.

## Book groups

The groups on the shelf. A server has it when `capabilities` holds `groups`.

```json
{"updatedAt": 1795600000000,
 "groups": [{"id": "g1", "name": "Saga", "bookIds": ["3fa94c0b12de", "0b12de3fa94c"],
             "createdAt": 1795500000000, "updatedAt": 1795600000000}],
 "deleted": [{"id": "g0", "at": 1795550000000}]}
```

`id` as a note's; `name` at most 200 characters; `bookIds` 2 to 500 ids, each once and at most 64 characters;
`updatedAt` may be left out (then `createdAt`).

- `GET /v1/groups` → the above; `{"updatedAt": 0, "groups": [], "deleted": []}` before the first one.
- `PUT /v1/groups` with `{"groups": [...], "deleted": [...]}` → the result of merging. `400`: it does not fit, or
  there would be more than 500 groups or 2,000 marks. `507`: the drive is full.

Merged group by group, with marks and times as for notes, by `updatedAt`, then `createdAt`. A book stays in one group:
of the groups that hold it the one changed last keeps it (then the one created last, then the lower `id`), and a group
left with fewer than two books is removed, without a mark. The server never removes a book id because its library
does not have that story.

## Readers

Several people can use one server, each with a token of their own (servers with `multiUser`). To an app nothing changes: it
sends its token, and the answers are about that reader. No route takes a reader's id except those below.

| | First reader | Other readers |
|---|---|---|
| Token | `token.txt` or `RACCONTAMI_TOKEN`, as always | their own, in `<data>/users.json` |
| Library, positions, notes, groups | where they always were | their own, in `<data>/users/<id>/` |
| Jobs | everybody's | those they sent; another one is `404`, as if it did not exist |
| Name and device of a job two have sent | their own, else those of who sent it first | their own, never another reader's |
| [Hold and continue](#hold-and-continue) | every job | those only they sent; their own holds and holds by no one |
| `GET /v1/books` | their library and everybody's jobs | their library and the jobs they sent |
| Voices, languages, models, queue | shared (not restricted to the first reader for now) | shared (can design, set default, delete unused) |
| Managing the server | yes | `403` |

`403` is for: `/v1/readers`, `POST /v1/languages/{code}/add` and `/remove`, `/v1/gpu-share`, `/v1/hold`, `/v1/continue`,
`/v1/jobs/{id}/power-off`, `/v1/power-off/cancel` and `/v1/server/stop`; and for `/v1/jobs/{id}/continue` on a job the
first reader put on hold.

For the first reader:

- `GET /v1/readers` → `{"readers": [<reader>, ...], "warning"}`, the first reader first. `warning` says what is wrong with
  `RACCONTAMI_PUBLIC_URL`, or is null.
- `POST /v1/readers` with `{"name": "Anna"}` → the new reader, with a new token. The name is trimmed and cut at 60
  characters. `400`: no name. `409`: the name is taken, or there are 100 readers already.
- `PUT /v1/readers/{id}` with `{"name"}` → the reader. `primary` is the first reader, whose name may also be empty.
- `POST /v1/readers/{id}/rotate` → the reader with a new token; the old one stops working at once. `400` for `primary`:
  that token is the server's own (`token.txt`). Tokens never rotate automatically. Because the app identifies readers by a
  hash of the token (there is no separate reader id in `/v1/health`), a rotated token is treated as a fresh connection:
  the app asks the library question again, and unsent deletions from the old token stay unsent.
- `DELETE /v1/readers/{id}` → `{"removed": "<id>", "dataDeleted"}`. The token stops working at once. The files stay unless
  `?deleteData=1` is given, and the jobs they sent stay either way. `400` for `primary`.

`404` when there is no such reader. `503` when another program is changing the readers at this moment, or keeps their file
open: nothing was changed, try again. A reader:

```json
{"id": "anna", "name": "Anna", "isPrimary": false, "createdAt": 1795600000000,
 "library": {"stories": 12, "bytes": 5120000000},
 "pairing": {"url": "https://192.168.1.20:8765", "token": "...", "code": "0458 4939 0331 2265 6608",
             "text": "luccica://pair?v=1&a=...", "qr": ["000...", "0111..."]}}
```

`pairing` is what that reader's app needs. `code` is null when the server does not encrypt by itself; `text` and `qr` when
there can be no [pairing code](#pairing-code); `url` when the server does not know its address. `qr` is one text per row,
`1` for a dark square, the margin included. `library` is null when the server keeps none.

The same without the server running: `python -m raccontami_sync.readers`, with `list`, `add`, `rename`, `pair`, `rotate` and
`remove` (README, [Several readers](../README.md#several-readers)). A running server sees the change at once. Each takes a
reader's id or name; one that is the id of one reader and the name of another is refused.

## Phone models

`GET /v1/models` → file names; `GET /v1/models/{name}` → the file (`<model>.int8.onnx`, `<model>.vocab.json`, made
by `tools/export_phone_model.py`). The app asks only when the `models-v1` GitHub release fails, and checks the
SHA-256 against the published one either way.

## The server's own page

The app does not need these.

`GET /` → the page (no token: it asks for the token itself). It lists the books with notes (`GET /v1/notes`) and
deletes them (`DELETE /v1/notes/<key>`). For the first reader it also manages the [readers](#readers).

`GET /v1/jobs` → every job, with the raw `error` (for the first reader; the others get the words of the job's own `error`), plus `about` (what it is, in words), `holding` (a hold was asked
for and the voice is stopping), `powerOff` and `powerOffOnFail` (see `power-off` below), `can`: `{"hold": bool, "continue": bool, "delete": bool}`, and `details`: `title`,
`device`, `lang` (its code), `language` (its name in English), `words`, `sent` and `lastWorked` (seconds since 1970)
and, for narrations, `beginning`,
`audioSecondsAbout`, `narrators`, `voices`, `piecesDone`, `piecesTotal` and `audioReadySeconds`.

`GET /v1/books` → `{"books": [...], "bytes"}`: the finished jobs and the stories of the library, each book once, largest
first. A book is `{"title", "lang", "kind", "device", "stories", "jobs", "bytes", "at"}`: `kind` is `audiobook`,
`narration` or `text`; `title`, `lang` and `device` may be null; `stories` and `jobs` are the ids to delete to free it
(`DELETE /v1/library/<id>` and `DELETE /v1/jobs/<id>`). Folders that share their audio are one book, and what they share
is counted once. `at` is when it was last changed, in seconds since 1970.

The routes below are `403` for all but the first reader, except `GET /v1/languages`.

`POST /v1/server/stop` → `{"stopping": true}`: ends the server within seconds, as its icon does, and keeps unfinished work. A
service or a container set to start again by itself comes back.

Its buttons for one job use [hold and continue](#hold-and-continue), which every reader has.

`POST /v1/jobs/{id}/power-off` with `{"on": true, "onFail": false}` → `{"on", "onFail"}`: turn the computer off when this
job has finished, and with `onFail` also when it has failed (Windows only). It waits until nothing is running or queued,
then waits 60 seconds itself and runs `shutdown /s /t 0` (not forced: `/t` above 0 would imply `/f`). Holding or deleting the job cancels the choice. The choice is kept in the job's
`status.json`. `400`: not booleans. `404`: unknown job. `409`: the job has ended or is on hold, or this is not Windows.
`onFail` is ignored without `on`.

During those 60 seconds, `GET /v1/health` says `"powerOff": {"pending": true}` (the field is absent unless the server
runs on Windows). `POST /v1/power-off/cancel` → `{"pending": false}` stops the countdown; `409` when there is none.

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
