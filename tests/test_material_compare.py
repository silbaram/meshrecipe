"""Cross-model material factors and the union of used material names."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_mesh_batch import encode, fixture
import material_check
import material_compare
from records import digest, read, write


class MaterialComparisonTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.parser = argparse.ArgumentParser()
        material_compare.arguments(self.parser.add_subparsers())

    def cli(self, paths, *flags):
        args = self.parser.parse_args(["compare-materials", "--input", *map(str, paths), *flags])
        with redirect_stdout(StringIO()) as out:
            material_compare.run(args)
        if args.out:
            return read(args.out / "materials.json")
        return json.loads(out.getvalue())

    def model(self, label, **factors):
        doc, data = fixture()
        doc["materials"][0]["pbrMetallicRoughness"] = factors
        doc["materials"][1]["pbrMetallicRoughness"] = {"baseColorFactor": [1, 1, 1, .3]}
        path = self.root / f"{label}.glb"
        path.write_bytes(encode(doc, data))
        return path

    def audit(self, path):
        exported = material_check.wire(path)
        meshes = [dict(name=p, triangles=sum(b.values())) for p, b in exported["bindings"].items()]
        audit = path.with_suffix(".json")
        write(audit, dict(roundtrip=dict(passed=True), source=dict(objects=len(meshes), meshes=meshes),
                          materials=material_check.compare(exported, exported, exported, [])))
        return audit

    def test_tolerance_is_independent_of_first_model(self):
        paths = [self.model(str(i), roughnessFactor=v, baseColorFactor=[.5, v, .2, 1])
                 for i, v in enumerate([.5, .499991, .500009])]
        for i in range(3):
            report = self.cli(paths[i:] + paths[:i])
            self.assertEqual(report["materials"]["paint"]["differences"], ["rgba", "roughness"])

    def test_only_roughness_changes_across_glbs_and_audits(self):
        a = self.model("a", roughnessFactor=.36, metallicFactor=.8)
        b = self.model("b", roughnessFactor=.48, metallicFactor=.8)
        paths = [a, self.audit(a), b, self.audit(b)]
        before = list(map(digest, paths))
        out = self.root / "report"
        report = self.cli(paths, "--out", str(out))
        row = report["materials"]["paint"]
        self.assertEqual(row["differences"], ["roughness"])
        self.assertEqual([s["roughness"] for s in row["samples"]], [.36, .36, .48, .48])
        self.assertEqual([s["metallic"] for s in row["samples"]], [.8] * 4)
        html = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn("<strong>거칠기 차이</strong>", html)
        self.assertEqual(html.count("<strong>"), 1)
        self.assertIn("거칠기 0.48 · 금속성 0.8", html)
        self.assertEqual(before, list(map(digest, paths)))

    def test_omitted_gltf_factors_default_to_one_and_zero_is_distinct(self):
        paths = [self.model("default"), self.model("explicit", roughnessFactor=1, metallicFactor=1)]
        self.assertEqual(self.cli(paths)["materials"]["paint"]["differences"], [])
        paths.append(self.model("nonmetal", metallicFactor=0))
        row = self.cli(paths)["materials"]["paint"]
        self.assertEqual(row["differences"], ["metallic"])
        self.assertEqual([s["metallic"] for s in row["samples"]], [1, 1, 0])
        self.assertEqual([s["roughness"] for s in row["samples"]], [1, 1, 1])

    def test_invalid_factors_are_not_treated_as_defaults(self):
        original = self.model("original")
        for field in ("metallicFactor", "roughnessFactor"):
            for value in (False, None, -0.1, 1.1, "0.5"):
                other = self.model("bad", **{field: value})
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    material_compare.compare([original, other])

    def glass(self, label, **options):
        doc, data = fixture()
        doc["materials"][1].update(pbrMetallicRoughness={"baseColorFactor": [1, 1, 1, .4]}, **options)
        if "extensions" in options:
            doc["extensionsUsed"] = list(options["extensions"])
        path = self.root / f"{label}.glb"
        path.write_bytes(encode(doc, data))
        return path

    def test_same_rgba_different_opacity_or_transmission_is_not_a_match(self):
        blend = self.glass("blend")
        audit = self.audit(blend)
        opaque = self.glass("opaque", alphaMode="OPAQUE")
        tinted = self.glass("tinted", extensions={"KHR_materials_transmission": {"transmissionFactor": .8}})
        for other, key, text in ((opaque, "alpha_mode", "알파 모드"), (tinted, "transmission", "투과율")):
            with self.subTest(key=key):
                report = self.cli([blend, audit, other], "--name", "glass")
                self.assertEqual(report["materials"]["glass"]["differences"], [key])
                self.assertIn(f"<strong>{text} 차이</strong>", material_compare.html(report))

    def test_mask_cutoff_has_a_default_and_a_hard_visibility_boundary(self):
        implicit = self.glass("mask", alphaMode="MASK")
        explicit = self.glass("same", alphaMode="MASK", alphaCutoff=.5)
        self.assertEqual(self.cli([implicit, explicit])["materials"]["glass"]["differences"], [])
        above = self.glass("above", alphaMode="MASK", alphaCutoff=.400001)
        visible = self.glass("visible", alphaMode="MASK", alphaCutoff=.4)
        report = self.cli([above, visible])
        self.assertEqual(report["materials"]["glass"]["differences"], ["alpha_cutoff"])
        self.assertIn("알파 임곗값 차이", material_compare.html(report))
        doc, data = fixture()
        doc["materials"][1].update(alphaMode="MASK", alphaCutoff=.4,
                                    pbrMetallicRoughness={"baseColorFactor": [1, 1, 1, .399999]})
        hidden = self.root / "hidden.glb"
        hidden.write_bytes(encode(doc, data))
        self.assertEqual(self.cli([hidden, visible])["materials"]["glass"]["differences"], ["rgba"])

    def test_legacy_mask_receipt_never_fabricates_a_cutoff(self):
        doc, data = fixture()
        doc["materials"][1].update(alphaMode="MASK", alphaCutoff=.25,
                                    pbrMetallicRoughness={"baseColorFactor": [1, 1, 1, 0]})
        glb = self.root / "invisible.glb"
        glb.write_bytes(encode(doc, data))
        current = self.audit(glb)
        old = read(current)
        old["materials"].pop("alpha_cutoffs", None)
        legacy = self.root / "legacy.json"
        write(legacy, old)
        report = self.cli([glb, current, legacy], "--name", "glass")
        row = report["materials"]["glass"]
        self.assertEqual(row["differences"], [])
        self.assertEqual([s["alpha_mode"] for s in row["samples"]], ["MASK"] * 3)
        self.assertEqual([s["alpha_cutoff"] for s in row["samples"]], [.25, .25, None])
        self.assertIn("임곗값 기록 없음", material_compare.html(report))
        for invalid in ({}, {"paint": .25}, {"glass": 0}, {"glass": True}):
            old["materials"]["alpha_cutoffs"] = invalid
            write(legacy, old, replace=True)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.cli([glb, legacy])

    def test_all_used_includes_singletons_and_skips_unassigned_materials(self):
        paths = []
        for i in range(6):
            doc, data = fixture()
            names = ["Shell", "Rim", "Paint"] + [f"Only{i}.{j}" for j in range(13 if i == 5 else 14)]
            doc["materials"] = [dict(name=n) for n in [*names, "Unused"]]
            prim = doc["meshes"][0]["primitives"][0]
            doc["meshes"][0]["primitives"] = [dict(prim, material=j) for j in range(len(names))]
            path = self.root / f"model{i}.glb"
            path.write_bytes(encode(doc, data))
            paths.append(path)
        shared = self.cli(paths)
        self.assertNotIn("summary", shared)
        self.assertEqual(set(shared["materials"]), {"Shell", "Rim", "Paint"})
        report = self.cli(paths, "--all-used")
        rows = report["materials"]
        self.assertEqual(report["summary"], dict(used_materials=86, single_input_materials=83))
        self.assertNotIn("Unused", rows)
        self.assertEqual(len(rows), 86)
        self.assertEqual(sum(len(r["samples"]) == 1 for r in rows.values()), 83)
        self.assertEqual(rows["Only5.0"]["samples"][0]["model"], 5)
        html = material_compare.html(report)
        self.assertEqual(html.count("단일 모델"), 83)
        self.assertIn("사용 재질 86개 · 한 파일에서만 사용 83개", html)
        picked = self.cli(paths, "--name", "Only5.0", "--name", "Rim")
        self.assertEqual(set(picked["materials"]), {"Only5.0", "Rim"})
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            self.cli(paths, "--all-used", "--name", "Shell")
