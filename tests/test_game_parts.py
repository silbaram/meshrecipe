"""Static glTF pivots and compound collision planning. No Blender or external models."""
from itertools import product
import json
from math import sqrt
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import game_parts
import glb_stats
import mesh_batch


def fixture(path, boxes):
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[])], nodes=[], meshes=[])
    rows = {}
    for name, limits in boxes.items():
        xyz = b"".join(struct.pack("<3f", *p) for p in product(*limits))
        attrs = dict(POSITION=xyz, NORMAL=struct.pack("<3f", 1, 0, 0) * 8)
        rows[name] = [(None, attrs, [0, 1, 2, 2, 1, 3, 4, 5, 6, 6, 5, 7])]
    with path.open("xb") as stream:
        mesh_batch._write(stream, doc, [], rows, set(rows))


class GamePartsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.src = self.root / "source.glb"
        self.parts = {
            "Body": [(-2, 2), (1, 3), (-2, 2)],
            "LF · Wheel arch": [(1, 4), (2, 3), (-2, 2)],
            "LF · Wheel barrel": [(2, 3), (0, 2), (-1, 1)],
            "LF · Tread": [(2, 3), (0, 2), (-1, 1)],
            "LF · Hubcap": [(3, 3.25), (.5, 1.5), (-.5, .5)],
            "LF · Axle": [(0, 2), (.5, 1.5), (-.5, .5)],
            "Head / rotary seat": [(-1, 1), (3, 4), (0, 2)],
            "Head / mast": [(-1, 1), (3, 6), (0, 1)],
            "Optics / shell": [(-2, 2), (5, 8), (-.5, 1)],
            "L · Trunnion cap": [(-2, -1), (5, 7), (0, 2)],
            "R · Trunnion cap": [(1, 2), (5, 7), (0, 2)],
        }
        fixture(self.src, self.parts)
        self.groups = {"Stereo head": list(self.parts)[8:], "LF Wheel": list(self.parts)[2:6],
                       "Azimuth column": list(self.parts)[6:8]}

    def test_references_and_parent_order_are_independent_of_static_merge(self):
        plan = game_parts.plan(self.src, self.groups, True, True)
        self.assertEqual(json.loads(json.dumps(plan, allow_nan=False)), plan)
        wheel, pan, tilt = plan["groups"]
        self.assertEqual([p["kind"] for p in plan["groups"]], ["wheel", "pan", "tilt"])
        self.assertEqual(wheel["center"], [2.5, 1, 0])
        self.assertEqual(wheel["axis"], [1, 0, 0])
        self.assertEqual(pan["center"], [0, 3.5, 1])
        self.assertEqual(pan["axis"], [0, 1, 0])
        self.assertEqual(tilt["center"], [0, 6, 1])
        self.assertEqual(tilt["axis"], [1, 0, 0])
        self.assertEqual(tilt["parent"], pan["name"])
        body, cylinder, _, _ = plan["colliders"]
        self.assertEqual(body, dict(group="", shape="box", center=[1, 2, 0], size=[6, 2, 4]))
        self.assertEqual(cylinder["shape"], "cylinder")
        self.assertEqual(cylinder["height"], 3.25)
        self.assertAlmostEqual(cylinder["radius"], sqrt(2))
        merged = self.root / "merged.glb"
        mesh_batch.merge(self.src, merged, set().union(*self.groups.values()))
        other = game_parts.plan(merged, self.groups, True, True)
        for result, source in ((plan, self.src), (other, merged)):
            doc = glb_stats.document(source)[0]
            for group in result["groups"]:
                actual = [doc["nodes"][i]["name"] for i in group.pop("node_indices")]
                self.assertEqual(actual, group["nodes"])
        self.assertEqual(plan, other)

    def test_auto_detects_wheel_but_excludes_arch_and_declines_unknown_parts(self):
        result = game_parts.plan(self.src, None, True, False)
        wheel, = result["groups"]
        self.assertEqual(wheel["nodes"], self.groups["LF Wheel"])
        self.assertEqual([c["shape"] for c in result["colliders"]], ["box", "cylinder"])
        self.assertFalse(result["pivots_enabled"])

    def test_group_file_rejects_ambiguous_input_and_preserves_unicode(self):
        path = self.root / "groups.json"
        for text in ('null', '[]', '"wheel"', '{"A":null}', '{"A":["Body",null]}',
                     '{"A":["Body"],"A":["Head / mast"]}',
                     '{"A":{"nodes":["Body"],"nodes":["Head / mast"]}}',
                     '{"A":{"nodes":["Body"],"axis":[NaN,0,1]}}'):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaises(ValueError):
                game_parts.load_groups(path)
        groups = {"바퀴": self.groups["LF Wheel"], "회전대": {"nodes": ["Head / mast"], "axis": "Y"}}
        path.write_text(json.dumps(groups, ensure_ascii=False), encoding="utf-8-sig")
        self.assertEqual(game_parts.load_groups(path), groups)

    def test_static_colliders_work_but_pivots_require_moving_groups(self):
        flat = self.root / "flat.glb"
        fixture(flat, {"Door trim": [(0, 0), (1, 2), (1, 2)]})
        for source, groups in ((flat, None), (self.src, {})):
            with self.subTest(groups=groups):
                result = game_parts.plan(source, groups, colliders=True, pivots=False)
                self.assertEqual(result["groups"], [])
                self.assertFalse(result["pivots_enabled"])
                body, = result["colliders"]
                self.assertEqual(body["shape"], "box")
                self.assertGreater(min(body["size"]), 0)
                for colliders in (False, True):
                    with self.assertRaisesRegex(ValueError, "--pivots"):
                        game_parts.plan(source, groups, colliders=colliders, pivots=True)

    def test_standalone_wheel_and_hinges(self):
        src = self.root / "single.glb"
        fixture(src, {"Wheel R": [(-1, 1), (-1, 1), (1, 2)],
                      "Door.Left": [(0, 2), (0, 5), (0, .25)],
                      "Lid": [(-2, 2), (4, 5), (-1, 1)]})
        result = game_parts.plan(src, None, False, True)
        wheel, door, lid = result["groups"]
        self.assertEqual(wheel["axis"], [0, 0, 1])
        self.assertEqual(door["center"], [0, 2.5, .125])
        self.assertEqual(door["axis"], [0, 1, 0])
        self.assertEqual(lid["center"], [0, 4.5, -1])
        self.assertEqual(lid["axis"], [1, 0, 0])
        self.assertEqual(result["colliders"], [])

    def test_hints_normalization_and_no_implicit_parent(self):
        groups = {"Pan": dict(nodes=["Body"], axis="-Y"),
                  "Stereo head": dict(nodes=["Optics / shell"], axis=[3, 4, 0], parent="",
                                      center=[1, 2, 3], kind="tilt")}
        a, b = game_parts.plan(self.src, groups, False, True)["groups"]
        self.assertEqual(a["axis"], [0, -1, 0])
        self.assertEqual(b["axis"], [.6, .8, 0])
        self.assertEqual(b["center"], [1, 2, 3])
        self.assertEqual(b["parent"], "")

    def test_refuses_invalid_names_overlaps_hints_and_cycles(self):
        bad = [[], {"": ["Body"]}, {"A": []}, {"A": ["typo"]}, {"A": ["Body", "Body"]},
               {"A": ["Body"], "B": ["Body"]}, {"A": dict(nodes=["Body"], parent="B"),
               "B": dict(nodes=["Head / mast"], parent="A")}]
        for hints in (dict(axis=[0, 0, 0]), dict(axis=[1, 0, float("nan")]), dict(axis="Q"),
                      dict(center=[True, 0, 0]), dict(parent="typo"), dict(kind="unknown"),
                      dict(axix="z")):
            bad.append({"A": dict(nodes=["Body"], **hints)})
        for groups in bad:
            with self.subTest(groups=groups), self.assertRaises(ValueError):
                game_parts.plan(self.src, groups, True, True)
