# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Static extraction must not execute a model or include its top-level workflow."""
import ast
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"
sys.path.insert(0, str(SCRIPTS))
import extract


EXAMPLE = """import bpy as b, os
from math import sin as wave, cos
RADIUS: float = 3.5
UNUSED = 999
PROFILE = [(1,-2), (2,3)]
finish = make_material()

def unrelated():
    return os.getcwd()

def ring(x=RADIUS):
    def point(i):
        return wave(i) * x
    return [point(i) for i, _ in PROFILE]

def wheel(unrelated):
    return b.data.meshes.new(unrelated), ring(), finish

def main():
    wheel("A")
    wheel("B")
main()
b.ops.wm.save_as_mainfile()
"""


class TestExtract(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "base.py"
        self.draft = self.root / "draft"
        self.marker = self.root / "ran"
        trigger = f"open({str(self.marker)!r}, 'w').close()\n"
        self.path.write_text(trigger + EXAMPLE, encoding="utf-8-sig")

    def test_suggest_and_select(self):
        rows = extract.suggest(self.path)
        self.assertEqual(rows[0]["name"], "wheel")
        self.assertEqual(rows[0]["calls"], 2)
        self.assertEqual(rows[0]["dependencies"], ["ring"])
        self.assertEqual(rows[0]["unresolved"], ["finish"])
        report = extract.Analysis(self.path).draft(["wheel"], self.draft)
        self.assertFalse(report["verified"])
        self.assertFalse(self.marker.exists())
        self.assertEqual(set(report["included"]), {"b", "wave", "RADIUS", "PROFILE", "ring", "wheel"})
        self.assertEqual(report["unresolved"], ["finish"])
        self.assertEqual({p.name for p in self.draft.iterdir()}, {"part.py", "draft.json"})
        source = (self.draft / "part.py").read_text(encoding="utf-8")
        ast.parse(source)
        self.assertIn("from math import sin as wave", source)
        self.assertIn("import bpy as b", source)
        for unsafe in ("open(", "make_material", "def unrelated", "main(", "save_as_mainfile",
                       "UNUSED", "cos", "import os"):
            self.assertNotIn(unsafe, source)
        with self.assertRaises(FileExistsError):
            extract.Analysis(self.path).draft(["wheel"], self.draft)
        self.assertEqual((self.draft / "part.py").read_text(encoding="utf-8"), source)

    def test_multiple_functions_cli(self):
        cmd = [sys.executable, "-B", SCRIPTS / "extract.py", self.path,
               "--function", "wheel", "--function", "unrelated", "--out", self.draft]
        subprocess.run(cmd, cwd=self.root, capture_output=True, check=True)
        data = json.loads((self.draft / "draft.json").read_text(encoding="utf-8"))
        self.assertIn("os", data["included"])
        self.assertEqual(data["selected"], ["wheel", "unrelated"])
        self.assertFalse(self.marker.exists())
        self.assertNotEqual(subprocess.run(cmd[:-2], cwd=self.root, capture_output=True).returncode, 0)

    def test_cycles_and_limit(self):
        self.path.write_text("def a(): return b()\ndef b(): return a()\n"
                             + "".join(f"def f{i}(): pass\n" for i in range(20)), encoding="utf-8")
        self.assertEqual(len(extract.suggest(self.path)), 12)
        self.assertEqual(extract.Analysis(self.path).draft(["a"], self.draft)["included"], ["a", "b"])

    def test_unsafe_defaults_ambiguous_names_and_missing_selection(self):
        self.path.write_text("def repeated(): pass\ndef repeated(): pass\n"
                             "def result(x=setup()): pass\n@setup\ndef wrapped(): pass\n", encoding="utf-8")
        for name in ("result", "wrapped", "repeated", "unknown"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                extract.Analysis(self.path).draft([name], self.draft)
            self.assertFalse(self.draft.exists())


if __name__ == "__main__":
    unittest.main()
