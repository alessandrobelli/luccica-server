"""Unfinished jobs, asked about when the server starts in a window.

A job is unfinished when it was waiting or running at the last stop, when it was put on hold at an
earlier start, or when it is a narration that stopped with an error and has finished pieces on disk
(closing the server's window in the middle of a narration ends that way).

With somebody at the keyboard the server asks, for each one: continue now? If not: delete the work
done so far? If not either, the job is on hold: it stays on disk, nothing works on it, and the
question comes back at every start until it is continued or deleted.

With nobody to ask (a service, Docker, no console) nothing changes from before: waiting and running
jobs continue, a failed narration stays failed until the phone sends it again, a job on hold stays so.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from . import languages
from .jsonfile import write_json

CONTINUE, HOLD, DELETE, LEAVE = "continue", "hold", "delete", "leave"
HELD = "held"  # the state of a job on hold, in status.json and for the phone

YES = ("y", "yes", "s", "si", "sì")  # also Italian: the question is in English, the habit may not be
NO = ("n", "no")


def pieces_done(job: Path) -> int:
    d = job / "pieces"
    return sum(1 for _ in d.glob("*.wav")) if d.is_dir() else 0


def drop_pieces(job: Path) -> int:
    """Deletes the pieces of audio a finished narration was put together from, and returns the bytes
    freed. They are several times the size of the finished file and nothing reads them again: the
    phone gets audio.m4a and result.json. Kept when the finished file is not there, whatever the
    status says: then the pieces are all there is."""
    pieces = job / "pieces"
    if not pieces.is_dir() or not (job / "audio.m4a").is_file() or not (job / "result.json").is_file():
        return 0
    freed = folder_bytes(pieces)
    shutil.rmtree(pieces, ignore_errors=True)
    return freed


def folder_bytes(job: Path) -> int:
    """How much disk a job takes. A file that goes away while it is counted is simply not counted."""
    total = 0
    for root, _dirs, files in os.walk(job):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


# what a failure usually means, and what to do: the raw error is for whoever reads the log.
# (name of the cause for the page, which says it in the reader's language; marks; the meaning in English)
_CAUSES = (
    ("memory", ("out of memory",), "The graphics card ran out of memory. Close what else is using it (a game, another "
                         "AI program) and continue; on a card under 12 GB, set RACCONTAMI_ONE_JOB=1 in settings.txt."),
    ("disk", ("no space left on device", "errno 28", "not enough space on the disk"),
     "The disk is full. Delete books below, or free space on the drive, then continue."),
    ("audio", ("failed to load audio", "invalid data found when processing input"),
     "The audio file could not be read. Try it in a player; if it plays, convert it to MP3 or M4A and send it again."),
    ("driver", ("cuda error", "no kernel image is available", "found no nvidia driver", "cuda driver"),
     "The graphics card or its driver did not answer. Update the NVIDIA driver, restart the computer, and continue."),
    ("network", ("connectionerror", "getaddrinfo failed", "failure in name resolution", "max retries exceeded"),
     "A model could not be downloaded. Check the internet connection of this computer and continue."),
)


# The same causes as told to the phone, in the job's "error": said from where the phone is (the page's
# "below" and "continue" are the server's page), and with Retry, the app's button that sends a story again.
# None of them may hold a word app 0.1.5 takes for an unreachable server (tests/test_unfinished.py), or it
# would keep waiting instead of saying the job failed.
_FOR_PHONE = {
    "memory": "The server's graphics card ran out of memory. Close what else is using it on that computer (a game, "
              "another AI program), then tap Retry. On a card under 12 GB, set RACCONTAMI_ONE_JOB=1 in the "
              "server's settings.txt.",
    "disk": "The server's disk is full. Delete books on the server's page, or free space on its drive, then tap Retry.",
    "audio": "The server could not read the audio file. Try it in a player; if it plays, convert it to MP3 or M4A and "
             "add the story again.",
    "driver": "The server's graphics card or its driver did not answer. Update the NVIDIA driver, restart that "
              "computer, then tap Retry.",
    "network": "The server could not download a model. Check that the computer is online, then tap Retry.",
}
UNEXPLAINED_FOR_PHONE = "The server stopped with an error it cannot explain. The server's page shows it. Tap Retry to try again."
# a job the server does not know: deleted on its page, or the server now runs on another data folder
JOB_GONE = ("The server no longer has this story: it was deleted there, or the server now uses another data "
            "folder. Tap Retry to send it again.")


def for_phone(error: str | None) -> str | None:
    """A failure as the phone shows it: the cause in words, never the raw error (that stays on the page)."""
    if error is None:
        return None
    return _FOR_PHONE.get(cause(error), UNEXPLAINED_FOR_PHONE)


def explain(error: str | None) -> str | None:
    """A failure in the reader's words, for the causes that have one; None for the rest.

    Whole phrases of the error messages themselves, never single words: an error often carries the
    last lines of a log, and a file path through "torch\\cuda" or "huggingface_hub" says nothing
    about the cause. A wrong explanation is worse than none."""
    found = cause(error)
    return next(meaning for name, _marks, meaning in _CAUSES if name == found) if found else None


def cause(error: str | None) -> str | None:
    """The name of a failure's cause ("memory", "disk", "audio", "driver", "network"), or None."""
    text = (error or "").lower()
    for name, marks, _meaning in _CAUSES:
        if any(mark in text for mark in marks):
            return name
    return None


