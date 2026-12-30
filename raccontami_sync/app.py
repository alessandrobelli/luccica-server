"""Lùccica server (the Raccontami server before the rename): syncs and narrates for the app.

  POST /v1/jobs              multipart: audio=<file>, meta=<json {"lang","tokens","silent"?}>  -> {"id", "state"}
  GET  /v1/jobs/{id}         -> {"state","stage","progress","etaSeconds","error"}
  GET  /v1/jobs/{id}/result  -> sync JSON (see pipeline.Result.to_json)
  GET  /v1/hello             -> {"app": "raccontami", "name", "version"}  (no token)
  GET  /v1/health            -> {"ok", "gpu", "queue", "capabilities"}

  POST /v1/jobs/{id}/retext  JSON {"lang","tokens","silent"?} -> a new sync with the audio and transcript of job {id}
  POST /v1/narrations        JSON {"lang", "tokens", "paragraphs": [first token of each paragraph]}
                             -> {"id", "state"}: the desktop narrates the text with the language's voice
  GET  /v1/jobs/{id}/audio   -> the narrated audio (AAC in .m4a), once the narration is done
       /v1/jobs/{id}/audio?part=N and /v1/jobs/{id}/result?part=N -> part N while narrating:
                             the finished beginning of the book (the job view's "partial" says
                             the latest N, its audio length and its last token)
  DELETE /v1/jobs/{id}       -> stops a narration and deletes its pieces (the story was deleted on the phone),
                                or deletes a sync the server is not working on (409 while it runs)
  POST /v1/gpu-share         JSON {"share": 10-100} -> {"share"}: how much of the graphics card the work takes
  POST /v1/jobs/{id}/power-off  JSON {"on", "onFail"}: turn the computer off when this job has ended (Windows,
                             power_off.py); POST /v1/power-off/cancel aborts the shutdown

  GET  /v1/voices            -> the voices of each language (voices.py); /v1/voices/{id}/sample to hear one,
                                POST /v1/voices/design to make one, PUT /v1/voices/default to choose one,
                                DELETE /v1/voices/{id}

  GET  /v1/notes             -> the books with notes (notes.py)
  GET/PUT/DELETE /v1/notes/{key} -> one book's notes; a PUT merges and answers with the result
  GET/PUT /v1/groups         -> the groups on the shelf (groups.py); a PUT merges the same way

Narrations run on their own queue, so a book narrated overnight does not hold up
audiobook syncs (unless RACCONTAMI_ONE_JOB=1: then they take turns, for small GPUs).
They resume after a restart from the last finished piece.

Every request needs "Authorization: Bearer <token>". The token is read from
RACCONTAMI_TOKEN or from <data>/token.txt, created on first start. It is the first reader's; each
other reader has a token, a library, positions, notes and groups of their own, sees only the jobs
they sent, and cannot manage the server (readers.py):

  GET/POST /v1/readers, PUT/DELETE /v1/readers/{id}, POST /v1/readers/{id}/rotate   (the first reader)
  POST /v1/server/stop       stops the server, as its icon does

A job's id is a hash of its audio and tokens, so sending the same project
twice returns the existing job (or its finished result) instead of redoing it.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import logging
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from .paths import DATA, MODELS as MODELS_DIR, ONNX, model_homes  # noqa: E402
os.environ.update(model_homes(os.environ, MODELS_DIR))
# the server's window is for people: no download bars, and none of the libraries' notes that change nothing
# (Windows without symlinks, no Hugging Face account, torch's "Redirects are not supported")
for _name, _value in (("HF_HUB_DISABLE_PROGRESS_BARS", "1"), ("HF_HUB_DISABLE_SYMLINKS_WARNING", "1"), ("HF_HUB_VERBOSITY", "error"),
                      ("TRANSFORMERS_VERBOSITY", "error"),
                      ("HF_HUB_DISABLE_TELEMETRY", "1"),  # no usage reports to Hugging Face (README, Privacy)
                      # a word-timing model with only the older weight format is loaded as it is: otherwise the
                      # loader fetches a converted copy in the background, 1.3 GB more, at the first sync
                      ("DISABLE_SAFETENSORS_CONVERSION", "1")):
    os.environ.setdefault(_name, _value)
logging.getLogger("torch.distributed.elastic.multiprocessing.redirects").setLevel(logging.ERROR)

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request, UploadFile  # noqa: E402
from starlette.concurrency import run_in_threadpool  # noqa: E402
from starlette.requests import ClientDisconnect  # noqa: E402
from starlette.responses import JSONResponse, Response  # noqa: E402

from . import address, aligners, apidoc, awake, banner, books, cleanup, connect_window, device, envs, gpu_share, headless, langmanage, languages, narrate, pairing, paths, pipeline, power_off, retext, settings, single, unfinished, voices as voiceshelf  # noqa: E402
HEADLESS = headless.wanted()
if HEADLESS:  # nothing with a window is even loaded
    desktopwindow = serverwindow = tray = headless
else:
    from . import desktopwindow, serverwindow, tray  # noqa: E402
from .disk import full_as  # noqa: E402
from .gate import Gate, Guesses  # noqa: E402
from .groups import Groups, TooMany, valid as valid_groups  # noqa: E402
from .jobform import read_job_form  # noqa: E402
from .uploads import PIECE_LIMIT, PIECE_TOO_LARGE, UploadError, Uploads, audio_suffix  # noqa: E402
from .jsonfile import read_json, write_json  # noqa: E402
from .library import Library, LibraryError, folder as library_folder  # noqa: E402
from .notes import MAX_BYTES as MAX_NOTES_BODY, Notes, TooLarge, valid as valid_notes  # noqa: E402
from .positions import KEY as BOOK_KEY, Positions, valid as valid_position  # noqa: E402
from .readers import PRIMARY, Reader, ReaderError, Readers, Stores, primary_token, senders, write_senders  # noqa: E402
from .version import LATEST, REPORT, VERSION  # noqa: E402

JOBS = DATA / "jobs"
JOBS.mkdir(parents=True, exist_ok=True)
LOG = DATA / "server.log"
DELETED = "deleted"  # empty file in a job folder: the phone deleted this story


def log(msg: str) -> None:
    """One readable line in the server window and in server.log. Without tokens: logs get shared when asking for help.
    And one line only, without what a console would obey: names come from phones, and errors from anywhere."""
    msg = "".join(c if c.isprintable() else " " for c in msg)
    if "readers" in globals():  # not yet while the server is starting
        msg = readers.hide(msg)
    now = time.localtime()
    line = time.strftime("%H:%M:%S", now) + "  " + msg
    if desktopwindow.current:  # the real window of a server without a console, as well as the lines below
        desktopwindow.current.line(time.strftime("%H:%M:%S", now), msg)
    if serverwindow.current:  # the Windows 95 window (serverwindow.py); server.log below stays plain
        serverwindow.current.line(time.strftime("%H:%M:%S", now), msg)
    else:
        with desktopwindow.quiet():  # in the real window already
            print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d ", now) + line + "\n")
    except OSError:
        pass


def log_block(lines: list[str], shown: list[str] | None = None, window: tuple | None = None) -> None:
    """Lines under the last log line, with no time of their own (banner.py): [shown] in the window
    ([lines] when None), [lines] in server.log, moved under the date there. [window] (title, sections)
    is what the Windows 95 window draws instead, when there is one."""
    if serverwindow.current and window:
        serverwindow.current.block(*window)
    else:
        with desktopwindow.quiet():
            print("\n".join(lines if shown is None else shown), flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("".join(" " * len("2026-01-01 ") + line + "\n" for line in lines))
    except OSError:
        pass


def hm(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


LANG_NAMES = {code: lang["name"] for code, lang in languages.LANGUAGES.items()}
# how the app names this server in its texts ("Narrate it on <name>"); the user can change it there too
NAME = os.environ.get("RACCONTAMI_NAME") or __import__("platform").node() or "Lùccica server"
STAGE_NAMES = {"decode": "reading the audio", "transcribe": "listening (Whisper)", "match": "matching the text",
               "align": "timing the words", "narrate": "preparing the voice", "encode": "writing the audio file"}


TOKEN = primary_token(os.environ, DATA)  # the first reader's
# everybody who may use this server; the first reader's own stores are the ones opened further down
readers = Readers(DATA, TOKEN, primary=lambda: Stores(library, positions, notes, groups), log=log)
ADMIN_ONLY = "Only the first reader of this server can do this, with the server's own token."


def auth(authorization: str = Header(default="")) -> Reader:
    """Whose token it is. The gate has checked it already, before the body was read, with the same readers."""
    reader = readers.who(authorization.encode("utf-8", "surrogateescape"))
    if reader is None:
        raise HTTPException(status_code=401, detail="bad token")
    return reader


def admin_auth(reader: Reader = Depends(auth)) -> Reader:
    """For what concerns the whole server: only the reader it belongs to."""
    if not reader.is_primary:
        raise HTTPException(status_code=403, detail=ADMIN_ONLY)
    return reader


# who is asking, in a route that depends on it. Without one (called from this program) it is the first reader
Asking = Annotated[Reader | None, Depends(auth)]


_saving = threading.Lock()


class JobState:
    """Progress of one job, persisted to status.json so a restart keeps finished work."""

    def __init__(self, job_id: str, kind: str = "sync"):
        self.id = job_id
        self.kind = kind
        self.cancelled = False
        self.hold = False  # asked to stop and keep everything (the server's page): see hold_job
        self.held_by: str | None = None  # who put it on hold (Reader.mark: PRIMARY or extra); None: held by no one (server start-up)
        self.halting = False  # its voice was told to stop because of a hold: see _narration_worker
        self.facts: dict | None = None  # what the job is, for the server's page (unfinished.facts), worked out once
        self.labels: dict[str, dict] = {}  # and what each reader calls it (unfinished.labels), read with them
        self.pieces_total = None  # narrations: how many pieces of audio, once planned
        self.pieces_done, self.counted_at = 0, -1e9  # and how many are made, counted now and then
        self.bytes, self.sized_at, self.sized_state = None, -1e9, None  # how much disk it takes, measured now and then
        self.partial = None  # narrations: latest published part {"release", "audioSeconds", "toToken"}
        self.dir = JOBS / job_id
        # who sent it (Reader.mark): they see it, and may delete it
        self.senders: list[str] = senders(self.dir) if (self.dir / "status.json").exists() else []
        self.state = "queued"
        self.stage = "queued"
        self.progress = 0.0
        self.error = None
        self.started = None
        self.base = 0.0  # progress when this run started: more than 0 for a narration resumed after a restart
        self.saved_at = 0.0
        self.power_off = self.power_off_on_fail = False  # turn the computer off when it ends (power_off.py)
        self.history: list[tuple[float, float]] = []  # (time, progress) for the ETA

    def begin(self):
        """The worker picked the job up."""
        self.state, self.started, self.base = "running", time.monotonic(), self.progress
        self.save()

    def set_progress(self, stage: str, frac: float):
        done = 0.0
        for name, weight in (narrate.STAGES if self.kind == "narrate" else pipeline.STAGES):
            if name == stage:
                done += weight * frac
                break
            done += weight
        if stage != self.stage and self.state == "running":
            log(f"{self.label()}: {STAGE_NAMES.get(stage, stage)}")
        self.stage, self.progress = stage, max(self.progress, min(done, 0.999))
        step = int(self.progress * 10)
        if step > getattr(self, "_logged_step", 0) and self.state == "running":
            self._logged_step = step
            eta = self.eta()
            log(f"{self.label()}: {step * 10} %" + (f", about {hm(eta)} left" if eta else ""))
        now = time.monotonic()
        self.history.append((now, self.progress))
        self.history = [h for h in self.history if now - h[0] < 120]  # last two minutes
        # keep the progress on disk too, so after a restart the phone does not see it fall back to 0
        if self.state == "running" and now - self.saved_at >= 30:
            self.saved_at = now
            try:
                self.save()
            except OSError:
                pass  # the next save will do; reporting progress must never stop the job

    def label(self) -> str:
        return ("narration " if self.kind == "narrate" else "sync ") + self.id[:8]

    def eta(self):
        if self.state != "running" or self.progress < 0.03 or len(self.history) < 2:
            return None
        (t0, p0), (t1, p1) = self.history[0], self.history[-1]
        if p1 <= p0 or t1 - t0 < 5:
            # only what this run did: a resumed narration starts far from 0
            elapsed = time.monotonic() - self.started
            rate = (self.progress - self.base) / elapsed if elapsed > 0 else 0
        else:
            rate = (p1 - p0) / (t1 - t0)
        return round((1 - self.progress) / rate) if rate > 0 else None

    def save(self):
        with _saving:  # the page's choices are saved while a worker may be saving too
            write_json(self.dir / "status.json",
                       {"state": self.state, "stage": self.stage, "progress": self.progress, "error": self.error,
                        "kind": self.kind, **({"heldBy": self.held_by} if self.held_by else {}), **power_off.to_status(self)})

    def view(self):
        """The job as the phone sees it. A failure is said in words (unfinished.for_phone); the raw error
        is for the server's page and its log."""
        return {"id": self.id, "kind": self.kind, "state": self.state, "stage": self.stage,
                "progress": round(self.progress if self.state != "done" else 1.0, 4),
                "etaSeconds": self.eta(), "error": unfinished.for_phone(self.error), "partial": self.partial}


# one job at a time on the GPU: a narration voice and Whisper together need ~12 GB
ONE_JOB = os.environ.get("RACCONTAMI_ONE_JOB") == "1"
device.wanted()  # a typo in RACCONTAMI_DEVICE stops the server here, not at the first sync
address.public_url()  # the same for RACCONTAMI_PUBLIC_URL
pipeline.check_whisper_model(pipeline.WHISPER_MODEL)
from whisper.tokenizer import LANGUAGES as WHISPER_LANGUAGES  # noqa: E402
aligners.check(pipeline.ALIGN_MODELS, set(WHISPER_LANGUAGES), log)
# the share of the graphics card the work may take: the setting at each start, the page while it runs
GPU_SHARE_FILE = DATA / gpu_share.FILE
_share_setting = os.environ.get("RACCONTAMI_GPU_SHARE", "100")
if gpu_share.parse(_share_setting) is None:
    raise ValueError(f"RACCONTAMI_GPU_SHARE={_share_setting!r}: a share in %, from {gpu_share.LOWEST} to 100, such as 50")
gpu_share.write(GPU_SHARE_FILE, gpu_share.parse(_share_setting))
models = pipeline.Models(MODELS_DIR, one_job=ONE_JOB, gpu_share=lambda: gpu_share.read(GPU_SHARE_FILE))
jobs: dict[str, JobState] = {}
work: "queue.Queue[str]" = queue.Queue()
narrations: "queue.Queue[str]" = queue.Queue()
stopping = threading.Event()  # the server is ending on purpose (its icon, Ctrl+C): see _narration_worker
HIDDEN = os.environ.get("RACCONTAMI_WINDOWLESS") == "1"  # started without a window (background.py)
_lock = None  # kept open while the server runs: one server per data folder (single.py)
_icon = None  # the icon next to the clock, while there is one (tray.py)
power = power_off.Switch(log=log)


_sending = threading.Lock()


