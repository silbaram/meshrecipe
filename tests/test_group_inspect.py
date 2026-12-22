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
    def test_axis_scale_does_not_change_direction(self):
        def axis(n):
            return {"Arm": {"nodes": ["Arm.Tip"], "axis": [n, n, n]}}
        self.assertEqual(group_inspect.group_changes(axis(1), axis(3))["manual_pivots"], {})
        self.assertIn("axis", group_inspect.group_changes(axis(1), axis(-3))["manual_pivots"]["Arm"])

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

    def test_prefix_refresh_adds_eleventh_member_without_changing_manual_pivots(self):
        doc, data = fixture()
        plant = ["Parasol.Stem", *(f"Parasol.Leaf.{i:03d}" for i in range(1, 11))]
        names = ["Tern.Body", "Tern.WingL", *plant]
        doc["nodes"] = [dict(name=name, mesh=i % 4, translation=[0, 0, i]) for i, name in enumerate(names)]
        doc["scenes"][0]["nodes"] = list(range(len(names)))
        self.src.write_bytes(encode(doc, data))
        wing = dict(nodes=["Tern.WingL"], kind="hinge", parent="Tern", center=[1, 2, -3], axis="-x")
        stem = dict(nodes=plant[:-1], kind="generic", center=[3, 4, 5], axis="z")
        write(self.config, {"Parasol": stem, "Tern": ["Tern.Body"], "Tern.WingL": wing})
        original = digest(self.config)
        result = self.cli("inspect", "--glb", self.src, "--groups", self.config,
                          "--group-by-prefix", "--out", self.out)
        self.assertEqual(result["changed_groups"], dict(membership=1, manual_pivots=0))
        report = read(Path(result["inspect"]))
        self.assertEqual(report["group_changes"], dict(
            membership={"Parasol": dict(before=10, after=11, added=[plant[-1]], removed=[])}, manual_pivots={}))
        self.assertEqual(report["groups"]["Parasol"]["triangles"], 11)
        self.assertEqual(report["groups"]["Parasol"]["pivot"], stem["center"])
        self.assertEqual(report["group_draft"]["Parasol"], dict(stem, nodes=plant))
        self.assertEqual(read(Path(result["groups"]))["Tern.WingL"], wing)
        self.assertEqual(digest(self.config), original)

    def test_previous_groups_compare_old_names_and_pivots_independently(self):
        self.src.write_bytes(encode(*fixture()))
        old = self.root / "old.json"
        write(old, {"Boat": ["Deck", "Retired"], "Platform": ["Trim"],
                    "Arm": dict(nodes=["Wheel"], center=[1, 2, 3], axis="-z", parent="Boat"),
                    "Lens": dict(nodes=["Glass"], axis=[0, 0, -2])})
        write(self.config, {"Boat": ["Deck"], "Platform": ["Trim"],
                            "Arm": dict(nodes=["Wheel"], center=[2, 2, 3], axis="y", parent="Platform"),
                            "Lens": dict(nodes=["Glass"], axis="-z")})
        result = self.cli("inspect", "--glb", self.src, "--previous-groups", old,
                          "--groups", self.config, "--out", self.out)
        self.assertEqual(result["changed_groups"], dict(membership=1, manual_pivots=1))
        report = read(Path(result["inspect"]))
        self.assertEqual(report["group_changes"]["membership"], {
            "Boat": dict(before=2, after=1, added=[], removed=["Retired"])})
        self.assertEqual(report["group_changes"]["manual_pivots"], {"Arm": {
            "center": dict(before=[1, 2, 3], after=[2, 2, 3]),
            "axis": dict(before=[0, 0, -1], after=[0, 1, 0]),
            "parent": dict(before="Boat", after="Platform")}})
        self.assertEqual(report["groups"]["Arm"]["parent"], "Platform")
        self.assertNotIn("group_draft", report)

    def test_previous_partial_draft_can_lose_an_implicit_parent(self):
        doc, data = fixture()
        for node in doc["nodes"]:
            node["name"] = "Luna." + node["name"]
        self.src.write_bytes(encode(doc, data))
        write(self.config, {"Left wing": dict(nodes=["Tern.WingL"], parent="Tern", kind="hinge")})
        report = self.cli("inspect", "--glb", self.src, "--previous-groups", self.config, "--group-by-prefix")
        self.assertEqual(set(report["groups"]), {"Luna"})
        changes = report["group_changes"]
        self.assertEqual(changes["membership"]["Left wing"]["removed"], ["Tern.WingL"])
        self.assertEqual(changes["manual_pivots"]["Left wing"]["parent"], dict(before="Tern", after=None))

    def test_previous_parent_can_be_explicit_or_inferred_from_a_dotted_group_name(self):
        for previous in (
            {"Boat.Wing": dict(nodes=["Wheel"], parent="Boat")},
            {"Boat": ["BOAT.Trim"], "Boat.Wing": dict(nodes=["Boat.Wing"], parent="Boat")},
        ):
            with self.subTest(previous=previous):
                changes = group_inspect.group_changes(previous, {})
                self.assertEqual(changes["manual_pivots"]["Boat.Wing"]["parent"]["before"], "Boat")

    def test_dotted_alias_case_collision_requires_an_explicit_parent_in_both_drafts(self):
        doc, data = fixture()
        for node, name in zip(doc["nodes"], ("Boat.Wing", "Boat.Deck", "Boat.Trim", "Boat.Glass")):
            node["name"] = name
        self.src.write_bytes(encode(doc, data))
        wing = {"BOAT.Wing": dict(nodes=["Boat.Wing"], parent="Boat")}
        explicit = {**wing, "Boat": ["Boat.Deck"]}
        with self.assertRaisesRegex(ValueError, "상위 그룹"):
            group_inspect.inspect(self.src, wing, True)
        with self.assertRaisesRegex(ValueError, "상위 그룹"):
            group_inspect.inspect(self.src, explicit, previous=wing)
        report = group_inspect.inspect(self.src, explicit, True)
        self.assertEqual(report["group_draft"], explicit)
        self.assertEqual(report["issues"], [
            dict(node=name, reason="prefix_collision", prefixes=["BOAT", "Boat"])
            for name in ("Boat.Trim", "Boat.Glass")])
        self.assertEqual(group_inspect.group_changes(explicit, report["group_draft"]),
                         dict(membership={}, manual_pivots={}))

    def test_collision_diagnostics_share_one_sorted_list_per_prefix(self):
        names = ["Sea.Rock", "SEA.Land", "sea.Reef", "Boat.Dock", "BOAT.Bow"]
        draft, issues = group_inspect.prefix_draft(names, {})
        self.assertFalse(draft)
        self.assertEqual([issue["node"] for issue in issues], names)
        self.assertEqual(issues[0]["prefixes"], ["SEA", "Sea", "sea"])
        self.assertEqual(issues[3]["prefixes"], ["BOAT", "Boat"])
        self.assertEqual(len({id(issue["prefixes"]) for issue in issues}), 2)

    def test_previous_parents_use_only_old_groups_and_include_automatic_tilt_links(self):
        self.src.write_bytes(encode(*fixture()))
        write(self.config, {"New": ["Deck"]})
        old = self.root / "old.json"
        for i, previous in enumerate((
            {"Arm": dict(nodes=["Wheel"], parent="New")},
            {"Arm": dict(nodes=[" .Wing"], parent=" ")},
            {"Arm": dict(nodes=["Boat..Wing"], parent="Boat")},
            {"Arm": dict(nodes=["Boat.Wing"], parent="Boat"), "Fin": ["BOAT.Trim"]},
            {"Arm": dict(nodes=["Boat.Wing"], parent="Boat"), "BOAT": ["Trim"]},
            {"Arm": dict(nodes=["Boat.Wing"], parent="Boat"), "Fin": ["Boat"]},
            {"Base": dict(nodes=["Deck"], kind="pan", parent="Lens"), "Lens": dict(nodes=["Wheel"], kind="tilt")},
            {"Base": dict(nodes=["Rotary.Seat"], parent="Lens"), "Lens": ["Arm.Trunnion"]},
        )):
            with self.subTest(previous=previous):
                out = self.root / f"invalid-{i}"
                write(old, previous, replace=True)
                with self.assertRaises(SystemExit):
                    self.cli("inspect", "--glb", self.src, "--groups", self.config,
                             "--previous-groups", old, "--out", out)
                self.assertFalse(out.exists())

    def test_explicit_copy_of_applied_baseline_uses_the_expanded_hierarchy(self):
        for names, groups in (
            (["Boat.Deck", "Wheel", "Trim", "Glass"], {"Arm": dict(nodes=["Wheel"], parent="Boat")}),
            # Adding Aux.Rotary.Seat makes Aux a second pan and removes the implicit tilt link.
            (["Base.Seat", "Lens.Trunnion", "Aux.Hub", "Aux.Rotary.Seat"],
             {"Base": dict(nodes=["Base.Seat"], kind="pan", parent="Lens"),
              "Lens": ["Lens.Trunnion"], "Aux": ["Aux.Hub"]}),
        ):
            with self.subTest(groups=groups):
                doc, data = fixture()
                for node, name in zip(doc["nodes"], names):
                    node["name"] = name
                self.src.write_bytes(encode(doc, data))
                write(self.config, groups, replace=True)
                args = ["inspect", "--glb", self.src, "--groups", self.config, "--group-by-prefix"]
                expected = self.cli(*args)
                self.assertEqual(self.cli(*args, "--previous-groups", self.config), expected)

    def test_applied_partial_draft_requires_the_parent_in_the_current_model(self):
        doc, data = fixture()
        doc["nodes"][0]["name"] = "Boat.Deck"
        self.src.write_bytes(encode(doc, data))
        wing = {"Arm": dict(nodes=["Wheel"], parent="Boat")}
        report = group_inspect.inspect(self.src, wing, True)
        self.assertEqual(report["groups"]["Arm"]["parent"], "Boat")
        self.assertEqual(report["group_changes"]["manual_pivots"], {})
        doc["nodes"][0]["name"] = "Ship.Deck"
        self.src.write_bytes(encode(doc, data))
        with self.assertRaises(ValueError):
            group_inspect.inspect(self.src, wing, True)

    def test_comparison_only_file_does_not_apply_overrides_even_if_inferred_center_matches(self):
        doc, data = fixture()
        for node in doc["nodes"]:
            node["name"] = "Boat." + node["name"]
        self.src.write_bytes(encode(doc, data))
        center = [1.5, .5, .5]
        write(self.config, {"Boat": dict(nodes=[n["name"] for n in reversed(doc["nodes"])], center=center)})
        result = self.cli("inspect", "--glb", self.src, "--previous-groups", self.config, "--group-by-prefix")
        self.assertEqual(result["groups"]["Boat"]["pivot"], center)
        self.assertNotIn("center", result["group_draft"]["Boat"])
        self.assertEqual(result["group_changes"], dict(membership={}, manual_pivots={
            "Boat": dict(center=dict(before=center, after=None))}))

    def test_no_prefix_always_includes_empty_issues_in_stdout_and_saved_report(self):
        self.src.write_bytes(encode(*fixture()))
        write(self.config, {"Boat": ["Deck"]})
        for i, options in enumerate(([], ["--groups", self.config])):
            args = ["inspect", "--glb", self.src, *options]
            printed = self.cli(*args, "--compact")
            summary = self.cli(*args, "--out", self.root / f"report-{i}")
            saved = read(Path(summary["inspect"]))
            self.assertEqual(printed, saved)
            self.assertEqual(summary["issues"], [])
            self.assertEqual(saved["issues"], [])
            for field in ("group_draft", "group_changes", "node_bounds"):
                self.assertNotIn(field, saved)
            self.assertNotIn("groups", summary)

    def test_node_bounds_match_individual_inspections_of_translated_shared_meshes(self):
        doc, data = fixture()
        names = [f"Island.Panel.{i:03d}" for i in range(51)]
        doc["nodes"] = [dict(name=name, mesh=i % 4, translation=[-i / 8, i, -i / 4])
                        for i, name in enumerate(names)]
        doc["scenes"][0]["nodes"] = list(range(len(names)))
        self.src.write_bytes(encode(doc, data))
        original = digest(self.src)
        args = ["inspect", "--glb", self.src, "--group-by-prefix"]
        baseline = self.cli(*args)
        result = self.cli(*args, "--node-bounds", "--out", self.out)
        report = read(Path(result["inspect"]))
        boxes = report.pop("node_bounds")
        self.assertEqual(report, baseline)
        self.assertEqual(list(boxes), names)
        self.assertEqual(report["groups"]["Island"]["triangles"], 51)
        self.assertEqual(boxes[names[8]], dict(min=[-1, 8, -2], max=[-1, 9, -1],
                                              center=[-1, 8.5, -1.5], size=[0, 1, 1]))
        for name in names[:46:2]:
            single = group_inspect.inspect(self.src, {"Single": [name]})
            self.assertEqual(boxes[name], single["groups"]["Single"]["bounds"])
        self.assertEqual(digest(self.src), original)

    def test_invalid_comparison_inputs_and_job_flags_never_publish(self):
        self.src.write_bytes(encode(*fixture()))
        write(self.config, {"Boat": ["Deck"]})
        old = self.root / "old.json"
        args = ["inspect", "--glb", self.src, "--previous-groups", old]
        write(old, {"Boat": ["Deck"]})
        with self.assertRaises(SystemExit):
            self.cli(*args, "--out", self.out)
        invalid = [dict(center=[1, 2]), dict(axis=[0, 0, 0]), dict(parent=5), dict(parent="Boat"),
                   dict(nodes=[]), dict(nodes=["Deck", "Deck"]), dict(nodes=[" "]), dict(kind="unknown")]
        cases = [{"Boat": {"nodes": ["Deck"], **hints}} for hints in invalid]
        cases.append({"Boat": ["Deck"], "Other": ["Deck"]})
        cases.append({"Boat": dict(nodes=["Deck"], parent="Other"),
                      "Other": dict(nodes=["Wheel"], parent="Boat")})
        for i, previous in enumerate(cases):
            target = self.root / f"bad-{i}"
            write(old, previous, replace=True)
            with self.subTest(previous=previous):
                with self.assertRaises(SystemExit):
                    self.cli(*args, "--groups", self.config, "--out", target)
                self.assertFalse(target.exists())
        old.write_text('{"Boat":["Deck"],"Boat":["Wheel"]}', encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.cli(*args, "--groups", self.config, "--out", self.out)
        with patch.object(job, "checked_spec", side_effect=AssertionError):
            for flags in (["--node-bounds"], ["--previous-groups", old]):
                with self.assertRaises(SystemExit):
                    self.cli("inspect", "--job", self.root, *flags)
        self.assertFalse(self.out.exists())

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
