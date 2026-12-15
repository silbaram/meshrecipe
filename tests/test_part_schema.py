"""Part intake checks the declared build contract without running any part code."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"
sys.path.insert(0, str(SCRIPTS))
import parts


SOURCE = """raise AssertionError('proposal must not execute module code')

def hub():
    pass

def build(width=300, *, bolts=8):
    pass
"""
DOC = {
    "schema": 1, "id": "wheel-v001", "title": "Wheel", "kind": "part",
    "category": "wheel", "description": "Test wheel", "tags": ["tire"],
    "parts": ["hub", "bolt"], "components": ["hub"],
    "mount": {"unit": "mm", "origin": [0, 0, 0], "axis": "Z"},
    "parameters": {"width": {"type": "number", "default": 300, "min": 250, "max": 350},
                   "bolts": {"type": "integer", "default": 8, "min": 6, "max": 10}},
    "checks": {"size_mm": [800, 800, 300], "size_params": {"2": "width"},
               "counts": {"Tread_": 40, "Bolt_": "bolts"}, "tolerance_mm": .5,
               "contacts": [{"a": "Hub", "b": "Plate", "tolerance": .1}]},
}


class PartSchemaTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def validate(self, doc=DOC, source=SOURCE):
        (self.path / "part.py").write_bytes(source.encode())
        (self.path / "manifest.json").write_text(json.dumps(doc), encoding="utf-8")
        return parts.validate(self.path)

    def test_optional_hash_and_no_execution(self):
        expected = {"part.py": sha256(SOURCE.encode()).hexdigest()}
        self.assertEqual(self.validate()["files"], expected)
        with_preview = dict(DOC, files={**expected, "angle.png": "0" * 64})
        self.assertEqual(self.validate(with_preview)["files"], expected)
        with self.assertRaises(ValueError):
            self.validate(with_preview, SOURCE + "# changed")
        keyword_only = SOURCE.replace("width=300, *, bolts=8", "*, bolts=8, width=300.0")
        self.validate(source=keyword_only)

    def test_missing_and_inconsistent_defaults(self):
        for signature in ("width, bolts=8", "width=300, *, bolts", "width=300, bolts=7",
                          "width=300, bolts=8.0", "width=300, bolts=True", "width=300, count=8",
                          "width=300, bolts=8, extra=3", "width=300, /, bolts=8", "width=300",
                          "width=300, bolts=8, **options", "width=300, bolts=8, bolts=8"):
            with self.subTest(signature=signature), self.assertRaises(ValueError):
                self.validate(source=SOURCE.replace("width=300, *, bolts=8", signature))
        marker = self.path / "ran"
        source = SOURCE.replace("width=300", f"width=open({str(marker)!r}, 'w')")
        with self.assertRaises(ValueError):
            self.validate(source=source)
        self.assertFalse(marker.exists())

    def test_ambiguous_declarations(self):
        for source in (SOURCE + SOURCE, SOURCE + "\nasync def build(): pass\n"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.validate(source=source)
        raw = json.dumps(DOC).replace('"width": {', '"width": {}, "width": {', 1)
        (self.path / "manifest.json").write_text(raw, encoding="utf-8")
        (self.path / "part.py").write_bytes(SOURCE.encode())
        with self.assertRaises(ValueError):
            parts.validate(self.path)

    def test_bad_parameter_ranges(self):
        for name, overrides in (("width", {"min": 310}), ("width", {"max": float("inf")}),
                                ("width", {"max": 10**500}),
                                ("bolts", {"min": 5.5}), ("bolts", {"min": -1}),
                                ("bolts", {"default": False}), ("width", {"type": "float"})):
            with self.subTest(name=name, rule=overrides), self.assertRaises(ValueError):
                doc = deepcopy(DOC)
                doc["parameters"][name].update(overrides)
                self.validate(doc)

    def test_invalid_checks(self):
        bad = {
            "counts": [{}, ["Bolt_"], {"": 1}, {"Bolt_": "missing"}, {"Bolt_": "width"},
                       {"Bolt_": -1}, {"Bolt_": 1.5}, {"Bolt_": True}],
            "tolerance_mm": [-1, True, float("nan"), float("inf"), "1"],
            "size_mm": [[800, 800], [0, 800, 300], [800, 800, 301]],
            "size_params": [[], {"3": "width"}, {"2": "missing"}],
            "contacts": [{}, [{}], [{"a": "A", "b": "A", "tolerance": 1}],
                         [{"a": "A", "b": "B", "tolerance": -.1}]],
        }
        for key, cases in bad.items():
            for value in cases:
                with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                    self.validate(dict(DOC, checks={**DOC["checks"], key: value}))

    def test_fixed_part(self):
        doc = dict(DOC, parameters={}, checks={"size_mm": [4, 5, 6], "counts": {"Hub": 1}})
        self.validate(doc, SOURCE.replace("width=300, *, bolts=8", ""))

    def test_required_metadata(self):
        for key, value in (("id", "wheel-v000"), ("components", ["unknown"]), ("schema", True),
                           ("files", []), ("mount", {**DOC["mount"], "axis": "Q"}),
                           ("mount", {**DOC["mount"], "origin": [True, 0, 0]})):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self.validate({**DOC, key: value})


if __name__ == "__main__":
    unittest.main()