def _sent(j: JobState, reader: Reader | None) -> None:
    """Notes that [reader] sent this job, also when it was here already: the same book is the same job. A server with
    one reader writes nothing down (readers.senders). A pause of another reader ends here: this one is waiting for it."""
    mark = reader.mark if reader else PRIMARY
    with _sending:
        if mark not in j.senders:
            j.senders = [*j.senders, mark]
        if j.senders != senders(j.dir):
            write_senders(j.dir, j.senders)
        if j.held_by and j.held_by != PRIMARY and j.held_by != mark:
            put_back(j)


def _label(j: JobState, given: dict, reader: Reader | None, known: dict | None = None) -> None:
    """Keeps what [reader] calls the job and the device they sent it from: for people, not part of what the job is.
    [known]: see unfinished.write_label."""
    with _sending:
        unfinished.write_label(j.dir, given.get("title"), given.get("device"), reader.mark if reader else PRIMARY, known)
        j.facts = None


def _others_want(j: JobState, reader: Reader | None) -> bool:
    """Takes [reader] off the job when somebody else has sent it too, and says whether that is so: it stays for them."""
    mark = reader.mark if reader else PRIMARY
    with _sending:
        here = {r.mark for r in readers.all()}  # without those who were removed since
        others = [m for m in j.senders if m != mark and m in here]
        if others and j.senders != others:
            j.senders = others
            write_senders(j.dir, others)
        if others and (reader is None or reader.is_primary) and j.held_by == PRIMARY and (j.hold or j.state == unfinished.HELD):
            put_back(j)
        return bool(others)


def _job_of(job_id: str, reader: Reader | None) -> JobState | None:
    """The job, when [reader] may see it: the first reader sees all, the others what they sent."""
    j = jobs.get(job_id)
    return j if j is None or reader is None or reader.is_primary or reader.mark in j.senders else None


def _why_not_hold(j: JobState, reader: Reader | None) -> str | None:
    """Why [reader] may not put the job on hold, in words for them, or None. The first reader always may."""
    if reader is None or reader.is_primary:
        return None
    here = {r.mark for r in readers.all()}
    if any(m != reader.mark and m in here for m in j.senders):
        return "Somebody else on this server is waiting for this book too, so it goes on."
    if j.power_off:
        return "The first reader of this server is waiting for this book to end, so it goes on."
    return None


def _why_not_continue(j: JobState, reader: Reader | None) -> str | None:
    """Why [reader] may not continue the job, or None: only an explicit hold of the first reader is theirs alone to end.
    A hold by no one (such as a server start-up hold) can be continued by whichever sender taps continue first."""
    if reader is None or reader.is_primary or j.held_by != PRIMARY or not (j.hold or j.state == unfinished.HELD):
        return None
    return "The first reader of this server put this on hold: only they can continue it."


def _check_power_off() -> None:
    """Called wherever a job ends or leaves the line. Not while the server is being stopped."""
    if power_off.available() and not stopping.is_set():
        power.check(list(jobs.values()))


def _recovered_status(d: Path):
    """A status for a job whose status.json cannot be read: finished when its result is there,
    to be run again when what the phone sent is there, otherwise None."""
    kind = "narrate" if d.name.startswith("n") else "sync"  # narration ids start with "n" (create_narration)
    if (d / "result.json").exists():
        return {"state": "done", "stage": "done", "progress": 1.0, "error": None, "kind": kind}
    if (d / "meta.json").exists():
        return {"state": "queued", "stage": "queued", "progress": 0.0, "error": None, "kind": kind}
    return None


def _load_existing():
    loaded = []
    for d in JOBS.iterdir():
        if d.name.startswith("upload-") and d.is_file():  # an audiobook that was arriving when the server stopped (_create_job)
            with contextlib.suppress(OSError):
                d.unlink()
            continue
        if (d / DELETED).exists():  # deleted on the phone while it was running, and the server stopped first
            shutil.rmtree(d, ignore_errors=True)
            log(f"  job {d.name[:8]}: deleted on the phone before the last stop; removed")
            continue
        st = d / "status.json"
        if not st.exists():
            continue
        s = read_json(st)
        if not isinstance(s, dict) or "state" not in s:
            s = _recovered_status(d)
            if s is None:
                log(f"  job {d.name[:8]} skipped: its status file cannot be read and it has nothing to resume from")
                continue
            log(f"  job {d.name[:8]}: its status file was damaged (a power cut?); taken as {s['state']}")
        s.setdefault("kind", "sync")
        loaded.append((d, s))

    # unfinished work: with somebody at the keyboard, asked about one by one (see unfinished.py)
    found = [(d, s) for d, s in loaded if unfinished.is_unfinished(d, s)]
    asked = {}
    asked_by_owner = False
    # a hidden console still looks like a keyboard: a question there would wait where nobody can see it
    if found and not HIDDEN and unfinished.interactive():
        asked = unfinished.choose(found, seconds=unfinished.wait_seconds())
        asked_by_owner = True
    elif HIDDEN and tray.why_not() is None:
        # started without a window: there is nowhere to ask, and taking the GPU unasked at login is
        # the opposite of asking. What was waiting or running is kept on hold, and the icon says so.
        asked = {d.name: unfinished.HOLD for d, s in found if s["state"] in ("queued", "running")}
    for d, s in loaded:
        choice = unfinished.LEAVE
        if unfinished.is_unfinished(d, s):
            choice = asked.get(d.name) or unfinished.default_choice(s)
        if choice == unfinished.DELETE:
            shutil.rmtree(d, ignore_errors=True)
            log(f"  job {d.name[:8]}: unfinished; deleted as answered at the start")
            continue
        j = JobState(d.name, s["kind"])
        if s["state"] != "done":
            j.partial = read_json(d / "release.json")  # None when there is no part yet, or the file is damaged
        elif s["kind"] == "narrate":  # finished before pieces were deleted at the end, or stopped right at it
            freed = unfinished.drop_pieces(d)
            if freed:
                log(f"  job {d.name[:8]}: finished; its {freed / 1e6:,.0f} MB of audio pieces deleted, the finished file is kept")
        j.state, j.stage = s["state"], s.get("stage", s["state"])
        j.progress, j.error = float(s.get("progress") or 0.0), s.get("error")
        power_off.from_status(j, s)
        if choice not in (unfinished.CONTINUE, unfinished.HOLD) and isinstance(s.get("heldBy"), str):
            j.held_by = s["heldBy"]  # else the person at the server has decided since
        if choice == unfinished.CONTINUE:  # run again (narrations keep their pieces)
            j.state, j.stage, j.error = "queued", "queued", None
            if j.kind == "sync":
                j.progress = 0.0
            j.save()
            (narrations if j.kind == "narrate" else work).put(j.id)
        elif choice == unfinished.HOLD:
            j.held_by = PRIMARY if asked_by_owner else None
            j.state, j.stage, j.error = unfinished.HELD, unfinished.HELD, None
            j.save()
        jobs[j.id] = j
    power.at_start(list(jobs.values()))


def _worker():
    while True:
        try:
            job_id = work.get(timeout=30)
        except queue.Empty:
            if models.unload_if_idle():
                log("idle for 10 min: models unloaded from the GPU")
            continue
        j = jobs.get(job_id)
        if j is None or j.state != "queued":  # put on hold, or deleted, while it waited
            continue
        if ONE_JOB and models.turn.locked():
            log(f"{j.label()}: waits for the narration to finish (RACCONTAMI_ONE_JOB)")
        # taken before begin(), so a job that waits still shows as queued; the computer stays awake while it runs
        with models.turn, awake.while_working():
            if j.state != "queued":
                continue
            j.begin()
            log(f"{j.label()}: started")
            try:
                meta = json.loads((j.dir / "meta.json").read_text(encoding="utf-8"))
                audio = next(j.dir.glob("audio.*"))
                res = pipeline.run(models, audio, meta["tokens"], meta["lang"],
                                   progress=lambda s, f: j.set_progress(s, f),
                                   transcript_cache=j.dir / "transcript.json", silent=meta.get("silent") or ())
                write_json(j.dir / "result.json", res.to_json())
                j.state, j.stage, j.progress = "done", "done", 1.0
                log(f"{j.label()}: done in {hm(time.monotonic() - j.started)} "
                    f"({res.stats.get('matchedPct')} % of the words found in the audio)")
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                j.state, j.error = "failed", f"{type(e).__name__}: {e}"
                log(f"{j.label()}: FAILED: {j.error}")
            j.save()
        _check_power_off()


def _narration_worker():
    while True:
        j = jobs.get(narrations.get())
        if stopping.is_set():  # the server is being stopped: what waits stays as it is, for the next start
            return
        if j is None or j.cancelled or j.state != "queued":  # deleted, or put on hold, while it waited
            continue
        if ONE_JOB and models.turn.locked():
            log(f"{j.label()}: waits for the sync to finish (RACCONTAMI_ONE_JOB)")
        with _designing:  # a voice being designed has the voice model on the card: not a second one beside it
            pass
        # taken before begin(), so a narration that waits still shows as queued; the computer stays awake while it runs
        with models.turn, awake.while_working():
            if j.cancelled or j.state != "queued":  # the same, while it waited for its turn
                continue
            if ONE_JOB and models.unload_whisper():
                log("Whisper unloaded from the GPU to make room for the voice (RACCONTAMI_ONE_JOB)")
            j.halting = False
            j.begin()
            log(f"{j.label()}: started (preparing the voice can take a few minutes the first time)")

            def stop(j=j) -> bool:
                j.halting = j.halting or j.hold  # stays, also when the hold is taken back while the voice stops
                return j.cancelled or j.halting or stopping.is_set()

            def on_release(info, j=j):
                j.partial = info
                log(f"{j.label()}: part {info['release']} ready for the phone, {hm(info['audioSeconds'])} of audio")

            try:
                res = narrate.run(models, j.dir, DATA, progress=lambda s, f: j.set_progress(s, f),
                                  stop=stop, on_release=on_release,
                                  note=lambda msg, j=j: log(f"{j.label()}: {msg}"))
                if j.cancelled:
                    raise InterruptedError("cancelled")
                write_json(j.dir / "result.json", res.to_json())
                j.state, j.stage, j.progress, j.partial = "done", "done", 1.0, None
                j.hold, j.held_by = False, None  # it ended before the hold took effect
                log(f"{j.label()}: done, {hm(res.duration)} of audio in {hm(time.monotonic() - j.started)}"
                    + (f" ({res.stats['respoken']} pieces read again)" if res.stats.get("respoken") else ""))
            except Exception as e:  # noqa: BLE001
                if j.cancelled:
                    shutil.rmtree(j.dir, ignore_errors=True)
                    log(f"{j.label()}: stopped and deleted (the story was deleted on the phone)")
                    _check_power_off()
                    continue
                if stopping.is_set():
                    # the server is being stopped on purpose: the status on disk still says "running",
                    # which is what makes the next start ask about it. Nothing is marked as failed.
                    log(f"{j.label()}: stopped with the server, its finished pieces are kept")
                    return
                went = None
                with _sending:
                    if j.hold:  # stopped on purpose: every finished piece stays, nothing is marked as failed
                        j.hold = False
                        j.state, j.stage, j.error = unfinished.HELD, unfinished.HELD, None
                        j.save()
                        went = "held"
                    elif j.halting:  # continued while the voice was being stopped for the hold: back in line, not failed
                        j.state, j.stage, j.error = "queued", "queued", None
                        j.save()
                        narrations.put(j.id)
                        went = "queued"
                if went == "held":
                    # the reason to put work on hold is often to leave the GPU to something else
                    busy = any(x.state == "running" for x in jobs.values())
                    freed = not busy and models.unload_now()
                    log(f"{j.label()}: put on hold, its finished pieces are kept"
                        + ("; models unloaded from the GPU" if freed else ""))
                    _check_power_off()
                    continue
                if went == "queued":
                    log(f"{j.label()}: continued before it was on hold; queued")
                    continue
                traceback.print_exc()
                j.state, j.error = "failed", f"{type(e).__name__}: {e}"
                log(f"{j.label()}: FAILED: {j.error}")
            j.save()
            # only now that "done" is written down: a stop between the two must not leave a narration
            # that looks unfinished and has nothing to continue from
            if j.state == "done":
                freed = unfinished.drop_pieces(j.dir)
                if freed:
                    log(f"{j.label()}: its {freed / 1e6:,.0f} MB of audio pieces deleted; the finished file is kept")
        _check_power_off()


def _gpu_name() -> str | None:
    """The name of the card the work runs on, or None on the processor (device.py)."""
    return device.gpu_name(device.pick())


@functools.cache  # asked at every GET /v1/voices, and it stays the same while the server runs
def _gpu_hardware() -> dict:
    """What the graphics card is, for the estimates: all None without one (see _gpu_name)."""
    return device.hardware(device.pick())


def _free_bytes() -> int | None:
    """Free space on the drive the jobs are on, for the server's page."""
    try:
        return shutil.disk_usage(JOBS).free
    except OSError:
        return None


def _show_page() -> None:
    """A second start on this data folder shows the server that runs: its page, where there is a browser."""
    if HEADLESS:
        log("a second start on this data folder was refused: this server goes on")
        return
    import webbrowser

    webbrowser.open(address.own_url())


