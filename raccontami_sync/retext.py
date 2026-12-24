"""Same audio, new text: a sync job made from one the server already has.

When the phone reads a book's PDF again (a better cleanup, chapters found), the words change but
the audiobook does not. The new job takes the old job's audio (a hard link, so no copy of a
gigabyte) and its transcript, so the server only matches the new words and times them: minutes
instead of the half hour a transcription takes, and nothing to send again from the phone.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Sequence
from pathlib import Path

AUDIO_KEY = "audio_key.txt"  # which audio a job has, the same through any number of new texts
TRANSCRIPT = "transcript.json"


class Refused(Exception):
    """The old job cannot give its audio. The message is plain words for the phone (no "connection",
    "network", "refused" or "timeout": app 0.1.5 takes those for a server it cannot reach)."""


def audio_key(source: Path) -> str:
    key = source / AUDIO_KEY
    return key.read_text(encoding="utf-8").strip() if key.exists() else source.name


def words_key(lang: str, tokens: list[str], silent: Sequence[int] = ()) -> bytes:
    """What a sync's id is made from besides its audio. [silent] is left out when there is none, so a book
    sent before it existed keeps its job."""
    key = {"lang": lang, "tokens": tokens, **({"silent": list(silent)} if silent else {})}
    return json.dumps(key, ensure_ascii=False).encode()


def job_id(source: Path, lang: str, tokens: list[str], silent: Sequence[int] = ()) -> str:
    """The new job's id: the same audio with the same words is the same job, so sending it twice
    returns the one already made."""
    h = hashlib.sha256(("retext:" + audio_key(source)).encode())
    h.update(words_key(lang, tokens, silent))
    return h.hexdigest()[:20]


def same_text(source: Path, lang: str, tokens: list[str], silent: Sequence[int] = ()) -> bool:
    """Whether [source] already synced exactly these words in this language, with the same ones [silent]: then its
    own result is the answer, and nothing needs doing again (the phone asked after it could not download it)."""
    try:
        meta = json.loads((source / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return meta.get("lang") == lang and meta.get("tokens") == tokens and (meta.get("silent") or []) == list(silent)


def _audio(source: Path, lang: str) -> Path:
    if source.name.startswith("n"):
        raise Refused("A narration has no audiobook to sync again: send the story again.")
    audio = next(source.glob("audio.*"), None)
    if audio is None or not (source / TRANSCRIPT).exists():
        raise Refused("The server has not finished listening to this audiobook yet: send the story again.")
    try:
        old = json.loads((source / "meta.json").read_text(encoding="utf-8")).get("lang")
    except (OSError, ValueError):
        old = None
    if old != lang:
        raise Refused("The audiobook was synced in another language: send the story again.")
    return audio


def prepare(source: Path, target: Path, lang: str, tokens: list[str], silent: Sequence[int] = ()) -> Path:
    """Fills [target] with the old job's audio and transcript and the new words. Returns the audio.
    Raises Refused, leaving nothing behind, when [source] cannot give them."""
    audio = _audio(source, lang)
    target.mkdir(parents=True)
    try:
        try:
            os.link(audio, target / audio.name)
        except OSError:  # another drive, or a file system without hard links
            shutil.copy2(audio, target / audio.name)
        shutil.copy2(source / TRANSCRIPT, target / TRANSCRIPT)
        (target / AUDIO_KEY).write_text(audio_key(source), encoding="utf-8")
        (target / "meta.json").write_text(json.dumps({"lang": lang, "tokens": tokens, "silent": list(silent)}, ensure_ascii=False),
                                          encoding="utf-8")
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target / audio.name
