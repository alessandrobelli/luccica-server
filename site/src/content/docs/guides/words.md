---
title: Words and tokens
description: How a text is sent to the server, and how the sync file refers to its words.
---

The server never sees a book as one text. Your app splits it into **tokens**, the words in reading
order, and sends the list. Everything the server answers refers to a word by its **index** in that
list: the [sync file](/raccontami-server/guides/sync-file/), a narration's parts and
[reading positions](/raccontami-server/guides/positions/).

## What the server needs

- `tokens` is a non-empty list of strings. The server takes it as it is and never splits it again.
- A token is shown to the reader as it is, punctuation included: `"Geppetto,"` is one token. The
  server works out the spoken words from it itself (`"l'amico"` is two spoken words in Italian, a
  number is read as words), so leave punctuation attached.
- A token can have no spoken word at all, such as `"—"`. It still has an index.
- For a narration, `paragraphs` lists the index of the first token of each paragraph. The voice
  reads a paragraph at a time, so send the text's real paragraphs.

Keep the split of a book the same once you have sent it: a sync file is only valid for the tokens
it was made from.

## Splitting the way the Raccontami app does

Any split works with the server. Split exactly like the Raccontami app when the same text should
give the same token numbers in both apps, and so the same jobs. The app's rule:

1. Line ends become `\n` (`\r\n` and a lone `\r` too); a byte order mark at the start is dropped.
2. Paragraphs are separated by a blank line: a line end, any whitespace (further line ends
   included), and another line end.
3. Each paragraph is split at whitespace, which includes non-breaking spaces. A paragraph with no
   token is dropped.

In Python:

```python
import re

BLANK_LINE = re.compile(r"\n\s*\n")


def split_book(raw: str) -> tuple[list[str], list[int]]:
    """The tokens of a book, and the index of the first token of each paragraph."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    tokens: list[str] = []
    paragraphs: list[int] = []
    for block in BLANK_LINE.split(text):
        words = block.split()
        if words:
            paragraphs.append(len(tokens))
            tokens += words
    return tokens, paragraphs
```

`str.split()` with no argument splits at the same characters as the app, except the rare control
character U+0085, which Python takes as whitespace and the app does not. Lines that hold nothing but
unusual spaces, such as non-breaking ones, are the other place where regular-expression libraries may
disagree on what counts as blank.

## A job's id comes from what you send

A job's id is a hash of what was sent: the audio and the tokens for a sync, the tokens, the
paragraphs and the voice for a narration (with `start`, `silent`, `narrators` and `cast` when
given). Sending the same thing again gives the same job, finished or not, instead of doing the work
twice. `title` and `device` are not part of it: they only name the job on the server's page.
