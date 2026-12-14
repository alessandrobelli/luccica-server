"""Run from the repository root with:  python -m unittest discover tests"""

import json
import unittest

# the form is read with Starlette; its test client needs httpx2 or httpx, its form parser
# python-multipart. Where they are missing these tests are skipped.
try:
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    from raccontami_sync.jobform import read_job_form

    MISSING = ""
except ImportError as e:
    MISSING = str(e)

if not MISSING:
    async def endpoint(request: Request):
        audio, meta = await read_job_form(request, meta_limit=4 * 1024 * 1024)
        return JSONResponse({"words": len(json.loads(meta)["tokens"]), "audio": audio.filename})

    client = TestClient(Starlette(routes=[Route("/v1/jobs", endpoint, methods=["POST"])]))


def post(meta: str):
    return client.post("/v1/jobs", data={"meta": meta}, files={"audio": ("audio.m4b", b"\x00" * 10)})


@unittest.skipIf(MISSING, f"the form is read with the server's web packages ({MISSING})")
class ReadJobForm(unittest.TestCase):
    def test_meta_larger_than_one_megabyte_is_read(self):
        # a long novel: its word list is well over the 1 MB a form field may hold by default
        meta = json.dumps({"lang": "en", "tokens": ["word"] * 300_000})
        self.assertEqual(post(meta).json()["words"], 300_000)

    def test_meta_over_the_limit_is_refused(self):
        meta = json.dumps({"lang": "en", "tokens": ["word"] * 700_000})
        self.assertEqual(post(meta).status_code, 400)

    def test_audio_missing_is_refused(self):
        r = client.post("/v1/jobs", data={"meta": json.dumps({"lang": "en", "tokens": ["a"]})})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
