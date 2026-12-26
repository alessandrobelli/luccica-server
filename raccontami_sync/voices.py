"""The voices a VoxCPM2 language can be read with: the ones that ship, the ones designed here, the user's own clips.

Each voice is a clip of a few seconds that VoxCPM2 copies, in any language it speaks:

  <repo>/voices/presets/*.wav, voices/voxcpm2_en_ref.wav   the shipped voices (PRESETS), for every language
  <repo>/voices/voxcpm2_it_ref.wav, <data>/narrators/      a language's own narrator, for that language
  <data>/voices/custom/                                    designed from the app (POST /v1/voices/design and design-jobs), every language
  <repo>/voices/<lang>/, <data>/voices/<lang>/             clips somebody put there, for that language

A voices.json beside the clips may say more about each. <data>/default_voices.json holds the voice chosen for a
language when it is not the built-in one.

An id is only ever looked up among the clips found on disk; a path is never made from an id that was sent,
except in custom/, where it must match SAFE_ID.

Standard library only: the GitHub check runs this without the server's packages.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import secrets
import subprocess
import threading
from pathlib import Path

from . import languages, paths
from .jsonfile import read_json, write_json

SAFE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,59}$")
DEFAULTS = "default_voices.json"
PUBLIC = ("id", "label", "gender", "depth", "style", "pace", "default", "builtin", "custom", "rev")  # what the app is told
TRAITS = ("depth", "style", "pace")  # each from 0 to 1, or None when nobody said

# the shipped voices, all made by VoxCPM2 itself (tools/design_voice.py), none of a real person.
# voices/presets/voices.json says the same beside the clips
PRESETS = {
    "doc-male": {"file": "voxcpm2_en_ref.wav", "label": "Documentary (Male)", "gender": "m",
                 "depth": 0.65, "style": 1.0, "pace": 0.55},
    "doc-female": {"file": "presets/doc-female.wav", "label": "Documentary (Female)", "gender": "f",
                   "depth": 0.50, "style": 1.0, "pace": 0.55},
    "deep-male": {"file": "presets/deep-male.wav", "label": "Deep Narrator (Male)", "gender": "m",
                  "depth": 0.95, "style": 0.35, "pace": 0.35},
    "normal-male": {"file": "presets/normal-male.wav", "label": "Warm Narrator (Male)", "gender": "m",
                    "depth": 0.45, "style": 0.20, "pace": 0.50},
    "warm-female": {"file": "presets/warm-female.wav", "label": "Warm Alto (Female)", "gender": "f",
                    "depth": 0.80, "style": 0.25, "pace": 0.40},
    "normal-female": {"file": "presets/normal-female.wav", "label": "Clear Narrator (Female)", "gender": "f",
                      "depth": 0.35, "style": 0.30, "pace": 0.55},
    "it-default": {"file": "voxcpm2_it_ref.wav", "label": "Italian Narrator", "gender": "m",
                   "depth": 0.50, "style": 0.25, "pace": 0.45},
}
OWN = {"it-default": "it"}  # a preset for one language only
# ids of before -> the voice now: apps, default_voices.json and jobs may still say them
LEGACY_IDS = {"bbc-male": "doc-male", "bbc-female": "doc-female"}

_changing = threading.Lock()  # the two JSON files are read, changed and written back
_encoding = threading.Lock()


def canonical_id(voice_id: str) -> str:
    """The id a voice has now, for one that may be from before it was renamed."""
    return LEGACY_IDS.get(voice_id, voice_id)


# ---------------------------------------------------------------- a voice in words

# words that make VoxCPM2 give a voice that crackles, and those that push a woman's voice below its natural range
_DISTORTS = ("rough", "raspy", "gravelly", "hoarse")
_TOO_LOW_FOR_A_WOMAN = ("deep", "bass", "baritone", "low-pitched")

# below 0.35, below 0.70, and from there on
_DEPTH = {"m": ("A bright, clear adult male tenor voice", "A natural, grounded adult male baritone voice",
                "A deep, rich, resonant low adult male baritone-bass voice"),
          "f": ("A clear, bright, crisp adult female voice", "A natural, poised, clear adult female voice",
                "A warm, rich, grounded adult female alto voice with clear resonance")}
_STYLE = ("a warm audiobook storyteller", "an articulate, engaging narrator",
          "a refined British documentary commentator with crisp diction and calm poise")
_PACE = ("at an unhurried, deliberate pace", "at a steady, measured, easy-to-follow pace", "at a crisp, alert, lively pace")
_SOUND = "clean studio recording"  # without it some voices come with a hiss, which every narration then copies


def _third(value: float) -> int:
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("a number from 0 to 1")
    value = min(1.0, max(0.0, value))
    return 0 if value < 0.35 else 1 if value < 0.70 else 2


def describe(gender: str, depth: float, style: float, pace: float) -> str:
    """What VoxCPM2 is asked for, in words. Depth means another thing for each gender: a woman's voice at its lowest
    is a warm alto, never a deep one, which comes out distorted."""
    if gender not in _DEPTH:
        raise ValueError("gender is m or f")
    text = f"{_DEPTH[gender][_third(depth)]}, {_STYLE[_third(style)]}, reading aloud {_PACE[_third(pace)]}, {_SOUND}"
    found = [w for w in _DISTORTS + (_TOO_LOW_FOR_A_WOMAN if gender == "f" else ()) if w in text.lower()]
    assert not found, f"words that distort the voice: {found}"
    return text


def auto_label(gender: str, depth: float, style: float, pace: float) -> str:
    """The name of a designed voice nobody named: "Deep Storyteller, unhurried (Male)"."""
    if gender not in _DEPTH:
        raise ValueError("gender is m or f")
    tone = {"m": ("Light", "Natural", "Deep"), "f": ("Bright", "Clear", "Warm")}[gender][_third(depth)]
    kind = ("Storyteller", "Narrator", "Commentator")[_third(style)]
    speed = (", unhurried", "", ", brisk")[_third(pace)]
    return f"{tone} {kind}{speed} ({'Male' if gender == 'm' else 'Female'})"


def new_id(label: str) -> str:
    """An id for a designed voice: readable, and never one that exists."""
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40].strip("-") or "voice"
    return f"custom-{slug}-{secrets.token_hex(3)}"


# ---------------------------------------------------------------- the default of each language

def read_defaults(data: Path) -> dict[str, str]:
    """Language -> the voice chosen for it. A language that keeps its built-in voice is not in it."""
    found = read_json(Path(data) / DEFAULTS)
    return {k: canonical_id(v) for k, v in found.items() if isinstance(v, str) and v} if isinstance(found, dict) else {}


def write_default(data: Path, lang: str, voice_id: str) -> None:
    """Chooses the voice of [lang]; an empty [voice_id] goes back to the built-in one."""
    with _changing:
        chosen = read_defaults(data)
        chosen.pop(lang, None)
        if voice_id:
            chosen[lang] = canonical_id(voice_id)
        write_json(Path(data) / DEFAULTS, chosen)


def builtin_default_id(lang: str) -> str:
    return "doc-male" if lang == "en" else f"{lang}-default"


def default_label(lang: str) -> str:
    preset = PRESETS.get(builtin_default_id(lang))
    return preset["label"] if preset else f"{languages.name(lang)} Narrator"


# ---------------------------------------------------------------- the voices there are

_revs: dict[str, tuple[tuple[int, int], str]] = {}  # clip -> (its time and size, its rev)


def rev(clip: Path) -> str:
    """Eight characters that change when the clip does, for whoever keeps a copy of its sample. Empty when it cannot
    be read. The clip is read again only when its time or size changed."""
    try:
        stat = clip.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        known = _revs.get(str(clip))
        if known is None or known[0] != stamp:
            known = _revs[str(clip)] = (stamp, hashlib.sha256(clip.read_bytes()).hexdigest()[:8])
        return known[1]
    except OSError:
        return ""


def _entry(voice_id: str, clip: Path, info, builtin: bool = False, custom: bool = False) -> dict:
    """A voice as the server keeps it: the public fields and "voice", its clip. [info] was written by hand, or
    by an older server: what does not fit counts as not said."""
    info = info if isinstance(info, dict) else {}

    def trait(name):
        v = info.get(name)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 else None

    return {"id": voice_id, "label": str(info.get("label") or voice_id),
            "gender": info.get("gender") if info.get("gender") in ("f", "m") else None,
            **{t: trait(t) for t in TRAITS},
            "default": False, "builtin": builtin, "custom": custom, "rev": rev(clip), "voice": str(clip)}


def _clips(folder: Path):
    """(id, clip, what voices.json says of it) for each .wav of a folder."""
    if folder.is_dir():
        info = read_json(folder / "voices.json")
        info = info if isinstance(info, dict) else {}
        for clip in sorted(folder.glob("*.wav")):
            yield clip.stem, clip, info.get(clip.stem)


def _custom_folder(data: Path) -> Path:
    return Path(data) / "voices" / "custom"


def _narrator(data: Path, lang: str) -> Path:
    """The language's own narrator, where languages.voice_config looks for it: shipped, or made here."""
    shipped = paths.VOICES / f"voxcpm2_{lang}_ref.wav"
    return shipped if shipped.exists() else Path(data) / "narrators" / f"voxcpm2_{lang}_ref.wav"


