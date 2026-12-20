"""Group drafts, referenced bounds and packed LOD accounting without Blender."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import game_parts
import game_share
import group_inspect
import job
import mesh_batch
from records import digest, read, write
from test_mesh_batch import encode, fixture


class GroupInspectTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.src = self.root / "source.glb"
        self.out = self.root / "out"
        self.config = self.root / "groups.json"
        self.enterContext(redirect_stderr(io.StringIO()))

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(sys, "argv", ["job", *map(str, args)]), redirect_stdout(output):
            job.main()
        return json.loads(output.getvalue())

    def test_prefix_preserves_wings_and_adds_only_new_leaf(self):
        names = ["Tern.WingL", "Tern.Body", "Luna.WingL", "Luna.Body", "Parasol.Stem"]
        wings = {n: dict(nodes=[n], kind="hinge", parent=n.split(".")[0],
                         center=[1, 2, -3], axis="-x") for n in names if ".Wing" in n}
        first, issues = group_inspect.prefix_draft(names, wings)
        self.assertFalse(issues)
        second, issues = group_inspect.prefix_draft([*names, "Parasol.Leaf.001"], first)
        self.assertFalse(issues)
        self.assertEqual(second["Parasol"]["nodes"], ["Parasol.Stem", "Parasol.Leaf.001"])
        self.assertEqual(first["Parasol"]["nodes"], ["Parasol.Stem"])
        for key in wings:
            self.assertEqual(second[key], wings[key])
        for parent in ("Tern", "Luna"):
            self.assertEqual(second[parent]["nodes"], [parent + ".Body"])

    def test_prefix_quarantines_ambiguous_names(self):
        names = ["Body", ".Leaf", "A.", "A..Leaf", "Sea.X", "SEA.Y", "A.WingL.Tip", "B.Leaf",
                 "K.A", "K.a", "Luna.WingL.Tip"]
        explicit = {"A.WingL": ["A.WingL"], "B": ["Z.Seed"], "Wing": ["Luna.WingL"]}
        draft, issues = group_inspect.prefix_draft([*names, "A.WingL", "A.Body", "Z.Seed", "Luna.WingL"],
                                                   explicit)
        self.assertEqual([row["node"] for row in issues], names)
        self.assertEqual(draft["A"]["nodes"], ["A.Body"])
        self.assertEqual(draft["B"], ["Z.Seed"])

    def test_explicit_child_conflicts_ignore_case_but_respect_dot_boundary(self):
        wing = dict(nodes=["Tern.WingL"], parent="Tern", kind="hinge", axis="x")
        names = ["Tern.WingL", "Tern.wingL.Tip", "Tern.WINGLET", "Tern.Body"]
        draft, issues = group_inspect.prefix_draft(names, {"Tern.WingL": wing})
        self.assertEqual(issues, [dict(node="Tern.wingL.Tip", reason="explicit_group_conflict")])
        self.assertEqual(draft["Tern.WingL"], wing)
        self.assertEqual(draft["Tern"]["nodes"], ["Tern.WINGLET", "Tern.Body"])

    def test_custom_child_name_keeps_nested_siblings_out_of_parent(self):
        wing = dict(nodes=["Tern.WingL.Hinge"], parent="Tern", kind="hinge", axis="x")
        names = ["Tern.WingL.Hinge", "Tern.wingl.Panel", "Tern.Winglet.Panel", "Tern.Body"]
        draft, issues = group_inspect.prefix_draft(names, {"Left wing": wing})
        self.assertEqual(issues, [dict(node="Tern.wingl.Panel", reason="explicit_group_conflict")])
        self.assertEqual(draft["Left wing"], wing)
        self.assertEqual(draft["Tern"]["nodes"], ["Tern.Winglet.Panel", "Tern.Body"])

    def test_exact_flat_bounds_ignore_unused_positions_and_pivot_changes(self):
        doc, data = fixture(large=True, mixed=True)
        struct.pack_into("<3f", data, 3 * 12, 500, -100, 100)
        doc["accessors"][0].update(min=[0, -100, 0], max=[500, 1, 100])
        self.src.write_bytes(encode(doc, data))
        groups = {"Hull": dict(nodes=["Deck"], center=[1, 2, 3]), "Glass": ["Glass"]}
        report = group_inspect.inspect(self.src, groups)
        hull = report["groups"]["Hull"]
        self.assertEqual(hull["bounds"], dict(min=[0, 0, 0], max=[0, 1, 1],
                                              size=[0, 1, 1], center=[0, .5, .5]))
        self.assertEqual(hull["pivot_to_center"], [-1, -1.5, -2.5])
        self.assertEqual(report["groups"]["Glass"]["triangles"], 2)
        self.assertEqual(report["body"]["triangles"], 2)
        self.assertEqual(report["triangles"], 5)
        groups["Hull"]["center"] = [-1, 0, 0]
        moved = group_inspect.inspect(self.src, groups)["groups"]["Hull"]
        self.assertEqual(moved["bounds"], hull["bounds"])
        self.assertEqual(moved["pivot_to_center"], [1, .5, .5])

    def test_translation_and_shared_mesh_only_in_read_mode(self):
        self.src.write_bytes(encode(*fixture()))
        shared = self.root / "shared.glb"
        game_share.share(self.src, shared)
        groups = {"Pair": ["Deck", "Trim"], "Child": dict(nodes=["Wheel"], parent="Pair")}
        self.assertEqual(group_inspect.inspect(self.src, groups)["groups"],
                         group_inspect.inspect(shared, groups)["groups"])
        with self.assertRaises(ValueError):
            mesh_batch._read(shared)
        for transform in (dict(scale=[1, 2, 3]), dict(translation=[True, 1, 0]),
                          dict(translation=[1, 2]), dict(translation=[0, 0, 0], children=[2])):
            doc, data = fixture()
            doc["nodes"][0].update(transform)
            self.src.write_bytes(encode(doc, data))
            with self.subTest(transform=transform), self.assertRaises(ValueError):
                group_inspect.inspect(self.src, {})

    def test_shared_transparent_mesh_counts_every_placement_in_root_order(self):
        doc, data = fixture(mixed=True)
        doc["nodes"].append(dict(name="Glass.Copy", mesh=3, translation=[-12, 3, 4]))
        doc["scenes"][0]["nodes"].insert(0, 4)
        self.src.write_bytes(encode(doc, data))
        _, _, _, transparent, stats = mesh_batch._read(self.src, allow_instances=True)
        self.assertEqual(transparent, {"Glass", "Glass.Copy"})
        self.assertEqual(stats["triangles"], 7)
        report = group_inspect.inspect(self.src, {"Both": ["Glass", "Glass.Copy"]})
        self.assertEqual(report["groups"]["Both"]["triangles"], 4)
        self.assertEqual(report["groups"]["Both"]["bounds"]["min"], [-9, 0, 0])
        self.assertEqual(report["groups"]["Both"]["bounds"]["max"], [4, 4, 5])
        self.assertEqual(report["body"]["triangles"], 3)

    def test_draft_cli_preserves_inputs_and_no_implicit_moving_groups(self):
        doc, data = fixture()
        for node, name in zip(doc["nodes"], ["Tern.Body", "Tern.WingL", "Tern.Body.001", "Glass"]):
            node["name"] = name
        self.src.write_bytes(encode(doc, data))
        write(self.config, {"Wing": dict(nodes=["Tern.WingL"], parent="Tern", axis="x")})
        before = [digest(self.src), digest(self.config)]
        with patch.object(job, "blender_exe", side_effect=AssertionError):
            plain = self.cli("inspect", "--glb", self.src, "--compact")
            self.assertEqual(plain["groups"], {})
            args = ["inspect", "--glb", self.src, "--groups", self.config, "--group-by-prefix", "--out", self.out]
            result = self.cli(*args)
            report = read(Path(result["inspect"]))
            draft = game_parts.load_groups(Path(result["groups"]))
            self.assertEqual(draft, report["group_draft"])
            self.assertEqual(report["body"]["nodes"], ["Glass"])
            self.assertEqual(report["issues"][0]["node"], "Glass")
            self.assertEqual(report["groups"]["Tern"]["triangles"], 2)
            self.assertEqual(report["groups"]["Wing"]["parent"], "Tern")
            self.assertEqual(len(game_parts.plan(self.src, draft, False, True)["groups"]), 2)
            with self.assertRaises(SystemExit):
                self.cli(*args)
            self.assertEqual(before, [digest(self.src), digest(self.config)])

    def test_duplicate_nodes_and_invalid_overrides_fail_before_publication(self):
        doc, data = fixture()
        self.src.write_bytes(encode(doc, data))
        for bad in ({"A": ["Deck"], "B": ["Deck"]}, {"A": ["Missing"]}, {"A": []}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                group_inspect.inspect(self.src, bad, True)
        doc["nodes"][1]["name"] = "Deck"
        self.src.write_bytes(encode(doc, data))
        with self.assertRaisesRegex(ValueError, "Deck"):
            group_inspect.inspect(self.src, {}, True)
        with self.assertRaises(SystemExit):
            self.cli("inspect", "--glb", self.src, "--group-by-prefix", "--out", self.out)
        self.assertFalse(self.out.exists())

    def test_game_packed_levels_include_body_once_after_merge_and_sharing(self):
        def model(path, repeats):
            doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[])], nodes=[], meshes=[])
            rows = {}
            for x, name in enumerate(("Tern", "Wing", "Deck", "Trim")):
                attrs = dict(POSITION=struct.pack("<9f", x, 0, 0, x, 1, 0, x, 0, 1),
                             NORMAL=struct.pack("<3f", 1, 0, 0) * 3)
                rows[name] = [(None, attrs, [0, 1, 2] * repeats)]
            with path.open("xb") as stream:
                mesh_batch._write(stream, doc, [], rows, set(rows))

        def worker(exe, script, args, root, log):
            plan = read(args[-1])
            if "verify" in plan:
                for glb, count in zip(map(Path, plan["verify"]), (8, 4), strict=True):
                    write(glb.with_name("glb.json"), dict(passed=True, triangles=count, objects=3))
            else:
                model(root / "level1.glb", 1)
                write(root / "geometry.json", dict(center=[0, 0, 0], floor_y=0, radius=4,
                                                   levels=[dict(triangles=n) for n in (8, 4)]))

        model(self.src, 2)
        write(self.config, {"Bird": ["Tern"], "Wing": dict(nodes=["Wing"], parent="Bird")})
        with patch.object(job, "blender_exe", return_value="stub"), patch.object(job, "invoke", worker):
            self.cli("game", "--glb", self.src, "--out", self.out, "--ratios", 1, .5,
                     "--groups", self.config, "--pivots", "--merge-static", "all")
        manifest = read(self.out / "manifest.json")
        self.assertFalse(manifest["parts"]["group_triangles_include_children"])
        for level, n in zip(manifest["levels"], (2, 1), strict=True):
            self.assertEqual(level["meshes"], 2)
            self.assertEqual(level["group_triangles"], {"Bird": n, "Wing": n})
            self.assertEqual(level["body_triangles"], n * 2)
            self.assertEqual(level["triangles"], n * 4)
