---
title: Words and tokens
description: How a text is sent to the server, and how the sync file refers to its words.
---

Your app splits a book into **tokens**, the words in reading order, and sends the list. The server refers to
a word by its **index** in that list, in the [sync file](/luccica-server/guides/sync-file/), a narration's
parts and [reading positions](/luccica-server/guides/positions/).

## What the server needs

- `tokens`: a non-empty list of strings. The server never splits it again.
- Leave punctuation attached: `"Geppetto,"` is one token. The server works out the spoken words itself.
- A token can have no spoken word, such as `"—"`. It still has an index.
- `paragraphs` (narrations): the index of the first token of each paragraph. The voice reads one at a time,
  so send the real ones.

Keep the split once you have sent it: a sync file is only valid for the tokens it was made from.

## Splitting the way the Lùccica app does

Any split works. Split like the app when the same text should give the same token numbers, and so the same
jobs, in both. `split_book` in [A first narration](/luccica-server/guides/first-narration/) does it:

1. `\r\n` and a lone `\r` become `\n`; a byte order mark at the start is dropped.
2. Paragraphs are separated by a blank line: a line end, any whitespace, and another line end.
3. Each paragraph is split at whitespace, non-breaking spaces included. One with no token is dropped.

Python's `str.split()` matches the app except for the rare control character U+0085, which only Python takes
as whitespace. Regular-expression libraries may also disagree on lines that hold only unusual spaces.

## A job's id comes from what you send

The id is a hash of the audio and the tokens for a sync (with `silent` when given); of the tokens, the
paragraphs and the voice for a narration (with `start`, `silent`, `narrators` and `cast` when given). Sending
the same thing again gives the same job, finished or not. `title` and `device` only name the job on the
server's page.
