---
title: The sync file
description: When each word is spoken, and how to highlight it during playback.
---

The result of a sync or a narration (`GET /v1/jobs/{id}/result`): when each token is spoken.

```json
{
  "format": "luccica-sync",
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
| `format`, `version` | `luccica-sync`, 3 at present. Sync files made by servers before 0.7.0 say `raccontami-sync` and are still served with it: read both. Refuse any other format. The Lùccica app reads both from 0.5.0; before that it did not look at this field. |
| `duration` | The audio's length, in seconds. |
| `engine` | The models that made it (a narration names its voice under `tts`). |
| `units` | `[firstToken, lastToken, startSeconds, endSeconds]`, both tokens included. |
| `audioGaps` | Audio with no text, such as an introduction or music. `excerpt` is what was heard. |
| `textGaps` | Tokens `from` to `to` that are not in the audio. |
| `corrections` | Tokens that were heard as another word (`w`). |
| `partial` | Only in a part of a narration: `{"release", "toToken"}`. |
| `stats` | Numbers about the run. Do not rely on them. |

Units are in token order, and their start times never go back. Each holds one token at present, but the
format allows a group: read both indexes. A token with no spoken word, such as a dash, or in a `textGap` has
no unit.

## Highlighting during playback

At time `t`, highlight the last unit that started. After its `endSeconds` the reader is in a pause: you can
keep it highlighted until the next begins.

```python
import bisect


def unit_at(units: list[list[float]], t: float) -> list[float] | None:
    starts = [u[2] for u in units]  # compute once per file
    i = bisect.bisect_right(starts, t) - 1
    return units[i] if i >= 0 else None
```

To start playback at a word, seek to the `startSeconds` of the first unit whose `firstToken` is at least that
word's index. This also covers a tapped token that has no unit.
