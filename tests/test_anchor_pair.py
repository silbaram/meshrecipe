"""Keep released GLBs paired with the selected Empty positions."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_material_check import state
from test_mesh_batch import encode, fixture
import job
import library
import material_check
from records import (VIEWS, anchor_pair, checked_audit, delivery_sources, digest, read,
                     result, verify_anchors, write)


class AnchorPairTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.run_dir = self.root / "base/v01"
        self.review = self.run_dir / "review"
        self.review.mkdir(parents=True)
        self.glb = self.review / "model.glb"
        self.glb.write_bytes(encode(*fixture()))
        self.anchors = self.review / "anchors.json"
        self.manifest = self.review / "anchor-pair.json"
        self.info = dict(schema=1, coordinate_system="glTF", unit="m", up_axis="Y",
                         glb_sha256=digest(self.glb), positions={"Boat.Stern": [-2.12, 0, 0]})
        write(self.anchors, self.info)
        self.pair = anchor_pair(digest(self.glb), digest(self.anchors))
        write(self.manifest, self.pair)

    def cli(self, *args, error=None):
        argv = ["job.py", "verify-anchors", "--manifest", str(self.manifest), *map(str, args)]
        with patch.object(sys, "argv", argv), redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            if error:
                with self.assertRaises(SystemExit) as status:
                    job.main()
                self.assertEqual(status.exception.code, 2)
                self.assertIn(error, err.getvalue())
                self.assertEqual(out.getvalue(), "")
            else:
                job.main()
                return json.loads(out.getvalue())

    def test_cli_defaults_and_explicit_paths_preserve_the_inputs(self):
        expected = dict(self.pair, passed=True)
        self.assertEqual(self.cli(), expected)
        self.assertEqual(self.pair["hashes"], {"model.glb": digest(self.glb), "anchors.json": digest(self.anchors)})
        boat, wake = self.root / "boat hull.glb", self.root / "wake.json"
        boat.write_bytes(self.glb.read_bytes())
        wake.write_bytes(self.anchors.read_bytes())
        files = [boat, wake, self.manifest]
        before = list(map(digest, files))
        self.glb.unlink()
        self.anchors.unlink()
        self.assertEqual(self.cli("--glb", boat, "--anchors", wake, "--version", self.pair["version"]), expected)
        self.assertEqual(before, list(map(digest, files)))
        self.cli(error="model.glb")

    def test_identical_glb_and_stern_moved_half_a_meter(self):
        stale = self.root / "earlier-stern.json"
        write(stale, dict(self.info, positions={"Boat.Stern": [-1.62, 0, 0]}))
        old_pair = anchor_pair(digest(self.glb), digest(stale))
        self.assertEqual(self.pair["hashes"]["model.glb"], old_pair["hashes"]["model.glb"])
        self.assertNotEqual(self.pair["version"], old_pair["version"])
        self.cli("--anchors", stale, error=stale.name)
        self.anchors.write_bytes(stale.read_bytes())
        self.cli(error="anchors.json")
        # A coherent older package is internally valid. The game must pin its expected version.
        write(self.manifest, old_pair, replace=True)
        self.assertEqual(self.cli()["version"], old_pair["version"])
        self.cli("--version", self.pair["version"], error="anchor-pair.json")

    def test_wrong_glb_and_untrusted_version_fail(self):
        other = self.root / "another-model.glb"
        other.write_bytes(encode(*fixture(mixed=True)))
        self.cli("--glb", other, error=other.name)
        write(self.manifest, dict(self.pair, version="0" * 64), replace=True)
        self.cli(error="anchor-pair.json")
        write(self.manifest, self.pair, replace=True)
        self.glb.write_bytes(other.read_bytes())
        self.cli(error="model.glb")

    def test_matching_hashes_do_not_override_anchor_checks(self):
        for change in (dict(schema=True), dict(schema=1.0), dict(glb_sha256="stale"), dict(unit="mm"),
                       dict(positions={}), dict(positions={"Boat.Stern": [False, 0, 0]})):
            write(self.anchors, dict(self.info, **change), replace=True)
            write(self.manifest, anchor_pair(digest(self.glb), digest(self.anchors)), replace=True)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "anchors.json"):
                verify_anchors(self.manifest)

    def test_manifest_schema_and_file_list_are_strict(self):
        for change in (dict(schema=True), dict(schema=1.0), dict(schema=2), dict(hashes=[]),
                       dict(hashes={**self.pair["hashes"], "extra.glb": digest(self.glb)})):
            write(self.manifest, dict(self.pair, **change), replace=True)
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_anchors(self.manifest)

    def _library_snapshot(self):
        """Build a library manifest with correct outer hashes for the files present."""
        item = library.item_dir(self.root, "boat-v001")
        item.mkdir(parents=True)
        for name in ("model.blend", "base.py", "angle.png", "audit.json", "report.md"):
            (item / name).write_bytes(b"fixture")
        for path in self.review.iterdir():
            (item / path.name).write_bytes(path.read_bytes())
        hashes = {p.name: digest(p) for p in item.iterdir()}
        write(item / "manifest.json", dict(id=item.name, family="boat", version=1, stage="base", hashes=hashes))
        return item

    def test_library_verify_rejects_rehashed_coordinates_from_another_release(self):
        write(self.anchors, dict(self.info, positions={"Boat.Stern": [-1.62, 0, 0]}), replace=True)
        self._library_snapshot()
        with self.assertRaisesRegex(ValueError, "anchors.json"):
            list(library.entries(self.root, check=True))

    def test_library_rejects_pair_without_coordinates_or_their_hash(self):
        self.anchors.unlink()
        item = self._library_snapshot()
        with self.assertRaisesRegex(ValueError, "anchors.json"):
            library.read_entry(self.root, item.name)

    def test_library_rechecks_pair_version_even_if_both_file_hashes_match(self):
        write(self.manifest, dict(self.pair, version="0" * 64), replace=True)
        item = self._library_snapshot()
        with self.assertRaisesRegex(ValueError, "anchor-pair.json"):
            library.read_entry(self.root, item.name)

    def test_legacy_library_entry_with_only_coordinates_remains_readable(self):
        self.manifest.unlink()
        item = self._library_snapshot()
        entry = library.read_entry(self.root, item.name)
        self.assertEqual(entry["hashes"]["anchors.json"], digest(self.anchors))
        self.assertNotIn("anchor-pair.json", entry["hashes"])

    def test_legacy_library_checks_glb_binding_even_with_matching_outer_hashes(self):
        self.manifest.unlink()
        self.glb.write_bytes(encode(*fixture(mixed=True)))
        item = self._library_snapshot()
        with self.assertRaisesRegex(ValueError, "anchors.json"):
            library.read_entry(self.root, item.name)
        with self.assertRaisesRegex(ValueError, "anchors.json"):
            list(library.entries(self.root, check=True))

    def test_legacy_receipt_reopens_but_fresh_export_requires_pair(self):
        self.manifest.unlink()
        write(self.root / "job.json", {})
        write(self.run_dir / "anchor-names.json", ["Boat.Stern"])
        write(self.review / "audit.json", dict(
            source=dict(objects=1, meshes=[dict(name="Cab", triangles=36)]),
            materials=material_check.compare(state(), state(), state(), []),
            roundtrip=dict(passed=True), clipping_risk=[]))
        for name in ["model.blend", "base.py", "handoff.md", "review/frame.json",
                     *(f"review/{view}.png" for view in VIEWS)]:
            (self.run_dir / name).write_bytes(b"fixture")
        hashes = {p.relative_to(self.run_dir).as_posix(): digest(p) for p in self.run_dir.rglob("*") if p.is_file()}
        receipt = self.run_dir.parent / "result.json"
        write(receipt, dict(label="base", run="v01", hashes=hashes, material_review=material_check.VERSION))
        self.assertEqual(result(self.root, "base")[0], self.run_dir.resolve())
        self.assertNotIn("anchor-pair.json", delivery_sources(self.run_dir))
        with self.assertRaisesRegex((ValueError, FileNotFoundError), "anchor-pair.json"):
            checked_audit(self.run_dir, require_pair=True)
        write(self.manifest, self.pair)
        checked_audit(self.run_dir, require_pair=True)
        self.assertEqual(delivery_sources(self.run_dir)["anchor-pair.json"], self.manifest)
        with self.assertRaisesRegex(ValueError, "anchor-pair.json"):
            result(self.root, "base")
        write(receipt, dict(read(receipt), hashes={**hashes, "review/anchor-pair.json": digest(self.manifest)}),
              replace=True)
        self.assertEqual(result(self.root, "base")[0], self.run_dir.resolve())
