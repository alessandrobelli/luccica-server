"""Designs a voice from a description with VoxCPM2 and saves it as a clip the narrations copy: 48 kHz mono, 16 bit,
without the silence at both ends, its peak at -1 dBFS. A take with a hiss in its pauses is made again with the next seed;
when none is clean, ffmpeg takes the hiss out of the best one.

Run with the Python of the VoxCPM2 environment (<home>/tts/env-a) on a computer with the graphics card:

  python tools/design_voice.py en <out.wav> --description "A warm, clear adult female voice" [--seed 1]

The server runs it for POST /v1/voices/design and design-jobs, and reads the "stage: " lines to say how far it is; the shipped voices in voices/presets were made with it too.
"""

from __future__ import annotations

import argparse
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from raccontami_sync import device, languages, settings  # noqa: E402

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
WORST_DB = 6.0  # how much louder than that the noisiest single pause may be
TAIL = int(0.05 * RATE)  # the silence after a take
HISS_FILTER = "afftdn=nr=24:nf=-40:nt=w"  # takes white noise out of the pauses and leaves the speech as it is
PAUSE_DB, PAUSE_FRAMES = -42.0, 4  # a pause: at least 200 ms below this
LAST_TRY = 120  # seconds after the first take began: no other is started, so a slow card still ends in time (app.DESIGN_SECONDS)


def finish(wav, sr: int):
    """A take as it is kept: at 48 kHz, trimmed, with soft ends, a moment of silence after it, its peak at -1 dBFS."""
    import numpy as np

    from raccontami_sync.narrate_worker import trim

    wav = np.asarray(wav, dtype=np.float32).squeeze()
    if sr != RATE:
        import torch
        import torchaudio.functional as F

        wav = F.resample(torch.from_numpy(wav), sr, RATE).numpy()
    return _ends(trim(wav, RATE))


def _ends(wav):
    """[wav] at 48 kHz with soft ends, its peak at -1 dBFS, and a moment of silence after it."""
    import numpy as np

    from raccontami_sync.narrate_worker import fade

    wav = fade(wav, RATE)
    top = float(np.max(np.abs(wav))) if len(wav) else 0.0
    if not np.isfinite(top) or top < 1e-3:
        raise RuntimeError("the voice made no sound")
    return np.concatenate([wav * (PEAK / top), np.zeros(TAIL, dtype=np.float32)])


def denoise_hiss(wav, sr: int):
    """[wav] without its hiss, as long as before and in step with it; [wav] itself when ffmpeg is missing or fails."""
    import numpy as np

    reach = sr // 10
    # the filter answers late (25 ms with ffmpeg 7.1) and drops as much at the end: silence after the clip makes room
    late = np.concatenate([np.asarray(wav, dtype=np.float32), np.zeros(reach, dtype=np.float32)])
    try:
        done = subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-",
                               "-af", HISS_FILTER, "-f", "f32le", "-"], input=late.tobytes(), capture_output=True,
                              check=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return wav
    if not done.stdout or len(done.stdout) % 4:
        return wav
    out = np.frombuffer(done.stdout, dtype=np.float32)
    if not np.all(np.isfinite(out)):
        return wav
    # how late is measured: another ffmpeg may differ
    size = 2 * len(late)
    match = np.fft.irfft(np.fft.rfft(out, size) * np.conj(np.fft.rfft(late, size)), size)
    lag = int(np.argmax(match[:reach + 1]))
    out = out[lag:lag + len(wav)].copy()
    return out if len(out) == len(wav) else wav


def clean(wav):
    """A finished take without its hiss, or [wav] itself when that did not make its pauses quieter. Not trimmed again:
    that could cut a quiet end of the speech."""
    out = denoise_hiss(wav, RATE)
    if out is wav:
        return wav
    try:
        out = _ends(out[:-TAIL])
    except RuntimeError:  # nothing was left of it
        return wav
    return out if pause_floor_db(out, RATE) < pause_floor_db(wav, RATE) else wav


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


def pause_runs_db(wav, sr: int) -> list[float]:
    """The noise in each pause, in dBFS: the median of its 50 ms frames without the first and the last, which may
    hold some speech. The first and last 200 ms of the clip do not count."""
    import numpy as np

    db = 20 * np.log10(np.maximum(_frames(wav, sr)[4:-4], 1e-6))  # digital silence is -120
    edges = np.flatnonzero(np.diff(np.concatenate([[False], db < PAUSE_DB, [False]]).astype(int)))
    return [float(np.median(db[i + 1:j - 1])) for i, j in zip(edges[::2], edges[1::2]) if j - i >= PAUSE_FRAMES]