@asynccontextmanager
async def _lifespan(_app):
    global _lock, _icon
    _lock = single.take(DATA)  # before anything looks at the jobs: see single.py
    if _lock is None:
        log(f"NOT STARTED: a Lùccica server is already running on {DATA}. Use that one (its icon next to the "
            "clock, or its page); stop it first to start another")
        single.ring(DATA)  # brings the running one up, if it listens
        raise RuntimeError("a Lùccica server is already running on this data folder")
    import asyncio

    from .serve import quiet_drops

    asyncio.get_running_loop().set_exception_handler(quiet_drops)  # a phone that hangs up is not an error
    _load_existing()
    if gone := uploads.cleanup(UPLOAD_MAX_AGE_S):
        log(f"{gone} unfinished upload(s) from over a week ago deleted")
    for reader in readers.all():
        try:
            if reader.library and (gone := reader.library.cleanup(UPLOAD_MAX_AGE_S)):
                log(f"{gone} file(s) in the library that no story uses deleted" + ("" if reader.is_primary else f" ({reader.id})"))
        except (OSError, ReaderError) as e:  # a drive that went away: the server starts, the library tries again at the next start
            log(f"the library could not be cleaned up: {e}")
    threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_narration_worker, daemon=True).start()

    code = os.environ.get("RACCONTAMI_TLS_CODE")  # set by serve.py when the link is encrypted
    for_phone, public = address.phone_url(), address.public_url() is not None
    token_file = "RACCONTAMI_TOKEN, where the server is started" if os.environ.get("RACCONTAMI_TOKEN") else DATA / "token.txt"
    waiting = [j for j in jobs.values() if j.state == "queued"]
    held = [j for j in jobs.values() if j.state == unfinished.HELD]
    desk = desktopwindow.current
    # the QR code of the windows: address, token and certificate in one scan (pairing.py); never logged
    pair = address.pair(for_phone, TOKEN)
    icon = tray.start(NAME, work_summary, work_can, hold_everything, continue_everything, stop_server, log, folder=DATA,
                      connect=lambda: connect_window.facts(for_phone, TOKEN, token_file, code, address.own_port(), public), pair=pair,
                      window=desk.show if desk else None, clean_up=clean_up_downloads if narrate.PACKAGED else None)
    _icon = icon

    def startup(token: str | None) -> list:
        """The start-up block's sections (banner.py); [token] None says which file holds it instead."""
        voices = narrate.voices(DATA)
        wrong = address.warning()
        return [
            ("CONNECT THE PHONE   in the app: Settings → Server",
             connect_window.facts(for_phone, token, token_file, code, address.own_port(), public)
             + ([("Warning", wrong, "")] if wrong else [])
             + ([("Readers", "python -m raccontami_sync.readers",
                  "Shows the address, the token and a QR code (pair), and gives other people a token of their own (add).")]
                if HEADLESS else [])),
            ("THIS SERVER", [
                ("Name", NAME, "Shown in the app. RACCONTAMI_NAME changes it."),
                ("GPU", _gpu_name() or "none", "" if device.pick() == "cuda" else "Whisper runs on the processor, which takes much longer."),
                ("GPU share", f"{gpu_share.read(GPU_SHARE_FILE)} %",
                 "Below 100 the work pauses between its steps, so the computer stays usable; jobs take longer. "
                 "RACCONTAMI_GPU_SHARE sets it at each start, the page changes it while jobs run."),
                ("Data", str(DATA), ""),
                ("Page", address.own_url(), "Open it in a browser: it shows the work, puts it on hold or continues it."),
            ] + ([] if HEADLESS else [
                ("Icon", "next to the clock" if icon else "none",
                 "Opens the page and the Connect window, puts the work on hold, stops the server. Windows may "
                 "keep it behind the small arrow there." if icon else tray.unavailable() or ""),
            ])),
            ("MODELS", [
                ("Sync", f"Whisper {pipeline.WHISPER_MODEL}",
                 "Syncs and narrations take turns on the GPU (RACCONTAMI_ONE_JOB)." if ONE_JOB else ""),
                ("Languages", ", ".join(LANG_NAMES.get(k, k) + ("" if aligners.DEFAULTS.get(k) == m else f" ({m})")
                                        for k, m in sorted(pipeline.ALIGN_MODELS.items())),
                 "The phone app offers these. Add more on the server's page, under Languages."),
                ("Voices", "\n".join(f"{LANG_NAMES.get(k, k)}: {v.get('label', v['engine'])}"
                                     for k, v in voices.items()) or "none",
                 "This server does not narrate (RACCONTAMI_SKIP_NARRATION)." if narrate.skipped() else ""),
            ]),
            ("UNFINISHED WORK",
             ([("Resuming", "\n".join(j.label() for j in waiting), "")] if waiting else [])
             + ([("On hold", "\n".join(j.label() for j in held),
                  "Not worked on. Continue them from the server's page, or start the server in a console to be "
                  "asked again.")] if held else [])),
        ]

    # the token goes to the window only, never into a log: logs get shared when asking for help.
    # Without a window what is printed ends in a file, so the token is not printed then either.
    # The same for a server without a desktop whose output nobody is reading: a service's log keeps it
    shown = startup(None if HIDDEN or (HEADLESS and not headless.shows_token()) else TOKEN)
    if serverwindow.current:  # the start-up window first, then the Activity window opens under it
        serverwindow.current.status = lambda: (work_summary(), address.own_url())
        log_block(banner.render(startup(None)), window=(f"Lùccica Server {VERSION}", shown))
        log(f"Lùccica server {VERSION} is running")
    else:
        log(f"Lùccica server {VERSION} is running")
        log_block(banner.render(startup(None)), shown=banner.render(shown))
        if HEADLESS and pair and headless.shows_token() and (picture := pairing.terminal(pair, encoding=sys.stdout.encoding)):
            print(f"{picture}\n{pairing.NOTE}", flush=True)  # on the screen only, never in server.log
    # a later start from the Start menu or a shortcut shows this server instead of refusing (single.py)
    single.listen(DATA, desk.show if desk else _show_page)
    asked = os.environ.get("RACCONTAMI_SHOW_WINDOW") == "1"
    if desk:  # the real window gets the token (in its fields, never in a log) and what it needs to act
        desk.status = lambda: (work_summary(), address.own_url())
        desk.quit_server, desk.has_icon = stop_server, icon is not None
        desk.block(f"Lùccica Server {VERSION}", startup(TOKEN), pair=pair)
        if asked or icon is None:  # without an icon the window is the only way to see and stop the server
            desk.show()
    if icon is not None and HIDDEN and not (desk and asked):
        # no window: without a word, a double click would seem to do nothing
        icon.announce("The server is running. This icon opens its page, shows how to connect the phone, and stops it."
                      + (f" {len(held)} unfinished job(s) are kept on hold: continue them from this icon's menu."
                         if held else ""))
    yield
    stopping.set()  # also on Ctrl+C: a narration that is still being stopped is not written down as failed
    if HEADLESS:  # asked by a signal (systemctl stop, docker stop, Ctrl+C), there is nobody to end it if it hangs
        _later(LAST_RESORT, _end_now)
    if icon is not None:
        icon.stop()
    if desk:
        desk.stop()


app = FastAPI(title="Lùccica server", version=VERSION, lifespan=_lifespan,
              generate_unique_id_function=lambda route: route.name)  # the reference names a route by its function
OPEN_PATHS = ("/v1/hello", "/")  # no token needed
# what an app cannot see from the other fields of /v1/health (docs/api.md): "code" among a story's files in the
# library, "silent" in a sync, the routes of the notes and of the groups, "pictures" among a story's files, the
# routes of the voices and "voice" in a narration, readers with a token each and "reader" in /v1/health. A name stays for good once a server has said it
CAPABILITIES = ("libraryCode", "syncSilent", "notes", "groups", "libraryPictures", "voiceChoice", "multiUser")
apidoc.install(app, OPEN_PATHS)  # the API reference: /openapi.json, the docs site (tools/export_openapi.py)
# token and size are checked here, before any of a request's body is read (see gate.py)
MAX_UPLOAD = 4 * 1024 ** 3  # an audiobook; long ones are around 1 GB
uploads = Uploads(DATA / "uploads", MAX_UPLOAD)  # audiobooks sent in pieces (uploads.py)
UPLOAD_MAX_AGE_S = 7 * 24 * 3600  # an upload never finished is deleted after a week
MAX_BODY = 64 * 1024 ** 2  # everything else, the text of a long book included
app.add_middleware(Gate, token=lambda given: readers.who(given) is not None, open_paths=OPEN_PATHS, default_limit=MAX_BODY,
                   limits={"/v1/jobs": MAX_UPLOAD, "/v1/notes/": MAX_NOTES_BODY}, guesses=Guesses(log=log))


@app.get("/v1/hello", tags=["Connect"], summary="Is this a Lùccica server?", responses=apidoc.answers(apidoc.Hello))
def hello():
    """No token needed: lets the app's "Search local network" recognize this server.
    Says only that it is a Lùccica server, its name and version. `app` stays `raccontami`, the name every app searches for."""
    return {"app": "raccontami", "name": NAME, "version": app.version}


@app.get("/v1/health", dependencies=[Depends(auth)], tags=["Connect"], summary="Check the token and what the server can do",
         responses=apidoc.answers(apidoc.Health))
def health(reader: Reader = Depends(auth)):
    kept = reader.library
    return {"ok": True, "version": app.version, "name": NAME, "capabilities": list(CAPABILITIES),
            # whose token it is: always a text, and absent for a first reader who gave no name
            **({"reader": reader.name} if reader.name else {}),
            "gpu": _gpu_name(),
            "freeBytes": _free_bytes(),
            "gpuShare": gpu_share.read(GPU_SHARE_FILE),
            # for the page; absent where the server cannot turn its computer off, or this reader may not
            **({"powerOff": {"pending": power.pending()}} if power_off.available() and reader.is_primary else {}),
            # for the page's "Check for a newer version", asked only when pressed; a Windows app package is
            # updated by Windows, so it has no check and the page says updates arrive by themselves
            "latestUrl": None if narrate.PACKAGED else LATEST,
            "updatesBySelf": narrate.PACKAGED,
            "reportUrl": REPORT,  # the page's "Report a problem"
            # absent when it is turned off: the app then offers nothing of it
            **({"library": {"version": 1, **kept.summary(), "maxFileBytes": MAX_UPLOAD}} if kept else {}),
            "queue": work.qsize(), "languages": sorted(pipeline.ALIGN_MODELS),
            "narration": {lang: v.get("label", v["engine"]) for lang, v in narrate.voices(DATA).items()},
            # the voices a text or a narrator can be given, per language (none: one voice only). The default is last here,
            # and first in /v1/voices: apps up to 0.9.3 give the first narrator the default without naming it and the second
            # one the first voice of this list, so with the default first both would have the same voice
            "voices": {lang: sorted(known, key=lambda v: v["default"]) for lang in narrate.voices(DATA) if (known := _voices_of(lang))}}


def _outdated(j: JobState) -> bool:
    """A finished job whose result predates the current sync format is redone
    (the transcript is cached, so this only reruns matching and alignment)."""
    if j.state != "done":
        return False
    try:
        return json.loads((j.dir / "result.json").read_text(encoding="utf-8")).get("version", 1) < 3
    except Exception:
        return True


def _ready(value) -> JSONResponse:
    """[value] as the answer FastAPI would make of it, already written out, in the route's own thread. FastAPI walks through a
    value before it writes it, for the kinds JSON does not have, and does so in the loop that serves everybody: a list of every
    book would keep all the others waiting. For what is large, or asked for all the time, and is JSON as it is."""
    return JSONResponse(value)


def _json_file(file: Path) -> Response:
    """A JSON file the server wrote, as it is on the drive: a long book's word times are megabytes, which nobody here has to read."""
    return Response(file.read_bytes(), media_type="application/json")


@app.post("/v1/jobs", dependencies=[Depends(auth)], tags=["Sync an audiobook"], summary="Send an audiobook and its text",
          openapi_extra=apidoc.body(apidoc.SyncUpload, "multipart/form-data"),
          responses=apidoc.answers(apidoc.Job, {400: "meta does not fit, or the server does not have the language"}))
async def create_job(request: Request, reader: Asking = None):
    # read here, not with File/Form: a long book's meta is over Starlette's 1 MB per field
    try:
        audio, meta = await read_job_form(request, meta_limit=MAX_BODY)
    except ClientDisconnect:
        return _hung_up()
    try:
        return await run_in_threadpool(_create_job, audio, meta, reader)
    finally:
        await request.close()  # the form's temporary file: the audio has been copied out of it


def _silent(m: dict, tokens: list[str]) -> list[int]:
    """The words that are in the text but not in the audio (the symbols that mark who narrates, a block of code), by
    their number, in order and each once. ValueError when they do not fit."""
    silent = m.get("silent", [])
    if not isinstance(silent, list) or not all(isinstance(k, int) and not isinstance(k, bool) and 0 <= k < len(tokens) for k in silent):
        raise ValueError("silent")
    return sorted(set(silent))


def _sync_meta(m, what: str = "meta") -> tuple[str, list[str], list[int]]:
    """The language, words and silent words of a sync, checked: 400 in plain words when they do not fit. [what] is
    where they came: the form's meta field or the body."""
    try:
        lang, tokens = m["lang"], m["tokens"]
        assert isinstance(lang, str) and isinstance(tokens, list) and tokens
        assert all(isinstance(t, str) for t in tokens)
        "".join(tokens).encode("utf-8")  # half of a character pair could not be written down
    except Exception:
        raise HTTPException(status_code=400, detail=f"{what} must be JSON with lang and a non-empty tokens list")
    try:
        silent = _silent(m, tokens)
    except ValueError:
        raise HTTPException(status_code=400, detail="silent must be a list of numbers of words in tokens, from 0")
    if lang not in pipeline.ALIGN_MODELS:
        raise HTTPException(status_code=400, detail=languages.missing(lang))  # plain words: the phone shows them
    return lang, tokens, silent


def _create_job(audio: UploadFile, meta: str, reader: Reader | None = None):
    try:
        m = json.loads(meta)
    except Exception:
        raise HTTPException(status_code=400, detail="meta must be JSON with lang and a non-empty tokens list")
    lang, tokens, silent = _sync_meta(m)
    tmp = JOBS / f"upload-{secrets.token_hex(6)}"
    try:
        h = hashlib.sha256()
        with open(tmp, "wb") as f:
            while chunk := audio.file.read(1 << 20):
                h.update(chunk)
                f.write(chunk)
        with _creating:
            return _job_from_file(tmp, h, audio_suffix(audio.filename or ""), m, lang, tokens, silent, reader)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)  # still there only when it could not become a job: a full drive, for one


# a job is looked for and made as one: the same book sent twice at once (a phone that gave up waiting and tries again) would
# otherwise find the first one's folder half made, and delete it with the audio in it
_creating = threading.Lock()
_finishing = threading.Lock()  # the same for an upload, which takes longer: its bytes are read first. Taken before _creating
_made_from: dict[str, str] = {}  # upload -> the job it became, for a phone that did not get the answer; the last ones
MADE_KEPT = 200


def _job_from_file(tmp: Path, h, suffix: str, m: dict, lang: str, tokens: list[str], silent: list[int],
                   reader: Reader | None = None):
    """A sync job from a received audiobook at [tmp], whose bytes [h] has hashed. The id is the hash of
    the audio and the words, so the same book sent again, in one request or in pieces, is the same job.
    The caller holds _creating."""
    h.update(retext.words_key(lang, tokens, silent))
    job_id = h.hexdigest()[:20]

    if job_id in jobs and jobs[job_id].state != "failed" and not _outdated(jobs[job_id]):
        tmp.unlink()
        _label(jobs[job_id], m, reader)
        _sent(jobs[job_id], reader)
        return jobs[job_id].view()

    j = JobState(job_id)
    transcript, known = None, unfinished.labels(j.dir)
    if (j.dir / "transcript.json").exists():
        transcript = (j.dir / "transcript.json").read_text(encoding="utf-8")
    if j.dir.exists():
        shutil.rmtree(j.dir)
    j.dir.mkdir(parents=True)
    if transcript is not None:
        (j.dir / "transcript.json").write_text(transcript, encoding="utf-8")
    tmp.replace(j.dir / f"audio{suffix}")
    (j.dir / "meta.json").write_text(json.dumps({"lang": lang, "tokens": tokens, "silent": silent}, ensure_ascii=False), encoding="utf-8")
    _label(j, m, reader, known)
    _sent(j, reader)
    j.save()
    jobs[job_id] = j
    work.put(job_id)
    log(f"{j.label()}: received from the phone, {LANG_NAMES.get(lang, lang)}, {len(tokens):,} words, "
        f"{(j.dir / f'audio{suffix}').stat().st_size / 1e6:.0f} MB of audio; queued")
    return j.view()


# ---- audiobooks sent in pieces: a send that stops goes on from where it stopped (uploads.py)

