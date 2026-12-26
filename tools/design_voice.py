"""Designs a voice from a description with VoxCPM2 and saves it as a clip the narrations copy: 48 kHz mono, 16 bit,
without the silence at both ends, its peak at -1 dBFS.

Run with the Python of the VoxCPM2 environment (<home>/tts/env-a) on a computer with the graphics card:

  python tools/design_voice.py en <out.wav> --description "A warm, clear adult female voice" [--seed 1]

The server runs it for POST /v1/voices/design; the shipped voices in voices/presets were made with it too.
"""

from __future__ import annotations

import argparse
import os
import sys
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


def finish(wav, sr: int):
    """A take as it is kept: at 48 kHz, trimmed, with soft ends, its peak at -1 dBFS."""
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
    return wav * (PEAK / top)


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


def design(model, lang: str, description: str, seed: int | None = None):
    """One take of the language's sample text, in a voice made from [description]. A runaway or cut take is made again."""
    import torch

    from raccontami_sync.narrate_worker import plausible

    if seed is not None:
        torch.manual_seed(seed)
    text = languages.SAMPLE_TEXT[lang]
    for _attempt in range(3):
        # a description in brackets before the text makes VoxCPM2 design the voice (no sample to copy)
        wav = finish(model.generate(text=f"({description}){text}"), model.tts_model.sample_rate)
        if plausible(len(wav) / RATE, text):
            return wav
    raise RuntimeError("the voice did not read the sample text")


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description="Design a voice with VoxCPM2")
    a.add_argument("lang", choices=sorted(languages.SAMPLE_TEXT))
    a.add_argument("out")
    a.add_argument("--description", required=True)
    a.add_argument("--seed", type=int, default=None, help="the same seed gives the same voice")
    args = a.parse_args(argv)

    import torch
    from voxcpm import VoxCPM

    torch.set_num_threads(2)
    # not compiled (optimize): that takes minutes and pays off over a book, not over one sentence somebody waits for
    model = VoxCPM.from_pretrained(languages.snapshot("openbmb/VoxCPM2"), load_denoiser=False, optimize=False)
    wav = design(model, args.lang, args.description, args.seed)
    save(wav, Path(args.out))
    print(f"Voice saved: {args.out} ({len(wav) / RATE:.1f} s)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
