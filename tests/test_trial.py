"""Trials stay separate from candidates, and missing review aids are reported."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import board
import clash
import job
import quality_gate as gate
import test_pipeline
from records import digest, read, result, write


def measured(parts=(), pairs=(), **extra):
    return dict(dict(edited=["A"], added=[], removed=[], open=[], size_mm=2500,
                     parts=[dict(part=n, before=a, after=b, blocked_by=[]) for n, a, b in parts],
                     pairs=[dict(a=a, b=b, before_mm=x, after_mm=y) for a, b, x, y in pairs]), **extra)


class ClashSummaryTest(unittest.TestCase):
    def test_only_clear_changes_are_listed(self):
        data = measured(parts=[("slight", .5, .45), ("ring", .41, .33), ("latch", .47, .26), ("inner", .05, 0)],
                        pairs=[("rod", "shin", 0, 20), ("bolt", "plate", 6, 12), ("cuff", "guard", 0, 3),
                               ("brow", "glass", 1, 8)])
        report = clash.summary(data)
        self.assertEqual([r["part"] for r in report["hidden"]], ["latch", "ring"])
        self.assertEqual([r["depth_mm"] for r in report["crossed"]], [20, 8])
        # The cuff is too shallow to list, but an empty list must not read as no contact at all.
        self.assertEqual(report["crossed_shallow"], 1)
        # The depth limit follows the model size.
        small = clash.summary(dict(data, size_mm=250))
        self.assertEqual(len(small["crossed"]), 2)
        self.assertNotIn("crossed_shallow", small)

    def test_shallow_count_ignores_noise_and_unchanged_contact(self):
        report = clash.summary(measured(pairs=[("a", "b", 0, .5), ("c", "d", 1.2, 1.3), ("e", "f", 0, 1.5)]))
        self.assertEqual((report["crossed"], report["crossed_shallow"]), ([], 1))

    def test_long_lists_say_what_was_left_out(self):
        rows = [(f"part{i:02}", .8, .1) for i in range(clash.SHOWN + 3)]
        report = clash.summary(measured(parts=rows, removed=["Handle"], open=["Cloth"]))
        self.assertEqual((len(report["hidden"]), report["hidden_omitted"]), (clash.SHOWN, 3))
        self.assertEqual((report["removed"], report["open"]), (["Handle"], ["Cloth"]))
        self.assertNotIn("crossed_omitted", report)


class TrialTest(unittest.TestCase):
    def setUp(self):
        # Reuse the disposable job without collecting that module's own tests again.
        self.case = test_pipeline.PipelineTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.path, self.put = self.case.path, self.case.put
        self.work = self.path / "retry"
        self.put(self.work / "refine.py")
        self.args = SimpleNamespace(job=self.path, stage="retry", size=960, padding=1.1, locks=None, lock=[],
                                    contacts=None, checks=None, extra=None, recover=False, executed_as="local")
        self.broken = False
        self.enterContext(patch.object(job, "blender_exe", return_value="stub"))
        self.enterContext(patch.object(job, "invoke", self.blender))
        self.enterContext(patch.object(job, "_compare_candidate", lambda *a: self.put(a[2] / "compare.html")))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def blender(self, exe, script, flags, target, log):
        """Stand in for each worker by writing the files it would publish."""
        if script.name == "review.py":
            review = target / "review"
            review.mkdir()
            paint = dict(values={"Body": job.material_check.factors({})}, bindings={"Panel": {"Body": 12}},
                         alpha_modes={"Body": "OPAQUE"})
            audit = read(self.case.base / "review/audit.json")
            audit["source"]["meshes"][0]["triangles"] = 12
            write(review / "audit.json", dict(audit, materials=job.material_check.compare(paint, paint, paint, [])))
            for name in ("model.glb", "frame.json", *(f"{v}.png" for v in board.VIEWS)):
                self.put(review / name, "retry " + name)
        elif script.name == "clash_blender.py":
            plan = read(flags[0])
            write(flags[1], measured(parts=[("Panel", .9, .2)],
                                     **{k + "_sha256": digest(Path(plan[k])) for k in ("before", "after")}))
        elif script.name == "board_blender.py":
            if self.broken:
                raise ValueError("시안을 읽지 못했습니다.\n로그")
            for item in read(flags[0])["boards"]:
                self.put(Path(item["out"]))
        else:
            if self.broken == "build":
                raise ValueError("NameError")
            self.put(target / "model.blend")

    def test_trials_do_not_publish_and_stop_at_the_limit(self):
        for i in range(1, job.TRIALS + 1):
            job.trial(self.args)
            info = read(self.work / f"trial-{i:02}/trial.json")
            self.assertEqual(info["trial"], f"{i}/{job.TRIALS}")
            self.assertEqual(info["clash"]["hidden"][0]["part"], "Panel")
            self.assertEqual(info["boards"]["files"], [f"{v}.png" for v in board.VIEWS])
        with self.assertRaisesRegex(ValueError, "--extra"):
            job.trial(self.args)
        self.args.extra = "손잡이가 떠 있음"
        job.trial(self.args)
        self.assertEqual(read(self.work / f"trial-{job.TRIALS + 1:02}/trial.json")["extra"], self.args.extra)
        self.assertFalse((self.work / "result.json").exists())
        self.assertEqual(set(gate.collect(self.path)[0]), {"base", "refined"})
        # The output is one JSON line per trial.
        self.assertEqual(len([json.loads(line) for line in self.output.getvalue().splitlines()]), job.TRIALS + 1)

    def test_failed_build_does_not_use_up_a_trial(self):
        self.broken = "build"
        with self.assertRaisesRegex(ValueError, "NameError"):
            job.trial(self.args)
        self.broken = False
        job.trial(self.args)
        self.assertEqual(read(self.work / "trial-02/trial.json")["trial"], f"1/{job.TRIALS}")

    def test_trial_needs_a_script_and_an_open_stage(self):
        self.args.stage = "refined"
        with self.assertRaisesRegex(ValueError, "성공한 단계"):
            job.trial(self.args)
        self.args.stage = "retry"
        (self.work / "refine.py").unlink()
        with self.assertRaisesRegex(ValueError, "refine.py"):
            job.trial(self.args)

    def publish(self):
        self.put(self.work / "handoff.md")
        job.run(self.args)

    def test_repair_round_accepts_one_step_less_effort(self):
        for stage, effort in (("retry", "medium"), ("retry", "low"), ("refined", "high")):
            self.args.stage, self.args.executed_as = stage, effort
            with self.subTest(stage=stage, effort=effort), self.assertRaisesRegex(ValueError, "추론 설정"):
                job.run(self.args)
        self.args.stage, self.args.executed_as = "retry", "high"
        self.publish()
        self.assertEqual(read(self.work / "result.json")["label"], "High · 재보강")

    def test_review_receives_overlap_and_boards(self):
        self.publish()
        report = gate.evidence(self.path, *gate.collect(self.path))["candidates"]
        self.assertEqual(report["retry"]["clash"]["hidden"][0]["part"], "Panel")
        self.assertEqual(report["retry"]["boards"]["files"], [f"{v}.png" for v in board.VIEWS])
        self.assertNotIn("clash", report["refined"])
        # The measurement is part of the verified record.
        self.put(self.work / "v01/clash.json", "{}")
        self.assertIn("retry", gate.collect(self.path)[1])

    def test_review_sees_what_changed_after_the_last_trial(self):
        lines = [f"step({i})" for i in range(9)]
        self.put(self.work / "refine.py", "\n".join(lines))
        job.trial(self.args)
        # Line endings alone are not an edit.
        (self.work / "refine.py").write_bytes("\r\n".join(lines).encode())
        self.assertIsNone(job._after_trial(self.work, self.work / "refine.py"))
        self.put(self.work / "refine.py", "\n".join(["step(0)", "fix()", "step(2)", "step(4)", "step(5)", "a()", "b()",
                                                     "step(8)"]))
        self.publish()
        row = gate.evidence(self.path, *gate.collect(self.path))["candidates"]["retry"]
        self.assertEqual(row["trial_notice"], "마지막 시험(trial-01) 뒤에 refine.py 수정  2, 4 앞 삭제, 6-7")
        self.assertIn(row["trial_notice"], self.output.getvalue())

    def test_untried_or_unchanged_script_has_no_notice(self):
        self.assertIsNone(job._after_trial(self.work, self.work / "refine.py"))
        job.trial(self.args)
        self.publish()
        self.assertNotIn("trial_notice", gate.evidence(self.path, *gate.collect(self.path))["candidates"]["retry"])

    def test_missing_aid_is_reported_and_keeps_the_candidate(self):
        self.broken = True
        self.publish()
        result(self.path, "retry")
        row = gate.evidence(self.path, *gate.collect(self.path))["candidates"]["retry"]
        self.assertEqual(row["aids_notice"], ["나란히 보기 생략  시안을 읽지 못했습니다."])
        self.assertIn("나란히 보기 생략", self.output.getvalue())
        self.assertIn("clash", row)
        self.assertNotIn("boards", row)


if __name__ == "__main__":
    unittest.main()
