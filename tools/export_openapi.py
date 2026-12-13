"""Writes docs/openapi.json, the spec the API reference on the docs site is built from, from the server's code.

    python tools/export_openapi.py           write it
    python tools/export_openapi.py --check   only say whether it is current (exit 1 when not)

Run it with the server's Python (it imports the app, so it needs FastAPI and PyTorch) after changing a
route or raccontami_sync/apidoc.py, and at each release: the spec carries the version.
tests/test_openapi.py fails while the file is out of date.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = REPO / "docs" / "openapi.json"

# imports the app in a Python of its own: importing it creates a token, a jobs folder and settings, so
# it gets an empty home, data and models folder of its own, and a token that is not a real one.
# The spec goes to a file, not to the console, where importing the app may print its own lines.
_EXPORT = ("import json, sys; from raccontami_sync.app import app; "
           "open(sys.argv[1], 'w', encoding='utf-8').write(json.dumps(app.openapi()))")


def generate() -> str:
    """The spec as the code makes it now, as it is written to the file."""
    with tempfile.TemporaryDirectory(prefix="raccontami-openapi-") as tmp:
        # none of this computer's own server settings: a model named in them would be looked up at import
        env = {k: v for k, v in os.environ.items() if not k.startswith("RACCONTAMI_")}
        env.update(RACCONTAMI_HOME=str(Path(tmp)), RACCONTAMI_DATA=str(Path(tmp) / "data"),
                   RACCONTAMI_MODELS=str(Path(tmp) / "models"), RACCONTAMI_TOKEN="export", PYTHONIOENCODING="utf-8")
        Path(env["RACCONTAMI_DATA"]).mkdir()
        out = Path(tmp) / "openapi.json"
        done = subprocess.run([sys.executable, "-c", _EXPORT, str(out)], cwd=REPO, env=env, capture_output=True, text=True,
                              encoding="utf-8", check=False)
        if done.returncode != 0:
            raise RuntimeError(f"the app could not be imported:\n{done.stderr.strip()}")
        spec = json.loads(out.read_text(encoding="utf-8"))
    return json.dumps(spec, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    spec = generate()
    current = SPEC.read_text(encoding="utf-8") if SPEC.exists() else None
    if "--check" in argv:
        print("docs/openapi.json is current" if spec == current else "docs/openapi.json is out of date: run tools/export_openapi.py")
        return 0 if spec == current else 1
    SPEC.write_text(spec, encoding="utf-8", newline="\n")
    print(f"wrote {SPEC.relative_to(REPO)}" + (" (unchanged)" if spec == current else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
