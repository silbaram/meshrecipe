"""Regression tests for usage-aware density plans and export decisions."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from contextlib import redirect_stdout
import io

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import budget
import job
import targets
from records import read
from test_budget import audit


class PurposeTest(unittest.TestCase):
    def test_targets_only_charge_unprotected_triangles(self):
        original = audit()
        for key, pct in zip(("film", "product", "pc-main", "pc-background", "mobile", "lod"),
                            (5, 15, 30, 50, 60, 80)):
            with self.subTest(key=key):
                plan = budget.plan(original, "auto", key)
                self.assertEqual(plan["target_percent"], pct)
                self.assertEqual(plan["budget"], 1048 - 1012 * pct // 100)
                self.assertEqual(plan["protected_triangles"], 36)
                self.assertLessEqual(plan["min_save"], 1048 - plan["budget"])
                self.assertGreaterEqual(plan["max_save"], 1048 - plan["budget"])
        self.assertEqual(budget.plan(original, "auto")["budget"], 745)
        original["locks"]["names"].append("Hidden cutter")
        hidden = budget.plan(original, "auto", "mobile")
        self.assertIn("Hidden cutter", hidden["protected"])
        self.assertEqual(hidden["protected_triangles"], 36)
        original["contacts"][0]["b"] = "Hidden cutter"
        with self.assertRaises(ValueError):
            budget.plan(original, "auto", "mobile")

    def test_absolute_cap_has_priority_and_distinct_directory(self):
        plan = budget.plan(audit(), 900, "mobile")
        self.assertEqual(plan["budget"], 900)
        self.assertNotIn("range_percent", plan)
        self.assertEqual(targets.folder_name(900, "mobile"), "mobile-900")
        self.assertEqual(targets.folder_name("auto", "mobile"), "mobile")
        self.assertEqual(targets.folder_name(900, None), "900")
        self.assertEqual(targets.folder_name("auto", None), "auto")
        with self.assertRaises(ValueError):
            budget.plan(audit(), "auto", "../wrong")

    def test_presets_gate_actual_cost_and_range(self):
        plan = budget.plan(audit(), "auto", "mobile")
        old = dict(bytes=9000, vertices=1000)
        good = dict(bytes=7000, vertices=900)
        def decide(n, stats=good, p=plan):
            return budget.verdict(p, n, old, stats)[0]
        self.assertEqual(decide(441), "met")
        self.assertEqual(decide(490), "within_range")
        self.assertEqual(decide(543), "over_budget")
        self.assertEqual(decide(339), "rejected")
        for key in old:
            costly = dict(good, **{key: old[key]+1})
            self.assertEqual(decide(440, costly), "rejected")
            self.assertEqual(decide(440, costly, budget.plan(audit(), "auto")), "rejected")
            self.assertEqual(decide(440, costly, budget.plan(audit(), 500, "mobile")), "met")
        self.assertEqual(decide(501, good, budget.plan(audit(), 500, "mobile")), "over_budget")

    def test_preserve_small_goals_and_avoid_normal_splits(self):
        C = targets.Candidate
        trials = {"A": [C(8, 5, 0.001, "bevel", 2)], "B": [C(36, 25, .02, "collapse", .64)]}
        self.assertEqual(list(targets.choose(trials, 30, 40)), ["B"])
        self.assertEqual(list(targets.choose(trials, 5, 10)), ["A"])
        self.assertFalse(targets.choose(trials, 2, 4))
        split = {"A": [C(30, -3, .01, "collapse", .7), C(40, 10, .02, "bevel", 1)]}
        self.assertEqual(targets.choose(split, 30, 40)["A"].fewer_vertices, 10)
        candidates = {str(i): [C(10, 5, .01, "bevel", 1)] for i in range(10)}
        self.assertEqual(len(targets.choose(candidates, 20)), 2)
        self.assertEqual(len(targets.choose(candidates, 60)), 6)

    def test_preset_can_prefer_in_range_candidate_to_a_vertex_increase(self):
        good = targets.Candidate(54, 20, 0, "bevel", 1)
        risky = targets.Candidate(60, -30, .1, "collapse", .4)
        trials = {"A": [good, risky]}
        self.assertEqual(targets.choose(trials, 60, 70, minimum=50)["A"], good)
        self.assertEqual(targets.choose(trials, 60, 70, minimum=55)["A"], risky)
        self.assertEqual(targets.choose(trials, 60)["A"], risky)

    def test_start_from_user_intent_and_plain_job_compatibility(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            folder = Path(tmp)
            image = folder / "ref.png"
            image.write_bytes(b"\x89PNG\r\n\x1a\n")
            def start(name, *options):
                path = folder / name
                args = ["job.py", "start", "--job", str(path), "--reference", str(image),
                        "--route", "simple", "--reason", "test", "--fresh", "--no-library",
                        "--library", str(folder / "library"), *options]
                with patch.object(sys, "argv", args):
                    job.main()
                return read(path / "job.json")
            plain = start("plain")
            self.assertNotIn("optimization", plain)
            self.assertNotIn("tri_budget", plain)
            mobile = start("mobile", "--purpose", "mobile")
            film = start("film", "--purpose", "film")
            self.assertEqual(mobile["tri_budget"], "auto")
            self.assertEqual(mobile["optimization"]["target_percent"], 60)
            self.assertLess(mobile["optimization"]["radial_segments"], film["optimization"]["radial_segments"])
            hard = start("hard", "--tri-budget", "100000", "--purpose", "mobile")
            self.assertEqual(hard["optimization"]["priority"], "absolute")
            self.assertEqual(hard["tri_budget"], 100000)

    def test_rejected_review_publishes_diagnosis_only(self):
        from records import write
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp).resolve()
            if set("{}") & set(str(root)):
                # No rendering in this mock. Use a real test folder without Blender path tokens.
                with TemporaryDirectory(dir=Path.cwd()) as folder:
                    self.assert_failed_review(Path(folder).resolve(), write)
            else:
                self.assert_failed_review(root, write)

    def assert_failed_review(self, root, write):
        (root / "model.blend").write_bytes(b"original")
        out = root / "optimized/mobile"
        def invoke(exe, script, args, work, log):
            if script.name == "lighten.py":
                write(work / "changes.json", dict(changed=[dict(name="Hull")], kept=[]))
            else:
                (out / "review").mkdir()
                write(out / "review/audit.json", dict(locks=dict(passed=False), roundtrip=None))
                raise ValueError("failed review")
        with patch.object(budget, "selected", return_value=({}, root, audit(), "receipt")):
            self.assertFalse(budget.optimize(root, "auto", None, lambda: "blender", invoke, "mobile"))
        self.assertTrue((out / "report.md").is_file())
        self.assertEqual(read(out / "result.json")["status"], "rejected")
        self.assertFalse((out / "model.glb").exists())
        self.assertFalse((out / "model.blend").exists())