def is_unfinished(job: Path, status: dict) -> bool:
    state = status.get("state")
    if state in ("queued", "running", HELD):
        return True
    return state == "failed" and status.get("kind") == "narrate" and pieces_done(job) > 0


def default_choice(status: dict) -> str:
    """What happens to an unfinished job when there is nobody to ask: what happened before the question existed."""
    return CONTINUE if status.get("state") in ("queued", "running") else LEAVE


def interactive(stdin=None, stdout=None) -> bool:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    try:
        return bool(stdin and stdout and stdin.isatty() and stdout.isatty())
    except (AttributeError, ValueError):  # no console at all, or a closed one
        return False


def _hm(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60} min" if seconds < 3600 else f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def can_continue(job: Path, status: dict) -> bool:
    """Work that is kept and not being done: on hold, or a narration that stopped with finished pieces."""
    return status.get("state") not in ("queued", "running") and is_unfinished(job, status)


def can_delete(status: dict) -> bool:
    """Any narration (a running one stops within seconds), and a sync the server is not working on:
    a running sync has no place to stop, and ends by itself."""
    return status.get("kind") == "narrate" or status.get("state") != "running"


LABEL = "label.json"  # what the phone calls the story and which device sent it: for people, never for the work


FIRST = "primary"  # the first reader, as readers.PRIMARY (which imports nothing from here)


def labels(job: Path) -> dict[str, dict]:
    """What each reader who sent the job (Reader.mark) calls it and sent it from, who came first first. A label without
    names of readers is the first reader's: there was nobody else, or it is from before there could be."""
    kept = _read(job / LABEL)
    by = kept.get("bySender")
    if isinstance(by, dict):
        return {sender: label for sender, label in by.items() if isinstance(label, dict)}
    return {FIRST: kept} if kept else {}


def write_label(job: Path, title, device, sender: str | None = None, known: dict[str, dict] | None = None) -> None:
    """Keeps the story's name and the sending device beside the job, for the reader [sender] (the first one without).
    Both are optional and come from the phone: kept short, and only as text. The same book is the same job, so another
    reader's label stays as it is. [known]: the labels() of the job from before its folder was made again.

    "title" and "device" at the top are for the person who runs the server: the first reader's, else those of who sent
    it first."""
    # half of a character pair cannot be written: it becomes a "?"
    label = {k: v.strip()[:200].encode("utf-8", "replace").decode("utf-8") for k, v in (("title", title), ("device", device))
             if isinstance(v, str) and v.strip()}
    by = labels(job) if known is None else known
    if label:
        by = {**by, sender or FIRST: label}
    if not by or (not label and known is None):
        return
    top = by.get(FIRST) or next(iter(by.values()))
    try:
        write_json(job / LABEL, {**top, **({"bySender": by} if by.keys() != {FIRST} else {})})
    except OSError:
        pass  # a name for the page is not worth failing a job for


def _shown(label: dict) -> dict:
    return {k: label.get(k) if isinstance(label.get(k), str) else None for k in ("title", "device")}


def facts_for(known: dict, by: dict[str, dict], sender: str) -> dict:
    """facts() as a reader who is not the first one may see them: with the name and the device they sent themselves,
    never another reader's. [by]: labels()."""
    return {**known, **_shown(by.get(sender, {}))}


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def facts(job: Path, kind: str) -> dict:
    """What stays true of a job for as long as it exists: its name (when the phone sent one), its
    language and length, who narrates. Reads the whole text of the book: work it out once per job,
    not at every look."""
    meta, label = _read(job / "meta.json"), _read(job / LABEL)
    tokens = meta.get("tokens") if isinstance(meta.get("tokens"), list) else []
    out = {**_shown(label),
           "lang": meta["lang"] if isinstance(meta.get("lang"), str) and meta["lang"] else None,
           "language": languages.name(meta.get("lang")) if meta.get("lang") else "unknown language",
           "words": len(tokens)}
    try:
        out["sent"] = int((job / "meta.json").stat().st_mtime)
    except OSError:
        out["sent"] = None
    if kind == "narrate":
        start = meta.get("start") if isinstance(meta.get("start"), int) else 0
        out["beginning"] = " ".join(str(t) for t in tokens[start:start + 8])
        out["audioSecondsAbout"] = int(len(tokens) / 2.5)
        cast = meta.get("cast") if isinstance(meta.get("cast"), dict) else {}
        names = {p[1] for p in meta.get("narrators") or [] if isinstance(p, list) and len(p) == 2}
        out["narrators"] = len(names)
        # narrators without a voice of their own share the language's usual one
        out["voices"] = len(set(cast.values())) + (1 if names - set(cast) else 0) if names else 1
    return out


