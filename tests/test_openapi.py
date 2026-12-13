"""The API reference's spec (docs/openapi.json, built into the docs site) matches the code."""

import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import export_openapi  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "raccontami_sync" / "app.py"
ROUTE = re.compile(r'^@app\.(get|post|put|delete)\("([^"]+)"(.*)', re.M)


class RoutesTest(unittest.TestCase):
    """Runs everywhere, also in the GitHub check, which cannot import the app: a route added to or removed
    from app.py without exporting the spec again is caught there too."""

    def test_the_spec_has_every_route_of_the_app(self):
        routes = {(method, path) for method, path, rest in ROUTE.findall(APP.read_text(encoding="utf-8"))
                  if "include_in_schema=False" not in rest}
        spec = json.loads(export_openapi.SPEC.read_text(encoding="utf-8"))
        self.assertEqual(routes, {(method, path) for path, methods in spec["paths"].items() for method in methods})


# importing the app loads FastAPI and PyTorch; without them (as in the GitHub check) these tests are skipped
NEEDS = ("fastapi", "torch", "whisper")
MISSING = [name for name in NEEDS if importlib.util.find_spec(name) is None]


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class SpecTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generated = export_openapi.generate()
        cls.spec = json.loads(cls.generated)

    def test_the_committed_spec_is_current(self):
        committed = export_openapi.SPEC.read_text(encoding="utf-8")
        self.assertEqual(committed, self.generated, "docs/openapi.json is out of date: run tools/export_openapi.py")

    def test_every_route_has_a_tag_and_a_summary(self):
        bare = [f"{method.upper()} {path}" for path, methods in self.spec["paths"].items()
                for method, op in methods.items() if not op.get("tags") or not op.get("summary")]
        self.assertEqual([], bare)

    def test_only_hello_is_open(self):
        open_ = [path for path, methods in self.spec["paths"].items() for op in methods.values() if op.get("security") == []]
        self.assertEqual(["/v1/hello"], open_)

    def test_every_reference_points_to_a_schema(self):
        refs = set()

        def walk(x):
            if isinstance(x, dict):
                if "$ref" in x:
                    refs.add(x["$ref"].rsplit("/", 1)[-1])
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)

        walk(self.spec)
        self.assertEqual(set(), refs - set(self.spec["components"]["schemas"]))


if __name__ == "__main__":
    unittest.main()
