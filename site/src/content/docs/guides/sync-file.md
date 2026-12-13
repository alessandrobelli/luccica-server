---
title: The sync file
description: When each word is spoken, and how to highlight it during playback.
---

The sync file is the result of a sync or a narration (`GET /v1/jobs/{id}/result`). It says when each
group of tokens is spoken in the audio.

```json
{
  "format": "raccontami-sync",
  "version": 3,
  "language": "it",
  "duration": 812.4,
  "engine": {"anchors": "whisper-turbo", "align": "<model>"},
  "units": [[0, 0, 1.52, 1.81], [1, 1, 1.81, 2.10], [2, 2, 2.30, 2.71]],
  "audioGaps": [{"t0": 0.0, "t1": 1.4, "excerpt": "Chapter one"}],
  "textGaps": [{"from": 120, "to": 133}],
  "corrections": [{"t": 57, "w": "Geppetto"}],
  "stats": {}
}
```

| Field | Meaning |
|---|---|
| `format`, `version` | Always `raccontami-sync`; the version is 3 at present. Refuse a format you do not know. |
| `duration` | The audio's length, in seconds. |
| `engine` | The models that made it (a narration names its voice under `tts`). For information only. |
| `units` | `[firstToken, lastToken, startSeconds, endSeconds]`: tokens `firstToken` to `lastToken`, both included, are spoken from `startSeconds` to `endSeconds`. |
| `audioGaps` | Stretches of audio with no text: an introduction, music, a passage the text does not have. `excerpt` is what was heard. |
| `textGaps` | Tokens `from` to `to` that are not in the audio. |
| `corrections` | Tokens that were heard as another word (`w`): a misspelled name, an edition that differs. |
| `partial` | Only in a part of a narration: `{"release", "toToken"}`. |
| `stats` | Numbers about the run. They may change; do not rely on them. |

Units are in token order, and their start times never go back. At present each unit holds one
token (`firstToken` equals `lastToken`), but the format allows a group: read both. A token with no
spoken word, such as a dash, has no unit, and neither has a token in a `textGap`.

## Highlighting during playback

At playback time `t`, find the last unit whose `startSeconds` is at most `t`, by binary search on
the units' start times. When `t` is before that unit's `endSeconds`, highlight its tokens;
otherwise the reader is in a pause, and you can keep the last unit highlighted until the next
begins.

```python
import bisect


def unit_at(units: list[list[float]], t: float) -> list[float] | None:
    starts = [u[2] for u in units]  # compute once per file
    i = bisect.bisect_right(starts, t) - 1
    return units[i] if i >= 0 else None
```

To start playback at a word, take the first unit whose `firstToken` is at least that word's index
and seek to its `startSeconds`.

When the reader taps a token that has no unit, start at the next unit instead.