def _hung_up() -> Response:
    """The phone went away in the middle of its body (Wi-Fi lost, app closed): an ordinary event, nothing was kept and
    nobody is left to answer. The 499 only ends the request properly, so that the server prints no traceback."""
    return Response(status_code=499)


def _upload_error(e: UploadError):
    return HTTPException(status_code=e.status, detail=str(e))


@app.post("/v1/uploads", dependencies=[Depends(auth)], tags=["Jobs"], summary="Start sending an audiobook in pieces",
          responses=apidoc.answers(None, {400: "size is missing or not a number", 413: "The file is larger than the server takes",
                                         507: "The file is larger than the free space of the server's drive"}))
def start_upload(body: dict = Body(...)):
    try:
        return uploads.start(body.get("size"), str(body.get("name") or ""))
    except UploadError as e:
        raise _upload_error(e)


@app.get("/v1/uploads/{upload_id}", dependencies=[Depends(auth)], tags=["Jobs"], summary="How much of an upload the server has",
         responses=apidoc.answers(None, {404: "The server does not know the upload: start again"}))
def upload_status(upload_id: str):
    try:
        return uploads.view(upload_id)
    except UploadError as e:
        raise _upload_error(e)


@app.put("/v1/uploads/{upload_id}", dependencies=[Depends(auth)], tags=["Jobs"], summary="Send the next piece",
         responses=apidoc.answers(None, {404: "The server does not know the upload", 409: "The piece does not start where the file ends",
                                         400: "The piece goes past the end", 413: "The piece is too large",
                                         507: "The drive is full: free space, then send this piece again"}))
async def upload_piece(upload_id: str, offset: int, request: Request):
    piece = bytearray()
    try:
        async for part in request.stream():
            piece += part
            if len(piece) > PIECE_LIMIT:  # not after all of it is in memory
                raise _upload_error(UploadError(413, PIECE_TOO_LARGE))
    except ClientDisconnect:
        return _hung_up()
    try:
        return await run_in_threadpool(uploads.append, upload_id, offset, piece)
    except UploadError as e:
        raise _upload_error(e)


@app.post("/v1/uploads/{upload_id}/job", dependencies=[Depends(auth)], tags=["Jobs"], summary="Sync a finished upload",
          openapi_extra=apidoc.body(apidoc.SyncMeta),
          responses=apidoc.answers(apidoc.Job, {400: "The body does not fit, or the language is missing",
                                                404: "The server does not know the upload", 409: "Not every byte has arrived yet"}))
def job_from_upload(upload_id: str, body: dict = Body(...), reader: Asking = None):
    lang, tokens, silent = _sync_meta(body)
    with _finishing:
        made = _job_of(_made_from.get(upload_id, ""), reader)
        if made is not None and made.state != "failed" and retext.same_text(made.dir, lang, tokens, silent):
            return made.view()  # asked again: the answer was lost on the way
        try:
            part = uploads.complete_file(upload_id)
            suffix = uploads.suffix(upload_id)
        except UploadError as e:
            raise _upload_error(e)
        with open(part, "rb") as f:
            h = hashlib.file_digest(f, "sha256")
        with _creating:
            view = _job_from_file(part, h, suffix, body, lang, tokens, silent, reader)
        uploads.remove(upload_id)  # the file has moved into the job (or was dropped as already there)
        _made_from[upload_id] = view["id"]
        while len(_made_from) > MADE_KEPT:
            del _made_from[next(iter(_made_from))]
        return view


@app.post("/v1/jobs/{job_id}/retext", dependencies=[Depends(auth)], tags=["Jobs"], summary="Sync the same audiobook with new text",
          openapi_extra=apidoc.body(apidoc.SyncMeta),
          responses=apidoc.answers(apidoc.Job, {400: "The body does not fit, or the language is missing",
                                                404: "The server does not know the job: send the story again",
                                                409: "The job cannot give its audio (not listened to yet, a narration, another language)"}))
def retext_job(job_id: str, body: dict = Body(...), reader: Asking = None):
    """A new sync job with the old job's audio and transcript and new words: the phone read the
    book again (see retext.py), and nothing has to be sent or transcribed again."""
    lang, tokens, silent = _sync_meta(body, "body")
    source = _job_of(job_id, reader)
    if source is None:
        raise HTTPException(status_code=404, detail=unfinished.JOB_GONE)
    # the very words that job synced (the phone could not download its result): its result is the answer
    if source.kind == "sync" and source.state in ("queued", "running", "done") and not _outdated(source) \
            and retext.same_text(source.dir, lang, tokens, silent):
        return source.view()

    with _creating:
        return _retext(source, body, lang, tokens, silent, reader)


def _retext(source: JobState, body: dict, lang: str, tokens: list[str], silent: list[int], reader: Reader | None) -> dict:
    """The new job of retext_job(). The caller holds _creating."""
    new_id = retext.job_id(source.dir, lang, tokens, silent)
    if new_id in jobs and jobs[new_id].state != "failed" and not _outdated(jobs[new_id]):
        _label(jobs[new_id], body, reader)
        _sent(jobs[new_id], reader)
        return jobs[new_id].view()
    j = JobState(new_id)
    known = unfinished.labels(j.dir)
    if j.dir.exists():
        shutil.rmtree(j.dir)
    try:
        audio = retext.prepare(source.dir, j.dir, lang, tokens, silent)
    except retext.Refused as e:
        raise HTTPException(status_code=409, detail=str(e))
    _label(j, body, reader, known)
    _sent(j, reader)
    j.save()
    jobs[new_id] = j
    work.put(new_id)
    log(f"{j.label()}: new text for the audio of sync {source.id[:8]}, {LANG_NAMES.get(lang, lang)}, {len(tokens):,} words, "
        f"{audio.stat().st_size / 1e6:.0f} MB of audio already here; queued")
    return j.view()


@app.post("/v1/narrations", dependencies=[Depends(auth)], tags=["Narrate a text"], summary="Send a text to narrate",
          openapi_extra=apidoc.body(apidoc.Narration),
          responses=apidoc.answers(apidoc.Job, {400: "The body does not fit, or the server has no voice for the language"}))
def create_narration(body: dict = Body(...), reader: Asking = None):
    try:
        lang, tokens, paragraphs = body["lang"], body["tokens"], body["paragraphs"]
        assert isinstance(lang, str) and isinstance(tokens, list) and tokens and all(isinstance(t, str) for t in tokens)
        assert isinstance(paragraphs, list) and all(isinstance(p, int) for p in paragraphs)
        # the first word to read: what is before it (title page, index) is in the text but not narrated
        start = body.get("start", 0)
        assert isinstance(start, int) and not isinstance(start, bool) and 0 <= start < len(tokens)
        silent = _silent(body, tokens)
        # who narrates from which word on, and the voice of each: see narrate.plan_pieces
        narrators = body.get("narrators", [])
        assert isinstance(narrators, list) and len(narrators) <= 50_000
        assert all(isinstance(p, list) and len(p) == 2 and isinstance(p[0], int) and not isinstance(p[0], bool)
                   and 0 <= p[0] < len(tokens) and isinstance(p[1], str) and len(p[1]) <= 60 for p in narrators)
        assert all(a[0] < b[0] for a, b in zip(narrators, narrators[1:]))
        cast = body.get("cast", {})
        assert isinstance(cast, dict) and len(cast) <= 200
        assert all(isinstance(k, str) and isinstance(v, str) and 0 < len(v) <= 60 for k, v in cast.items())
        cast = {k: voiceshelf.canonical_id(v) for k, v in sorted(cast.items())}
        if not cast or not narrators:  # one voice for everything
            narrators, cast = [], {}
        voice_id = body.get("voice", "")  # who reads it, instead of the language's default
        assert isinstance(voice_id, str) and len(voice_id) <= 60
        voice_id = voiceshelf.canonical_id(voice_id)
        for words in (tokens, (name for _at, name in narrators), cast, cast.values(), (voice_id,)):
            "".join(words).encode("utf-8")  # half of a character pair could not be written down
    except Exception:
        raise HTTPException(status_code=400, detail="body must be JSON with lang, a non-empty tokens list, paragraphs, "
                                                    "and optional start, silent, narrators, cast and voice")
    if len(tokens) - start == sum(k >= start for k in silent):  # a book of code only: it would be a narration of pauses
        raise HTTPException(status_code=400, detail="There is nothing to narrate: every word of this text is marked as not read aloud.")
    # plain words: the phone shows them
    if lang not in pipeline.ALIGN_MODELS:
        raise HTTPException(status_code=400, detail=languages.missing(lang))
    if lang not in narrate.voices(DATA):
        raise HTTPException(status_code=400, detail=languages.no_voice(lang))
    voice = narrate.voices(DATA)[lang]
    # the voice is settled now, also when none was named: a default changed while the text waits is for the next ones
    resolved = voice_id or _default_voice_id(lang)
    if voice_id:
        chosen = narrate.voice_library(DATA, lang).get(voice_id)
        if chosen is None:
            raise HTTPException(status_code=400, detail=f"The server does not have this voice for {languages.name(lang)}. Choose another one.")
        voice = narrate.with_voice(voice, chosen)  # so another default does not make it another narration
    key = {"kind": "narrate", "v": narrate.VERSION, "lang": lang, "tokens": tokens, "paragraphs": paragraphs,
           "voice": {k: v for k, v in voice.items() if k != "python"}}
    if start:
        key["start"] = start  # left out for 0, so books sent before this existed keep their job
    if silent:
        key["silent"] = silent
    if cast:
        key["narrators"], key["cast"] = narrators, cast
    if voice_id:
        # left out without one, so an Italian book sent before voices could be chosen keeps its job. An English one is a
        # new job where VoxCPM2 is installed: English moved to it from Qwen3-TTS, and "voice" above says so
        key["voiceId"] = voice_id
    job_id = "n" + hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:19]
    j = jobs.get(job_id)
    if j is not None and j.state != "failed":
        # the name can arrive later than the job: an app from before it sent one, updated since
        _label(j, body, reader)
        _sent(j, reader)
        return j.view()
    retry = j is not None
    j = JobState(job_id, "narrate")
    j.dir.mkdir(parents=True, exist_ok=True)  # a failed narration keeps its finished pieces
    _label(j, body, reader)
    _sent(j, reader)
    (j.dir / DELETED).unlink(missing_ok=True)  # sent again after being deleted: it is wanted again
    (j.dir / "meta.json").write_text(json.dumps({"lang": lang, "tokens": tokens, "paragraphs": paragraphs, "start": start, "silent": silent,
                                                 "narrators": narrators, "cast": cast, **({"voice": resolved} if resolved else {})},
                                                ensure_ascii=False), encoding="utf-8")
    j.save()
    jobs[job_id] = j
    narrations.put(job_id)
    log(f"{j.label()}: {'sent again' if retry else 'received'} from the phone, {LANG_NAMES.get(lang, lang)}, "
        f"{len(tokens):,} words (about {hm(len(tokens) / 2.5)} of audio); queued")
    return j.view()


# ---- the voices a text can be read with (voices.py): listed, heard, designed, chosen

_designing = threading.Lock()  # one voice at a time: it takes the graphics card
DESIGN_SECONDS = 5 * 60  # one that takes longer is stuck: a fast card needs up to three minutes, when no take is clean
NO_CARD = "This server has no graphics card, and designing a voice needs one. Choose one of the voices it has."
NO_SUCH_VOICE = "The server does not have this voice."
DESIGN_FAILED = "The voice could not be made. Try again; the server's log says why."
_design_jobs: dict[str, dict] = {}  # the voices designed in the background, by job, oldest first; gone with the server
_design_jobs_lock = threading.Lock()
DESIGN_JOBS_KEPT = 50  # of those that ended


def _design_language(lang) -> None:
    """400 when [lang] is not read by the voice model whose voices can be chosen."""
    if not isinstance(lang, str) or lang not in pipeline.ALIGN_MODELS:
        raise HTTPException(status_code=400, detail=languages.missing(lang[:20] if isinstance(lang, str) else ""))
    engine = narrate.voices(DATA).get(lang, {}).get("engine")
    if engine is None and "voxcpm2" in narrate.installed_voices():
        raise HTTPException(status_code=400, detail=languages.no_voice(lang))
    if engine not in (None, "voxcpm2"):
        raise HTTPException(status_code=400, detail=f"This server reads {languages.name(lang)} with a voice model that has one voice only.")


def _has_card() -> bool:
    """Whether the voice model runs on a graphics card. On the processor a design does not end within DESIGN_SECONDS."""
    return _gpu_hardware()["gpu"] is not None


def _can_design(lang: str) -> bool:
    return _has_card() and lang in languages.SAMPLE_TEXT and "voxcpm2" in narrate.installed_voices()


def _design_estimate(engine: str) -> int | None:
    """About how many seconds a voice takes to design on this computer now; None for a voice model that designs none."""
    card = _gpu_hardware()
    return voiceshelf.estimate_design_seconds(engine, card["gpu"], card["vramGb"], card["smCount"],
                                              gpu_share=gpu_share.read(GPU_SHARE_FILE), one_job=ONE_JOB,
                                              history=voiceshelf.read_design_timings(DATA, engine, card["gpu"]))


def _voices_of(lang: str) -> list[dict]:
    return [voiceshelf.public(v) for v in narrate.voice_library(DATA, lang).values()]


def _default_voice_id(lang: str) -> str:
    """The voice that reads [lang] when none is named; empty when the language has no voices to choose from."""
    return next((v["id"] for v in narrate.voice_library(DATA, lang).values() if v["default"]), "")


@app.get("/v1/voices", dependencies=[Depends(auth)], tags=["Voices"], summary="Every voice, by language",
         responses=apidoc.answers(apidoc.VoicesResponse))
def list_voices():
    """The languages the server narrates, each with its voices, the default one first, and about how long the
    design of a new one takes on this computer."""
    out = {}
    for lang, config in narrate.voices(DATA).items():
        known, can_design = _voices_of(lang), config["engine"] == "voxcpm2" and _can_design(lang)
        out[lang] = {"default": next((v["id"] for v in known if v["default"]), ""), "engine": config["engine"],
                     "canDesign": can_design,
                     "designModel": languages.VOICE_MODELS[config["engine"]]["label"] if can_design else None,
                     "designEstimateSeconds": _design_estimate(config["engine"]) if can_design else None, "voices": known}
    return {"gpu": _gpu_hardware()["gpu"], "languages": out}


@app.get("/v1/voices/{voice_id}/sample", dependencies=[Depends(auth)], tags=["Voices"], summary="Hear a voice",
         responses=apidoc.answers({"type": "string", "format": "binary"}, {404: "The server does not have this voice",
                                                                         500: "The sample could not be made"}, media="audio/mp4"))
