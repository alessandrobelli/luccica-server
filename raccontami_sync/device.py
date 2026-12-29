"""What the models run on: an NVIDIA card ("cuda"), an Apple one ("mps") or the processor ("cpu").

RACCONTAMI_DEVICE in settings.txt chooses one; "auto", the default, takes the best there is.

The voices' own Python environments import this file by itself (narrate_worker.py), and the tests run
where there is no PyTorch: only the standard library at the top, torch inside the functions.
"""

from __future__ import annotations

import os

CHOICES = ("auto", "cuda", "mps", "cpu")


def wanted(env=os.environ) -> str:
    """The device asked for in the settings. A typo stops the server at its start, not at the first sync."""
    given = (env.get("RACCONTAMI_DEVICE") or "auto").strip().lower()
    if given not in CHOICES:
        raise ValueError(f"RACCONTAMI_DEVICE={given!r}: use one of {', '.join(CHOICES)}")
    return given


def _has_mps(torch) -> bool:
    mps = getattr(getattr(torch, "backends", None), "mps", None)
    return bool(mps and mps.is_available())


def pick(env=os.environ) -> str:
    """The device to use now: "cuda", "mps" or "cpu". One asked for by name is taken at its word."""
    given = wanted(env)
    if given != "auto":
        return given
    import torch

    if torch.cuda.is_available():
        return "cuda"
    return "mps" if _has_mps(torch) else "cpu"


def for_whisper(dev: str) -> str:
    """Where Whisper runs. Its word times need 64-bit numbers and sparse tables, and Apple's cards have
    neither: there it runs on the processor, and only the word-timing model uses the card."""
    return "cpu" if dev == "mps" else dev


def use_fp16(dev: str) -> bool:
    """Half precision: only on an NVIDIA card. Processors cannot, or are slower with it."""
    return dev == "cuda"


def align_emissions(em):
    """The letters' scores where forced_align can read them: it has no version for Apple's cards."""
    return em.cpu() if em.device.type == "mps" else em


def empty_cache(dev: str) -> None:
    """Gives the card's unused memory back. Nothing to do on the processor."""
    if dev == "cpu":
        return
    import torch

    card = getattr(torch, dev, None)
    if card is not None and hasattr(card, "empty_cache"):
        card.empty_cache()


def _card(dev: str):
    """The NVIDIA card's properties, or None. CUDA can be installed with no card to use (hidden from
    this process, or a driver without a device): that is "no card", not an error."""
    if dev != "cuda":
        return None
    import torch

    try:
        return torch.cuda.get_device_properties(0) if torch.cuda.is_available() and torch.cuda.device_count() > 0 else None
    except (AssertionError, RuntimeError):
        return None


def gpu_name(dev: str) -> str | None:
    """The card's name, or None on the processor."""
    if dev == "mps":
        return "Apple GPU"
    card = _card(dev)
    return card.name if card else None


def _gb(card) -> float:
    return round(card.total_memory / 1024 ** 3, 1)


def vram_gb(dev: str) -> float | None:
    """The card's own memory. None on the processor, and on Apple's cards, which share the computer's."""
    card = _card(dev)
    return _gb(card) if card else None


def hardware(dev: str) -> dict:
    """What the card is, for the estimates: all None without an NVIDIA one."""
    card = _card(dev)
    if card is None:
        return {"gpu": gpu_name(dev), "vramGb": None, "smCount": None, "computeCap": None}
    return {"gpu": card.name, "vramGb": _gb(card), "smCount": card.multi_processor_count,
            "computeCap": f"{card.major}.{card.minor}"}
