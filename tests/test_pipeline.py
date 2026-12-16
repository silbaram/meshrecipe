"""Offline workflow regressions. Every job and library is disposable."""
from pathlib import Path
from contextlib import redirect_stdout
import io
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import job
import library
import quality_gate as gate
from test_silhouette import write_png
from records import VIEWS, digest, read, write, result


class PipelineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.collection = self.root / "library"
        self.path = self.root / "job"
        self.path.mkdir()
        self.spec = dict(family="case", route="precision", reason="test", title="Case",
                         library=str(self.collection), agents=[dict(effort="high"), dict(effort="xhigh")],
                         reviewer=dict(name="qa_high"), references={"art.png": self.put(self.path/"art.png")})
        write(self.path / "job.json", self.spec)
        self.base = self.build("base")
        self.refined = self.build("refined")
        self.args = SimpleNamespace(job=self.path, choose="auto", assessment=None, no_library=True,
                                    accept_warning=None, why="test", visual="test", limits="test")

    @staticmethod
    def put(path, text="data"):
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf-8")
        return digest(path)

    def build(self, stage):
        run = self.path / stage / "v01"
        inputs = ["model.blend", "review/model.glb", "review/frame.json", "handoff.md"]
        inputs += [f"review/{name}.png" for name in VIEWS]
        inputs += ["base.py"] if stage == "base" else ["refine.py","compare.html"]
        for file in inputs:
            self.put(run/file, stage + "/" + file)
        write(run/"review/audit.json", dict(
            source=dict(objects=1, triangles=12, degenerate_triangles=0,
                        non_manifold_edges=0, meshes=[dict(name="Panel")]),
            roundtrip=dict(passed=True, bounds_max_error=0, part_bounds_max_error=0),
            clipping_risk=[], locks=None, warnings=[]))
        rec = dict(label=stage, run="v01", hashes={
            p.relative_to(run).as_posix(): digest(p) for p in run.rglob("*") if p.is_file()})
        if stage != "base":
            rec.update(base_sha256=digest(self.base/"model.blend"),
                       base_receipt_sha256=digest(self.base.parent/"result.json"))
        write(run.parent/"result.json", rec)
        return run

    def verdict(self, **changes):
        evidence = gate.evidence(self.path, *gate.collect(self.path))
        record = dict(evidence=evidence["evidence"], decision="refined", reviewer="qa_high",
                      views=list(VIEWS), why="a", visual="b", limits="c")
        record.update(changes)
        write(self.path/"assessment.json", record, replace=True)

    def test_rejects_invalid_view_confirmation_and_route(self):
        for invalid in [dict(views=dict.fromkeys(VIEWS,False)), dict(views=list(VIEWS)[:-1]),
                        dict(reviewer="qa_medium"), dict(evidence="stale")]:
            with self.subTest(invalid=invalid):
                self.verdict(**invalid)
                with self.assertRaises(ValueError):
                    job.finish(self.args)
                self.assertFalse((self.path/"final").exists())

    def test_budget_rejects_modified_selection_files(self):
        self.verdict()
        job.finish(self.args)
        self.assertEqual(job.budget.selected(self.path)[1], self.refined)
        for name in ("model.blend", "model.glb", "audit.json", "angle.png"):
            path = self.path / "final" / name
            saved = path.read_bytes()
            self.put(path, "different file")
            with self.subTest(file=name), self.assertRaises(ValueError):
                job.budget.selected(self.path)
            path.write_bytes(saved)

    def test_budget_rejects_new_evidence_after_selection(self):
        self.verdict()
        job.finish(self.args)
        self.put(self.path / "analysis.md", "Changed analysis after finalization")
        with self.assertRaises(ValueError):
            job.budget.selected(self.path)

    def test_register_rechecks_the_same_reviewed_inputs_as_optimization(self):
        self.verdict()
        job.finish(self.args)
        self.put(self.path / "analysis.md", "Changed after approval")
        with self.assertRaises(ValueError):
            library.register(None, self.path)
        self.assertFalse(self.collection.exists())

    def test_only_legacy_jobs_can_register_without_a_selection(self):
        self.verdict()
        job.finish(self.args)
        (self.path / "final/selection.json").rename(self.path / "selection-backup.json")
        with self.assertRaises(ValueError):
            library.register(None, self.path, stage="refined")
        self.spec.pop("reviewer")
        write(self.path / "job.json", self.spec, replace=True)
        self.assertEqual(library.register(None, self.path, stage="refined"), "case-v001")

    def test_recovery_needs_explicit_checks_if_hash_or_file_is_missing(self):
        for name in ("locks.json", "contacts.json"):
            with self.subTest(name=name):
                path = self.refined / name
                self.assertIsNone(job.prior_checks(self.refined.parent, name, None))
                write(path, ["Panel"])
                with self.assertRaises(ValueError):
                    job.prior_checks(self.refined.parent, name, None)
                self.assertIsNone(job.prior_checks(self.refined.parent, name, path))
                receipt = self.refined.parent / "result.json"
                data = read(receipt)
                data["hashes"][name] = digest(path)
                write(receipt, data, replace=True)
                self.assertEqual(job.prior_checks(self.refined.parent, name, None), path)
                path.rename(path.with_suffix(".lost"))
                with self.assertRaises(ValueError):
                    job.prior_checks(self.refined.parent, name, None)

    def test_interrupted_stage_must_not_drop_unverified_checks(self):
        work = self.refined.parent
        receipt = work / "result.json"
        receipt.rename(work / "backup.json")
        self.assertIsNone(job.prior_checks(work, "locks.json", None))
        for name in ("locks.json", "contacts.json"):
            write(self.refined / name, ["Panel"])
        for record in (None, "{", '{"run":"v02","hashes":{}}', '{"run":"v01","hashes":[]}'):
            if record is not None:
                self.put(receipt, record)
            for name in ("locks.json", "contacts.json"):
                with self.subTest(record=record, name=name):
                    with self.assertRaisesRegex(ValueError, name):
                        job.prior_checks(work, name, None)
                    self.assertIsNone(job.prior_checks(work, name, self.refined / name))

    def test_failed_attempt_can_repeat_unchanged_inherited_checks(self):
        work = self.refined.parent
        (work / "result.json").rename(work / "backup.json")
        for name in ("locks.json", "contacts.json"):
            write(self.base / name, ["Panel"])
            write(self.refined / name, ["Panel"])
            self.assertIsNone(job.prior_checks(work, name, None, self.base))
            write(self.refined / name, ["Panel", "Lid"], replace=True)
            with self.assertRaisesRegex(ValueError, name):
                job.prior_checks(work, name, None, self.base)

    def test_audit_must_cover_requested_locks_and_contacts(self):
        path = self.refined / "review/audit.json"
        receipt = self.refined.parent / "result.json"
        rec = read(receipt)
        audit = read(path)
        pair = dict(a="Panel", b="Lid", tolerance=0.1)
        for name, data in (("locks.json", ["Panel"]), ("contacts.json", [pair])):
            write(self.refined / name, data)
            rec["hashes"][name] = digest(self.refined / name)
        def publish():
            write(path, audit, replace=True)
            rec["hashes"]["review/audit.json"] = digest(path)
            write(receipt, rec, replace=True)
        publish()
        with self.assertRaisesRegex(ValueError, "잠금"):
            result(self.path, "refined")
        audit["locks"] = dict(passed=True, names=["Panel"], checked=1)
        audit["contacts"] = [dict(pair, b="Other", status="near")]
        publish()
        with self.assertRaisesRegex(ValueError, "접합"):
            result(self.path, "refined")
        audit["contacts"] = [dict(pair, status="near")]
        publish()
        result(self.path, "refined")

    def test_extra_mask_cannot_change_views_after_start(self):
        self.spec.update(masks=True, inputs={"masks/front.png": self.put(self.path / "masks/front.png")})
        write(self.path / "job.json", self.spec, replace=True)
        self.assertEqual(job.checked_spec(self.path), self.spec)
        self.put(self.path / "masks/left.png")
        with self.assertRaises(ValueError):
            job.checked_spec(self.path)

    def test_six_images_are_part_of_receipt(self):
        rec = self.refined.parent/"result.json"
        data = read(rec)
        data["hashes"].pop("review/back.png")
        write(rec, data, replace=True)
        self.assertIn("refined", gate.collect(self.path)[1])

    def test_landmarks_are_explicit_and_frozen_at_start(self):
        source = self.root/"front.png"
        write_png(source, (8, 8), lambda x, y: bytes([255 if 2 <= x < 6 and 2 <= y < 6 else 0]), mode=0)
        marks = self.root/"marks.json"
        write(marks, {"front": [dict(name="Panel", nodes=["Panel"], point=[4, 4])]})
        folder = self.root/"points"
        args = SimpleNamespace(job=folder, library=self.collection, route="precision", reference=source,
                               views=None, part=[], from_code=False, reuse=None, fresh=True, no_library=True,
                               tag=[], title="Case", reason="test", family="case", description="",
                               masks=None, landmarks=marks)
        with self.assertRaisesRegex(ValueError, "--masks"):
            job.start(args)
        self.assertFalse(folder.exists())
        args.masks = self.root
        with redirect_stdout(io.StringIO()):
            job.start(args)
        frozen = folder/"masks/landmarks.json"
        self.assertEqual(job.checked_spec(folder)["inputs"]["masks/landmarks.json"], digest(marks))
        marks.unlink()
        job.checked_spec(folder)
        frozen.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            job.checked_spec(folder)

    def test_report_exposes_regressing_view_and_landmark(self):
        row = dict(base_iou=.91, refined_iou=.90, delta=-.01)
        mark = dict(name="Case | lid", view="left", base_error_px=2, refined_error_px=5, delta_px=3)
        marks = dict(count=1, base_mean_px=2, refined_mean_px=5, base_max_px=2, refined_max_px=5, points=[mark])
        scores = dict(base_iou=.90, refined_iou=.92, delta=.02, warnings=[],
                      views={"left": row}, landmarks=marks)
        path = self.refined/"silhouette.json"
        write(path, scores)
        record = self.refined.parent/"result.json"
        rec = read(record)
        rec["hashes"]["silhouette.json"] = digest(path)
        write(record, rec, replace=True)
        summary = gate.evidence(self.path, *gate.collect(self.path))["candidates"]["refined"]["silhouette"]
        self.assertEqual(summary["views"]["left"], row)
        self.assertEqual(summary["landmarks"]["regressions"], 1)
        self.verdict()
        job.finish(self.args)
        report = (self.path/"final/report.md").read_text(encoding="utf-8")
        self.assertIn("좌측면 | 91.00% | 90.00% | -1.00", report)
        self.assertIn("Case &#124; lid | 2.00 | 5.00 | +3.00", report)
        self.assertTrue(gate.comparison_lines(dict(base_iou=.90, refined_iou=.92), "refined"))

    def test_unrecorded_silhouette_invalidates_candidate(self):
        self.verdict()
        write(self.refined/"silhouette.json", dict(base_iou=0.2,refined_iou=1,delta=0.8,warnings=[]))
        self.assertIn("refined", gate.collect(self.path)[1])
        with self.assertRaises(ValueError):
            job.finish(self.args)

    def test_missing_or_stale_parent_is_not_storable(self):
        self.verdict()
        job.finish(self.args)
        receipt = self.refined.parent/"result.json"
        data = read(receipt)
        for parent in ["stale",None]:
            data["base_sha256"] = parent
            write(receipt, data, replace=True)
            with self.assertRaises(ValueError):
                result(self.path, "refined")
            with self.assertRaises(ValueError):
                library.register(self.collection, self.path)

    def test_corrupt_spare_does_not_block_valid_candidate(self):
        extra=self.build("retry")
        self.put(extra/"review/angle.png", "broken")
        self.verdict()
        job.finish(self.args)
        self.assertEqual(read(self.path/"final/selection.json")["stage"], "refined")
        self.assertIn("retry", (self.path/"final/report.md").read_text(encoding="utf-8"))

    def test_manual_recovery_requires_explanation(self):
        self.put(self.refined/"model.blend","broken")
        self.verdict(decision="base")
        with self.assertRaises(ValueError):
            job.finish(self.args)
        self.args.choose = "base"
        job.finish(self.args)
        self.assertFalse((self.path/"final/compare.html").exists())

    def test_isolated_copy_protects_verified_base(self):
        for file in ["handoff.md","refine.py"]:
            self.put(self.path/"retry"/file)
        self.args.stage="retry"
        self.args.recover=False
        self.args.executed_as="local"
        self.args.lock=[]
        self.args.contacts=self.args.locks=None
        def overwrite(exe, script, args, directory, log):
            path=args[args.index("--base")+1]
            self.assertNotEqual(path,self.base/"model.blend")
            self.put(path,"accident")
        with patch.object(job,"blender_exe",return_value="blender"), patch.object(job,"invoke",overwrite):
            with self.assertRaisesRegex(ValueError,"--base"):
                job.run(self.args)
        result(self.path,"base")

    def test_registration_retries_in_job_library(self):
        self.verdict()
        job.finish(self.args)
        for _ in range(2):
            self.assertEqual(library.register(None,self.path), "case-v001")
        self.assertEqual(len(list(library.entries(self.collection,check=True))),1)

    def test_parent_must_match_source(self):
        self.verdict()
        job.finish(self.args)
        self.spec["reuse"] = dict(id="case-v001",model_sha256="changed",code_sha256="changed")
        write(self.path/"job.json",self.spec,replace=True)
        with self.assertRaises(ValueError):
            library.register(self.collection,self.path)
        self.assertFalse((self.collection/"items/case-v001").exists())

    def test_incomplete_item_does_not_erase_catalog(self):
        self.put(self.collection/"index.html","previous")
        (self.collection/"items/case-v001").mkdir(parents=True)
        with self.assertRaises(ValueError):
            library.index(self.collection)
        self.assertEqual((self.collection/"index.html").read_text(encoding="utf8"), "previous")
        with self.assertRaises(ValueError):
            list(library.entries(self.collection,check=True))


if __name__ == "__main__":
    unittest.main()
