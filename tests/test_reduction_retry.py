"""Offline coverage of retry limits and publication after a failed geometry check."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory, gettempdir
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import budget
from records import digest, read, write
from test_budget import audit


class ReductionRetryTest(unittest.TestCase):
    def setUp(self):
        # Blender interprets braces in some Windows sandbox paths as render tokens.
        parent = Path.cwd() if set("{}") & set(gettempdir()) else None
        self.job = Path(self.enterContext(TemporaryDirectory(dir=parent))).resolve()
        self.out = self.job / "optimized/sample"
        self.picked = self.job / "final"
        (self.picked / "review").mkdir(parents=True)
        (self.picked / "model.blend").write_bytes(b"original")
        for name in ("audit.json", "roundtrip.png"):
            (self.picked / "review" / name).touch()
        self.original = audit()
        selection = (dict(reference="ref.png"), self.picked, self.original, "receipt")
        self.selected = self.enterContext(patch.object(budget, "selected", return_value=selection))
        self.enterContext(patch.object(budget.subprocess, "run"))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.real_candidate = budget._candidate
        self.trial = self.enterContext(patch.object(budget, "_candidate", side_effect=self.candidate))
        self.accept = None

    def optimize(self, request="auto", purpose="mobile"):
        return budget.optimize(self.job, request, self.out, lambda: "unused", None, purpose)

    def candidate(self, picked, original, info, work, review, exe, invoke, metrics):
        self.assertEqual((picked / "model.blend").read_bytes(), b"original")
        plan = read(work / "plan.json")
        goal = plan["budget"]
        review.mkdir()
        for path in (work / "model.blend", review / "model.glb"):
            path.write_bytes(str(goal).encode())
        write(review / "audit.json", dict(blend_sha256=digest(work / "model.blend"),
                                          glb_sha256=digest(review / "model.glb")))
        stats = dict(bytes=5000, vertices=500, primitives=4)
        metrics.update(after_triangles=goal, before_glb=stats, after_glb=stats)
        if goal != self.accept:
            return "rejected", "silhouette mismatch"
        return budget.verdict(info, goal, stats, stats)

    def test_mobile_reduces_only_the_1012_editable_triangles(self):
        plan = budget.plan(self.original, "auto", "mobile")
        self.assertEqual(plan["protected_triangles"], 36)
        self.assertEqual(list(budget.reduction_steps(plan)), [(60, 441), (55, 492), (50, 542)])

    def test_success_at_55_stops_and_publishes_only_the_verified_trial(self):
        self.accept = 492
        self.assertTrue(self.optimize())
        result = read(self.out / "result.json")
        self.assertEqual([a["status"] for a in result["attempts"]], ["rejected", "within_range"])
        self.assertEqual((result["budget"], result["after_triangles"]), (441, 492))
        self.assertEqual(result["status"], "within_range")
        self.assertTrue(result["published"])
        for name in ("model.blend", "model.glb"):
            self.assertEqual((self.out / name).read_bytes(), b"492")
        self.assertEqual((self.out / "rejected-60/trial/model.blend").read_bytes(), b"441")

    def test_all_rejected_stops_at_50_and_publishes_nothing(self):
        self.assertFalse(self.optimize())
        result = read(self.out / "result.json")
        self.assertEqual([(a["percent"], a["triangles"]) for a in result["attempts"]],
                         [(60, 441), (55, 492), (50, 542)])
        self.assertEqual(result["status"], "rejected")
        self.assertFalse(result["published"])
        for name in ("model.blend", "model.glb"):
            self.assertFalse((self.out / name).exists())
        self.assertEqual((self.picked / "model.blend").read_bytes(), b"original")

    def test_substituted_candidate_cannot_be_published_after_comparison(self):
        self.accept = 441
        for i, file in enumerate(("trial/model.blend", "review/model.glb", "review/audit.json")):
            self.out = self.job / "optimized" / f"changed-{i}"
            with self.subTest(file=file), patch.object(budget.subprocess, "run") as compare:
                compare.side_effect = lambda *a, **kw: (self.out / file).write_bytes(b"other model")
                with self.assertRaisesRegex(ValueError, "검수|해시"):
                    self.optimize()
                for name in ("result.json", "model.blend", "model.glb"):
                    self.assertFalse((self.out / name).exists())

    def test_retry_excludes_the_rejected_bevel_and_can_take_a_softer_cut(self):
        self.accept = 492
        self.assertTrue(self.optimize())
        config = read(self.out / "trial/plan.json")
        options = [budget.targets.Candidate(607, 80, .001, "bevel", 1),
                   budget.targets.Candidate(556, 60, .002, "collapse", .45)]
        def choose(choices):
            return budget.targets.choose({"Hull": choices}, 556, config["max_save"],
                                         minimum=config["min_save"])
        self.assertEqual(choose(options[:1]), {})
        self.assertEqual(choose(options)["Hull"], options[-1])

    def test_an_interrupted_trial_must_match_the_chosen_budget_and_protection(self):
        self.out = self.job / "optimized/mobile"
        self.trial.side_effect = ValueError("aborted")
        with self.assertRaisesRegex(ValueError, "aborted"):
            self.optimize()
        file = self.out / "trial/plan.json"
        plan = read(file)
        for field in (dict(budget=442), dict(target_percent=55), dict(protected=[])):
            write(file, dict(plan, **field), replace=True)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "예산"):
                budget.for_texture(self.job, "auto", "mobile", None, None)
        self.trial.assert_called_once()

    def test_missing_or_fabricated_retry_history_cannot_relabel_a_55_percent_result(self):
        self.out = self.job / "optimized/mobile"
        self.accept = 492
        self.assertTrue(self.optimize())
        file = self.out / "result.json"
        result = read(file)
        first, last = result.pop("attempts")
        for changed in ({}, dict(attempts=[]), dict(attempts=[dict(last, budget=441, percent=60)]),
                        dict(attempts=[dict(first, status="met"), last])):
            write(file, dict(result, **changed), replace=True)
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "감축|예산"):
                budget.for_texture(self.job, "auto", "mobile", None, None)

    def test_corrupt_png_is_an_execution_error_not_a_reason_to_reduce_less(self):
        self.trial.side_effect = self.real_candidate
        def invoke(exe, script, args, work, log):
            if script.name == "lighten.py":
                write(work / "changes.json", dict(changed=[{}], kept=[]))
                (work / "baseline").mkdir()
                (work / "baseline/front.png").write_bytes(b"broken")
            else:
                review = work.parent / "review"
                review.mkdir()
                write(review / "audit.json", self.original)
        with patch.object(budget.glb_stats, "measure", return_value={"bytes": 500}), \
                patch.object(budget.material_check, "require"), patch.object(budget, "validate"), \
                patch.object(budget.material_check, "summary", return_value="ok"), \
                self.assertRaisesRegex(ValueError, "PNG header"):
            budget.optimize(self.job, "auto", self.out, lambda: "unused", invoke, "mobile")
        self.trial.assert_called_once()
        self.assertFalse((self.out / "model.glb").exists())

    def test_execution_error_aborts_immediately(self):
        self.trial.side_effect = ValueError("interrupted")
        with self.assertRaisesRegex(ValueError, "interrupted"):
            self.optimize()
        self.trial.assert_called_once()

    def test_changed_source_aborts_before_retry(self):
        def changed(*args):
            (self.picked / "model.blend").write_bytes(b"changed")
            return "rejected", "silhouette mismatch"

        self.trial.side_effect = changed
        with self.assertRaisesRegex(ValueError, "원본"):
            self.optimize()
        self.trial.assert_called_once()

    def test_reselection_with_identical_evidence_and_blend_aborts_before_retry(self):
        other = self.job / "refined"
        other.mkdir()
        (other / "model.blend").write_bytes(b"original")
        first = self.selected.return_value
        self.selected.side_effect = [first, (first[0], other, first[2], first[3])]
        with self.assertRaisesRegex(ValueError, "원본"):
            self.optimize()
        self.trial.assert_called_once()

    def legacy_rejection(self):
        self.out = self.job / "optimized/mobile"
        with patch.object(budget, "reduction_steps", return_value=[(60, 441)]):
            self.assertFalse(self.optimize())
        path = self.out / "result.json"
        receipt = read(path)
        del receipt["attempts"]
        write(path, receipt, replace=True)
        return path, receipt

    def test_legacy_rejection_retries_in_a_new_folder(self):
        path, receipt = self.legacy_rejection()
        with patch.object(budget, "optimize", return_value=False) as retry, self.assertRaises(SystemExit) as err:
            budget.for_texture(self.job, "auto", "mobile", None, None)
        self.assertEqual(err.exception.code, 3)
        retry.assert_called_once_with(self.job, "auto", self.out.with_name("mobile-retry-1"), None, None, "mobile")
        self.assertEqual(read(path), receipt)

    def test_tampered_legacy_budget_or_hash_blocks_retry(self):
        path, receipt = self.legacy_rejection()
        bad_hashes = {**receipt["hashes"], "trial/plan.json": "0" * 64}
        for change in (dict(budget=442), dict(hashes=bad_hashes)):
            with self.subTest(field=next(iter(change))), patch.object(budget, "optimize") as retry:
                retry.side_effect = AssertionError("Tampered receipt triggered a retry")
                write(path, dict(receipt, **change), replace=True)
                with self.assertRaises(ValueError):
                    budget.for_texture(self.job, "auto", "mobile", None, None)
                retry.assert_not_called()

    def test_numeric_and_prop_ceilings_are_never_relaxed(self):
        self.original["source"]["triangles"] += 5000
        self.original["source"]["meshes"][0]["triangles"] += 5000
        for request, purpose, ceiling in ((4000, "mobile", 4000), ("auto", "light", 5000)):
            with self.subTest(request=request, purpose=purpose):
                self.out = self.job / "optimized" / purpose
                self.trial.reset_mock()
                self.assertFalse(self.optimize(request, purpose))
                self.trial.assert_called_once()
                result = read(self.out / "result.json")
                self.assertEqual([a["budget"] for a in result["attempts"]], [ceiling])