def pause_floor_db(wav, sr: int) -> float:
    """The noise in the pauses, in dBFS: that of the median pause, so a single silent one does not hide the hiss in the
    others. Of two, the noisier; without a pause, the ten quietest 50 ms that are not digital silence."""
    import numpy as np

    runs = pause_runs_db(wav, sr)
    if runs:
        return float(np.median(runs)) if len(runs) >= 3 else max(runs)
    rms = _frames(wav, sr)[4:-4]
    return _db(np.sort(rms[rms > 1e-5])[:10])


def _pauses_db(wav) -> tuple[float, float]:
    """The noise in the pauses of a take: pause_floor_db, and that of the noisiest one."""
    floor = pause_floor_db(wav, RATE)
    return floor, max(pause_runs_db(wav, RATE), default=floor)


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
    those that read the text, with its hiss taken out. Each take has the next seed. Returns (the take, its seed, its
    pause_floor_db)."""
    import torch

    from raccontami_sync.narrate_worker import plausible

    text = languages.SAMPLE_TEXT[lang]
    first = secrets.randbelow(2 ** 31) if seed is None else seed
    best, best_rank = None, None
    began = time.monotonic()
    for i in range(max(1, max_tries)):
        if best is not None and time.monotonic() - began > LAST_TRY:
            break
        print(f"stage: generating {i + 1}/{max(1, max_tries)}", flush=True)
        torch.manual_seed(first + i)
        try:
            # a description in brackets before the text makes VoxCPM2 design the voice (no sample to copy)
            wav = finish(model.generate(text=f"({description}){text}"), model.tts_model.sample_rate)
        except RuntimeError as e:
            if not str(e).startswith("the voice made no sound"):
                raise
            print(f"take {i + 1} (seed {first + i}): no sound", flush=True)
            continue
        seconds, loud = len(wav) / RATE, speech_db(wav, RATE)
        floor, worst = _pauses_db(wav)
        fits = SECONDS[0] <= seconds <= SECONDS[1] and SPEECH_DB[0] <= loud <= SPEECH_DB[1]
        print(f"take {i + 1} (seed {first + i}): {seconds:.1f} s, speech {loud:.1f} dBFS, pauses {floor:.1f} dBFS, the worst {worst:.1f}", flush=True)
        if fits and floor <= max_floor_db and worst <= max_floor_db + WORST_DB:
            return wav, first + i, floor
        rank = (not fits, max(floor, worst - WORST_DB))
        if (fits or plausible(seconds, text)) and (best is None or rank < best_rank):
            best, best_rank = (wav, first + i, floor), rank
    if best is None:
        raise RuntimeError("the voice did not read the sample text")
    print(f"take kept: seed {best[1]}, the best of those there were, none as it should be; its pauses are at {best[2]:.1f} dBFS", flush=True)
    wav, kept, floor = best
    worst = _pauses_db(wav)[1]
    if floor <= max_floor_db and worst <= max_floor_db + WORST_DB:  # only its length or loudness is off
        return best
    print("stage: cleaning", flush=True)
    cleaned = clean(wav)
    if cleaned is wav:
        print("take kept as it was: taking its hiss out did not help", flush=True)
        return best
    now, now_worst = _pauses_db(cleaned)
    print(f"take cleaned: pauses {floor:.1f} -> {now:.1f} dBFS, the worst {worst:.1f} -> {now_worst:.1f}", flush=True)
    return cleaned, kept, now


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
    print("stage: loading", flush=True)
    # not compiled (optimize): that takes minutes and pays off over a book, not over one sentence somebody waits for
    model = VoxCPM.from_pretrained(languages.snapshot("openbmb/VoxCPM2"), load_denoiser=False,
                                   device=device.pick(), optimize=False)
    wav, seed, floor = design(model, args.lang, args.description, args.seed, args.max_tries, args.max_floor_db)
    print("stage: saving", flush=True)
    save(wav, Path(args.out))
    print(f"Voice saved: {args.out} ({len(wav) / RATE:.1f} s, seed {seed}, pauses at {floor:.1f} dBFS)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
