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
import texture
from records import read
from test_budget import audit


class PurposeTest(unittest.TestCase):
    def test_avoid_redundant_polygon_cuts(self):
        candidate = targets.Candidate
        for savings in ((98, 100), (70, 60, 40)):
            options = {str(n): [candidate(n, n, i * .001, "bevel", 1)] for i, n in enumerate(savings)}
            self.assertEqual(sum(c.saved for c in targets.choose(options, 100).values()), 100)
        options = {n: [candidate(n, n, .001, "bevel", 1)] for n in (380, 290, 250)}
        self.assertEqual(set(targets.choose(options, 500, 600, minimum=400)), {290, 250})

    def test_geometry_choice_with_a_texture_limit(self):
        from argparse import Namespace
        args = Namespace(command="texture", texture_limit=1024, purpose=None, job=None)
        legacy = dict(purpose="film", tri_budget="auto", optimization={"target_percent": 5})
        # A texture-only override on a legacy job cannot trigger the unrelated 30% default.
        self.assertIsNone(texture.geometry_request(args, legacy, texture.settings(args, legacy)[0]))
        args.command = "optimize"
        self.assertEqual(texture.settings(args, legacy), ("film", 1024))
        self.assertEqual(texture.geometry_request(args, legacy, "film"), "auto")
        args.command = "texture"
        args.texture_limit = None
        self.assertEqual(texture.geometry_request(args, dict(tri_budget="auto"), None), "auto")
        self.assertIsNone(texture.geometry_request(args, {}, None))

    def test_interrupted_trial_can_recover_without_changing_old_files(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp).resolve()
            (root / "model.blend").write_bytes(b"sample")
            def stop(*args):
                raise ValueError("Blender interrupted")
            with patch.object(budget, "selected", return_value=({}, root, audit(), "selection")):
                with self.assertRaisesRegex(ValueError, "interrupted"):
                    budget.for_texture(root, 800, "light", lambda: "blender", stop)
                plan = root / "optimized/light-800/trial/plan.json"
                before = plan.read_bytes()
                with self.assertRaisesRegex(ValueError, "interrupted"):
                    budget.for_texture(root, 800, "light", lambda: "blender", stop)
                self.assertEqual(plan.read_bytes(), before)
                self.assertTrue((root / "optimized/light-800-retry-1/trial/plan.json").is_file())
                (root / "optimized/light-800/model.blend").touch()
                with self.assertRaisesRegex(ValueError, "기록"):
                    budget.for_texture(root, 800, "light", lambda: "blender", stop)

    def test_prop_ceilings_and_cost_guard(self):
        for name, goal, size in (("light", 5000, 1024), ("standard", 10000, 1024),
                                 ("detail", 10000, 2048), ("hero", 45000, 4096)):
            with self.subTest(name=name):
                target = targets.limits(45000, 500, "auto", name)
                self.assertEqual((target["budget"], target["texture_limit"]), (goal, size))
                self.assertEqual(targets.limits(45000, 500, 9500, name)["budget"], 9500)
                self.assertNotIn("target_percent", target)
        plan = dict(targets.limits(7000, 100, "auto", "light"), before_triangles=7000)
        old = dict(bytes=1000, vertices=100)
        self.assertEqual(budget.verdict(plan, 5050, old, old)[0], "over_budget")
        self.assertEqual(budget.verdict(plan, 5000, old, dict(old, bytes=1001))[0], "rejected")
        self.assertEqual(budget.verdict(plan, 4998, old, old)[0], "met")

    def test_surface_and_data_map_caps(self):
        tiers = targets.tiers(dict(main=50, large=25, trim=10, knob=2, unknown=0))
        self.assertEqual(tiers, dict(main=0, large=0, trim=1, knob=2, unknown=0))
        for limit, expected in ((1024, [(1024, 1024, 512), (768, 768, 512), (512, 512, 512)]),
                                (2048, [(2048, 1536, 1024), (1280, 1024, 1024), (1024, 768, 768)])):
            for tier, values in enumerate(expected):
                self.assertEqual(tuple(targets.map_limit(k, limit, tier)
                                       for k in ("base_color", "metallic_roughness", "normal")), values)
        for bad in (True, 2048., "1024", -1024, 2049):
            with self.assertRaises(ValueError):
                targets.texture_limit("hero", bad)

    def test_inheritance_and_precedence(self):
        from argparse import Namespace
        spec = dict(purpose="detail", optimization={"texture_limit": 4096})
        args = Namespace(job=None, purpose=None, texture_limit=None)
        self.assertEqual(texture.settings(args, {"purpose": "lod"}), (None, None))
        self.assertEqual(texture.settings(args, spec), ("detail", 4096))
        args.purpose = "light"
        self.assertEqual(texture.settings(args, spec), ("light", 1024))
        args.texture_limit = 2048
        self.assertEqual(texture.settings(args, spec), ("light", 2048))

    def test_saved_job_budget_is_respected_by_both_commands(self):
        from records import write
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            params = ["job.py", "optimize", "--job", str(root)]
            spec = dict(purpose="hero", optimization=targets.brief("auto", "hero"), tri_budget="auto")
            with patch.object(sys, "argv", params + ["--tri-budget", "auto"]), \
                    patch.object(job, "checked_spec", return_value=spec), patch.object(budget, "optimize") as run:
                job.main()
                self.assertEqual(run.call_args.args[-1], "hero")
            (root / "final").mkdir()
            (root / "final/model.blend").touch()
            write(root / "job.json", dict(tri_budget=5000, references={"ref": "abc"}))
            manifest = root / "maps.json"
            (root / "map.png").touch()
            write(manifest, {"materials": {"main": {"base_color": "map.png"}}})
            for command in ("optimize", "texture"):
                argv = [*params, "--manifest", str(manifest), "--out", str(root / "out")]
                argv[1] = command
                with patch.object(sys, "argv", argv), patch.object(texture, "checked_spec", return_value={"tri_budget": 5000}), \
                        patch.object(budget, "for_texture", side_effect=SystemExit(3)) as derive:
                    with self.assertRaises(SystemExit) as exc:
                        job.main()
                    self.assertEqual(exc.exception.code, 3)
                    self.assertEqual(derive.call_args.args[:3], (root, 5000, None))
                    self.assertFalse((root / "out").exists())

    def test_plain_job_checks_the_final_selection_before_texturing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "final").mkdir()
            (root / "final/model.blend").touch()
            argv = ["job.py", "texture", "--job", str(root), "--uv-only", "--out", str(root / "out")]
            with patch.object(sys, "argv", argv), patch.object(texture, "checked_spec", return_value={}), \
                    patch.object(budget, "selected", side_effect=RuntimeError("changed")):
                with self.assertRaisesRegex(RuntimeError, "changed"):
                    job.main()
            self.assertFalse((root / "out").exists())

    def test_prop_reuse_and_protection(self):
        from records import write
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp).resolve()
            (root / "model.blend").write_bytes(b"sample")
            with patch.object(budget, "selected", return_value=({}, root, audit(), "selection")):
                path, _, info = budget.for_texture(root, "auto", "light", None, None)
                self.assertEqual(path, root / "final/model.blend")
                self.assertEqual((info["status"], info["after"]), ("already_within", 1048))
                file = root / "optimized/light/result.json"
                result = read(file)
                for changed in (dict(status="over_budget"), dict(published=True),
                                dict(after_triangles=1), dict(evidence="stale"), dict(budget=6000)):
                    write(file, dict(result, **changed), replace=True)
                    with self.assertRaises(ValueError):
                        budget.for_texture(root, "auto", "light", None, None)
                with self.assertRaises(SystemExit) as exc:
                    budget.for_texture(root, 30, "light", None, None)
                self.assertEqual(exc.exception.code, 3)
                self.assertFalse((root / "optimized/light-30/model.blend").exists())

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
            detail = start("detail", "--purpose", "detail", "--texture-limit", "1024")
            self.assertEqual(detail["optimization"]["triangle_limit"], 10000)
            self.assertEqual(detail["optimization"]["texture_limit"], 1024)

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
