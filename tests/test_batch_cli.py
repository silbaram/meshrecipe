"""Static batch command routing, protected groups and publication boundaries."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import batch
import job
from records import digest, read, write
from test_budget import audit
from test_mesh_batch import fixture, encode, prefix_fixture


class BatchCliTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.source = self.root / "in.glb"
        self.source.write_bytes(encode(*fixture()))
        self.out, self.names = self.root / "export", self.root / "moving.json"
        write(self.names, ["Wheel"])

    def cli(self, *args):
        with patch.object(sys, "argv", ["job", "optimize", *map(str, args), "--out", str(self.out)]):
            job.main()

    def test_protected_list_never_falls_back_to_all(self):
        self.assertEqual(batch.protected("all"), set())
        for value in ([], "", {}, [None], [1], [" "], ["Wheel", "Wheel"]):
            write(self.names, value, replace=True)
            with self.subTest(value=value), self.assertRaises(ValueError):
                batch.protected(self.names)

    def test_job_locks_contacts_and_unknown_names(self):
        source = audit()
        source["locks"]["names"].append("Hidden cutter")
        with patch.object(batch.budget, "selected", return_value=({}, self.root, source, "id")):
            self.assertEqual(batch.protected("all", self.root), {"Fixed", "Joint"})
            with self.assertRaises(ValueError):
                batch.protected(self.names, self.root)
            write(self.names, ["Rim"], replace=True)
            self.assertEqual(batch.protected(self.names, self.root), {"Fixed", "Joint", "Rim"})

    def test_standalone_and_combined_outputs(self):
        with patch.object(batch, "publish") as publish, patch.object(job.texture, "repack") as repack:
            self.cli("--glb", self.source, "--merge-static", self.names)
            publish.assert_called_once_with(self.source, self.out, {"Wheel"}, job.blender_exe, job.invoke,
                                            by_prefix=False)
            repack.assert_not_called()
            publish.reset_mock()
            self.cli("--glb", self.source, "--texture-limit", 1024, "--merge-static", "all", "--merge-by-prefix")
            repack.assert_called_once()
            publish.assert_called_once_with(self.out / "model.glb", self.out / "merged", set(),
                                            job.blender_exe, job.invoke, expected_sha=repack.return_value,
                                            by_prefix=True)
            publish.reset_mock()
            self.cli("--glb", self.source, "--texture-limit", 1024)
            publish.assert_not_called()

    def test_unbudgeted_job_uses_approved_final(self):
        (self.root / "review").mkdir()
        reviewed = self.root / "review/model.glb"
        reviewed.write_bytes(self.source.read_bytes())
        with patch.object(batch, "publish") as publish, patch.object(job, "checked_spec", return_value={}), \
                patch.object(batch.budget, "selected", return_value=({}, self.root, audit(), "id")):
            self.out = self.root / "reference/unsafe"
            with self.assertRaises(SystemExit):
                self.cli("--job", self.root, "--merge-static", "all")
            publish.assert_not_called()
            self.out = self.root / "optimized/game"
            self.cli("--job", self.root, "--merge-static", "all", "--merge-by-prefix")
            publish.assert_called_once_with(self.root / "final/model.glb", self.out, {"Fixed", "Joint"},
                                            job.blender_exe, job.invoke, expected_sha=digest(reviewed),
                                            by_prefix=True)

    def test_optimize_preserves_partial_group_alias_and_member(self):
        self.source.write_bytes(prefix_fixture(("Tern.Rudder", "Tern.Body", "Tern.Frame", "Other.A")))
        write(self.names, {"Tern.Static": {"nodes": ["Tern.Rudder"], "parent": "Tern"}}, replace=True)
        def check(exe, script, args, root, log):
            kept = ["Tern.Rudder", "Other.A"]
            def stats(n):
                return dict(triangles=4, objects=n, prefix_triangles={"Tern": 3, "Other": 1})
            write(root / "roundtrip.json", dict(kept=kept, passed=True, before=stats(4), after=stats(3)))

        with patch.object(job, "invoke", side_effect=check), patch.object(job, "blender_exe", return_value="stub"):
            self.cli("--glb", self.source, "--groups", self.names, "--merge-static", "all", "--merge-by-prefix")
        mapping = read(self.out / "audit.json")["node_map"]
        self.assertEqual(mapping["Tern.Rudder"], "Tern.Rudder")
        self.assertEqual(mapping["Tern.Body"], "Tern.Static_001")
        self.assertEqual(mapping["Tern.Frame"], mapping["Tern.Body"])

    def test_optimize_rejects_groups_without_prefix_merge(self):
        with patch.object(job, "_optimize") as optimize:
            for flags in ((), ("--merge-static", "all")):
                with self.assertRaises(SystemExit):
                    self.cli("--glb", self.source, "--groups", self.names, *flags)
            optimize.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_optimize_skips_when_only_pair_would_swallow_a_wing_panel(self):
        names = ("Tern.Body", "Tern.WingL.Hinge", "Tern.WingL.Panel", "Tern.Tail")
        self.source.write_bytes(prefix_fixture(names))
        write(self.names, {"Tern": ["Tern.Body"], "Tern.WingL": dict(
            nodes=["Tern.WingL.Hinge"], kind="hinge", parent="Tern", axis="x")}, replace=True)
        with patch.object(job, "invoke") as blender, patch.object(job, "blender_exe"), \
                redirect_stdout(io.StringIO()) as output:
            self.cli("--glb", self.source, "--merge-static", "all", "--merge-by-prefix", "--groups", self.names)
        self.assertIn('"status": "skipped"', output.getvalue())
        blender.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_unassigned_trunnion_does_not_turn_explicit_parent_into_tilt(self):
        names = ("Base.Seat", "Lens.Core", "Lens.Trunnion", "Lens.Hub")
        self.source.write_bytes(prefix_fixture(names))
        write(self.names, {"Base": dict(nodes=["Base.Seat"], kind="pan", parent="Lens"),
                           "Lens": ["Lens.Core"]}, replace=True)

        def verify(exe, script, args, stage, log):
            totals = dict(triangles=4, prefix_triangles={"Base": 1, "Lens": 3})
            write(stage / "roundtrip.json", dict(kept=list(names[:2]), passed=True,
                  before=dict(objects=4, **totals), after=dict(objects=3, **totals)))

        with patch.object(job, "invoke", verify), patch.object(job, "blender_exe", return_value="stub"):
            self.cli("--glb", self.source, "--groups", self.names, "--merge-static", "all", "--merge-by-prefix")
        audit = read(self.out / "audit.json")
        self.assertEqual(audit["kept"], list(names[:2]))
        self.assertEqual(audit["node_map"]["Lens.Trunnion"], "Lens.Static")
        self.assertTrue(audit["checks"]["group_membership_equal"])

    def test_prefix_option_requires_merge_and_skips_without_pairs(self):
        with patch.object(job, "_optimize") as optimize, patch.object(job, "invoke") as blender:
            with self.assertRaises(SystemExit):
                self.cli("--glb", self.source, "--merge-by-prefix")
            optimize.assert_not_called()
            with redirect_stdout(io.StringIO()) as output:
                self.cli("--glb", self.source, "--merge-static", "all", "--merge-by-prefix")
            self.assertIn('"status": "skipped"', output.getvalue())
            blender.assert_not_called()
            self.assertFalse(self.out.exists())

    def test_prefix_publication_requires_matching_blender_counts(self):
        self.source.write_bytes(prefix_fixture())
        counts = {"Island": 2, "Drift": 2}

        def verify(exe, script, args, stage, log):
            self.assertIn("--by-prefix", args)
            write(stage / "roundtrip.json", dict(passed=True, kept=[],
                  before=dict(objects=4, triangles=4, prefix_triangles=counts),
                  after=dict(objects=2, triangles=4, prefix_triangles=reimported)))

        with patch.object(job, "blender_exe", return_value="stub"), patch.object(job, "invoke", verify):
            for reimported in (None, {"Island": 1, "Drift": 3}):
                with self.assertRaises(SystemExit):
                    self.cli("--glb", self.source, "--merge-static", "all", "--merge-by-prefix")
                self.assertFalse(self.out.exists())
            reimported = counts
            self.cli("--glb", self.source, "--merge-static", "all", "--merge-by-prefix")
        audit = read(self.out / "audit.json")
        self.assertTrue(audit["passed"])
        self.assertEqual(audit["node_map"]["Island.Sand"], "Island.Static")
        self.assertEqual(audit["roundtrip"]["after"]["prefix_triangles"], counts)

    def test_already_within_never_uses_unverified_file_in_output(self):
        (self.root / "review").mkdir()
        reviewed = self.root / "review/model.glb"
        reviewed.write_bytes(self.source.read_bytes())
        self.out.mkdir()
        write(self.out / "result.json", dict(status="already_within"))
        (self.out / "model.glb").write_bytes(b"replaced")
        with patch.object(batch, "publish") as publish, patch.object(job, "_optimize"), \
                patch.object(batch.budget, "selected", return_value=({}, self.root, audit(), "id")):
            self.cli("--job", self.root, "--purpose", "hero", "--merge-static", "all")
            self.assertEqual(publish.call_args.args[0], self.root / "final/model.glb")
            self.assertEqual(publish.call_args.kwargs["expected_sha"], digest(reviewed))

    def test_changed_repacked_model_fails_before_batch(self):
        self.out.mkdir()
        (self.out / "model.glb").write_bytes(self.source.read_bytes())
        with patch.object(job.texture, "repack", return_value="a" * 64), \
                patch.object(batch.mesh_batch, "merge") as worker, self.assertRaises(SystemExit):
            self.cli("--glb", self.source, "--texture-limit", 1024, "--merge-static", "all")
        worker.assert_not_called()
        self.assertFalse((self.out / "merged").exists())

    def test_too_few_eligible_meshes_keeps_source_and_skips_blender(self):
        before = digest(self.source)
        write(self.names, ["Wheel", "Deck"], replace=True)
        with patch.object(job, "invoke") as worker, redirect_stdout(io.StringIO()) as output:
            self.cli("--glb", self.source, "--merge-static", self.names)
        self.assertIn('"status": "skipped"', output.getvalue())
        worker.assert_not_called()
        self.assertEqual(before, digest(self.source))
        self.assertFalse(self.out.exists())

    def test_bad_names_and_failed_blender_leave_no_publication(self):
        original = self.source.read_bytes()
        with patch.object(job, "blender_exe", return_value="unused"), \
                patch.object(job, "invoke", side_effect=ValueError("failed")) as worker:
            for names in (["Typo"], ["Wheel"]):
                write(self.names, names, replace=True)
                with self.assertRaises(SystemExit) as failure:
                    self.cli("--glb", self.source, "--merge-static", self.names)
                self.assertEqual(failure.exception.code, 2)
                self.assertFalse(self.out.exists())
                self.assertEqual(self.source.read_bytes(), original)
            worker.assert_called_once()

    def test_verified_receipt_and_tamper_guard(self):
        def verify(exe, script, args, stage, log):
            write(stage / "roundtrip.json", dict(passed=True, kept=["Wheel", "Glass"],
                before=dict(objects=4, triangles=4), after=dict(objects=3, triangles=4)))
            if tamper:
                (stage / "model.glb").write_bytes(b"changed")

        tamper = True
        with self.assertRaises(ValueError):
            batch.publish(self.source, self.out, {"Wheel"}, lambda: "", verify)
        self.assertFalse(self.out.exists())
        tamper = False
        batch.publish(self.source, self.out, {"Wheel"}, lambda: "", verify)
        self.assertTrue(read(self.out / "audit.json")["passed"])
        with self.assertRaises(FileExistsError):
            batch.publish(self.source, self.out, {"Wheel"}, lambda: "", verify)