def voice_sample(voice_id: str, lang: str = ""):
    """The clip the voice is copied from, about ten seconds. `lang` says which voice is meant when two languages
    have one with the same id."""
    from fastapi.responses import FileResponse

    voice_id = voiceshelf.canonical_id(voice_id)
    # looked up among the voices there are: no path is made from what was sent
    voice = (narrate.voice_library(DATA, lang) if lang else voiceshelf.by_id(DATA)).get(voice_id)
    if voice is None or not Path(voice["voice"]).is_file():
        raise HTTPException(status_code=404, detail=NO_SUCH_VOICE)
    try:
        sample = voiceshelf.preview(DATA, voice)
    except (OSError, subprocess.SubprocessError) as e:
        log(f"the sample of voice {voice_id} could not be made: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="The sample of this voice could not be made. The server's log says why.")
    return FileResponse(sample, media_type="audio/mp4")


def _design_fields(body: dict) -> dict:
    """The voice to design, checked: its name, its seed, the words VoxCPM2 is asked with (prompt) and what is written down
    of it (meta). With a description the gender and the sliders may be missing, and are only written down."""
    description = body.get("description")
    if description is not None and not isinstance(description, str):
        raise HTTPException(status_code=400, detail="description must be a text")
    if description and description.strip():
        try:
            description = voiceshelf.clean_description(description)
        except ValueError:
            raise HTTPException(status_code=400, detail="description must be a text in words of at most "
                                                        f"{voiceshelf.MAX_DESCRIPTION} characters")
    else:
        description = None
    gender = body.get("gender")
    if description and gender in (None, ""):
        gender = None
    elif gender not in ("m", "f"):
        raise HTTPException(status_code=400, detail="gender must be m or f")
    traits = {}
    for name in voiceshelf.TRAITS:
        value = body.get(name)
        if description and value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:  # NaN is not either
            raise HTTPException(status_code=400, detail=f"{name} must be a number from 0 to 1")
        traits[name] = float(value)
    label = body.get("label")
    if label is not None and (not isinstance(label, str) or len(label) > 80):
        raise HTTPException(status_code=400, detail="label must be a text of at most 80 characters")
    seed = body.get("seed")
    if seed is None:
        seed = secrets.randbelow(2 ** 31)
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2 ** 32:
        raise HTTPException(status_code=400, detail="seed must be a whole number from 0 to 4294967295")
    label = " ".join((label or "").split())
    if description:
        label = label or voiceshelf.label_from_description(description)
        prompt = voiceshelf.compose_description(description=description)
    else:
        label = label or voiceshelf.auto_label(gender, **traits)
        prompt = voiceshelf.compose_description(gender=gender, **traits)
    meta = {**({"gender": gender} if gender else {}), **traits, **({"description": description} if description else {})}
    return {"label": label, "seed": seed, "prompt": prompt, "meta": meta}


@app.post("/v1/voices/design", dependencies=[Depends(auth)], tags=["Voices"], summary="Design a voice",
          openapi_extra=apidoc.body(apidoc.DesignVoice),
          responses=apidoc.answers(apidoc.Voice, {400: "The body does not fit, or the language has no voices to design",
                                                  409: "Not now: see the detail", 500: "The voice could not be made"}))
def design_voice(body: dict = Body(...)):
    """Makes a voice from a description, or from a gender and three sliders, and answers when it is there: one to a
    few minutes, by the graphics card. It can then read every language that has voices to choose from. A phone that may lock its
    screen meanwhile uses `POST /v1/voices/design-jobs`."""
    wanted = _design_wanted(body)
    give_back = _take_card_for_design()
    try:
        return _make_voice(voiceshelf.new_id(wanted["label"]), **wanted)
    finally:
        give_back()


@app.post("/v1/voices/design-jobs", dependencies=[Depends(auth)], tags=["Voices"], summary="Design a voice in the background",
          openapi_extra=apidoc.body(apidoc.DesignVoice),
          responses=apidoc.answers(apidoc.VoiceDesignJob, {400: "The body does not fit, or the language has no voices to design",
                                                           409: "Not now: see the detail", 500: "The work could not be started"}))
def start_voice_design(body: dict = Body(...)):
    """The same as `POST /v1/voices/design`, but it answers at once: ask `GET /v1/voices/design-jobs/{job_id}` every
    few seconds until `state` is no longer `running`."""
    wanted = _design_wanted(body)
    give_back = _take_card_for_design()
    job_id = "v" + secrets.token_hex(8)
    try:
        voice_id = voiceshelf.new_id(wanted["label"])
        job = {"id": job_id, "state": "running", "voice": None, "error": None, "stage": None, "attempt": None, "maxAttempts": None,
               "estimateSeconds": _design_estimate("voxcpm2"), "_started_at": time.monotonic(), "_ended_at": None}
        started = _design_job_view(job)
        with _design_jobs_lock:
            _design_jobs[job_id] = job
            _prune_design_jobs()
        threading.Thread(target=_design_in_background, args=(job_id, voice_id, wanted, give_back), daemon=True).start()
    except Exception as e:  # noqa: BLE001
        with _design_jobs_lock:
            _design_jobs.pop(job_id, None)
        give_back()
        log(f"the design of a voice could not be started: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail=DESIGN_FAILED)
    return started


def _design_job_view(job: dict) -> dict:
    """A job as the phone gets it: with how long it has run and about how long it still takes, without the clock's own times."""
    elapsed = int(max(0, (job["_ended_at"] or time.monotonic()) - job["_started_at"]))
    estimate, eta = job["estimateSeconds"], None
    if job["state"] == "done":
        eta = 0
    elif job["state"] == "running":
        if job["stage"] in ("cleaning", "saving"):
            eta = 5 if job["stage"] == "cleaning" else 2
        elif estimate is not None and elapsed < estimate:  # past it nobody knows
            eta = max(5, estimate - elapsed)
    return {**{k: v for k, v in job.items() if not k.startswith("_")}, "elapsedSeconds": elapsed, "etaSeconds": eta}


@app.get("/v1/voices/design-jobs/{job_id}", dependencies=[Depends(auth)], tags=["Voices"], summary="Follow the design of a voice",
         responses=apidoc.answers(apidoc.VoiceDesignJob, {404: "The server does not have this voice design job"}))
def voice_design_job(job_id: str):
    """How far it is, and the voice once it is there. The last 50 that ended are kept, until the server is restarted."""
    with _design_jobs_lock:
        job = _design_jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="The server does not have this voice design job.")
        return _design_job_view(job)


def _prune_design_jobs() -> None:
    """Forgets the oldest jobs that ended; one that runs is always kept. The caller holds _design_jobs_lock."""
    ended = [k for k, job in _design_jobs.items() if job["state"] != "running"]
    for k in ended[:-DESIGN_JOBS_KEPT]:
        del _design_jobs[k]


def _design_in_background(job_id: str, voice_id: str, wanted: dict, give_back) -> None:
    def on_stage(stage: str, attempt: int | None, max_attempts: int | None) -> None:
        with _design_jobs_lock:
            _design_jobs[job_id].update(stage=stage, attempt=attempt, maxAttempts=max_attempts)

    ended = {"state": "failed", "error": DESIGN_FAILED}
    try:
        ended = {"state": "done", "voice": _make_voice(voice_id, **wanted, on_stage=on_stage)}
    except HTTPException as e:  # its words are for the phone, and the log has the cause already
        ended["error"] = e.detail
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        log(f"the voice could not be designed: {type(e).__name__}: {e}")
    finally:
        give_back()  # before it is told: a phone that sees the end may ask for the next voice at once
        with _design_jobs_lock:
            _design_jobs[job_id].update(ended, stage=None, attempt=None, maxAttempts=None, _ended_at=time.monotonic())
            _prune_design_jobs()


def _design_wanted(body: dict) -> dict:
    """The voice to design, checked; 400 when the body does not fit or there is no graphics card, 409 when this server
    does not have the voice model."""
    lang = body.get("lang")
    _design_language(lang)
    if not _has_card():
        raise HTTPException(status_code=400, detail=NO_CARD)
    fields = _design_fields(body)
    if not _can_design(lang):
        raise HTTPException(status_code=409, detail="This server cannot design voices: its installer adds the voice model VoxCPM2 "
                                                    "with a language that uses it.")
    return {"lang": lang, **fields}


def _take_card_for_design():
    """Takes the graphics card for one voice, or 409 when something else has it: the phone is told, not kept waiting.
    Returns what gives it back, to be called once, from any thread."""
    if not _designing.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another voice is being designed: wait until it is done.")
    turn, got_turn = models.turn, False  # a lock only with RACCONTAMI_ONE_JOB
    try:
        # with RACCONTAMI_ONE_JOB a job has the card from just before it says "running"
        busy = ADDING["step"] == "narrator" or any(j.state == "running" for j in list(jobs.values()))
        if not busy and ONE_JOB:
            got_turn = turn.acquire(blocking=False)
            busy = not got_turn
        if busy:
            raise HTTPException(status_code=409, detail="Wait until the work running now has ended: designing a voice needs the graphics card.")
    except BaseException:
        _designing.release()
        raise

    def give_back() -> None:
        if got_turn:
            turn.release()
        _designing.release()

    return give_back


def _make_voice(voice_id: str, lang: str, label: str, seed: int, prompt: str, meta: dict, on_stage=None) -> dict:
    """Designs the voice and keeps it. The caller has the graphics card (_take_card_for_design)."""
    log(f"designing a voice: {label}")
    began = time.monotonic()
    clip = voiceshelf.custom_clip(DATA, voice_id)
    with awake.while_working():
        if ONE_JOB:
            models.unload_whisper()  # a small card has no room for both
        _run_design(lang, clip, prompt, seed, on_stage)
        try:
            voice = voiceshelf.save_custom(DATA, voice_id, {"label": label, **meta, "lang": lang, "seed": seed})
        except Exception:
            clip.unlink(missing_ok=True)  # else it would be offered as a voice without a name
            raise
    try:
        voiceshelf.record_design_timing(DATA, "voxcpm2", _gpu_hardware()["gpu"], time.monotonic() - began,
                                        gpu_share=gpu_share.read(GPU_SHARE_FILE))
    except OSError as e:  # the voice is there: only the next estimate knows less
        log(f"how long the voice took could not be written down: {e}")
    log(f"voice designed: {label} ({voice_id})")
    return voiceshelf.public(voice)


_STAGE = re.compile(r"stage: (?:(loading|cleaning|saving)|(generating) (\d+)/(\d+))")  # a line of tools/design_voice.py


def _run_design(lang: str, clip: Path, description: str, seed: int, on_stage=None) -> None:
    """tools/design_voice.py in the voice model's own Python. [on_stage] is told how far it is: (stage, take, takes at most),
    the last two only while generating. What went wrong goes to the log, never to the phone."""
    takes: list[str] = []
    try:
        status, errors, late = _follow_design(
            # with "=", a description that begins with a dash is not taken for an option
            [narrate._voice_python("voxcpm2"), str(paths.REPO / "tools" / "design_voice.py"), lang, str(clip),
             f"--description={description}", "--seed", str(seed)], takes, on_stage)
        if status == 0 and clip.is_file():
            why = None
        elif late:
            why = f"stopped after {DESIGN_SECONDS} s"
        else:
            why = (errors.strip().splitlines() or ["no clip was written"])[-1]
    except (OSError, subprocess.SubprocessError) as e:
        why = f"{type(e).__name__}: {e}"
    if why is None:
        for line in takes:  # how clean each one was
            log(f"  {line}")
    else:
        clip.unlink(missing_ok=True)
        log(f"the voice could not be designed: {why}")
        raise HTTPException(status_code=500, detail=DESIGN_FAILED)


def _follow_design(argv: list[str], takes: list[str], on_stage) -> tuple[int, str, bool]:
    """Runs the program and reads its lines as they come, for DESIGN_SECONDS at most: its exit code, its errors, and
    whether it was stopped for being late. Nothing of it is left when this returns or raises."""
    errors: list[str] = []
    late = threading.Event()
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace", env=narrate.worker_environ("voxcpm2"),
                          creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
                          | getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:  # closes both pipes

        def stop() -> None:
            late.set()
            proc.kill()

        started: list[threading.Thread] = []
        timer = threading.Timer(DESIGN_SECONDS, stop)
        try:
            # its errors are read beside its lines: a full pipe would make it wait for ever
            for t in (threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True), timer):
                t.daemon = True
                t.start()
                started.append(t)
            for line in proc.stdout:
                if line.startswith("take "):
                    takes.append(line.rstrip())
                elif on_stage is not None and (said := _STAGE.fullmatch(line.strip())):
                    on_stage(said[1] or said[2], *(int(n) if n else None for n in said.group(3, 4)))
            proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
            for t in started:
                t.join()
    return proc.returncode, "".join(errors), late.is_set()


@app.put("/v1/voices/default", dependencies=[Depends(auth)], tags=["Voices"], summary="Choose the voice of a language",
         openapi_extra=apidoc.body(apidoc.SetDefaultVoice),
         responses=apidoc.answers(apidoc.DefaultVoiceAnswer, {400: "The language has no voices to choose from, or not this one"}))
def set_default_voice(body: dict = Body(...)):
    """The voice of the narrations that name none, from now on. Those already sent, finished or not, keep theirs."""
    lang, voice_id = body.get("lang"), body.get("voice")
    _design_language(lang)
    known = narrate.voice_library(DATA, lang)
    if isinstance(voice_id, str):
        voice_id = voiceshelf.canonical_id(voice_id)
    if not isinstance(voice_id, str) or (voice_id and voice_id not in known):
        raise HTTPException(status_code=400, detail=f"The server does not have this voice for {languages.name(lang)}.")
    voiceshelf.write_default(DATA, lang, voice_id)
    now = next((v for v in narrate.voice_library(DATA, lang).values() if v["default"]), None)
    label = now["label"] if now else narrate.voices(DATA).get(lang, {}).get("label", "")
    log(f"voice of {languages.name(lang)}: {label}")
    return {"lang": lang, "default": now["id"] if now else "", "label": label}


def _reads_with(j: JobState, voice: dict) -> bool:
    """Whether an unfinished narration needs the clip of [voice]: the voice model reads it again for every piece."""
    if j.kind != "narrate" or j.state not in ("queued", "running", unfinished.HELD):
        return False
    meta, plan = read_json(j.dir / "meta.json") or {}, read_json(j.dir / "plan.json") or {}
    # one sent before the voice was always written down, and not started yet, will be read by the default of that moment
    named = meta.get("voice") or ("" if plan else _default_voice_id(meta.get("lang")))
    return (voice["id"] in map(voiceshelf.canonical_id, (named, *(meta.get("cast") or {}).values()))
            or voice["voice"] in ((plan.get("voice") or {}).get("voice"), *(plan.get("voices") or {}).values()))


@app.delete("/v1/voices/{voice_id}", dependencies=[Depends(auth)], tags=["Voices"], summary="Delete a designed voice",
            responses=apidoc.answers(apidoc.DeletedVoice, {400: "Not a designed voice", 404: "The server does not have this voice",
                                                           409: "An unfinished narration is read with it"}))
def delete_voice(voice_id: str):
    """Only the voices designed from the app can be deleted. A language that had it as its default goes back to the
    built-in one; finished narrations stay."""
    voice_id = voiceshelf.canonical_id(voice_id)
    voice = voiceshelf.by_id(DATA).get(voice_id) if voiceshelf.SAFE_ID.match(voice_id) else None
    if voice is None:
        raise HTTPException(status_code=404, detail=NO_SUCH_VOICE)
    if not voice["custom"]:
        raise HTTPException(status_code=400, detail="Only a voice you designed can be deleted.")
    if any(_reads_with(j, voice) for j in list(jobs.values())):
        raise HTTPException(status_code=409, detail="A narration that is not finished is read with this voice. Finish it or delete it first.")
    if not voiceshelf.delete_custom(DATA, voice_id):
        raise HTTPException(status_code=404, detail=NO_SUCH_VOICE)
    log(f"voice deleted: {voice['label']} ({voice_id})")
    return {"deleted": voice_id}


