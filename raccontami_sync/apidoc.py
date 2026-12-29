"""What the API reference says (the docs site, built from site/openapi.json): the shapes of the
requests and answers, for people writing their own app.

These models only describe. The routes still check what they are sent themselves, so a request that
does not fit gets the same 400 with a sentence as before, and an answer is never filtered by a model. Export the spec with tools/export_openapi.py.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from . import formats

DESCRIPTION = """The [Lùccica server](https://github.com/alessandrobelli/luccica-server), the companion of the Lùccica app: it times an
audiobook to its text word by word, narrates a text with a voice, and keeps where a reader stopped.

Every request except `GET /v1/hello` needs `Authorization: Bearer <token>`. The server speaks HTTPS
with a certificate it made itself: see the guide pages for how a client pins it. Errors are
`{"detail": "<sentence>"}`. Routes tagged *Server page* are for the server's own page and may change."""

TAGS = [
    {"name": "Connect", "description": "Finding the server and checking the token."},
    {"name": "Sync an audiobook", "description": "Sending an audiobook and its text to be timed word by word."},
    {"name": "Narrate a text", "description": "Sending a text to be read aloud, and downloading the audio."},
    {"name": "Voices", "description": "The voices a text can be read with: listing and hearing them, designing one, choosing a language's default."},
    {"name": "Jobs", "description": "Following a sync or a narration and getting its sync file."},
    {"name": "Reading positions", "description": "Where a reader stopped, shared between their devices."},
    {"name": "Library", "description": "A copy of each finished story, so another device gets it without syncing or narrating again."},
    {"name": "Notes", "description": "The notes made in each book, merged between a reader's devices."},
    {"name": "Book groups", "description": "The groups on the shelf, merged between a reader's devices."},
    {"name": "Readers", "description": "The people who use the server, each with a token, a library, positions, notes and groups of "
                                       "their own. Only the first reader, whose token is the server's own, can manage them."},
    {"name": "Phone models", "description": "Model files for syncing on the phone itself."},
    {"name": "Server page", "description": "Used by the server's own page. Not part of the stable API: they may change."},
]


class _Doc(BaseModel):
    """Answers may get new fields and requests new optional ones (the guide's "What stays stable" says so),
    so the schemas do not list "additional properties" on every object."""


class Error(_Doc):
    detail: str = Field(description="What went wrong, in a sentence that can be shown to the reader as it is.")


class Hello(_Doc):
    app: Literal["raccontami"] = Field(description="Always `raccontami`, the app's name before it was renamed: how a search recognizes the server.")
    name: str = Field(description="The server's name, by default its computer's name.")
    version: str = Field(description="The server's version, such as `0.5.0`.")


class Voice(_Doc):
    id: str = Field(description="What `voice` and `cast` in a narration use.")
    label: str = Field(description="Its name, to show.")
    gender: Optional[str] = Field(None, description="`m`, `f`, or null when nobody said.")
    depth: Optional[float] = Field(None, description="From 0 to 1, within the gender's natural range: a man's from a light tenor to a "
                                                     "deep bass-baritone, a woman's from a bright soprano to a warm alto. Null when nobody said.")
    style: Optional[float] = Field(None, description="From 0 (a storyteller) to 1 (a documentary commentator). Null when nobody said.")
    pace: Optional[float] = Field(None, description="From 0 (unhurried) to 1 (brisk). Null when nobody said.")
    description: Optional[str] = Field(None, description="The words it was designed from. Null for one made with the sliders, and for "
                                                         "any other voice. Missing on an older server.")
    default: bool = Field(False, description="The one voice that reads the language when a narration names none.")
    builtin: bool = Field(False, description="It comes with the server.")
    custom: bool = Field(False, description="It was designed with `POST /v1/voices/design` or `POST /v1/voices/design-jobs`, and can be deleted.")
    rev: Optional[str] = Field(None, description="Eight characters that change when the voice's clip does: a sample kept under "
                                                 "another `rev` is out of date. Empty when the clip cannot be read.")


class LanguageVoices(_Doc):
    default: str = Field(description="The id of the voice with `default`; empty when the language has no voices to choose from.")
    engine: str = Field(description="The voice model that reads the language: `voxcpm2` has voices to choose from, `qwen3` has one.")
    canDesign: bool = Field(description="Whether `POST /v1/voices/design` and `POST /v1/voices/design-jobs` take this language. "
                                       "False on a server without a graphics card.")
    designModel: Optional[str] = Field(None, description="The name of the voice model that designs, to show: `VoxCPM2`. Null without `canDesign`. "
                                                         "Missing on an older server, which takes no `description` in a design.")
    designEstimateSeconds: Optional[int] = Field(
        None, description="About how many seconds a design takes on this computer, from 15 to 290: by its graphics card, then by its own "
                          "last designs. Null without `canDesign`.")
    voices: list[Voice] = Field(description="The default first, then those of the server, the designed ones and the language's own clips.")


class VoicesResponse(_Doc):
    gpu: Optional[str] = Field(None, description="The name of the graphics card, or null without one.")
    languages: dict[str, LanguageVoices] = Field(description="The languages the server narrates, by code.")


class DesignVoice(_Doc):
    lang: str = Field(description="The language of the sample it reads: one with `canDesign`. The voice can then read the others too.",
                      examples=["en"])
    description: Optional[str] = Field(
        None, max_length=300, description="The voice in words, best in English. With it `gender`, `depth`, `style` and `pace` are optional and "
                                          "only written down: the words alone make the voice. Brackets become commas. Left out or empty: "
                                          "the four others are required. An older server ignores it (see `designModel`).",
        examples=["A warm, elderly Scottish storyteller with a soft, gentle voice"])
    gender: Optional[Literal["m", "f"]] = Field(None, description="Required without `description`.")
    depth: Optional[float] = Field(None, ge=0, le=1, description="See Voice. Required without `description`.", examples=[0.6])
    style: Optional[float] = Field(None, ge=0, le=1, description="See Voice. Required without `description`.", examples=[0.2])
    pace: Optional[float] = Field(None, ge=0, le=1, description="See Voice. Required without `description`.", examples=[0.5])
    label: Optional[str] = Field(None, max_length=80, description="Its name. Left out or empty: one made from the other fields.")
    seed: Optional[int] = Field(None, ge=0, lt=2 ** 32, description="The same seed and fields give the same voice. Left out: a new voice each time.")


class VoiceDesignJob(_Doc):
    id: str = Field(description="The job's id, for `GET /v1/voices/design-jobs/{job_id}`.")
    state: Literal["running", "done", "failed"]
    voice: Optional[Voice] = Field(None, description="The new voice, once `state` is `done`; null until then.")
    error: Optional[str] = Field(None, description="Why there is no voice, in a sentence that can be shown to the reader, when `state` is "
                                                   "`failed`; null otherwise.")
    stage: Optional[Literal["loading", "generating", "cleaning", "saving"]] = Field(
        None, description="What it does now: loads the voice model, makes a take, takes the hiss out of the best one, writes the clip. Null "
                          "before the first of them and once it ended. `cleaning` comes only when no take was clean.")
    attempt: Optional[int] = Field(None, description="The take being made, from 1, while `stage` is `generating`; null otherwise.")
    maxAttempts: Optional[int] = Field(None, description="How many takes it makes at most: it stops at the first clean one. Null with `attempt`.")
    estimateSeconds: Optional[int] = Field(None, description="About how many seconds it takes in all, as estimated when it started.")
    elapsedSeconds: int = Field(0, description="How many seconds it has run, or ran.")
    etaSeconds: Optional[int] = Field(None, description="About how many seconds are left: 0 when `done`, null when `failed` and when it takes "
                                                        "longer than estimated.")


class SetDefaultVoice(_Doc):
    lang: str = Field(examples=["en"])
    voice: str = Field(description="The id of one of the language's voices, or empty for the built-in one.", examples=["warm-female"])


class DefaultVoiceAnswer(_Doc):
    lang: str
    default: str = Field(description="The id of the voice that reads the language now.")
    label: str = Field(description="Its name.")


class DeletedVoice(_Doc):
    deleted: str = Field(description="The voice's id.")


class LibrarySize(_Doc):
    version: int = Field(description="1 at present.")
    stories: int
    bytes: int = Field(description="What their files take.")
    freeBytes: Optional[int] = Field(description="Free space on the library's drive.")
    maxFileBytes: int = Field(description="The largest file it takes.")


class PowerOff(_Doc):
    on: bool = Field(description="Turn the computer off when this job has finished.")
    onFail: bool = Field(False, description="Also when it has failed. Only with `on`.")


class PowerOffState(_Doc):
    pending: bool = Field(description="The server is counting down to turning the computer off, which can still be cancelled.")


class Health(_Doc):
    ok: bool
    version: str
    name: str
    gpu: Optional[str] = Field(description="The graphics card that does the work, or null without one.")
    capabilities: list[str] = Field(
        [], description="What this server can do besides the first version of the API; ignore a name you do not know. "
                        "`libraryCode`: a story in the library may have a `code` file. `syncSilent`: a sync takes `silent`. "
                        "`notes`: the `/v1/notes` routes. `groups`: the `/v1/groups` routes. `libraryPictures`: a story in "
                        "the library may have a `pictures` file. `voiceChoice`: the `/v1/voices` routes, all fields of a voice, "
                        "and `voice` in a narration. `multiUser`: other people can have a token and a library of their own "
                        "(`/v1/readers`), and `reader` below says whose this one is. Absent on an older server, which has none of them.",
        examples=[["libraryCode", "syncSilent", "notes", "groups", "libraryPictures", "voiceChoice", "multiUser"]])
    reader: Optional[str] = Field(None, description="The name of the reader whose token it is. Absent when the server's first reader "
                                                    "gave no name, and on a server without `multiUser`.")
    queue: int = Field(description="Syncs waiting.")
    languages: list[str] = Field(description="The languages the server syncs, as codes like `en`.")
    narration: dict[str, str] = Field(description="The languages the server narrates, each with the label of its voice.")
    voices: dict[str, list[Voice]] = Field(
        description="The voices a text or a narrator can be given, per language. The one with `default` is last here, for older apps, "
                    "and first in `GET /v1/voices`: go by `default`, not by the order. A language missing here has one voice.")
    library: Optional[LibrarySize] = Field(None, description="Absent when the server keeps no library.")
    freeBytes: Optional[int] = Field(None, description="For the server's page.")
    gpuShare: Optional[int] = Field(None, description="For the server's page.")
    powerOff: Optional[PowerOffState] = Field(None, description="For the server's page. Absent unless it runs on Windows.")
    latestUrl: Optional[str] = Field(None, description="For the server's page.")
    updatesBySelf: Optional[bool] = Field(None, description="For the server's page.")
    reportUrl: Optional[str] = Field(None, description="For the server's page.")


class Partial(_Doc):
    release: int = Field(description="The part's number: ask for it with `?part=N`. A newer part replaces an older one.")
    audioSeconds: Optional[float] = Field(None, description="How long the part's audio is.")
    toToken: int = Field(description="The last token the part reaches.")


class Job(_Doc):
    id: str = Field(description="A hash of what was sent: sending the same thing again gives the same job.")
    kind: Literal["sync", "narrate"]
    state: Literal["queued", "running", "held", "done", "failed"] = Field(
        description="`held`: on hold, until somebody continues it. Treat a state you do not know as waiting.")
    stage: Optional[str] = Field(
        None, description="What it is doing: `queued`, `decode`, `transcribe`, `match`, `align`, `narrate`, `encode`, `done` "
                          "or `held`.")
    progress: float = Field(description="From 0 to 1.")
    etaSeconds: Optional[int] = Field(None, description="Roughly how long until it is done, when the server can tell.")
    error: Optional[str] = Field(None, description="Why it failed, in a sentence for the reader.")
    partial: Optional[Partial] = Field(None, description="Narrations: the latest part that can already be downloaded.")


class SyncMeta(_Doc):
    """The `meta` field of `POST /v1/jobs`, sent as a JSON text."""
    lang: str = Field(description="A language from `languages` in `GET /v1/health`.", examples=["en"])
    tokens: list[str] = Field(min_length=1, description="The book's words in order. The sync file refers to them by index.",
                              examples=[["Once", "upon", "a", "time,"]])
    silent: Optional[list[int]] = Field(
        None, description="Tokens that are in the text but not in the audiobook, such as a block of code, by their index: they "
                          "get no time and are not in `textGaps`. Part of the job's id, unless it is empty. Needs `syncSilent` "
                          "in `capabilities`: an older server ignores it.")
    title: Optional[str] = Field(None, description="What the story is called, shown on the server's page. Not part of the job's id.")
    device: Optional[str] = Field(None, description="Which device sent it, shown on the server's page. Not part of the job's id.")


class SyncUpload(_Doc):
    audio: bytes = Field(json_schema_extra={"format": "binary"},
                         description="The audiobook: one audio file that FFmpeg can read (MP3, M4A/M4B, OGG, WAV...). Up to 4 GB.")
    meta: str = Field(description="A JSON text: see SyncMeta, such as `{\"lang\": \"en\", \"tokens\": [\"Once\", \"upon\"]}`.",
                      examples=['{"lang": "en", "tokens": ["Once", "upon", "a", "time,"]}'])


class Narration(_Doc):
    lang: str = Field(description="A language from `narration` in `GET /v1/health`.", examples=["en"])
    tokens: list[str] = Field(min_length=1, description="The text's words in order.", examples=[["Once", "upon", "a", "time,"]])
    paragraphs: list[int] = Field(description="The index of the first token of each paragraph.", examples=[[0]])
    start: Optional[int] = Field(
        None, description="The first token to read: the words before it (title page, index) are kept but not read. Leave it out for 0.")
    silent: Optional[list[int]] = Field(None, description="Tokens that are in the text but never read aloud, by "
                                                               "their index. Not every token from `start` on: that is `400`.")
    narrators: Optional[list[list[Any]]] = Field(
        None, description="`[[firstToken, \"<narrator>\"], ...]` in increasing order: who reads from which token on. "
                          "Send it with `cast`, or neither: one voice then reads everything.")
    cast: Optional[dict[str, str]] = Field(
        None, description="`{\"<narrator>\": \"<voice id>\"}`, with ids from `voices` in `GET /v1/health`.")
    voice: Optional[str] = Field(
        None, max_length=60, description="The id of the voice that reads it, from `voices` in `GET /v1/health`: also the parts of narrators "
                                         "without one in `cast`. Left out or empty: the language's default. Part of the job's id. Needs "
                                         "`voiceChoice` in `capabilities`: an older server ignores it.", examples=["doc-female"])
    title: Optional[str] = Field(None, description="Shown on the server's page. Not part of the job's id.")
    device: Optional[str] = Field(None, description="Shown on the server's page. Not part of the job's id.")


class AudioGap(_Doc):
    t0: float
    t1: float
    excerpt: str = Field(description="What was heard there that is not in the text.")


class TextGap(_Doc):
    from_: int = Field(alias="from")
    to: int


class Correction(_Doc):
    t: int = Field(description="The token.")
    w: str = Field(description="The word that was heard instead.")


class SyncFile(_Doc):
    format: Literal[formats.SYNC_READ] = Field(  # type: ignore[valid-type]  the tuple gives Literal its values
        description=f"`{formats.SYNC}`. Sync files made before 0.7.0 say `raccontami-sync`: read both.")
    version: int = Field(description="3 at present.")
    language: str
    duration: float = Field(description="The audio's length in seconds.")
    engine: dict[str, str] = Field(description="The models that made it.")
    units: list[list[float]] = Field(
        description="`[firstToken, lastToken, startSeconds, endSeconds]`, in order: when each group of tokens is spoken.")
    audioGaps: list[AudioGap] = Field(description="Audio with no text: an intro, music, a chapter read twice.")
    textGaps: list[TextGap] = Field(description="Tokens that are not in the audio.")
    corrections: list[Correction] = Field(description="Tokens that were heard as another word.")
    partial: Optional[dict[str, int]] = Field(None, description="Only in a part: `{\"release\", \"toToken\"}`.")
    stats: dict[str, Any] = Field(description="Numbers about the run; they may change.")


class PositionIn(_Doc):
    token: int = Field(ge=0, description="The token the reader is at.", examples=[1234])
    at: int = Field(gt=0, description="When they were there, in milliseconds since 1970.", examples=[1765650000000])
    device: str = Field(min_length=1, max_length=60, description="An id of the device.", examples=["pixel-8-a1b2"])
    name: Optional[str] = Field(None, max_length=60, description="The device's name, to show on the other devices.",
                                examples=["Anna's phone"])


class Place(_Doc):
    token: int
    at: int
    device: str
    name: str


class Position(Place):
    places: list[Place] = Field(description="The last place of each device in this book, newest first; at most 10.")


class Positions(_Doc):
    books: dict[str, Position] = Field(description="Every book the server knows a position of, by its key.")


class StoredFile(_Doc):
    sha256: str = Field(description="The SHA-256 of its bytes, 64 lowercase hex characters: also its name.")
    bytes: int


class StoryAudio(StoredFile):
    name: str = Field(description="The file's name on the phone.", examples=["audio.mp3"])


class StoryFiles(_Doc):
    text: StoredFile
    sync: Optional[StoredFile] = Field(None, description="Its sync file. Required unless the kind is `text`.")
    audio: Optional[StoryAudio] = Field(None, description="Required unless the kind is `text`.")
    cover: Optional[StoredFile] = None
    code: Optional[StoredFile] = Field(
        None, description="The book's blocks of code: a JSON object in UTF-8, at most 10 MB. The server checks no more of it. Needs "
                          "`libraryCode` in `capabilities`: an older server answers `400`.")
    pictures: Optional[StoredFile] = Field(
        None, description="The book's pictures: a ZIP archive of flat files (stored or deflated) with a `pictures.json`, "
                          "`{\"version\", \"textKey\", \"pictures\": [{\"file\", ...}]}`. At most 200 MB, 300 MB unpacked "
                          "and 2,000 pictures; `pictures.json` at most 10 MB. Needs `libraryPictures` in `capabilities`: "
                          "an older server answers `400`.")


class Story(_Doc):
    """A story's manifest. Other fields are kept and given back; at most 1 MB in all."""
    id: str = Field(description="The story's id from the phone that made it: 8 to 32 lowercase hex characters.", examples=["3fa94c0b12de"])
    updatedAt: int = Field(gt=0, description="When it was changed, in milliseconds since 1970: the newest change wins. "
                                             "One ahead of the server's clock is kept as the server's time.", examples=[1795600000000])
    device: str = Field(min_length=1, max_length=60, description="An id of the device that changed it.")
    deviceName: Optional[str] = Field(None, max_length=60, description="Its name, to show on the other devices.")
    title: str = Field(max_length=300)
    lang: str = Field(examples=["it"])
    kind: Literal["audiobook", "narration", "text"]
    createdAt: Optional[int] = None
    durationMs: Optional[int] = None
    textKey: Optional[str] = Field(None, description="The key of its reading position. Set by the server from the text's hash.")
    files: StoryFiles


class StoryWithPosition(Story):
    position: Optional[Position] = Field(None, description="Where the reader is, when the server knows.")


class Mark(_Doc):
    id: str
    at: int
    where: Literal["everywhere", "server"] = Field(
        description="`everywhere`: offer to remove the device's copy. `server`: keep it, and do not send it again unasked.")
    device: str
    deviceName: str
    title: str


class Shelf(_Doc):
    stories: list[StoryWithPosition]
    gone: list[Mark] = Field(description="The stories that were deleted. One that is in neither list was never here.")
    bytes: int
    freeBytes: Optional[int] = None


class KeptStory(_Doc):
    kept: Literal["yours", "server"] = Field(description="`server`: the server's story is as new or newer: take it over.")
    story: Story


class GoneStory(_Doc):
    gone: Mark


class FileSource(_Doc):
    """One of the two."""
    upload: Optional[str] = Field(None, description="A finished upload (`POST /v1/uploads`). It is gone afterwards.")
    job: Optional[str] = Field(None, description="A finished job whose audio it is.")


class Book(_Doc):
    title: Optional[str] = None
    lang: Optional[str] = None
    kind: Literal["audiobook", "narration", "text"]
    device: Optional[str] = Field(None, description="The device that sent it.")
    stories: list[str] = Field(description="Its ids in the library: the phones that have not got it can fetch it.")
    jobs: list[str] = Field(description="Its finished jobs: more than one when the audio was synced again with a new text.")
    bytes: int = Field(description="What it takes on the drive: a file that two of its folders share is counted once.")
    at: Optional[int] = Field(None, description="When it was last changed, in seconds since 1970.")


class NoteItem(_Doc):
    id: str = Field(min_length=1, max_length=64, description="Made by the device: letters, digits, `_` and `-`.")
    first: int = Field(ge=-1, description="The first token of the note; -1 when its place was lost.")
    last: int = Field(ge=-1, description="Its last token.")
    quote: str = Field(max_length=20000, description="The words as they were shown.")
    chapter: str = Field("", max_length=300)
    color: Literal["green", "blue", "pink", "orange"]
    note: str = Field("", max_length=20000, description="What the reader wrote.")
    createdAt: int = Field(ge=0, description="In milliseconds since 1970.")
    editedAt: Optional[int] = Field(None, ge=0, description="When it was last changed: `createdAt` when left out.")


class DeletedNoteItem(_Doc):
    id: str = Field(min_length=1, max_length=64)
    at: int = Field(gt=0, description="When it was deleted, in milliseconds since 1970.")


class NotesSummary(_Doc):
    key: str
    title: str
    lang: str
    count: int = Field(description="How many notes it has.")
    updatedAt: int = Field(description="The newest time among its notes and delete marks.")


class NotesList(_Doc):
    books: list[NotesSummary] = Field(description="The last changed first.")


class BookNotes(_Doc):
    key: str
    title: str
    lang: str
    updatedAt: int = Field(description="The newest time among its notes and delete marks; 0 when it has neither.")
    notes: list[NoteItem]
    deleted: list[DeletedNoteItem]


class PutBookNotes(_Doc):
    title: Optional[str] = Field(None, max_length=300, description="The book's; left out or empty, the one kept stays.")
    lang: Optional[str] = Field(None, max_length=20)
    notes: list[NoteItem] = Field(max_length=10000, description="A book keeps at most 10,000; 16 MB in all.")
    deleted: list[DeletedNoteItem] = Field(max_length=20000)


class DeletedNotes(_Doc):
    deleted: str = Field(description="The book's key.")


class BookGroupItem(_Doc):
    id: str = Field(min_length=1, max_length=64, description="Made by the device: letters, digits, `_` and `-`.")
    name: str = Field("", max_length=200)
    bookIds: list[str] = Field(min_length=2, max_length=500, description="The stories' ids, each once, at most 64 characters.")
    createdAt: int = Field(ge=0, description="In milliseconds since 1970.")
    updatedAt: Optional[int] = Field(None, ge=0, description="When it was last changed: `createdAt` when left out.")


class DeletedGroupItem(_Doc):
    id: str = Field(min_length=1, max_length=64)
    at: int = Field(gt=0, description="When it was deleted, in milliseconds since 1970.")


class BookGroups(_Doc):
    updatedAt: int = Field(description="The newest time among the groups and delete marks; 0 when there are none.")
    groups: list[BookGroupItem]
    deleted: list[DeletedGroupItem]


class PutBookGroups(_Doc):
    groups: list[BookGroupItem] = Field(max_length=500)
    deleted: list[DeletedGroupItem] = Field(max_length=2000)


class Books(_Doc):
    books: list[Book] = Field(description="Largest first.")
    bytes: int = Field(description="What they take together.")


class GpuShare(_Doc):
    share: int = Field(ge=10, le=100, description="How much of the graphics card the work may take, in %.", examples=[50])


class RemoveLanguage(_Doc):
    dryRun: Optional[bool] = Field(None, description="Only say what removing would free.")
    voices: Optional[list[str]] = Field(None, description="Voice models to delete as well, from `unusedVoices`.")


class AddLanguage(_Doc):
    narrator: Optional[str] = Field(None, description="A description of the narrator to make, for a language that needs one.")


class Message(_Doc):
    message: str


class Deleted(_Doc):
    deleted: str = Field(description="The job's id.")


class ReaderName(_Doc):
    name: str = Field(max_length=60, description="A longer one is cut. No two readers have the same.", examples=["Anna"])


class ReaderPairing(_Doc):
    url: Optional[str] = Field(None, description="The address phones use: `RACCONTAMI_PUBLIC_URL`, or the computer's own on its network.")
    token: str = Field(description="The reader's token.")
    code: Optional[str] = Field(None, description="The 20 digits to compare in the app; null when the server does not encrypt by itself.")
    text: Optional[str] = Field(None, description="The pairing code's text (`luccica://pair?v=1&...`), or null when there can be none: "
                                                  "then the address and the token are typed.")
    qr: Optional[list[str]] = Field(None, description="The pairing code as a picture: one text per row, `1` a dark square, the margin included.")


class ReaderLibrary(_Doc):
    stories: int
    bytes: int


class ReaderInfo(_Doc):
    id: str = Field(description="`primary` for the first reader.")
    name: str = Field(description="Empty for a first reader who gave none.")
    isPrimary: bool
    createdAt: Optional[int] = Field(None, description="In milliseconds since 1970; null for the first reader.")
    library: Optional[ReaderLibrary] = Field(None, description="Null when the server keeps no library.")
    pairing: ReaderPairing


class ReaderList(_Doc):
    readers: list[ReaderInfo] = Field(description="The first reader first.")
    warning: Optional[str] = Field(None, description="What is wrong with `RACCONTAMI_PUBLIC_URL`, for the person who runs the server.")


class RemovedReader(_Doc):
    removed: str = Field(description="The reader's id.")
    dataDeleted: bool = Field(description="Whether their library, positions, notes and groups are deleted too.")


class Stopping(_Doc):
    stopping: bool


# where an optional field is left out rather than null: in requests (the routes refuse null) and in the sync file
NEVER_NULL = ("SyncMeta", "Narration", "PositionIn", "RemoveLanguage", "AddLanguage", "SyncFile", "Story", "StoryFiles", "FileSource",
              "NoteItem", "PutBookNotes", "BookGroupItem", "DesignVoice")
SERVERS = [{"url": "https://192.168.1.20:8765", "description": "An example: the address in the server's window"}]

MODELS = [Error, Hello, Voice, LanguageVoices, VoicesResponse, DesignVoice, VoiceDesignJob, SetDefaultVoice, DefaultVoiceAnswer, DeletedVoice, LibrarySize, Health, Partial, Job, SyncMeta, SyncUpload, Narration, AudioGap, TextGap, Correction,
          SyncFile, PositionIn, Place, Position, Positions,
          StoredFile, StoryAudio, StoryFiles, Story, StoryWithPosition, Mark, Shelf, KeptStory, GoneStory, FileSource,
          NoteItem, DeletedNoteItem, NotesSummary, NotesList, BookNotes, PutBookNotes, DeletedNotes,
          BookGroupItem, DeletedGroupItem, BookGroups, PutBookGroups,
          Book, Books, GpuShare, PowerOff, PowerOffState, RemoveLanguage, AddLanguage, Message, Deleted,
          ReaderName, ReaderPairing, ReaderLibrary, ReaderInfo, ReaderList, RemovedReader, Stopping]


def body(model: type[BaseModel], media: str = "application/json", required: bool = True) -> dict:
    """openapi_extra for a route: its request body is [model]. The route still reads and checks it itself."""
    return {"requestBody": {"required": required, "content": {media: {"schema": _ref(model)}}}}


def answers(ok: type[BaseModel] | dict | None = None, errors: dict[int, str] | None = None, media: str = "application/json") -> dict:
    """responses for a route: what it answers when it works ([ok]: a model, or an OpenAPI schema), and the errors it may
    give besides 401 (all routes but /v1/hello), 413 (a body too large, see gate.py) and FastAPI's 422 (a body that is
    not JSON, a part number that is not a number): those are added by finish()."""
    out: dict = {}
    if ok is not None:
        out[200] = {"content": {media: {"schema": ok if isinstance(ok, dict) else _ref(ok)}}}
    for status, why in (errors or {}).items():
        out[status] = {"description": why, "content": {"application/json": {"schema": _ref(Error)}}}
    return out


def _ref(model: type[BaseModel]) -> dict:
    return {"$ref": f"#/components/schemas/{model.__name__}"}


def finish(spec: dict, open_paths: tuple[str, ...], admin: set[tuple[str, str]] = frozenset()) -> dict:
    """The spec FastAPI makes, with the models above, the token as a bearer scheme instead of a header
    parameter of every route, and the gate's answers. [admin]: the routes (method, path) for the first reader
    only. Changes [spec] and returns it."""
    schemas = spec.setdefault("components", {}).setdefault("schemas", {})
    for model in MODELS:
        found = model.model_json_schema(ref_template="#/components/schemas/{model}", by_alias=True)
        schemas.update(found.pop("$defs", {}))
        schemas[model.__name__] = found
    for name, schema in schemas.items():
        for field in schema.get("properties", {}).values():
            field.pop("title", None)  # pydantic's title for each field only repeats its name
            if name in NEVER_NULL and field.get("default", ...) is None:
                del field["default"]
                field.update(next(t for t in field.pop("anyOf") if t != {"type": "null"}))
    # FastAPI's own name for the upload form: replaced by SyncUpload
    for name in [n for n in schemas if n.startswith("Body_")]:
        del schemas[name]
    spec["components"]["securitySchemes"] = {"token": {
        "type": "http", "scheme": "bearer",
        "description": "The server's token: shown in its window and in its Connect the phone window."}}
    spec["security"] = [{"token": []}]
    for path, methods in spec["paths"].items():
        for method, op in methods.items():
            op["parameters"] = [p for p in op.get("parameters", []) if not (p["in"] == "header" and p["name"] == "authorization")]
            if not op["parameters"]:
                del op["parameters"]
            for media in op.get("requestBody", {}).get("content", {}).values():
                if "$ref" in media.get("schema", {}):  # the model given with body(), without FastAPI's plain dict
                    media["schema"] = {"$ref": media["schema"]["$ref"]}
            responses = op.setdefault("responses", {})
            if path in open_paths:
                op["security"] = []
            else:
                responses["401"] = {"description": "The token is missing or wrong (`bad token`).",
                                    "content": {"application/json": {"schema": _ref(Error)}}}
            if (method, path) in admin:
                responses["403"] = {"description": "The token is another reader's: this is for the server's first reader.",
                                    "content": {"application/json": {"schema": _ref(Error)}}}
            if "requestBody" in op:
                responses["413"] = {"description": "The request is too large (`too large`): 4 GB for an audiobook, 16 MB for a book's notes, "
                                                   "64 MB for the rest.",
                                    "content": {"application/json": {"schema": _ref(Error)}}}
            # FastAPI lists 422 for every route with a parameter; it happens only for a body that is not JSON
            # or a parameter that is not a number (the token's header, which has a default, never gives it)
            if "requestBody" not in op and all(p.get("schema", {}).get("type") == "string" for p in op.get("parameters", [])):
                responses.pop("422", None)
    return spec


def install(app, open_paths: tuple[str, ...]) -> None:
    """Makes app.openapi() (served at /openapi.json and /docs) return the finished spec."""
    from fastapi.openapi.utils import get_openapi

    def openapi() -> dict:
        if app.openapi_schema is None:
            spec = get_openapi(title=app.title, version=app.version, description=DESCRIPTION, routes=app.routes, tags=TAGS,
                               servers=SERVERS)
            admin = {(method.lower(), route.path) for route in app.routes if hasattr(route, "dependant")
                     for method in route.methods if any(d.call.__name__ == "admin_auth" for d in route.dependant.dependencies)}
            app.openapi_schema = finish(spec, open_paths, admin)
        return app.openapi_schema

    app.openapi = openapi