def _own_clip(data: Path, lang: str, base_voice: dict | None) -> Path | None:
    """The clip <data>/voices.json gives [lang] in place of its narrator (README, Voices), if it does."""
    given = (base_voice or {}).get("voice")
    return Path(given) if given and Path(given) != _narrator(data, lang) else None


def base_id(data: Path, lang: str, base_voice: dict | None = None) -> str:
    """The voice of [lang] when none was chosen: the built-in one, or the user's clip from voices.json."""
    return f"{lang}-default" if _own_clip(data, lang, base_voice) else builtin_default_id(lang)


def catalog(data: Path, lang: str, base_voice: dict | None = None) -> list[dict]:
    """The voices of [lang], the one it is read with now first, then the built-in ones, the designed ones and the
    language's own clips. Only those whose clip is on disk. [base_voice]: what narrates the language when nothing
    was chosen (narrate.py), which knows the changes made in voices.json."""
    data = Path(data)
    found: dict[str, dict] = {}

    def add(entry: dict) -> None:
        found.setdefault(entry["id"], entry)

    own_id = f"{lang}-default"
    own = _own_clip(data, lang, base_voice)
    if own is not None:
        add(_entry(own_id, own, {"label": base_voice.get("label") or default_label(lang)}))
    for voice_id, preset in PRESETS.items():
        clip = paths.VOICES / preset["file"]
        if OWN.get(voice_id, lang) == lang and clip.exists():
            add(_entry(voice_id, clip, preset, builtin=True))
    if builtin_default_id(lang) == own_id and _narrator(data, lang).exists():
        add(_entry(own_id, _narrator(data, lang), {"label": default_label(lang)}, builtin=True))
    for voice_id, clip, info in _clips(_custom_folder(data)):
        if SAFE_ID.match(voice_id):
            add(_entry(voice_id, clip, info, custom=True))
    # a clip of the user's wins over a shipped one of the same name, as it always did
    local = {voice_id: _entry(voice_id, clip, info, builtin=folder.parent == paths.VOICES)
             for folder in (paths.VOICES / lang, data / "voices" / lang) for voice_id, clip, info in _clips(folder)}
    for entry in local.values():
        add(entry)

    active = found.get(read_defaults(data).get(lang, "")) or found.get(base_id(data, lang, base_voice))
    if active is None:
        return list(found.values())
    active["default"] = True
    return [active] + [v for v in found.values() if v is not active]


