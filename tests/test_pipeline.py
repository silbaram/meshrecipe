"""Offline workflow regressions. Every job and library is disposable."""
from pathlib import Path
from contextlib import redirect_stdout
import io
import json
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

    def inspect(self, *flags):
        output = io.StringIO()
        args = ["job", "inspect", "--job", str(self.path), *flags]
        with patch.object(sys, "argv", args), redirect_stdout(output):
            job.main()
        return output.getvalue()

    def test_finish_announces_the_selected_material_inventory(self):
        self.verdict()
        with patch.object(job.material_plan, "announce") as announce, redirect_stdout(io.StringIO()):
            job.finish(self.args)
        announce.assert_called_once_with(read(self.refined / "review/audit.json"))

    def test_fresh_finish_never_suggests_materials(self):
        write(self.path / "job.json", dict(self.spec, fresh=True), replace=True)
        self.verdict()
        with patch.object(job.material_plan, "announce") as announce, redirect_stdout(io.StringIO()) as out:
            job.finish(self.args)
        announce.assert_not_called()
        self.assertIn("--no-suggest", out.getvalue())

    def test_compact_inspect_is_lossless_even_with_exclusions(self):
        self.put(self.refined / "review/angle.png", "changed")
        normal, compact = self.inspect(), self.inspect("--compact")
        self.assertEqual(json.loads(compact), json.loads(normal))
        self.assertEqual(json.loads(compact), gate.evidence(self.path, *gate.collect(self.path)))
        self.assertIn("refined", json.loads(compact)["excluded"])
        self.assertLess(len(compact), len(normal))

    def refresh_base(self, *files):
        receipt = self.base.parent / "result.json"
        info = read(receipt)
        for key in files:
            info["hashes"][key] = digest(self.base / key)
        write(receipt, info, replace=True)

    def test_brief_reads_versioned_files_not_working_copy(self):
        self.put(self.base.parent / "base.py", "different")
        self.put(self.path / "analysis.md", "검토")
        self.spec.update(optimization={"texture_limit": 2048}, tri_budget=10000, reuse={"mode": "parts"})
        self.spec["references"]["side.jpg"] = self.put(self.path / "side.jpg")
        write(self.path / "job.json", self.spec, replace=True)
        before = self.inspect("--compact")
        brief = json.loads(self.inspect("--brief"))
        self.assertEqual(brief["source"]["text"], "base/base.py")
        self.assertEqual(brief["analysis"], "검토")
        self.assertEqual(brief["handoff"], "base/handoff.md")
        self.assertEqual(brief["role"], "precision_xhigh")
        self.assertEqual(brief["spec"]["optimization"], self.spec["optimization"])
        self.assertEqual(brief["spec"]["reuse"], self.spec["reuse"])
        self.assertEqual(brief["spec"]["tri_budget"], 10000)
        self.assertEqual(len(brief["images"]), len(VIEWS) + 2)
        self.assertTrue(all(Path(p).is_file() for p in brief["images"]))
        self.assertNotIn("evidence", brief)
        self.assertNotIn("mesh_names", brief["review"])
        self.assertNotIn("below_ground", brief["review"])
        self.assertEqual(self.inspect("--compact"), before)

    def test_brief_long_script_and_missing_analysis_are_explicit(self):
        self.put(self.base / "base.py", "x" * 33000)
        self.refresh_base("base.py")
        self.spec["route"] = "simple"
        write(self.path / "job.json", self.spec, replace=True)
        brief = json.loads(self.inspect("--brief"))
        self.assertNotIn("text", brief["source"])
        self.assertEqual(Path(brief["source"]["path"]), self.base / "base.py")
        self.assertEqual(brief["role"], "prop_medium")
        self.assertIsNone(brief["analysis"])

    def test_brief_selects_defects_contacts_ground_landmarks_and_extra(self):
        names = ("Panel", "Seal", "Latch", "Wheel", "Anchor", "Manual", "Skip")
        audit = read(self.base / "review/audit.json")
        rows = [dict(name=n, bounds=dict(min=[0, 0, -.002 if n == "Wheel" else -.0010000000474974513],
                                         max=[1, 1, 1])) for n in names]
        rows[0]["degenerate_triangles"] = 1
        audit["source"].update(objects=len(rows), meshes=rows, degenerate_triangles=1)
        pair = dict(a="Seal", b="Latch", tolerance=.002)
        audit.update(contacts=[dict(pair, status="near")], meters_per_unit=.001,
                     locks=dict(names=["Skip"], checked=1, passed=True))
        write(self.base / "contacts.json", [pair])
        write(self.base / "locks.json", ["Skip"])
        write(self.base / "review/audit.json", audit, replace=True)
        self.refresh_base("review/audit.json", "contacts.json", "locks.json")
        mask, marks = "masks/front.png", "masks/landmarks.json"
        points = dict(front=[dict(name="Hook", nodes=["Anchor"], point=[3, 7])])
        self.spec["inputs"] = {mask: self.put(self.path / mask),
                               marks: self.put(self.path / marks, json.dumps(points))}
        write(self.path / "job.json", self.spec, replace=True)
        review = json.loads(self.inspect("--brief", "--ground-z", "0", "--mesh", "Manual"))["review"]
        self.assertEqual(set(review["bounds_m"]), set(names) - {"Skip"})
        self.assertEqual(review["landmarks"], points)
        self.assertEqual(review["locks"], audit["locks"])
        self.assertEqual(review["below_ground"]["names"], ["Wheel"])
        self.assertEqual(review["meters_per_unit"], .001)

    def test_brief_rejects_invalid_modes_names_and_damaged_receipts(self):
        for flags in [("--ground-z", "0"), ("--surface", "."), ("--brief", "--mesh", "Typo"),
                      ("--brief", "--ground-z", "nan"), ("--brief", "--stage", "base")]:
            with self.subTest(flags=flags), self.assertRaises(SystemExit), patch.object(sys, "stderr", io.StringIO()):
                self.inspect(*flags)
        self.put(self.base / "base.py", "changed")
        with self.assertRaises(SystemExit), patch.object(sys, "stderr", io.StringIO()):
            self.inspect("--brief")

    def test_brief_uses_only_receipted_budget(self):
        write(self.base / "budget.json", {"protected": 42})
        self.assertNotIn("budget", json.loads(self.inspect("--brief"))["review"])
        self.refresh_base("budget.json")
        self.assertEqual(json.loads(self.inspect("--brief"))["review"]["budget"]["protected"], 42)

    def test_brief_keeps_unresolved_probes_and_rejects_stale_surface(self):
        from test_surface import plan
        root = self.root / "details"
        (root / "base").mkdir(parents=True)
        checks = plan()
        write(root / "checks.json", checks)
        rows = [dict(name=r["name"], kind=r["kind"], status="unresolved", values=[], note="누락")
                for r in checks["checks"]]
        valid = dict(rows=rows, objects=1, glb_sha256=digest(self.base / "review/model.glb"),
                     checks_sha256=digest(root / "checks.json"))
        image = root / "base/01.png"
        hashes = {"01.png": self.put(image)}
        flags = ("--brief", "--surface", str(root))
        for problem in ("none", "other", "missing", "changed"):
            sample = dict(valid)
            if problem == "other":
                sample["glb_sha256"] = "0"*64
            if problem == "missing":
                sample["rows"] = []
            if problem == "changed":
                self.put(image, "changed")
            write(root / "base/measurements.json", sample, replace=True)
            write(root / "surface.json", dict(base=dict(sample, images=hashes)), replace=True)
            if problem == "none":
                brief = json.loads(self.inspect(*flags))
                self.assertEqual(brief["review"]["surface"]["rows"], rows)
                self.assertIn("seal", brief["review"]["surface"]["missing"])
                self.assertIn(image.resolve(), map(Path, brief["images"]))
            else:
                with self.subTest(problem=problem), self.assertRaises(SystemExit), patch.object(sys, "stderr", io.StringIO()):
                    self.inspect(*flags)

    def test_stage_review_keeps_defects_and_never_replaces_verdict(self):
        file = self.base / "review/audit.json"
        audit = read(file)
        audit["warnings"] = ["Review rim"]
        audit["source"]["meshes"][0].update(boundary_edges=4, non_manifold_edges=4)
        audit["source"].update(boundary_edges=4, non_manifold_edges=4)
        audit["roundtrip"]["imported"] = dict(meshes=[dict(name="Panel", boundary_edges=8)])
        write(file, audit, replace=True)
        receipt = self.path / "base/result.json"
        info = read(receipt)
        info["hashes"]["review/audit.json"] = digest(file)
        write(receipt, info, replace=True)
        summary = json.loads(self.inspect("--stage", "base"))
        self.assertEqual(summary["issues"]["Panel"], dict(boundary_edges=4, non_manifold_edges=4))
        self.assertEqual(summary["warnings"], audit["warnings"])
        self.assertNotIn("meshes", summary["source"])
        self.assertNotIn("evidence", summary)
        selected = json.loads(self.inspect("--stage", "base", "--mesh", "Panel"))
        self.assertEqual(selected["meshes"]["Panel"]["source"], audit["source"]["meshes"][0])
        self.assertEqual(selected["meshes"]["Panel"]["imported"]["boundary_edges"], 8)
        self.assertEqual(summary["materials"], "미검증")

    def test_stage_lookup_rejects_unknown_names_and_changed_inputs(self):
        for flags in (("--mesh", "Panel"), ("--stage", "base", "--mesh", "Panel", "--mesh", "Typo")):
            with self.subTest(flags=flags), self.assertRaises(SystemExit), patch.object(sys, "stderr", io.StringIO()):
                self.inspect(*flags)
        self.put(self.refined / "review/audit.json", "{}")
        with self.assertRaises(SystemExit), patch.object(sys, "stderr", io.StringIO()):
            self.inspect("--stage", "refined")
        self.put(self.path / "art.png", "changed")
        with self.assertRaises(SystemExit), patch.object(sys, "stderr", io.StringIO()):
            self.inspect("--stage", "base", "--mesh", "Panel")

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

    def test_finish_rechecks_staged_delivery_before_publication(self):
        self.verdict()
        original = job.copy

        def replace_model(src, dst):
            sha = original(src, dst)
            if dst.name == "model.glb":
                self.put(dst, "different GLB")
            return sha

        with patch.object(job, "copy", replace_model), self.assertRaisesRegex(ValueError, "model.glb"):
            job.finish(self.args)
        self.assertFalse((self.path / "final").exists())
        self.assertFalse(list(self.path.glob(".prepare-*")))
        job.finish(self.args)
        self.assertEqual(gate.selection(self.path)[0], "refined")

    def test_library_preserves_base_comparison_with_latest_verified_revision(self):
        retry = self.build("retry")
        write(retry / "silhouette.json", dict(base_iou=.9, refined_iou=.9, delta=0., warnings=[]))
        record = retry.parent / "result.json"
        receipt = read(record)
        receipt["hashes"]["silhouette.json"] = digest(retry / "silhouette.json")
        write(record, receipt, replace=True)
        self.verdict(decision="base")
        job.finish(self.args)
        self.assertEqual(gate.selection(self.path)[0], "base")
        for name in ("compare.html", "silhouette.json"):
            final = self.path / "final" / name
            self.assertEqual(digest(final), digest(retry / name))
            self.put(final, "from another version")
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                library.register(self.collection, self.path)
            final.write_bytes((retry / name).read_bytes())
        self.assertFalse(self.collection.exists())

    def test_registration_cannot_rehash_a_later_replacement_as_approved(self):
        self.verdict()
        job.finish(self.args)

        def swap_file(*args, **kwargs):
            checked = gate.selection(*args, **kwargs)
            self.put(self.path / "final/model.glb", "not the selected model")
            return checked

        with patch.object(library, "selection", swap_file), self.assertRaisesRegex(ValueError, "model.glb"):
            library.register(self.collection, self.path)
        self.assertEqual(list(library.entries(self.collection)), [])

    def test_unrequested_final_anchor_cannot_be_mistaken_for_verified_positions(self):
        self.verdict()
        with redirect_stdout(io.StringIO()):
            job.finish(self.args)
        write(self.path / "final/anchors.json", {"positions": {"Stale": [0, 1, 2]}})
        with self.assertRaisesRegex(ValueError, "anchors.json"):
            gate.selection(self.path)

    def test_unhashed_library_anchor_is_rejected(self):
        self.verdict()
        with redirect_stdout(io.StringIO()):
            job.finish(self.args)
            item = library.register(self.collection, self.path)
        write(library.item_dir(self.collection, item) / "anchors.json", {"positions": {"Stale": [0, 1, 2]}})
        with self.assertRaisesRegex(ValueError, "anchors.json"):
            library.read_entry(self.collection, item)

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

    def test_recovery_does_not_revert_newer_unverified_checks(self):
        work = self.refined.parent
        receipt = work/"result.json"
        prior = read(receipt)
        recent = work/"v100"
        recent.mkdir()
        for name in ("locks.json", "contacts.json"):
            with self.subTest(name=name):
                saved = self.refined/name
                write(saved, ["Panel"])
                prior["hashes"][name] = digest(saved)
                write(receipt, prior, replace=True)
                write(recent/name, ["Panel", "Lid"])
                with self.assertRaisesRegex(ValueError, name):
                    job.prior_checks(work, name, None)
                self.assertEqual(job.prior_checks(work, name, recent/name), saved)
                write(recent/name, ["Panel"], replace=True)
                self.assertEqual(job.prior_checks(work, name, None), saved)
                # An older failed attempt must not block a later verified version.
                write(recent/name, ["Lid"], replace=True)
                updated = dict(prior, run=recent.name, hashes={name:digest(recent/name)})
                write(receipt, updated, replace=True)
                self.assertEqual(job.prior_checks(work, name, None), recent/name)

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

    def test_malformed_success_flags_are_rejected_even_with_matching_hashes(self):
        path = self.base / "review/audit.json"
        write(self.base / "locks.json", ["Panel"])
        for section, key, value in (("roundtrip", "passed", "false"), ("roundtrip", "passed", 1),
                                    ("locks", "passed", "false"), ("locks", "checked", True)):
            with self.subTest(section=section, key=key, value=value):
                audit = read(path)
                audit["roundtrip"]["passed"] = True
                audit["locks"] = dict(passed=True, names=["Panel"], checked=1)
                audit[section][key] = value
                write(path, audit, replace=True)
                self.refresh_base("locks.json", "review/audit.json")
                with self.assertRaises(ValueError):
                    result(self.path, "base")

    def test_success_flags_do_not_override_reported_lock_or_geometry_failures(self):
        self.put(self.base / "locks.json", '["Panel"]')
        path = self.base / "review/audit.json"
        original = read(path)
        for section, key, value in (("locks", "changed", [{"name": "Panel", "fields": ["mesh"]}]),
                                    ("locks", "missing_refined", ["Panel"]),
                                    ("locks", "missing_baseline", ["Panel"]),
                                    ("roundtrip", "geometry_mismatched_parts", ["Panel"]),
                                    ("roundtrip", "mismatched_parts", ["Panel"]),
                                    ("roundtrip", "triangle_delta", 1)):
            audit = dict(original, locks=dict(passed=True, names=["Panel"], checked=1),
                         roundtrip=original["roundtrip"].copy())
            audit[section][key] = value
            write(path, audit, replace=True)
            self.refresh_base("locks.json", "review/audit.json")
            with self.subTest(field=key), self.assertRaises(ValueError):
                result(self.path, "base")

    def test_receipt_cannot_relabel_a_different_render_or_model_as_reviewed(self):
        path = self.base / "review/audit.json"
        audit = read(path)
        audit.update(blend_sha256=digest(self.base / "model.blend"),
                     glb_sha256=digest(self.base / "review/model.glb"),
                     image_sha256={f"{name}.png": digest(self.base / "review" / f"{name}.png") for name in VIEWS})
        write(path, audit, replace=True)
        self.refresh_base("review/audit.json")
        result(self.path, "base")
        for name in ("model.blend", "review/model.glb", "review/angle.png"):
            target = self.base / name
            saved = target.read_bytes()
            self.put(target, "later model")
            self.refresh_base(name)
            with self.subTest(file=name), self.assertRaisesRegex(ValueError, name):
                result(self.path, "base")
            target.write_bytes(saved)
            self.refresh_base(name)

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

    def test_failed_start_can_retry_same_job(self):
        source = self.root/"input.png"
        write_png(source, (2, 2), lambda x, y: bytes([128]), mode=0)
        folder = self.root/"new"
        args = SimpleNamespace(job=folder, library=self.collection, route="simple", reference=source,
                               views=None, part=[], from_code=False, reuse=None, fresh=True, no_library=True,
                               tag=[], title=None, reason="test", family=None, description="", masks=None)
        with patch.object(job, "copy", side_effect=OSError("copy interrupted")), self.assertRaises(OSError):
            job.start(args)
        self.assertFalse(folder.exists())
        with redirect_stdout(io.StringIO()):
            job.start(args)
        self.assertEqual(job.checked_spec(folder)["title"], "new")
        with self.assertRaises(FileExistsError):
            job.start(args)
        self.assertEqual(digest(folder/"reference/sheet.png"), digest(source))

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

    def test_model_or_review_cannot_shorten_required_checks(self):
        work = self.path/"retry"
        for f in ("refine.py", "handoff.md"):
            self.put(work/f)
        contacts = self.root/"pairs.json"
        write(contacts, [dict(a="Panel",b="Lid",tolerance=.1)])
        args = SimpleNamespace(job=self.path, stage="retry", recover=False, executed_as="local",
                               locks=None, lock=["Panel","Lid"], contacts=contacts)
        for phase in ("refine.py", "review.py"):
            for name in ("locks.json", "contacts.json", "refine.py", "handoff.md"):
                def change(exe, script, flags, target, log):
                    if script.name == phase:
                        write(target/name, ["Panel"] if name=="locks.json" else [], replace=True)
                with (self.subTest(phase=phase, filename=name),
                      patch.object(job, "blender_exe", return_value="stub"),
                      patch.object(job, "invoke", side_effect=change) as worker,
                      patch.object(job, "checked_audit", side_effect=AssertionError("changed input accepted")),
                      self.assertRaisesRegex(ValueError, name)):
                    job.run(args)
                self.assertFalse((work/"result.json").exists())
                self.assertEqual(worker.call_count, 1 if phase == "refine.py" else 2)

    def test_incomplete_review_can_retry_and_inherit_locks(self):
        folder = self.root / "workflow"
        self.put(folder / "art.png")
        write(folder / "job.json", dict(self.spec, reference="art.png"))
        state = dict(values={"Body": job.material_check.factors({})},
                     bindings={"Panel": {"Body": 12}}, alpha_modes={"Body": "OPAQUE"})

        def worker(exe, script, flags, target, log):
            if script.name != "review.py":
                self.put(target / "model.blend")
                return
            review = target / "review"
            self.put(review / "model.glb")
            audit = read(self.base / "review/audit.json")
            audit["frame"] = {"size": 960}
            audit["source"]["meshes"][0]["triangles"] = 12
            audit["materials"] = job.material_check.compare(state, state, state, [])
            if (target / "locks.json").exists():
                names = read(target / "locks.json")
                audit["locks"] = dict(names=names, passed=True, checked=len(names))
            write(review / "frame.json", audit["frame"])
            write(review / "audit.json", audit)
            for view in VIEWS:
                if target != folder / "base/v01" or view != "angle":
                    self.put(review / f"{view}.png")

        args = SimpleNamespace(job=folder, size=960, padding=1.1, executed_as="local",
                               locks=None, lock=[], contacts=None, recover=False)
        with (patch.object(job, "blender_exe", return_value="stub"),
              patch.object(job, "invoke", worker), redirect_stdout(io.StringIO()),
              patch.object(job.subprocess, "run", lambda cmd, **kw: self.put(Path(cmd[-1])))):
            for stage in ("base", "refined", "retry"):
                args.stage = stage
                args.lock = ["Panel"] if stage == "refined" else []
                work = folder / stage
                self.put(work / ("base.py" if stage == "base" else "refine.py"))
                self.put(work / "handoff.md")
                if stage == "base":
                    with self.assertRaisesRegex(ValueError, "angle.png"):
                        job.run(args)
                    self.assertFalse((work / "result.json").exists())
                    (work / "v100").mkdir()
                if stage == "refined":
                    def replace_base(cmd, **kw):
                        self.put(Path(cmd[-1]))
                        receipt = folder / "base/result.json"
                        parent = read(receipt)
                        view = "review/angle.png"
                        parent["hashes"][view] = self.put(folder / "base" / parent["run"] / view, "new view")
                        write(receipt, parent, replace=True)
                        result(folder, "base")

                    with patch.object(job.subprocess, "run", replace_base), self.assertRaisesRegex(ValueError, "초안"):
                        job.run(args)
                    self.assertFalse((work / "result.json").exists())
                job.run(args)
                path, _, audit = result(folder, stage)
                if stage == "base":
                    self.assertEqual(path.name, "v101")
                else:
                    self.assertEqual(audit["locks"]["names"], ["Panel"])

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