@app.get("/v1/jobs/{job_id}/audio", dependencies=[Depends(auth)], tags=["Narrate a text"], summary="Download the narration, or a part of it",
         responses=apidoc.answers({"type": "string", "format": "binary"}, {404: "Unknown narration, or no such part",
                                                                         409: "The narration is not done yet"}, media="audio/mp4"))
def job_audio(job_id: str, part: int = 0, reader: Asking = None):
    from fastapi.responses import FileResponse

    j = _job_of(job_id, reader)
    if j is None or j.kind != "narrate":
        raise HTTPException(status_code=404, detail="unknown narration")
    if part:
        f = j.dir / f"partial-{part}.m4a"
        if not f.exists():
            raise HTTPException(status_code=404, detail="no such part (a newer one may be out)")
        log(f"{j.label()}: the phone is downloading part {part}")
        return FileResponse(f, media_type="audio/mp4", filename=f.name)
    if j.state != "done":
        raise HTTPException(status_code=409, detail=f"narration is {j.state}")
    log(f"{j.label()}: the phone is downloading the finished narration")
    return FileResponse(j.dir / "audio.m4a", media_type="audio/mp4", filename="audio.m4a")


@app.delete("/v1/jobs/{job_id}", dependencies=[Depends(auth)], tags=["Jobs"], summary="Delete a job",
            responses=apidoc.answers(apidoc.Deleted, {403: "`everyone` is for the first reader", 404: "Unknown job",
                                                     409: "A sync that is running ends by itself"}))
def delete_job(job_id: str, everyone: bool = False, reader: Asking = None):
    """Deletes a narration (a running one stops within seconds), or a sync the server is not working
    on: the phone syncs it itself now, or no longer has the story. A running sync ends by itself.
    When another reader sent the same book, it stays for them. `everyone`: also then (the server's page)."""
    if everyone and reader is not None:
        admin_auth(reader)
    j = _job_of(job_id, reader)
    if j is None:
        raise HTTPException(status_code=404, detail="unknown job")
    if not everyone and _others_want(j, reader):
        log(f"{j.label()}: deleted by one reader; kept for the others who sent it")
        return {"deleted": job_id}
    if not unfinished.can_delete({"state": j.state, "kind": j.kind}):
        raise HTTPException(status_code=409, detail="a sync that is running cannot be stopped: it ends by itself, "
                                                    "usually within minutes")
    j.cancelled = True
    jobs.pop(job_id, None)
    if j.state != "running":  # a running one is removed by its worker once the voice stops
        j.state = "deleted"  # a worker that already took it from the line skips it
        shutil.rmtree(j.dir, ignore_errors=True)
        log(f"{j.label()}: deleted")
    else:
        # the worker may not get to it before the server stops: this mark makes the next start
        # finish the deletion instead of narrating a story the phone no longer has
        try:
            (j.dir / DELETED).touch()
            write_senders(j.dir, [])  # sent again before that, it is only theirs who send it
        except OSError:
            pass
    _check_power_off()  # it may have been the last one waited for
    return {"deleted": job_id}


SYNC_CANNOT_HOLD = ("a sync that is running cannot be put on hold: it has no place to stop and pick up again. "
                    "It ends by itself, usually within minutes")


def put_on_hold(j: JobState, by: str | None = PRIMARY) -> str | None:
    """Stops working on a job and keeps everything it has made; returns why not, or None.
    A narration that is running stops within seconds (it still says "running" until it has); a job
    that waits is taken out of the line. Used by the server's page and by its icon. [by]: who asks
    (Reader.mark, PRIMARY for the first reader; None for a hold by no one). The first reader's hold
    replaces an extra reader's or a no-one hold, never the other way round."""
    if j.state == "queued":
        j.held_by = by
        j.state, j.stage = unfinished.HELD, unfinished.HELD
        j.save()
        log(f"{j.label()}: put on hold while it waited")
        _check_power_off()  # cancels its own choice, or it was the last one waited for
    elif j.state == "running" and j.kind == "narrate":
        if not j.hold or by == PRIMARY:
            j.held_by = by
        j.hold = True
        if j.power_off:  # cancelled at once, not when the voice has stopped
            power.choose(j, False, False)
    elif j.state == "running":
        return SYNC_CANNOT_HOLD
    elif j.state != unfinished.HELD:
        return f"this job is {j.state}: there is nothing to put on hold"
    elif by == PRIMARY and j.held_by != PRIMARY:
        j.held_by = PRIMARY
        j.save()
    return None


def put_back(j: JobState) -> str | None:
    """Puts a job on hold, or a narration that stopped with finished pieces, back in line; returns why not, or None."""
    if j.state in ("queued", "running"):
        j.hold, j.held_by = False, None  # asked to continue before the hold took effect
        return None
    if not unfinished.can_continue(j.dir, {"state": j.state, "kind": j.kind}):
        return f"this job is {j.state}: there is nothing to continue"
    j.state, j.stage, j.error, j.held_by = "queued", "queued", None, None
    if j.kind == "sync":
        j.progress = 0.0
    j.save()
    (narrations if j.kind == "narrate" else work).put(j.id)
    log(f"{j.label()}: continued; queued")
    return None


def hold_everything() -> str | None:
    """Everything that can be put on hold is: first what waits (or the next in line would start the
    moment the running one stops), then what runs. What an extra reader has put on hold is on hold for the first one from
    now on. Returns what could not be, for the reader."""
    for j in [x for x in list(jobs.values()) if x.state in ("queued", unfinished.HELD)]:
        put_on_hold(j)
    refused = [put_on_hold(j) for j in list(jobs.values()) if j.state == "running"]
    return "A sync is still running: it cannot be put on hold, and ends by itself." if any(refused) else None


def continue_everything() -> str | None:
    """Continues what is on hold. A narration that stopped with an error is left to be continued one by one."""
    for j in [x for x in list(jobs.values()) if x.state == unfinished.HELD]:
        put_back(j)
    return None


def work_summary() -> tuple[str, str]:
    """What the server is doing, in a word for the colour of the icon and a line for its tip."""
    all_jobs = list(jobs.values())
    running = [j for j in all_jobs if j.state == "running"]
    waiting = sum(j.state == "queued" for j in all_jobs)
    held = sum(j.state == unfinished.HELD for j in all_jobs)
    if running:
        j = running[0]
        text = ("narrating" if j.kind == "narrate" else "syncing") + f", {int(j.progress * 100)} %"
        if j.hold:
            text = "stopping, to be kept on hold"
        more = len(running) - 1 + waiting
        return "working", text + (f"; {more} more in line" if more else "") + (f"; {held} on hold" if held else "")
    if waiting:
        return "working", f"{waiting} job(s) about to start"
    if held:
        return "hold", f"{held} job(s) on hold, nothing is being worked on"
    return "idle", "nothing to do"


def work_can() -> dict:
    all_jobs = list(jobs.values())
    return {"hold": any(j.state == "queued" or (j.state == "running" and j.kind == "narrate" and not j.hold) for j in all_jobs),
            "continue": any(j.state == unfinished.HELD for j in all_jobs)}


def clean_up_downloads() -> None:
    """The icon's "Remove the downloaded programs and models" (Windows app package): the questions in a program of
    their own, then the removal in another that waits for this server to stop, since it runs from those packages."""
    pythonw = str(Path(sys.executable).with_name("pythonw.exe"))
    env = {**os.environ, "PYTHONPATH": str(paths.REPO)}  # the server's own code, not the packages being removed
    asked = subprocess.run([pythonw, "-m", "raccontami_sync.cleanup", "ask", "--home", str(paths.HOME)], env=env)
    if asked.returncode not in (cleanup.DOWNLOADS, cleanup.WITH_DATA):
        return
    subprocess.Popen([pythonw, "-m", "raccontami_sync.cleanup", "remove", "--home", str(paths.HOME)]
                     + (["--with-data"] if asked.returncode == cleanup.WITH_DATA else []),
                     env=env, cwd=str(paths.HOME), close_fds=True,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    log("removing the downloaded programs and models, asked from the icon: the server stops first")
    stop_server()


VOICE_STOPS = 1.5  # seconds for a voice that is speaking to be stopped by its watcher (narrate.py)
LAST_RESORT = 5.0  # seconds the server gets to end by itself, once asked
_leaving = threading.Lock()  # taken once, by the first _leave(), and never given back


def _later(seconds: float, then) -> None:
    timer = threading.Timer(seconds, then)
    timer.daemon = True  # never what the program waits for at its end
    timer.start()


def stop_server() -> None:
    """Stops the server from its icon, its window or POST /v1/server/stop. A narration in progress is stopped first and left as it is on
    disk ("running"), so the next start asks about it; it is never marked as failed. Asked again, it does not wait
    any longer, unless a voice is being stopped: left alone it would go on, on the graphics card."""
    if not stopping.is_set():
        log("stopping, asked from the icon or the page: unfinished work is kept and asked about at the next start")
        stopping.set()
        _later(VOICE_STOPS, _leave)
    elif not any(j.state == "running" and j.kind == "narrate" for j in list(jobs.values())):
        _leave()


def _leave() -> None:
    """Ends the server, once however often it is asked."""
    from . import serve

    if not _leaving.acquire(blocking=False):
        return
    _later(LAST_RESORT, _end_now)
    if not serve.request_exit():
        import signal

        signal.raise_signal(signal.SIGINT)  # started by the uvicorn command: the same as Ctrl+C in its window


def _end_now() -> None:
    """The last resort: something (a library's thread, the graphics card) keeps the program from ending."""
    def tidy():
        log(f"the server did not end by itself in {LAST_RESORT:.0f} s: ended now; unfinished work is kept")
        if _icon is not None:
            _icon.stop()
        if _lock is not None:
            _lock.close()
        if desktopwindow.current:
            desktopwindow.current.stop()

    tidying = threading.Thread(target=tidy, daemon=True)
    tidying.start()
    tidying.join(2)  # what hangs may hang this too
    os._exit(0)


@app.post("/v1/jobs/{job_id}/hold", dependencies=[Depends(auth)], tags=["Jobs"], summary="Put a job on hold",
          responses=apidoc.answers(apidoc.Job, {404: "Unknown job, or another reader's",
                                                409: "It cannot be put on hold now, or somebody else is waiting for it"}))
def hold_job(job_id: str, reader: Asking = None):
    """Stops working on a job and keeps everything it has made. It stays on hold until it is continued. The first reader
    can hold every job; the others one they sent, unless another reader sent the same book too or the computer is to be
    turned off after it."""
    j = _job_of(job_id, reader)
    if j is None:
        raise HTTPException(status_code=404, detail="unknown job")
    with _sending:  # nobody else sends the same book between the question and the hold
        refusal = _why_not_hold(j, reader) or put_on_hold(j, reader.mark if reader else PRIMARY)
    if refusal:
        raise HTTPException(status_code=409, detail=refusal)
    return j.view()


@app.post("/v1/jobs/{job_id}/continue", dependencies=[Depends(auth)], tags=["Jobs"], summary="Continue a job",
          responses=apidoc.answers(apidoc.Job, {403: "The first reader put it on hold: only the first reader continues it",
                                                404: "Unknown job, or another reader's", 409: "There is nothing to continue"}))
def continue_job(job_id: str, reader: Asking = None):
    """Puts a job that is on hold, or a narration that stopped with finished pieces, back in line. Extra readers can
    continue what they put on hold themselves, and jobs held by no one (such as an automatic start-up hold)."""
    j = _job_of(job_id, reader)
    if j is None:
        raise HTTPException(status_code=404, detail="unknown job")
    with _sending:
        if refusal := _why_not_continue(j, reader):
            raise HTTPException(status_code=403, detail=refusal)
        refusal = put_back(j)
    if refusal:
        raise HTTPException(status_code=409, detail=refusal)
    return j.view()


@app.post("/v1/gpu-share", dependencies=[Depends(admin_auth)], tags=["Server page"], summary="Set how much of the graphics card the work takes",
          openapi_extra=apidoc.body(apidoc.GpuShare), responses=apidoc.answers(apidoc.GpuShare, {400: "Not a share from 10 to 100"}))
def set_gpu_share(body: dict = Body(...)):
    """{"share": 10-100}: the share of the graphics card the work may take from now on, running
    work included (gpu_share.py). Until the server stops: then the setting again."""
    share = gpu_share.parse(str(body.get("share", "")))
    if share is None:
        raise HTTPException(status_code=400, detail=f"share: a number from {gpu_share.LOWEST} to 100")
    if share != gpu_share.read(GPU_SHARE_FILE):
        gpu_share.write(GPU_SHARE_FILE, share)
        log(f"graphics card share: {share} %" + (" (full speed)" if share == 100 else ", with pauses between steps"))
    return {"share": share}


@app.post("/v1/jobs/{job_id}/power-off", dependencies=[Depends(admin_auth)], tags=["Server page"],
          summary="Turn the computer off when a job has ended", openapi_extra=apidoc.body(apidoc.PowerOff),
          responses=apidoc.answers(apidoc.PowerOff, {400: "on and onFail are true or false", 404: "Unknown job",
                                                     409: "There is nothing to wait for, or this is not Windows"}))
def set_power_off(job_id: str, body: dict = Body(...)):
    """{"on": bool, "onFail": bool}: turn the computer off when this job has finished, and with "onFail" also
    when it has failed, once nothing else is running or waiting (power_off.py). Windows only."""
    on, on_fail = body.get("on"), body.get("onFail", False)
    if not isinstance(on, bool) or not isinstance(on_fail, bool):
        raise HTTPException(status_code=400, detail="on and onFail: true or false")
    j = jobs.get(job_id)
    if j is None:
        raise HTTPException(status_code=404, detail="unknown job")
    if not power_off.available():
        raise HTTPException(status_code=409, detail="This server cannot turn its computer off.")
    refusal = "this job is being put on hold" if on and j.hold else power.choose(j, on, on_fail)
    if refusal:
        raise HTTPException(status_code=409, detail=refusal)
    log(f"{j.label()}: " + ("the computer turns off when it has " + ("ended, also in failure" if on_fail else "finished")
                            if on else "the computer stays on after it"))
    return {"on": j.power_off, "onFail": j.power_off_on_fail}


@app.post("/v1/power-off/cancel", dependencies=[Depends(admin_auth)], tags=["Server page"], summary="Cancel the shutdown",
          responses=apidoc.answers(apidoc.PowerOffState, {409: "There is none to cancel"}))
def cancel_power_off():
    """Stops the server's countdown to turning the computer off."""
    if not power_off.available() or not power.cancel():
        raise HTTPException(status_code=409, detail="There is no shutdown to cancel.")
    return {"pending": False}


@app.post("/v1/hold", dependencies=[Depends(admin_auth)], tags=["Server page"], summary="Put everything on hold", responses=apidoc.answers(apidoc.Message))
def hold_all():
    """Puts everything that can be on hold: what waits first, then what runs (see hold_everything)."""
    return {"message": hold_everything()}


@app.post("/v1/continue", dependencies=[Depends(admin_auth)], tags=["Server page"], summary="Continue everything on hold",
          responses=apidoc.answers(apidoc.Message))
def continue_all():
    """Continues everything that is on hold."""
    return {"message": continue_everything()}


# ---- The languages, managed from the page (langmanage.py): removed at once, added in the background.
HUB = Path(os.environ["HF_HOME"]) / "hub"
ADDING = {"code": None, "step": None, "error": None}  # the language being added, what it is doing, or why it stopped
_adding_lock = threading.Lock()
LANGUAGES_NOTE = "# The languages installed: set by the installer and by the server's page."


def _job_language(j) -> str | None:
    return (read_json(j.dir / "meta.json") or {}).get("lang")


def _set_languages(langs: list[str]) -> None:
    """The languages written to settings.txt and applied at once: what the server offers and syncs."""
    file = settings.home() / settings.FILE
    try:
        text = file.read_text(encoding="utf-8-sig")
    except OSError:
        text = ""
    file.write_text(settings.set_line(text, "RACCONTAMI_LANGUAGES", ",".join(langs), LANGUAGES_NOTE), encoding="utf-8")
    os.environ["RACCONTAMI_LANGUAGES"] = ",".join(langs)
    current = aligners.align_models(os.environ)
    for code in list(pipeline.ALIGN_MODELS):
        if code not in current:
            del pipeline.ALIGN_MODELS[code]
    pipeline.ALIGN_MODELS.update(current)


@app.get("/v1/languages", dependencies=[Depends(auth)], tags=["Server page"], summary="Every language the server can have")
def list_languages():
    """Every language the server can have: installed or not, its voice, the space it takes, how to add it."""
    return {"languages": langmanage.status(languages.enabled(os.environ), narrate.installed_voices(), HUB, MODELS_DIR, DATA,
                                            narrates=not narrate.skipped()),
            "shared": not langmanage.ours(HUB, MODELS_DIR), "adding": dict(ADDING), "narrator": languages.NARRATOR}


@app.post("/v1/languages/{code}/remove", dependencies=[Depends(admin_auth)], tags=["Server page"], summary="Remove a language",
          openapi_extra=apidoc.body(apidoc.RemoveLanguage, required=False),
          responses=apidoc.answers(errors={400: "The last language, or one that is not installed", 409: "Not now: see the detail"}))
def remove_language(code: str, body: dict = Body(default={})):
    """Removes a language: its word-timing model and its narrator made here are deleted (in the server's own
    models folder only), and the voice models named in "voices" if no remaining language needs them."""
    enabled = languages.enabled(os.environ)
    plan = langmanage.remove_plan(code, enabled, narrate.installed_voices(), HUB, MODELS_DIR, DATA,
                                  envs.voices_root(paths.HOME, paths.TTS, narrate.PACKAGED))
    if plan["refused"]:
        raise HTTPException(status_code=400, detail=plan["refused"])
    if body.get("dryRun"):  # what the page's question says before anything is deleted
        return {"bytes": plan["bytes"], "shared": plan["shared"],
                "unusedVoices": {v: {"label": u["label"], "bytes": u["bytes"]} for v, u in plan["unusedVoices"].items()}}
    if ADDING.get("step") in ("model", "narrator"):  # it may need the voice model, and it writes settings.txt too
        raise HTTPException(status_code=409, detail=f"{languages.name(ADDING['code'])} is being added: wait until it is done.")
    if any(j.state in ("queued", "running", unfinished.HELD) and _job_language(j) == code for j in jobs.values()):
        raise HTTPException(status_code=409, detail=f"{languages.name(code)} still has work on this server. "
                                                    "Finish it or delete it first, then remove the language.")
    voices = [v for v in body.get("voices", []) if v in plan["unusedVoices"]]
    if voices and any(j.state == "running" for j in jobs.values()):
        raise HTTPException(status_code=409, detail="Wait until the work running now has ended: the voice model may be in use.")
    gone = plan["delete"] + [p for v in voices for p in plan["unusedVoices"][v]["delete"]]
    freed = plan["bytes"] + sum(plan["unusedVoices"][v]["bytes"] for v in voices)
    for p in gone:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)
    _set_languages(plan["languages"])
    log(f"language removed: {languages.name(code)}" + (f", with {', '.join(voices)}" if voices else "")
        + (f"; {freed / 1e9:.1f} GB freed" if freed >= 1e8 else f"; {freed / 1e6:.0f} MB freed")
        + (" (models kept: the Hugging Face folder is shared)" if plan["shared"] else ""))
    return {"removed": code, "freedBytes": freed, "shared": plan["shared"]}


