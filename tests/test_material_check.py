"""Plain material validation, including non-Blender failures and legacy receipts."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import material_check as check


def glass():
    return {"alphaMode": "BLEND", "doubleSided": True,
            "pbrMetallicRoughness": {"baseColorFactor": [.18, .405, .41, .37],
                                     "metallicFactor": .08, "roughnessFactor": .25}}


def state():
    return dict(values={"Glass": check.factors(glass()), "Body": check.factors({})},
                bindings={"Cab": {"Glass": 12, "Body": 24}}, alpha_modes={"Glass": "BLEND", "Body": "OPAQUE"})


class MaterialTest(unittest.TestCase):
    def test_glb_defaults_and_extension_meaning(self):
        self.assertEqual(check.factors({}), dict(rgba=[1]*4, mode="OPAQUE", double_sided=False,
                                                metallic=1, roughness=1, emission=[0]*3,
                                                transmission=0, ior=None))
        mat = glass()
        mat.update(emissiveFactor=[.5, 0, .25],
                   extensions={"KHR_materials_emissive_strength": {"emissiveStrength": 4},
                               "KHR_materials_transmission": {"transmissionFactor": .2},
                               "KHR_materials_ior": {"ior": 1.4}})
        values = check.factors(mat)
        self.assertEqual(values["emission"], [2, 0, 1])
        self.assertEqual((values["transmission"], values["ior"]), (.2, 1.4))

    def test_zero_alpha_mask_only_when_actually_invisible(self):
        mat = glass()
        mat["alphaMode"] = "MASK"
        self.assertEqual(check.factors(mat)["mode"], "MASK")
        mat["pbrMetallicRoughness"]["baseColorFactor"][3] = 0
        self.assertEqual(check.factors(mat)["mode"], "BLEND")
        mat["alphaCutoff"] = 0
        self.assertEqual(check.factors(mat)["mode"], "MASK")

    def test_wire_and_import_fail_independently(self):
        original = state()
        for field, value in (("mode", "OPAQUE"), ("rgba", [.18, .405, .41, 1]),
                             ("metallic", .9), ("roughness", .7), ("double_sided", False),
                             ("transmission", .2), ("emission", [.15, .2, 1])):
            bad = state()
            bad["values"]["Glass"][field] = value
            with self.subTest(field=field):
                self.assertFalse(check.compare(original, bad, original, [])["passed"])
                self.assertFalse(check.compare(original, original, bad, [])["passed"])
        slight = state()
        slight["values"]["Glass"]["rgba"][3] += .0000001
        self.assertTrue(check.compare(original, slight, original, [])["passed"])

    def test_reduction_allows_only_single_material_triangle_count_change(self):
        original, changed = state(), state()
        changed["bindings"]["Cab"] = {"Body": 12, "Glass": 24}
        self.assertTrue(check.differences(original, changed, reduced=True))
        original["bindings"]["Cab"] = {"Glass": 36}
        changed["bindings"]["Cab"] = {"Glass": 12}
        self.assertTrue(check.differences(original, changed))
        self.assertFalse(check.differences(original, changed, reduced=True))
        changed["bindings"]["Cab"] = {"Body": 12}
        self.assertTrue(check.differences(original, changed, reduced=True))

    def test_missing_source_or_inconsistent_alpha_metadata_is_not_a_pass(self):
        original = check.compare(state(), state(), state(), [])
        for field in ("source", "alpha_modes", "transparent_materials"):
            altered = deepcopy(original)
            if field == "source":
                altered[field]["values"]["Glass"] = {}
            elif field == "alpha_modes":
                altered[field]["Glass"] = "OPAQUE"
            else:
                altered[field] = []
            audit = dict(source=dict(objects=1, meshes=[dict(name="Cab", triangles=36)]), materials=altered)
            with self.subTest(field=field), self.assertRaises(ValueError):
                check.require(audit)

    def test_missing_legacy_report_is_unverified_not_a_pass(self):
        old = dict(source=dict(objects=1, meshes=[dict(name="Cab", triangles=36)]))
        check.require(old, legacy=True)
        self.assertEqual(check.summary(old), "미검증")
        with self.assertRaises(ValueError):
            check.require(old)
        good = dict(old, materials=check.compare(state(), state(), state(), []))
        check.require(good)
        for stage in ("glb", "imported"):
            broken = deepcopy(good)
            broken["materials"][stage]["Glass"]["rgba"][3] = 1
            with self.subTest(stage=stage), self.assertRaises(ValueError):
                check.require(broken)
        for k, v in (("passed", False), ("mismatches", ["Glass"]), ("checked_parts", 0),
                     ("checked_materials", 0), ("version", -1)):
            broken = deepcopy(good)
            broken["materials"][k] = v
            with self.subTest(field=k), self.assertRaises(ValueError):
                check.require(broken, legacy=True)

    def test_invalid_counts_cannot_cancel_out_or_hide_duplicate_parts(self):
        for glass_count in (-1, 0.5, True):
            original = state()
            original["bindings"]["Cab"] = {"Glass": glass_count, "Body": 36 - glass_count}
            report = check.compare(original, original, original, [])
            audit = dict(source=dict(objects=1, meshes=[dict(name="Cab", triangles=36)]), materials=report)
            with self.subTest(count=glass_count), self.assertRaises(ValueError):
                check.require(audit)
        report = check.compare(state(), state(), state(), [])
        meshes = [dict(name="Cab", triangles=1), dict(name="Cab", triangles=36)]
        with self.assertRaises(ValueError):
            check.require(dict(source=dict(objects=1, meshes=meshes), materials=report))
