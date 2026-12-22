"""Local attachment, save diagnostic and material report regressions."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_material_check import state
from test_mesh_batch import encode, fixture
import job
import material_check
import material_compare
from records import checked_audit, digest, read, write


class ExportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_thumbnail_probe_opt_in_no_residue(self):
        def doctor(*args):
            with redirect_stdout(StringIO()) as output, patch.object(job, "blender_exe", return_value="stub"), \
                    patch.object(sys, "argv", ["job", "doctor", *map(str, args)]):
                job.main()
                return json.loads(output.getvalue())

        with patch.object(job, "NamedTemporaryFile") as probe:
            self.assertNotIn("thumbnail_cache", doctor())
            probe.assert_not_called()
        ok = doctor("--check-thumbnail-cache", self.root)["thumbnail_cache"]
        self.assertIs(ok["exists"], True)
        self.assertIs(ok["writable"], True)
        missing = doctor("--check-thumbnail-cache", self.root / "absent")["thumbnail_cache"]
        self.assertIs(missing["exists"], False)
        self.assertIsNone(missing["writable"])
        self.assertIn("warning", missing)
        self.assertFalse(list(self.root.iterdir()))

    def test_thumbnail_probe_distinguishes_stat_and_write_errors(self):
        with patch.object(job, "NamedTemporaryFile", side_effect=OSError):
            result = job.thumbnail_cache_status(self.root)
        self.assertIs(result["exists"], True)
        self.assertIs(result["writable"], False)
        self.assertIn("warning", result)
        with patch.object(Path, "stat", side_effect=OSError):
            result = job.thumbnail_cache_status(self.root)
        self.assertIsNone(result["exists"])
        self.assertIsNone(result["writable"])
        self.assertNotIn("권한", result["warning"])

    def test_thumbnail_only_not_mixed_failure(self):
        line = r'ERROR OpenImageIO write failed: Could not open file "C:\Home\.thumbnails\large\blender_123.png.png"'
        log = self.root / "build.log"
        self.assertFalse(job.thumbnail_failed(self.root))
        log.write_text(line + "\n", encoding="utf-8")
        before = digest(log)
        self.assertTrue(job.thumbnail_failed(self.root))
        self.assertEqual(before, digest(log))
        extra = self.root / "review.log"
        for other in ("angle.png", "model.glb", "texture.png", ".thumbnails/project/render.png"):
            extra.write_text(f'ERROR OpenImageIO write failed: Could not open file "{other}"', encoding="utf-8")
            self.assertFalse(job.thumbnail_failed(self.root))
        extra.write_text(line.replace("\\", "/"), encoding="utf-8")
        self.assertTrue(job.thumbnail_failed(self.root))

    def test_thumbnail_does_not_hide_a_second_save_error(self):
        thumbnail = 'ERROR OpenImageIO write failed: Could not open file "/tmp/.thumbnails/large/blender_x.png"'
        log = self.root / "build.log"
        for msg in ("Error: Cannot save file 'model.blend'", "ERROR: Could not write image texture.png",
                    "ERROR OPENIMAGEIO WRITE FAILED: angle.png"):
            log.write_text(thumbnail + "\n" + msg, encoding="utf-8")
            with self.subTest(msg=msg):
                self.assertFalse(job.thumbnail_failed(self.root))

    def test_anchor_matches_glb_names_units_and_coordinates(self):
        root = self.root
        target = root / "review"
        target.mkdir()
        write(target / "audit.json", dict(roundtrip=dict(passed=True), clipping_risk=[], warnings=[]))
        glb = target / "model.glb"
        glb.write_bytes(b"test")
        checked_audit(root, legacy=True)
        write(root / "anchor-names.json", ["Waterline", "Stern"])
        info = dict(schema=1, coordinate_system="glTF", unit="m", up_axis="Y", glb_sha256=digest(glb),
                    positions=dict(Waterline=[0, 0, 0], Stern=[-1, 0, 0]))
        path = target / "anchors.json"
        write(path, info)
        checked_audit(root, legacy=True)
        for change in [dict(unit="mm"), dict(up_axis="Z"), dict(positions={"Other": [1, 1, 1]}),
                       dict(positions=dict(Waterline=[0, 0, 0], Stern=[False, 0, 0])), dict(glb_sha256="stale")]:
            write(path, {**info, **change}, replace=True)
            with self.subTest(change=change), self.assertRaises(ValueError):
                checked_audit(root, legacy=True)

    def test_recover_inherits_only_verified_names(self):
        args = SimpleNamespace(job=self.root, stage="refined", locks=None, lock=[], contacts=None, anchor=None)
        work = self.root / args.stage
        old = work / "v01/anchor-names.json"
        old.parent.mkdir(parents=True)
        write(old, ["Stern"])
        write(work / "result.json", dict(run="v01", hashes={old.name: digest(old)}))
        self.assertEqual(job._review_inputs(args, None)[2], ["Stern"])
        write(old, ["Edited"], replace=True)
        with self.assertRaises(ValueError):
            job._review_inputs(args, None)
        args.anchor = ["Stern", "Stern"]
        with self.assertRaises(ValueError):
            job._review_inputs(args, None)
        args.anchor = ["New"]
        self.assertEqual(job._review_inputs(args, None)[2], args.anchor)

    def test_glb_distinguishes_omitted_and_explicit_emission(self):
        paths = []
        for i, value in enumerate([None, [0, 0, 0], [.5, 0, .25]]):
            path = self.root / f"scene{i}.glb"
            doc, data = fixture()
            mat = doc["materials"][0]
            if value is not None:
                mat.update(emissiveFactor=value,
                           extensions={"KHR_materials_emissive_strength": {"emissiveStrength": 4}})
            doc["nodes"][0]["name"] = "<deck>"
            path.write_bytes(encode(doc, data))
            paths.append(path)
        before = list(map(digest, paths))
        rows = material_compare.compare(paths[:2])["materials"]
        self.assertEqual(rows["paint"]["differences"], ["explicit_emission"])
        report = material_compare.compare(paths, ["paint"])
        row = report["materials"]["paint"]
        self.assertEqual(row["differences"], ["emission", "explicit_emission"])
        self.assertEqual(row["samples"][2]["emission"], [2, 0, 1])
        self.assertIn("&lt;deck&gt;", material_compare.html(report))
        self.assertEqual(before, list(map(digest, paths)))
        with self.assertRaises(ValueError):
            material_compare.compare(paths, ["Missing"])
        with self.assertRaises(ValueError):
            material_compare.compare(paths[:1] * 2)

    def test_material_comparison_uses_only_nodes_in_selected_scene(self):
        first, second = self.root / "a.glb", self.root / "b.glb"
        doc, data = fixture()
        first.write_bytes(encode(doc, data))
        # The glass part belongs to a different scene. Deck remains visible under a parent.
        doc["nodes"].append(dict(children=[0, 1]))
        doc["scenes"] = [dict(nodes=[3]), dict(nodes=[4, 2])]
        doc["scene"] = 1
        second.write_bytes(encode(doc, data))
        materials = material_compare.compare([first, second])["materials"]
        self.assertEqual(set(materials), {"paint"})
        self.assertEqual(materials["paint"]["samples"][1]["parts"], ["Deck", "Trim", "Wheel"])

    def test_new_audit_preserves_explicit_zero_and_old_audits_still_work(self):
        path = self.root / "model.glb"
        doc, data = fixture()
        doc["materials"][0]["emissiveFactor"] = [0, 0, 0]
        doc["materials"][1]["pbrMetallicRoughness"] = {"baseColorFactor": [1, 1, 1, .3]}
        path.write_bytes(encode(doc, data))
        exported = material_check.wire(path)
        audit = self.root / "audit.json"
        parts = [dict(name=n["name"], triangles=1) for n in doc["nodes"]]
        write(audit, dict(roundtrip=dict(passed=True), source=dict(objects=4, meshes=parts),
                          materials=material_check.compare(exported, exported, exported, [])))
        rows = material_compare.compare([path, audit])["materials"]
        for key, expected in [("paint", True), ("glass", False)]:
            self.assertEqual([s["explicit_emission"] for s in rows[key]["samples"]], [expected, expected])

    def test_bad_glb_fields_cannot_select_another_part_or_change_emission(self):
        first, second = self.root / "a.glb", self.root / "b.glb"
        doc, data = fixture()
        first.write_bytes(encode(doc, data))
        for key in ("material", "mesh", "indices", "cycle", "name", "emission", "power"):
            doc, data = fixture()
            if key in ("material", "indices"):
                doc["meshes"][0]["primitives"][0][key] = -1
            elif key == "mesh":
                doc["nodes"][0]["mesh"] = False
            elif key == "cycle":
                doc["nodes"][0]["children"] = [0]
            elif key == "name":
                doc["nodes"][0]["name"] = 42
            elif key == "emission":
                doc["materials"][0]["emissiveFactor"] = [True, 0, 0]
            else:
                doc["materials"][0]["extensions"] = {"KHR_materials_emissive_strength": {"emissiveStrength": -1}}
            second.write_bytes(encode(doc, data))
            with self.subTest(key=key), self.assertRaises(ValueError):
                material_compare.compare([first, second])

    def test_audit_labels_and_failed_roundtrip(self):
        audit = dict(source=dict(objects=1, meshes=[dict(name="Cab", triangles=36)]),
                     materials=material_check.compare(state(), state(), state(), []), roundtrip=dict(passed=True))
        paths = []
        for stage in ("base", "refined"):
            path = self.root / stage / "v01/review/audit.json"
            path.parent.mkdir(parents=True)
            write(path, audit)
            paths.append(path)
        report = material_compare.compare(paths)
        self.assertEqual([r["label"] for r in report["models"]], ["base/v01/review", "refined/v01/review"])
        self.assertIsNone(report["materials"]["Glass"]["samples"][0]["explicit_emission"])
        args = SimpleNamespace(input=paths, name=None, out=self.root / "report")
        with redirect_stdout(StringIO()):
            material_compare.run(args)
        self.assertEqual(read(args.out / "materials.json"), report)
        self.assertIn("refined/v01/review", (args.out / "index.html").read_text(encoding="utf-8"))
        audit["roundtrip"]["passed"] = False
        write(paths[1], audit, replace=True)
        with self.assertRaises(ValueError):
            material_compare.compare(paths)

    def test_game_help_and_inspect_modes(self):
        output = StringIO()
        with patch.object(sys, "argv", ["job.py", "game", "--help"]), redirect_stdout(output), \
                self.assertRaises(SystemExit) as status:
            job.main()
        self.assertEqual(status.exception.code, 0)
        self.assertGreaterEqual(" ".join(output.getvalue().split()).count("--preset 또는 Godot"), 2)
        for args in (["--job", ".", "--group-by-prefix"], ["--job", ".", "--glb", "file.glb"]):
            with patch.object(sys, "argv", ["job.py", "inspect", *args]), redirect_stderr(StringIO()), \
                    self.assertRaises(SystemExit) as status:
                job.main()
            self.assertEqual(status.exception.code, 2)