def _add_language(code: str, description: str) -> None:
    lang = languages.LANGUAGES[code]
    try:
        ADDING.update(step="model", error=None)
        log(f"adding {lang['name']}: its word-timing model")
        aligners.fetch(lang["aligner"])
        narrator = DATA / "narrators" / f"voxcpm2_{code}_ref.wav"
        if not narrate.skipped() and languages.narrators_to_make([code]) and not narrator.exists():
            ADDING.update(step="narrator")
            log(f"adding {lang['name']}: making its narrator (a few minutes on the graphics card)")
            done = subprocess.run([narrate._voice_python("voxcpm2"), str(paths.REPO / "tools" / "make_narrator.py"), code,
                                   str(narrator), f"--description={description or languages.NARRATOR}"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                  env=narrate.voice_environ(os.environ, "voxcpm2"))
            if done.returncode != 0:
                raise RuntimeError(done.stderr.strip().splitlines()[-1] if done.stderr.strip() else "the narrator could not be made")
        _set_languages(languages.enabled(os.environ) + [code])
        ADDING.update(step="done")
        log(f"language added: {lang['name']}")
    except Exception as e:  # noqa: BLE001  said on the page; the language stays off
        ADDING.update(step=None, error=f"{lang['name']} could not be added: {unfinished.for_phone(str(e)) or e}")
        log(f"adding {lang['name']} failed: {e}")


@app.post("/v1/languages/{code}/add", dependencies=[Depends(admin_auth)], tags=["Server page"], summary="Add a language",
          openapi_extra=apidoc.body(apidoc.AddLanguage, required=False),
          responses=apidoc.answers(errors={400: "Already installed", 404: "A language the server does not know",
                                           409: "Not now: see the detail"}))
def add_language(code: str, body: dict = Body(default={})):
    """Adds a language whose voice model is installed: its word-timing model is downloaded and, for a
    VoxCPM2 language without a narrator, one is made from body "narrator" (a description). In the background;
    GET /v1/languages says how it goes. A language needing a voice model not installed needs the installer."""
    if code not in languages.LANGUAGES:
        raise HTTPException(status_code=404, detail="This language is not one the server knows.")
    if code in languages.enabled(os.environ):
        raise HTTPException(status_code=400, detail=f"{languages.name(code)} is already installed.")
    voice = None if narrate.skipped() else next(iter(languages.voices_needed([code], languages.samples(DATA))), None)
    if voice and voice not in narrate.installed_voices():
        raise HTTPException(status_code=409, detail=f"{languages.name(code)} needs the voice model "
                            f"{languages.VOICE_MODELS[voice]['label']}, which only the installer can add: open it again and tick "
                            f"{languages.name(code)}.")
    if any(j.state == "running" for j in jobs.values()) and not narrate.skipped() and languages.narrators_to_make([code]):
        raise HTTPException(status_code=409, detail="Wait until the work running now has ended: making a narrator needs the graphics card.")
    with _adding_lock:
        if ADDING["step"] in ("model", "narrator"):
            raise HTTPException(status_code=409, detail=f"{languages.name(ADDING['code'])} is being added: wait until it is done.")
        ADDING.update(code=code, step="model", error=None)
    threading.Thread(target=_add_language, args=(code, str(body.get("narrator") or "").strip()), daemon=True,
                     name="add-language").start()
    return {"adding": code}


def _facts(j: JobState, reader: Reader | None) -> dict:
    """What the job is, for [reader]: only the first one sees what somebody else calls it and which device they have."""
    known, by = j.facts, j.labels
    if known is None:  # read once: it takes the whole text of the book
        with _sending:  # a name that comes meanwhile (_label) is not missed
            j.labels, j.facts = unfinished.labels(j.dir), unfinished.facts(j.dir, j.kind)
            known, by = j.facts, j.labels
    return known if reader is None or reader.is_primary else unfinished.facts_for(known, by, reader.mark)


@app.get("/v1/jobs", dependencies=[Depends(auth)], tags=["Server page"], summary="Every job, with details for the page")
def list_jobs(reader: Asking = None):
    """Every job the server knows, for its own page: what the phone sees of each, what it is in words,
    and what can be done with it now. For a reader who is not the first one, the jobs they sent."""
    out = []
    now = time.monotonic()
    for j in list(jobs.values()):
        if _job_of(j.id, reader) is None:
            continue
        details = dict(_facts(j, reader))
        about = unfinished.about(j.dir, j.kind, details)
        if j.kind == "narrate":
            if j.pieces_total is None:
                j.pieces_total = unfinished.pieces_total(j.dir)
            if now - j.counted_at > 10:  # thousands of files: not at every look
                j.counted_at, j.pieces_done = now, unfinished.pieces_done(j.dir)
            details.update(piecesDone=j.pieces_done, piecesTotal=j.pieces_total,
                           audioReadySeconds=(j.partial or {}).get("audioSeconds") if j.state != "done" else None)
        try:
            details["lastWorked"] = int((j.dir / "status.json").stat().st_mtime)
        except OSError:
            details["lastWorked"] = None
        # thousands of files: a finished job is measured once, one that still grows once a minute
        if j.sized_state != j.state or (j.state != "done" and now - j.sized_at > 60):
            j.bytes, j.sized_at, j.sized_state = unfinished.folder_bytes(j.dir), now, j.state
        details["bytes"] = j.bytes
        status = {"state": j.state, "kind": j.kind}
        # the page shows the raw error under its details, and the cause in the reader's language. The raw one can name the
        # folders of this computer: it is for the person who runs it
        error = j.error if reader is None or reader.is_primary else unfinished.for_phone(j.error)
        out.append({**j.view(), "error": error, "about": about, "details": details, "holding": j.hold,
                    "powerOff": j.power_off, "powerOffOnFail": j.power_off_on_fail,
                    "errorHint": unfinished.explain(j.error) if j.state == "failed" else None,
                    "errorCause": unfinished.cause(j.error) if j.state == "failed" else None,
                    "can": {"hold": (j.state == "queued" or (j.state == "running" and j.kind == "narrate" and not j.hold))
                            and not _why_not_hold(j, reader),
                            "continue": unfinished.can_continue(j.dir, status) and not _why_not_continue(j, reader),
                            "delete": unfinished.can_delete(status)}})
    order = {"running": 0, "queued": 1, unfinished.HELD: 2, "failed": 3, "done": 4}
    return _ready(sorted(out, key=lambda v: order.get(v["state"], 5)))


@app.get("/v1/books", dependencies=[Depends(auth)], tags=["Server page"], summary="The books kept on this computer, and the space each takes",
         responses=apidoc.answers(apidoc.Books))
def list_books(reader: Asking = None):
    """Finished jobs and the stories of the library, each book once, largest first. A job and a story that share
    their audio are one book: deleting it means deleting both (see books.py). Each reader sees their own library and
    the jobs they sent; the first reader every job, but not the others' libraries."""
    kept = reader.library if reader else library
    done = [(j.id, j.kind, _facts(j, reader), j.dir) for j in list(jobs.values()) if j.state == "done" and _job_of(j.id, reader)]
    found = books.shelf(kept.folders() if kept else [], done)
    return _ready({"books": found, "bytes": sum(b["bytes"] for b in found)})


# what the page may load and ask: itself, this server, and the one file on GitHub its "Check for a newer version" reads
PAGE_POLICY = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; "
               f"connect-src 'self' {LATEST}; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


@app.get("/", include_in_schema=False)
def page():
    """The server's own page. It holds no secret: what it shows and does goes through the routes
    above, with the token the reader types into it once."""
    from fastapi.responses import FileResponse

    return FileResponse(Path(__file__).with_name("page.html"), media_type="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-cache", "Content-Security-Policy": PAGE_POLICY})


@app.get("/v1/jobs/{job_id}", dependencies=[Depends(auth)], tags=["Jobs"], summary="Follow a job",
         responses=apidoc.answers(apidoc.Job, {404: "The server does not know the job: send it again"}))
def job_status(job_id: str, reader: Asking = None):
    j = _job_of(job_id, reader)
    if j is None:  # still 404, which app 0.1.5 shows as "Server error 404: <detail>"
        raise HTTPException(status_code=404, detail=unfinished.JOB_GONE)
    return j.view()


# ---- reading positions, so another phone or tablet continues where this one stopped

positions = Positions(DATA / "positions.json")


@app.get("/v1/positions", dependencies=[Depends(auth)], tags=["Reading positions"], summary="Where the reader is in every book",
         responses=apidoc.answers(apidoc.Positions))
def all_positions(reader: Reader = Depends(auth)):
    return _ready({"books": reader.positions.all()})


@app.get("/v1/positions/{key}", dependencies=[Depends(auth)], tags=["Reading positions"], summary="Where the reader is in a book",
         responses=apidoc.answers(apidoc.Position, {404: "No position for this book yet"}))
def get_position(key: str, reader: Reader = Depends(auth)):
    found = reader.positions.get(key)
    if found is None:
        raise HTTPException(status_code=404, detail="no position for this book")
    return found


@app.put("/v1/positions/{key}", dependencies=[Depends(auth)], tags=["Reading positions"], summary="Say where the reader is",
         openapi_extra=apidoc.body(apidoc.PositionIn),
         responses=apidoc.answers(apidoc.Position, {400: "The body or the key does not fit"}))
def put_position(key: str, body: dict = Body(...), reader: Reader = Depends(auth)):
    given = valid_position(key, body)
    if given is None:
        raise HTTPException(status_code=400, detail="body must be JSON with token, at and device; the key is the book's hash")
    return reader.positions.put(key, *given)  # the newest known, which may be another device's


# ---- the notes made in the books (notes.py), so another device has them too

notes = Notes(DATA / "notes")


def _book_key(key: str) -> None:
    if not BOOK_KEY.fullmatch(key):
        raise HTTPException(status_code=400, detail="the key is the book's hash")


@app.get("/v1/notes", dependencies=[Depends(auth)], tags=["Notes"], summary="Every book with notes",
         responses=apidoc.answers(apidoc.NotesList))
def list_notes(reader: Reader = Depends(auth)):
    """The books the server keeps notes or delete marks of, the last changed first."""
    return _ready({"books": reader.notes.all()})


@app.get("/v1/notes/{key}", dependencies=[Depends(auth)], tags=["Notes"], summary="One book's notes",
         responses=apidoc.answers(apidoc.BookNotes, {400: "The key does not fit", 404: "No notes for this book"}))
def get_notes(key: str, reader: Reader = Depends(auth)):
    _book_key(key)
    found = reader.notes.get(key)
    if found is None:
        raise HTTPException(status_code=404, detail="no notes for this book")
    return _ready(found)