def about(job: Path, kind: str, known: dict | None = None) -> str:
    """One line that lets the reader recognise the job: by its name when the phone sent one, and
    always by its language, its length and, for a narration, its first words."""
    f = known or facts(job, kind)
    name = f'"{f["title"]}": ' if f.get("title") else ""
    if kind != "narrate":
        return f"{name}{'a' if name else 'A'} sync of an audiobook with its text, {f['language']}, {f['words']:,} words"
    return (f"{name}{'a' if name else 'A'} narration, {f['language']}, {f['words']:,} words "
            f"(about {_hm(f['audioSecondsAbout'])} of audio)"
            + (f', beginning "{f["beginning"]} ..."' if f.get("beginning") else ""))


def pieces_total(job: Path) -> int | None:
    """How many pieces of audio the narration is cut into, once it has been planned."""
    pieces = _read(job / "plan.json").get("pieces")
    return sum(1 for p in pieces if isinstance(p, dict) and p.get("say")) if isinstance(pieces, list) else None


def describe(job: Path, status: dict) -> list[str]:
    """A few lines about an unfinished job, for the question at the start."""
    kind = status.get("kind", "sync")
    percent = f"{int(float(status.get('progress') or 0) * 100)} % done"
    try:
        last = time.strftime("%d %b %H:%M", time.localtime((job / "status.json").stat().st_mtime))
    except OSError:
        last = "unknown"
    state = status.get("state")
    how = {"failed": "It stopped with an error (closing the server's window while it works does that).",
           HELD: "It was put on hold at an earlier start.",
           "queued": "It was waiting for its turn."}.get(state, "It was being worked on when the server stopped.")
    lines = [about(job, kind)]
    if kind == "narrate":
        done = pieces_done(job)
        lines.append(f"{percent}" + (f", {done:,} pieces of audio already made" if done else "") + f". Last worked on: {last}.")
    else:
        lines.append(f"Last worked on: {last}. A sync starts again from the beginning (what was heard so far is kept).")
    lines.append(how)
    return lines


def _yes_no(ask, question: str, default: bool) -> bool:
    """Asks until the answer is a yes or a no; Enter alone takes the default."""
    while True:
        answer = ask(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
        if not answer:
            return default
        if answer in YES:
            return True
        if answer in NO:
            return False


def wait_seconds(env=None) -> float:
    """How long the question waits for an answer: RACCONTAMI_ASK_SECONDS, 60 when not set, 0 = for ever."""
    value = (os.environ if env is None else env).get("RACCONTAMI_ASK_SECONDS", "60").strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        return 60.0


def patient(ask, seconds: float):
    """An ask() that gives up after [seconds] without an answer, as if the answers had ended
    (EOFError): a server started with nobody at the keyboard, at login or after a power cut, then
    goes on by itself. Once it has given up it does not ask again: the first question is still
    waiting for a key that may come later, and must not be taken as the answer to another one."""
    if not seconds:
        return ask
    gave_up = threading.Event()

    def asking(question: str) -> str:
        if gave_up.is_set():
            raise EOFError
        box: list = []

        def read():
            try:
                box.append(ask(question))
            except BaseException as e:  # noqa: BLE001  handed to the one who waits
                box.append(e)

        threading.Thread(target=read, daemon=True).start()
        waited = 0.0
        while not box and waited < seconds:
            time.sleep(0.1)
            waited += 0.1
        if not box:
            gave_up.set()
            raise EOFError
        if isinstance(box[0], BaseException):
            raise box[0]
        return box[0]

    return asking


def choose(found: list[tuple[Path, dict]], ask=input, say=print, seconds: float = 0) -> dict[str, str]:
    """Asks about each unfinished job and returns job folder name -> CONTINUE, HOLD or DELETE.
    When the answers end (the window has no keyboard after all, or nobody answered within
    [seconds]), the rest gets what it got before the question existed, and nothing is deleted."""
    choices: dict[str, str] = {}
    ask = patient(ask, seconds)
    say("")
    say(f"  Unfinished work was found: {len(found)} job(s)."
        + (f" Without an answer within {int(seconds)} s, the server goes on by itself: work that was running "
           "continues, and nothing is deleted." if seconds else ""))
    for job, status in found:
        say("")
        for line in describe(job, status):
            say("    " + line)
        try:
            go = _yes_no(ask, "  Continue it now?", default=True)
        except EOFError:
            choices[job.name] = default_choice(status)
            continue
        if go:
            choices[job.name] = CONTINUE
            continue
        try:
            delete = _yes_no(ask, "  Delete the work done so far? This cannot be undone.", default=False)
        except EOFError:
            delete = False  # "do not continue" was said: the work is kept and not started
        choices[job.name] = DELETE if delete else HOLD
        if not delete:
            say("  Kept, on hold: nothing works on it, and you will be asked again at the next start.")
    say("")
    return choices