def by_id(data: Path, lang: str | None = None, base_voice: dict | None = None) -> dict[str, dict]:
    """The same by id, in the same order. Without [lang], the voices of every language, none of them marked as default."""
    if lang is not None:
        return {v["id"]: v for v in catalog(data, lang, base_voice)}
    found: dict[str, dict] = {}
    for code in languages.LANGUAGES:
        for v in catalog(data, code):
            found.setdefault(v["id"], {**v, "default": False})
    return found


def renamed_clip(clip: str) -> str:
    """Where a shipped clip is now, for a path written down before it was renamed; [clip] itself otherwise."""
    old = Path(clip)
    now = PRESETS.get(LEGACY_IDS.get(old.stem, ""))
    return str(paths.VOICES / now["file"]) if now and old.parent == paths.VOICES / "presets" and not old.exists() else clip


def public(voice: dict) -> dict:
    return {k: voice[k] for k in PUBLIC}


# ---------------------------------------------------------------- the voices designed here

def custom_clip(data: Path, voice_id: str) -> Path:
    """Where the clip of a designed voice goes. ValueError for an id that is not safe as a file name."""
    if not SAFE_ID.match(voice_id) or voice_id in PRESETS or voice_id in LEGACY_IDS:
        raise ValueError("not the id of a designed voice")
    return _custom_folder(data) / f"{voice_id}.wav"