@app.put("/v1/notes/{key}", dependencies=[Depends(auth)], tags=["Notes"], summary="Send a book's notes and take the merged ones",
         openapi_extra=apidoc.body(apidoc.PutBookNotes),
         responses=apidoc.answers(apidoc.BookNotes, {400: "The body or the key does not fit, or the book would have too many notes",
                                                     507: "The drive is full"}))
def put_notes(key: str, body: dict = Body(...), reader: Reader = Depends(auth)):
    """Merged note by note: of two versions of a note the newer wins, and a note that is missing is not deleted."""
    given = valid_notes(key, body)
    if given is None:
        raise HTTPException(status_code=400, detail="body must be JSON with notes and deleted, and optionally title and "
                                                    "lang; the key is the book's hash")
    try:
        with full_as(HTTPException):
            return _ready(reader.notes.put(key, *given))
    except TooLarge:
        raise HTTPException(status_code=400, detail="This book has more notes than the server keeps.")


@app.delete("/v1/notes/{key}", dependencies=[Depends(auth)], tags=["Notes"], summary="Delete a book's notes from the server",
            responses=apidoc.answers(apidoc.DeletedNotes, {400: "The key does not fit", 404: "No notes for this book"}))
def delete_notes(key: str, reader: Reader = Depends(auth)):
    """For the server's page. The marks go too: a device that has the notes and sends them again brings them back."""
    _book_key(key)
    if not reader.notes.delete(key):
        raise HTTPException(status_code=404, detail="no notes for this book")
    log(f"notes: those of book {key[:8]} deleted")
    return {"deleted": key}


# ---- the groups on the shelf (groups.py)

groups = Groups(DATA / "groups.json")


@app.get("/v1/groups", dependencies=[Depends(auth)], tags=["Book groups"], summary="The groups on the shelf",
         responses=apidoc.answers(apidoc.BookGroups))
def get_groups(reader: Reader = Depends(auth)):
    return _ready(reader.groups.get())


@app.put("/v1/groups", dependencies=[Depends(auth)], tags=["Book groups"], summary="Send the groups and take the merged ones",
         openapi_extra=apidoc.body(apidoc.PutBookGroups),
         responses=apidoc.answers(apidoc.BookGroups, {400: "The body does not fit, or there would be too many groups",
                                                      507: "The drive is full"}))
def put_groups(body: dict = Body(...), reader: Reader = Depends(auth)):
    """Merged group by group, as the notes are. A book is left in one group only: the group changed last."""
    given = valid_groups(body)
    if given is None:
        raise HTTPException(status_code=400, detail="body must be JSON with groups and deleted")
    try:
        with full_as(HTTPException):
            return _ready(reader.groups.put(*given))
    except TooMany:
        raise HTTPException(status_code=400, detail="There are more groups than the server keeps.")


# ---- the library: a copy of each finished story, for another phone (library.py)

def _open_library() -> Library | None:
    where = library_folder(os.environ, DATA)
    if where is None:
        return None
    try:
        return Library(where)
    except OSError as e:  # a drive that is not plugged in must not stop the syncs and narrations
        log(f"the library is off: its folder {where} cannot be used ({e})")
        return None


library = _open_library()


def _library(reader: Reader = Depends(auth)) -> Library:
    """The library of who is asking."""
    kept = reader.library
    if kept is None:
        raise LibraryError(404, "This server keeps no library.")
    return kept


@app.exception_handler(LibraryError)
def _library_error(_request, e: LibraryError):
    return JSONResponse({"detail": str(e), **e.extra}, status_code=e.status)


def _with_position(story: dict, positions: Positions) -> dict:
    position = positions.get(story["textKey"])
    return {**story, "position": position} if position else story


def _job_audio(job_id: str, reader: Reader) -> Path:
    """The audio of a finished job: the audiobook the phone sent, or the narration made from its text."""
    j = _job_of(job_id, reader)
    if j is None:
        raise LibraryError(404, "The server does not have this job: send the audio.")
    if j.state != "done":
        raise LibraryError(409, "The server has not finished this job yet.")
    audio = j.dir / "audio.m4a" if j.kind == "narrate" else next(j.dir.glob("audio.*"), None)
    if audio is None or not audio.is_file():
        raise LibraryError(404, "The server no longer has the audio of this job: send the audio.")
    return audio


@app.get("/v1/library", dependencies=[Depends(auth)], tags=["Library"], summary="Every story the server keeps",
         responses=apidoc.answers(apidoc.Shelf, {404: "This server keeps no library"}))
def list_library(kept: Library = Depends(_library), reader: Reader = Depends(auth)):
    size, places = kept.summary(), reader.positions  # asked once: each time it is looked up whether the reader is still one
    return _ready({"stories": [_with_position(s, places) for s in kept.stories()], "gone": kept.marks(),
                   "bytes": size["bytes"], "freeBytes": size["freeBytes"]})


@app.get("/v1/library/{story_id}", dependencies=[Depends(auth)], tags=["Library"], summary="One story's manifest",
         responses=apidoc.answers(apidoc.StoryWithPosition, {404: "Unknown story", 410: "Deleted: `gone` has the mark"}))
def get_story(story_id: str, kept: Library = Depends(_library), reader: Reader = Depends(auth)):
    return _with_position(kept.get(story_id), reader.positions)


@app.put("/v1/library/{story_id}", dependencies=[Depends(auth)], tags=["Library"], summary="Keep a story, or its newest change",
         openapi_extra=apidoc.body(apidoc.Story),
         responses=apidoc.answers(apidoc.KeptStory, {400: "The manifest does not fit",
                                                     409: "Files are missing: `missing` names them. Send them, then the manifest again",
                                                     410: "Deleted since: `gone` has the mark", 507: "The drive is full"}))
def put_story(story_id: str, body: dict = Body(...), kept: Library = Depends(_library)):
    answer = kept.put(story_id, body)
    if answer["kept"] == "yours":
        log(f"library: story {story_id} kept, {sum(f['bytes'] for f in answer['story']['files'].values()) / 1e6:.0f} MB")
    return answer


@app.delete("/v1/library/{story_id}", dependencies=[Depends(auth)], tags=["Library"], summary="Delete a story from the library",
            responses=apidoc.answers(apidoc.GoneStory, {400: "where, at or device does not fit", 404: "The server never had it",
                                                        409: "Changed after `at`, so it stays: `story` has it"}))
def delete_story(story_id: str, where: str, device: str, at: int | None = None, deviceName: str = "",  # noqa: N803  the name in the address
                 kept: Library = Depends(_library)):
    mark = kept.remove(story_id, where, at, device, deviceName)
    log(f"library: story {story_id} deleted ({where})")
    return {"gone": mark}


@app.post("/v1/library/{story_id}/files/{sha256}", dependencies=[Depends(auth)], tags=["Library"],
          summary="Give a story one of its files", openapi_extra=apidoc.body(apidoc.FileSource),
          responses=apidoc.answers(apidoc.StoredFile, {400: "The body names neither an upload nor a job",
                                                       404: "The upload, or the job's audio, is not there",
                                                       409: "The upload or the job is not finished",
                                                       422: "The bytes have another hash: send them again", 507: "The drive is full"}))
def attach_file(story_id: str, sha256: str, body: dict = Body(...), kept: Library = Depends(_library), reader: Reader = Depends(auth)):
    """The file is a finished upload, or the audio of a finished job, which then does not have to be sent."""
    upload, job = body.get("upload"), body.get("job")
    if isinstance(job, str):
        return kept.attach(story_id, sha256, _job_audio(job, reader))
    if not isinstance(upload, str):
        raise HTTPException(status_code=400, detail="body must be JSON with upload or job")
    try:
        part = uploads.complete_file(upload)
    except UploadError as e:
        if e.status == 404 and kept.has(story_id, sha256):  # asked again: the answer was lost on the way
            return kept.attach(story_id, sha256, None)  # never a path made from what was sent
        raise _upload_error(e)
    try:
        stored = kept.attach(story_id, sha256, part)
    except LibraryError as e:
        if e.status == 422:  # these bytes are of no use to anybody
            uploads.remove(upload)
        raise
    uploads.remove(upload)
    return stored


@app.get("/v1/library/{story_id}/files/{sha256}", dependencies=[Depends(auth)], tags=["Library"], summary="Download a story's file",
         responses=apidoc.answers({"type": "string", "format": "binary"}, {404: "The story does not have this file now"},
                                  media="application/octet-stream"))
def library_file(story_id: str, sha256: str, kept: Library = Depends(_library)):
    """Answers `Range: bytes=N-` with `206`, so a download that stopped goes on from there."""
    from fastapi.responses import FileResponse

    return FileResponse(kept.file(story_id, sha256), media_type="application/octet-stream")


# ---- the readers, each with a token of their own (readers.py): managed by the first one

@app.exception_handler(ReaderError)
def _reader_error(_request, e: ReaderError):
    return JSONResponse({"detail": str(e)}, status_code=e.status)


READERS_BUSY = "Another program is changing the readers, or has their file open: try again"


def _reader_view(reader: Reader) -> dict:
    """A reader for the server's page, with what their phone needs: it holds the token, so it is for the first reader only."""
    kept, url = reader.library, address.phone_url()
    text = address.pair(url, reader.token)
    rows = pairing.modules(text) if text else None
    return {"id": reader.id, "name": reader.name, "isPrimary": reader.is_primary, "createdAt": reader.created_at or None,
            "library": {k: v for k, v in kept.summary().items() if k != "freeBytes"} if kept else None,
            "pairing": {"url": url, "token": reader.token, "code": os.environ.get("RACCONTAMI_TLS_CODE"), "text": text,
                        "qr": ["".join("1" if dark else "0" for dark in row) for row in rows] if rows else None}}


@app.get("/v1/readers", dependencies=[Depends(admin_auth)], tags=["Readers"], summary="Everybody who has a token",
         responses=apidoc.answers(apidoc.ReaderList))
def list_readers():
    """The first reader, then the others in the order they were added, each with what the app needs to connect."""
    found = []
    for r in readers.all():
        with contextlib.suppress(ReaderError):  # removed from the command line at this moment: not in the list, as if asked later
            found.append(_reader_view(r))
    return {"readers": found, "warning": address.warning()}


@app.post("/v1/readers", dependencies=[Depends(admin_auth)], tags=["Readers"], summary="Add a reader",
          openapi_extra=apidoc.body(apidoc.ReaderName),
          responses=apidoc.answers(apidoc.ReaderInfo, {400: "No name", 409: "The name is taken, or there are too many readers",
                                                 503: READERS_BUSY}))
def add_reader(body: dict = Body(...)):
    """Gives somebody a token of their own, with an empty library, no positions, notes or groups."""
    reader = readers.add(body.get("name"))
    log(f"reader added: {reader.name} ({reader.id})")
    return _reader_view(reader)


@app.put("/v1/readers/{reader_id}", dependencies=[Depends(admin_auth)], tags=["Readers"], summary="Rename a reader",
         openapi_extra=apidoc.body(apidoc.ReaderName),
         responses=apidoc.answers(apidoc.ReaderInfo, {400: "No name", 404: "Unknown reader", 409: "The name is taken",
                                                 503: READERS_BUSY}))
def rename_reader(reader_id: str, body: dict = Body(...)):
    """`primary` is the first reader, whose name may also be empty: `/v1/health` then has no `reader`."""
    reader = readers.rename(reader_id, body.get("name"))
    log(f"reader renamed: {reader.name or 'no name'} ({reader.id})")
    return _reader_view(reader)


@app.post("/v1/readers/{reader_id}/rotate", dependencies=[Depends(admin_auth)], tags=["Readers"], summary="Give a reader a new token",
          responses=apidoc.answers(apidoc.ReaderInfo, {400: "The first reader's token is the server's own", 404: "Unknown reader",
                                                 503: READERS_BUSY}))
def rotate_reader(reader_id: str):
    """The old token stops working at once: their phones have to connect again. Their stories stay."""
    reader = readers.rotate(reader_id)
    log(f"reader {reader.id}: a new token; the old one no longer works")
    return _reader_view(reader)


@app.delete("/v1/readers/{reader_id}", dependencies=[Depends(admin_auth)], tags=["Readers"], summary="Remove a reader",
            responses=apidoc.answers(apidoc.RemovedReader, {400: "The first reader cannot be removed", 404: "Unknown reader",
                                                 503: READERS_BUSY}))
def remove_reader(reader_id: str, deleteData: bool = False):  # noqa: N803  the name in the address
    """Their token stops working at once. Their library, positions, notes and groups stay on the server's drive unless
    `deleteData` is given; the jobs they sent stay either way, for the first reader to delete."""
    gone = readers.remove(reader_id, deleteData)
    log(f"reader removed: {reader_id}" + (", with their data" if deleteData and gone else ""))
    return {"removed": reader_id, "dataDeleted": deleteData and gone}


@app.post("/v1/server/stop", dependencies=[Depends(admin_auth)], tags=["Server page"], summary="Stop the server",
          responses=apidoc.answers(apidoc.Stopping))
def stop_from_afar():
    """Ends the server within seconds, as its icon does. Unfinished work is kept. A service or a container set to start
    again by itself comes back."""
    stop_server()
    return {"stopping": True}


# ---- on-phone sync models (made by server/onnx/export_ctc.py)

MODEL_DIR = ONNX


@app.get("/v1/models", dependencies=[Depends(auth)], tags=["Phone models"], summary="The model files the server has",
         responses=apidoc.answers({"type": "array", "items": {"type": "string"}}))
def list_models():
    return sorted(f.name for f in MODEL_DIR.glob("*") if f.name.endswith((".int8.onnx", ".vocab.json")))


@app.get("/v1/models/{name}", dependencies=[Depends(auth)], tags=["Phone models"], summary="Download a model file",
         responses=apidoc.answers({"type": "string", "format": "binary"}, {404: "No such model file"}, media="application/octet-stream"))
def model_file(name: str):
    from fastapi.responses import FileResponse

    # looked up among the files there are. No path is made from what was sent: on Windows, only asking whether
    # \\another-computer\x is there signs in to that computer with this one's user
    if name not in list_models():
        raise HTTPException(status_code=404, detail="no such model file")
    return FileResponse(MODEL_DIR / name, media_type="application/octet-stream", filename=name)


@app.get("/v1/jobs/{job_id}/result", dependencies=[Depends(auth)], tags=["Jobs"], summary="Get the sync file, or a part's",
         responses=apidoc.answers(apidoc.SyncFile, {404: "Unknown job, or no such part", 409: "The job is not done yet"}))
def job_result(job_id: str, part: int = 0, reader: Asking = None):
    j = _job_of(job_id, reader)
    if j is None:
        raise HTTPException(status_code=404, detail=unfinished.JOB_GONE)
    if part:
        f = j.dir / f"partial-{part}.json"
        if not f.exists():
            raise HTTPException(status_code=404, detail="no such part (a newer one may be out)")
        return _json_file(f)
    if j.state != "done":
        raise HTTPException(status_code=409, detail=f"job is {j.state}")
    return _json_file(j.dir / "result.json")
