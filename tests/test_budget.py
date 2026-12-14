"""Offline tests of triangle budgets, protected parts and candidate validation."""
import argparse
from contextlib import redirect_stdout
from copy import deepcopy
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import budget
from records import digest, read


def audit():
    counts = {"Hull": 1000, "Rim": 12, "Fixed": 12, "Joint": 24}
    meshes = [dict(name=name, triangles=n, non_manifold_edges=0, boundary_edges=0,
                   degenerate_triangles=0, bounds=dict(min=[0, 0, 0], max=[1, 1, 1]))
              for name, n in counts.items()]
    return dict(source=dict(objects=len(meshes), triangles=sum(counts.values()), meshes=meshes),
                frame=dict(size=256, ortho_scale=2.56), clipping_risk=[],
                locks=dict(names=["Fixed"], passed=True),
                contacts=[dict(a="Fixed", b="Joint", tolerance=0.01, status="near")],
                roundtrip=dict(passed=True, geometry_checked_parts=len(meshes), triangle_delta=0))


class BudgetTest(unittest.TestCase):
    def test_parse(self):
        for token, expected in [("auto", "auto"), ("1600", 1600), ("1", 1), (str(2**63-1), 2**63-1)]:
            self.assertEqual(budget.parse(token), expected)
        for token in ("", "0", "-1", "1.5", "1e3", "+7", " 3", "1_000", "１２", "AUTO", str(2**63)):
            with self.subTest(token=token), self.assertRaises(argparse.ArgumentTypeError):
                budget.parse(token)

    def test_auto_only_reduces_unprotected_triangles(self):
        original = audit()
        config = budget.plan(original, "auto")
        self.assertEqual(config["protected"], ["Fixed", "Joint"])
        self.assertEqual(config["protected_triangles"], 36)  # Fixed appears in both lists.
        self.assertEqual(config["before_triangles"], 1048)
        self.assertEqual(config["budget"], 1048 - 303)
        self.assertEqual(budget.plan(original, 700)["budget"], 700)
        original["locks"] = dict(names=["Hull", "Rim"])
        self.assertEqual(budget.plan(original, "auto")["budget"], 1048)

    def test_plan_rejects_inconsistent_inputs(self):
        for value in (0, -1, True, 3.5, "700"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                budget.plan(audit(), value)
        original = audit()
        original["contacts"][0]["b"] = "Missing"
        with self.assertRaises(ValueError):
            budget.plan(original, 700)
        original = audit()
        original["source"]["triangles"] += 1
        with self.assertRaises(ValueError):
            budget.plan(original, "auto")

    def test_candidate_validation(self):
        original = audit()
        config = budget.plan(original, 700)
        candidate = deepcopy(original)
        candidate["locks"]["names"] = ["Fixed", "Joint"]
        candidate["source"]["meshes"][0]["triangles"] = 640
        candidate["source"]["triangles"] = 688
        changes = dict(pixel_size=0.01, changed=[dict(name="Hull", before=1000, after=640)])
        budget.validate(original, candidate, config, changes)

        for path, value in [
            (("frame", "size"), 512), (("clipping_risk",), ["front"]),
            (("roundtrip", "passed"), False), (("roundtrip", "triangle_delta"), 1),
            (("roundtrip", "geometry_checked_parts"), 3), (("locks", "passed"), False),
            (("locks", "names"), ["Fixed"]), (("contacts",), []),
            (("contacts", 0, "b"), "Rim"), (("contacts", 0, "tolerance"), 1),
            (("source", "objects"), 3),
            (("contacts", 0, "status"), "gap"), (("source", "meshes", 1, "name"), "Other"),
            (("source", "meshes", 0, "bounds", "max", 0), 1.02),
            *[(("source", "meshes", 0, key), 1)
              for key in ("non_manifold_edges", "boundary_edges", "degenerate_triangles")],
        ]:
            with self.subTest(field=path), self.assertRaises(ValueError):
                altered = deepcopy(candidate)
                target = altered
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                budget.validate(original, altered, config, changes)

        # Total still drops, but an undeclared, growing or protected part changed.
        for i, n, declared in [(0, 630, False), (1, 10, False), (1, 14, True), (2, 10, True)]:
            with self.subTest(mesh=i, count=n), self.assertRaises(ValueError):
                altered, log = deepcopy(candidate), deepcopy(changes)
                row = altered["source"]["meshes"][i]
                if declared:
                    log["changed"].append(dict(name=row["name"], before=row["triangles"], after=n))
                altered["source"]["triangles"] += n - row["triangles"]
                row["triangles"] = n
                budget.validate(original, altered, config, log)

    def test_no_blender_needed_within_budget_or_at_protected_floor(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            job = Path(tmp).resolve()
            source = job / "model.blend"
            source.write_bytes(b"source")
            sha = digest(source)
            exe, invoke = Mock(), Mock()
            with patch.object(budget, "selected", return_value=({}, job, audit(), "evidence")):
                for target, status, success in [(1048, "already_within", True), (36, "unchanged", False)]:
                    folder = job / "optimized" / str(target)
                    self.assertEqual(budget.optimize(job, target, None, exe, invoke), success)
                    result = read(folder / "result.json")
                    self.assertEqual(result["status"], status)
                    self.assertEqual(result["after_triangles"], 1048)
                    self.assertEqual(result["source_sha256"], sha)
                    self.assertFalse((folder / "model.blend").exists())
                    self.assertFalse((folder / "model.glb").exists())
                    with self.assertRaises(FileExistsError):
                        budget.optimize(job, target, None, exe, invoke)
                self.assertEqual(digest(source), sha)
                exe.assert_not_called()
                invoke.assert_not_called()