def save_custom(data: Path, voice_id: str, meta: dict) -> dict:
    """Writes down what a designed voice is (its clip is there already) and returns it as the catalog has it."""
    clip = custom_clip(data, voice_id)
    clip.parent.mkdir(parents=True, exist_ok=True)
    with _changing:
        known = read_json(clip.parent / "voices.json")
        write_json(clip.parent / "voices.json", {**(known if isinstance(known, dict) else {}), voice_id: meta})
    return _entry(voice_id, clip, meta, custom=True)


def delete_custom(data: Path, voice_id: str) -> bool:
    """Deletes a designed voice: its clip, what was written of it, its preview, and its place as a default.
    False when there is no such designed voice."""
    try:
        clip = custom_clip(data, voice_id)
    except ValueError:
        return False
    if not clip.is_file():
        return False
    clip.unlink()
    with _changing:
        known = read_json(clip.parent / "voices.json")
        if isinstance(known, dict) and known.pop(voice_id, None) is not None:
            write_json(clip.parent / "voices.json", known)
        chosen = read_defaults(data)
        kept = {lang: v for lang, v in chosen.items() if v != voice_id}
        if kept != chosen:
            write_json(Path(data) / DEFAULTS, kept)
    for f in _preview_files(data, voice_id):
        f.unlink(missing_ok=True)
    return True


# ---------------------------------------------------------------- a sample to listen to

def _preview_files(data: Path, voice_id: str) -> tuple[Path, Path]:
    folder = Path(data) / "voices" / ".previews"
    return folder / f"{voice_id}.m4a", folder / f"{voice_id}.json"


def preview(data: Path, voice: dict) -> Path:
    """The clip of a voice of the catalog as a small AAC file for the phone, made once. Made again when the clip is
    another one: changed, or that of another language with the same id. OSError or CalledProcessError when it cannot be."""
    clip = Path(voice["voice"])
    stat = clip.stat()
    source = {"clip": str(clip), "mtime": stat.st_mtime_ns, "bytes": stat.st_size, "rev": rev(clip)}
    out, made_from = _preview_files(data, voice["id"])
    with _encoding:
        if out.is_file() and read_json(made_from) == source:
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-ac", "1", "-ar", "48000", "-c:a", "aac",
                            "-b:a", "96k", "-movflags", "+faststart", "-f", "ipod", str(tmp)], check=True, timeout=60,
                           stdin=subprocess.DEVNULL, capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            made_from.unlink(missing_ok=True)  # never an old file taken for the new clip's
            os.replace(tmp, out)
        finally:
            tmp.unlink(missing_ok=True)
        write_json(made_from, source)
    return out
