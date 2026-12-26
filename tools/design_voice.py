"""Designs a voice from a description with VoxCPM2 and saves it as a clip the narrations copy: 48 kHz mono, 16 bit,
without the silence at both ends, its peak at -1 dBFS. A take with a hiss in its pauses is made again with the next seed.

Run with the Python of the VoxCPM2 environment (<home>/tts/env-a) on a computer with the graphics card:

  python tools/design_voice.py en <out.wav> --description "A warm, clear adult female voice" [--seed 1]

The server runs it for POST /v1/voices/design; the shipped voices in voices/presets were made with it too.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from raccontami_sync import languages, settings  # noqa: E402

settings.load()  # the models folder may be named there
from raccontami_sync.paths import MODELS, model_homes  # noqa: E402

os.environ.update(model_homes(os.environ, MODELS))
for _name, _value in (("HF_HUB_DISABLE_SYMLINKS_WARNING", "1"), ("HF_HUB_VERBOSITY", "error"), ("TRANSFORMERS_VERBOSITY", "error"),
                      ("HF_HUB_DISABLE_TELEMETRY", "1")):  # no usage reports to Hugging Face (README, Privacy)
    os.environ.setdefault(_name, _value)

RATE = 48000
PEAK = 10 ** (-1 / 20)  # -1 dBFS
SECONDS = (7.5, 15.0)  # the length a voice sample needs
SPEECH_DB = (-23.0, -14.0)  # how loud its speech is
MAX_TRIES = 5
MAX_FLOOR_DB = -70.0  # what is left in the pauses: a narration copies the hiss of its sample
LAST_TRY = 120  # seconds after the first take began: no other is started, so a slow card still ends in time (app.DESIGN_SECONDS)


def finish(wav, sr: int):
    """A take as it is kept: at 48 kHz, trimmed, with soft ends, a moment of silence after it, its peak at -1 dBFS."""
    import numpy as np

    from raccontami_sync.narrate_worker import fade, trim

    wav = np.asarray(wav, dtype=np.float32).squeeze()
    if sr != RATE:
        import torch
        import torchaudio.functional as F

        wav = F.resample(torch.from_numpy(wav), sr, RATE).numpy()
    wav = fade(trim(wav, RATE), RATE)
    top = float(np.max(np.abs(wav))) if len(wav) else 0.0
    if not np.isfinite(top) or top < 1e-3:
        raise RuntimeError("the voice made no sound")
    return np.concatenate([wav * (PEAK / top), np.zeros(int(0.05 * RATE), dtype=np.float32)])


def _frames(wav, sr: int):
    """The loudness (RMS) of each 50 ms."""
    import numpy as np

    n = max(1, sr // 20)
    k = len(wav) // n
    return np.sqrt(np.mean(np.asarray(wav[:k * n], dtype=np.float64).reshape(k, n) ** 2, axis=1))


def _db(rms) -> float:
    """dBFS of several frames together."""
    import numpy as np

    power = float(np.mean(np.square(rms))) if len(rms) else 0.0
    return 10 * float(np.log10(power)) if power > 0 else -120.0


def pause_floor_db(wav, sr: int) -> float:
    """The noise in the pauses, in dBFS: the ten quietest 50 ms away from both ends, without those of digital silence."""
    import numpy as np

    edge = int(0.2 * sr)
    rms = _frames(wav[edge:max(edge, len(wav) - edge)], sr)
    return _db(np.sort(rms[rms > 1e-5])[:10])


def speech_db(wav, sr: int) -> float:
    """How loud the speech is, in dBFS, without the pauses: what is less than 35 dB below the loudest 50 ms."""
    rms = _frames(wav, sr)
    return _db(rms[rms > rms.max() * 10 ** (-35 / 20)]) if len(rms) else -120.0


def save(wav, out: Path) -> None:
    """Writes [wav] in one step, so a clip cut short never counts as a voice."""
    import soundfile as sf

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    try:
        sf.write(str(tmp), wav, RATE, subtype="PCM_16", format="WAV")
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


def design(model, lang: str, description: str, seed: int | None = None, max_tries: int = MAX_TRIES,
           max_floor_db: float = MAX_FLOOR_DB):
    """The language's sample text in a voice made from [description]: the first take that is clean, or the quietest of
    those that read the text. Each take has the next seed. Returns (the take, its seed, its pause_floor_db)."""
    import torch

    from raccontami_sync.narrate_worker import plausible

    text = languages.SAMPLE_TEXT[lang]
    first = secrets.randbelow(2 ** 31) if seed is None else seed
    best, best_rank = None, None
    began = time.monotonic()
    for i in range(max(1, max_tries)):
        if best is not None and time.monotonic() - began > LAST_TRY:
            break
        torch.manual_seed(first + i)
        try:
            # a description in brackets before the text makes VoxCPM2 design the voice (no sample to copy)
            wav = finish(model.generate(text=f"({description}){text}"), model.tts_model.sample_rate)
        except RuntimeError as e:
            if not str(e).startswith("the voice made no sound"):
                raise
            print(f"take {i + 1} (seed {first + i}): no sound", flush=True)
            continue
        seconds, loud, floor = len(wav) / RATE, speech_db(wav, RATE), pause_floor_db(wav, RATE)
        fits = SECONDS[0] <= seconds <= SECONDS[1] and SPEECH_DB[0] <= loud <= SPEECH_DB[1]
        print(f"take {i + 1} (seed {first + i}): {seconds:.1f} s, speech {loud:.1f} dBFS, pauses {floor:.1f} dBFS", flush=True)
        if fits and floor <= max_floor_db:
            return wav, first + i, floor
        rank = (not fits, floor)
        if (fits or plausible(seconds, text)) and (best is None or rank < best_rank):
            best, best_rank = (wav, first + i, floor), rank
    if best is None:
        raise RuntimeError("the voice did not read the sample text")
    print(f"take kept: seed {best[1]}, the best of those there were, none as it should be; its pauses are at {best[2]:.1f} dBFS", flush=True)
    return best


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description="Design a voice with VoxCPM2")
    a.add_argument("lang", choices=sorted(languages.SAMPLE_TEXT))
    a.add_argument("out")
    a.add_argument("--description", required=True)
    a.add_argument("--seed", type=int, default=None, help="the same seed gives the same voice")
    a.add_argument("--max-tries", type=int, default=MAX_TRIES, help="how many takes at most, until one has clean pauses")
    a.add_argument("--max-floor-db", type=float, default=MAX_FLOOR_DB, help="the most noise a clean take has in its pauses, in dBFS")
    args = a.parse_args(argv)

    import torch
    from voxcpm import VoxCPM

    torch.set_num_threads(2)
    # not compiled (optimize): that takes minutes and pays off over a book, not over one sentence somebody waits for
    model = VoxCPM.from_pretrained(languages.snapshot("openbmb/VoxCPM2"), load_denoiser=False, optimize=False)
    wav, seed, floor = design(model, args.lang, args.description, args.seed, args.max_tries, args.max_floor_db)
    save(wav, Path(args.out))
    print(f"Voice saved: {args.out} ({len(wav) / RATE:.1f} s, seed {seed}, pauses at {floor:.1f} dBFS)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
