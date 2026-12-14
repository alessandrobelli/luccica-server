"""Reads the form of POST /v1/jobs: the audiobook and its `meta`.

`meta` holds every word of the book, and a long novel's list is well over the 1 MB that
Starlette lets a form field hold by default ("Part exceeded maximum size of 1024KB"), so
the form is read here with a larger limit instead of through FastAPI's File/Form.
"""

from __future__ import annotations

from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.requests import Request


async def read_job_form(request: Request, meta_limit: int) -> tuple[UploadFile, str]:
    """(the audio file, the meta text). A field over [meta_limit] bytes, or a missing one, is 400."""
    form = await request.form(max_part_size=meta_limit)
    audio, meta = form.get("audio"), form.get("meta")
    if not isinstance(audio, UploadFile) or not isinstance(meta, str):
        raise HTTPException(status_code=400, detail="the form needs an audio file and meta")
    return audio, meta
