"""Exercise the game command and its publication boundary without a Blender install."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import game
import group_inspect
import job
from records import digest, read, staged_output, write
from test_mesh_batch import fixture, encode, prefix_fixture


class GameTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.object(job, "blender_exe", return_value="stub"))
        self.source = self.root / "static.glb"
        self.source.write_bytes(encode(*fixture()))
        self.out = self.root / "out"
        self.invoke = self.enterContext(patch.object(job, "invoke", side_effect=self.worker))

    def cli(self, *flags):
        with patch.object(sys, "argv", ["job", "game", "--glb", str(self.source),
                                       "--out", str(self.out), "--ratios", "1", *map(str, flags)]):
            job.main()

    def worker(self, exe, script, args, root, log):
        if script.name == "game_fbx.py":
            raise ValueError("FBX rejected")
        plan = read(args[-1])
        if "verify" in plan:
            for path in map(Path, plan["verify"]):
                doc = game.glb_stats.document(path)[0]
                report = dict(passed=True, objects=len(doc["nodes"]), triangles=4)
                if plan.get("by_prefix"):
                    report["prefix_triangles"] = self.imported_counts
                write(path.with_name("glb.json"), report)
        else:
            write(root / "geometry.json", dict(center=[0,0,0], radius=2, floor_y=0,
                                               levels=[dict(triangles=4, ratio=1)]))

    def test_failed_trials_preserve_last_good_counts_without_publishing(self):
        def failed(exe, script, args, root, log):
            attempts = [dict(lod=1, passed=True), dict(lod=2, setting=.45, iou={"side": .94742},
                        minimum_iou=.96, below_minimum=["side"], passed=False)]
            write(root / "lod-failure.json", dict(failed_lod=2, attempts=attempts, last_passed=dict(
                lod=1, triangles=3, node_triangles={"Wheel": 1, "Deck": 1, "Trim": 1})))
            raise ValueError("LOD2")

        self.invoke.side_effect = failed
        groups = self.root / "groups.json"
        write(groups, {"Rolling": ["Wheel"]})
        for suffix in ("", "-2"):
            with self.assertRaises(SystemExit):
                self.cli(".75", ".45", "--groups", groups, "--pivots")
            self.assertFalse(self.out.exists())
            report = read(self.root / f"out.lod-failure{suffix}.json")
            self.assertFalse(report["published"])
            self.assertEqual(report["source_sha256"], digest(self.source))
            self.assertEqual(report["attempts"][1]["below_minimum"], ["side"])
            self.assertEqual(report["last_passed"], dict(lod=1, triangles=3, group_triangles={"Rolling": 1},
                                                        body_triangles=2))
        self.assertFalse(list(self.root.glob(".game-*")))

    def test_failed_prefix_trials_keep_both_accounting_views(self):
        self.source.write_bytes(prefix_fixture())
        def failed(exe, script, args, root, log):
            totals = {"Island.Rock": 1, "Island.Sand": 1, "Drift.Board": 1, "Drift.Rope": 1}
            write(root / "lod-failure.json", dict(failed_lod=1, attempts=[], last_passed=dict(
                  lod=0, triangles=4, node_triangles=totals)))
            raise ValueError("LOD1")

        self.invoke.side_effect = failed
        groups = self.root / "groups.json"
        write(groups, {"Moving": ["Drift.Board"]})
        with self.assertRaises(SystemExit):
            self.cli(".5", "--groups", groups, "--pivots", "--merge-static", "all", "--merge-by-prefix")
        self.assertFalse(self.out.exists())
        last = read(self.root / "out.lod-failure.json")["last_passed"]
        self.assertEqual(last["prefix_triangles"], {"Island": 2, "Drift": 2})
        self.assertEqual(last["group_triangles"], {"Moving": 1})
        self.assertEqual(last["body_triangles"], 3)

    def test_failed_trial_does_not_attribute_replaced_geometry_to_original_file(self):
        self.source.write_bytes(prefix_fixture())

        def failed(exe, script, args, root, log):
            totals = {f"Other.{suffix}": 1 for suffix in "ABCD"}
            self.source.write_bytes(prefix_fixture(tuple(totals)))
            write(root / "lod-failure.json", dict(failed_lod=1, attempts=[], last_passed=dict(
                  lod=0, triangles=4, node_triangles=totals)))
            raise ValueError("LOD1")

        self.invoke.side_effect = failed
        with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit):
            self.cli(".5", "--merge-static", "all", "--merge-by-prefix")
        self.assertFalse(list(self.root.glob("out.lod-failure*.json")))
        self.assertFalse(self.out.exists())
        self.assertIn("원본 파일이 변경", stderr.getvalue())

    def test_strict_ratios_and_thresholds(self):
        self.assertEqual(game.thresholds([1, .2], None), [480, 0])
        self.assertEqual(game.thresholds([1], None), [0])
        for ratios, pixels in [([], None), ([1, 0], None), ([.6, .1], None), ([1, float("nan")], None),
                               ([1, .3, .3], None), ([1, .4], [0]), ([1, .4], [200, 10]),
                               ([1, .4], [float("inf"), 0]), ([1, .7, .4], [100, 100, 0])]:
            with self.subTest(ratios=ratios, pixels=pixels), self.assertRaises(ValueError):
                game.thresholds(ratios, pixels)

    def test_default_names_sharing_and_portable_assets(self):
        sha = digest(self.source)
        self.cli("--godot")
        receipt = read(self.out / "manifest.json")
        row, = receipt["levels"]
        self.assertEqual((row["objects"], row["meshes"]), (4, 2))
        self.assertEqual(receipt["source_sha256"], sha)
        self.assertEqual(digest(self.source), sha)
        self.assertEqual(row["glb_sha256"], digest(self.out / row["glb"]))
        for name in game.GODOT_FILES:
            self.assertTrue((self.out / "Godot" / name).is_file())
        self.assertEqual((self.out / "Godot/MeshRecipe-Apache-2.0.txt").read_bytes(),
                         (Path(__file__).resolve().parents[1] / "LICENSE").read_bytes())
        with self.assertRaises(SystemExit):
            self.cli()
        self.assertEqual(self.invoke.call_count, 2)

    def test_staged_output_preserves_concurrent_result(self):
        with self.assertRaises(FileExistsError):
            with staged_output(self.out, ".test-") as stage:
                (stage/"mine").write_bytes(b"new")
                self.assertFalse(self.out.exists())
                self.out.mkdir()
                (self.out/"other").write_bytes(b"keep")
        self.assertEqual((self.out/"other").read_bytes(), b"keep")
        self.assertFalse((self.out/"mine").exists())
        self.assertFalse(stage.parent.exists())

    def test_mapped_texture_receipt_requires_unchanged_source_and_geometry(self):
        mapped = self.root/"mapped.glb"
        mapped.write_bytes(self.source.read_bytes())
        meta, blobs, slots, stats = game.inspect_source(self.source)
        expected = meta, slots, stats["triangles"]
        receipt = dict(passed=True, source_sha256=digest(self.source),target_sha256=digest(mapped),
                       limit=512,after=dict(rgba8_mip_bytes=1234))
        report = mapped.with_suffix(".maps.json")
        self.out.mkdir()
        for change in (dict(passed=False),dict(source_sha256="other"),dict(target_sha256="other"),dict(limit=256)):
            write(report,dict(receipt,**change),replace=True)
            with self.assertRaises(ValueError):
                game._mapped_textures(self.source,mapped,512,self.out,expected)
        write(report,receipt,replace=True)
        with self.assertRaises(ValueError):
            game._mapped_textures(self.source,mapped,512,self.out,(meta,slots,0))
        self.assertFalse((self.out/"maps.json").exists())
        self.assertEqual(game._mapped_textures(self.source,mapped,512,self.out,expected),(blobs,1234))
        self.assertEqual(read(self.out/"maps.json"),receipt)

    def test_game_prefix_merge_and_already_batched_input(self):
        self.source.write_bytes(prefix_fixture())
        self.imported_counts = {"Island": 2, "Drift": 2}
        original = digest(self.source)
        flags = ("--merge-static", "all", "--merge-by-prefix")
        self.cli(*flags)
        self.assertEqual(original, digest(self.source))
        level, = read(self.out / "manifest.json")["levels"]
        self.assertEqual(level["prefix_triangles"], self.imported_counts)
        self.assertEqual(level["objects"], 2)
        mapping = read(self.out / "LOD0/batch.json")["node_map"]
        self.assertEqual(set(mapping.values()), {"Island.Static", "Drift.Static"})
        # Reuse a separate GLB from optimize, which does not share translated meshes.
        source = self.root / "optimized.glb"
        game.mesh_batch.merge(self.source, source, set(), by_prefix=True)
        self.source, self.out = source, self.root / "second"
        self.cli(*flags)
        self.assertIn("skipped", read(self.out / "LOD0/batch.json"))
        row, = read(self.out / "manifest.json")["levels"]
        self.assertEqual(row["prefix_triangles"], self.imported_counts)

    def test_game_prefix_preserves_pivots_and_protected_nodes(self):
        self.source.write_bytes(prefix_fixture(("Boat.Port", "Boat.Deck", "Boat.Starboard", "Boat.Mast")))
        keep, groups = self.root / "keep.json", self.root / "groups.json"
        write(keep, ["Boat.Mast"])
        write(groups, {"Rudder": ["Boat.Port"]})
        self.imported_counts = {"Boat": 4}
        self.cli("--merge-static", keep, "--merge-by-prefix", "--groups", groups, "--pivots")
        self.assertEqual(set(read(self.out / "LOD0/batch.json")["kept"]), {"Boat.Port", "Boat.Mast"})
        level, = read(self.out / "manifest.json")["levels"]
        self.assertEqual(level["group_triangles"], {"Rudder": 1})
        self.assertEqual(level["prefix_triangles"], {"Boat": 4})
        self.assertEqual(level["body_triangles"], 3)

    def test_game_reserves_group_alias_before_merging(self):
        self.source.write_bytes(prefix_fixture(("Boat.Rudder", "Boat.Core", "Boat.Trim", "Boat.Deck")))
        groups = {"Boat.Static": {"nodes": ["Boat.Rudder"], "parent": "Boat"}, "Boat": ["Boat.Core"]}
        path = self.root / "groups.json"
        write(path, groups)
        self.imported_counts = {"Boat": 4}
        self.cli("--groups", path, "--pivots", "--merge-static", "all", "--merge-by-prefix")
        merged = self.out / "LOD0/model.glb"
        before, after = (group_inspect.inspect(p, groups, True) for p in (self.source, merged))
        self.assertEqual(after["issues"], [])
        self.assertEqual(after["body"]["triangles"], 0)
        for name in ("Boat", "Boat.Static"):
            self.assertEqual(after["groups"][name]["triangles"], before["groups"][name]["triangles"])

    def test_game_rejects_prefix_count_mismatch_even_if_total_matches(self):
        self.source.write_bytes(prefix_fixture())
        self.imported_counts = {"Island": 3, "Drift": 1}
        with self.assertRaises(SystemExit):
            self.cli("--merge-static", "all", "--merge-by-prefix")
        self.assertEqual(self.invoke.call_count, 2)
        self.assertFalse(self.out.exists())

    def test_game_keeps_ambiguous_panel_while_merging_unrelated_body_nodes(self):
        names = ("Tern.WingL.Hinge", "Tern.WingL.Panel", "Tern.Body", "Tern.Tail")
        self.source.write_bytes(prefix_fixture(names))
        groups = {"Left wing": dict(nodes=[names[0]], kind="hinge", axis="x")}
        path = self.root / "groups.json"
        write(path, groups)
        self.imported_counts = {"Tern": 4}
        self.cli("--groups", path, "--pivots", "--merge-static", "all", "--merge-by-prefix")
        folder = self.out / "LOD0"
        batch = read(folder / "batch.json")
        self.assertEqual(batch["kept"], list(names[:2]))
        self.assertEqual(batch["merged"], list(names[2:]))
        self.assertEqual(batch["node_map"][names[1]], names[1])
        before, after = (group_inspect.inspect(p, groups, True) for p in (self.source, folder / "model.glb"))
        self.assertEqual(after["issues"], [{"node": names[1], "reason": "explicit_group_conflict"}])
        self.assertEqual(after["body"], before["body"])
        self.assertEqual(after["groups"]["Left wing"], before["groups"]["Left wing"])
        self.assertEqual(after["groups"]["Tern"]["triangles"], 2)

    def test_auto_door_keeps_unassigned_children_separate(self):
        names = ("Door", "Door.Handle", "Door.Panel", "Hull.Body")
        self.source.write_bytes(prefix_fixture(names))
        self.imported_counts = {"Door": 2, "Hull": 1}
        self.cli("--pivots", "--merge-static", "all", "--merge-by-prefix")
        self.assertIn("skipped", read(self.out / "LOD0/batch.json"))
        manifest = read(self.out / "manifest.json")
        self.assertTrue(manifest["parts"]["automatic"])
        door, = manifest["parts"]["groups"]
        self.assertEqual(door["nodes"], ["Door"])
        report = group_inspect.inspect(self.out / "LOD0/model.glb", {"Door": ["Door"]}, True)
        self.assertEqual(report["groups"]["Door"]["nodes"], ["Door"])
        self.assertEqual(report["issues"], [dict(node=n, reason="explicit_group_conflict")
                                            for n in names[1:3]])
        self.assertEqual(report["body"]["triangles"], 2)

    def test_game_requires_merge_static_for_prefix_mode(self):
        with self.assertRaises(SystemExit):
            self.cli("--merge-by-prefix")
        self.invoke.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_protected_parts_and_blended_nodes(self):
        keep = self.root / "list.json"
        write(keep, ["Wheel"])
        self.cli("--merge-static", keep)
        report = read(self.out / "LOD0/batch.json")
        self.assertEqual(set(report["kept"]), {"Wheel", "Glass"})
        self.assertEqual(set(report["merged"]), {"Trim", "Deck"})

    def test_fbx_error_rolls_back_every_level(self):
        with self.assertRaises(SystemExit):
            self.cli("--fbx")
        self.assertFalse(self.out.exists())
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_preset_keeps_moving_names_and_collision_metadata(self):
        groups = self.root / "groups.json"
        write(groups, {"Wheel": ["Wheel"]})
        self.cli("--preset", "godot", "--merge-static", "all", "--groups", groups, "--colliders", "--pivots")
        manifest = read(self.out / "manifest.json")
        self.assertEqual(manifest["profiles"], {"godot":"godot.json"})
        profile = read(self.out / "godot.json")
        self.assertEqual(profile["levels"][0]["sha256"], manifest["levels"][0]["glb_sha256"])
        self.assertTrue((self.out / profile["physics"]).is_file())
        self.assertEqual(manifest["parts"]["groups"][0]["nodes"], ["Wheel"])
        self.assertEqual(len(manifest["parts"]["colliders"]), 2)
        self.assertIn("Wheel", read(self.out / "LOD0/batch.json")["kept"])

    def test_texture_settings_and_group_failures(self):
        for flags in [("--texture-limits", 128), ("--texture-limits", 512, 256),
                      ("--groups", self.source), ("--texture-limits", 512, "--texture-profile", "mobile")]:
            with self.subTest(flags=flags), self.assertRaises(SystemExit):
                self.cli(*flags)
        self.invoke.assert_not_called()

    def test_old_godot_receipt_rejected_before_publication(self):
        def stale(cmd, **kwargs):
            folder = Path(cmd[-1])
            folder.mkdir()
            write(folder / "quality.json", {"passed": True, "manifest_sha256": "0"*64})
            return game.subprocess.CompletedProcess(cmd, 0, stdout=b"")
        with patch.object(game.subprocess, "run", side_effect=stale), self.assertRaises(SystemExit):
            self.cli("--verify-godot", sys.executable)
        self.assertFalse(self.out.exists())

    def test_bad_groups_never_fall_back_to_automatic_merge(self):
        path = self.root / "groups.json"
        for text in ('null', '{}', '{"part":["Deck"],"part":["Wheel"]}'):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaises(SystemExit):
                self.cli("--groups", path, "--merge-static", "all", "--pivots")
            self.assertFalse(self.out.exists())
        self.invoke.assert_not_called()

    def test_incomplete_godot_evidence_is_not_published(self):
        def incomplete(cmd, **kwargs):
            folder = Path(cmd[-1])
            folder.mkdir()
            manifest = kwargs["cwd"] / "manifest.json"
            write(folder / "quality.json", dict(passed=flag, manifest_sha256=digest(manifest),
                                                source_sha256=digest(self.source)))
            return game.subprocess.CompletedProcess(cmd, 0, stdout=b"")
        for flag in ("false", True):
            with self.subTest(flag=flag), patch.object(game.subprocess, "run", side_effect=incomplete):
                with self.assertRaises(SystemExit):
                    self.cli("--verify-godot", sys.executable)
                self.assertFalse(self.out.exists())

    def test_visual_coverage_and_boundary_evidence(self):
        levels = [dict(glb_sha256="a", min_pixels=960), dict(glb_sha256="b", min_pixels=0)]
        hops = [{"from": i, "to": 1-i, "passed": True} for i in range(2)]
        camera = dict(passed=True, boundaries_passed=True, order=[0, 1, 0], samples=241, transitions=hops)
        views = [dict(view=i, lod=1, valid=True, passed=True) for i in range(3)]
        pairs = [{"from": 0, "to": 1, "diameter": 960, **row} for row in views]
        evidence = dict(camera=camera, views=views, switch_pairs=pairs, level_sha256=["a", "b"])
        self.assertTrue(game.visual_evidence(evidence, levels))
        for change in (dict(views=[views[0]] * 3), dict(level_sha256=["b", "a"]),
                       dict(switch_pairs=pairs[:-1]), dict(camera=dict(camera, samples=240)),
                       dict(camera=dict(camera, boundaries_passed=False)),
                       dict(camera=dict(camera, transitions=hops[::-1]))):
            self.assertFalse(game.visual_evidence({**evidence, **change}, levels))
        pairs[0]["diameter"] = 504
        self.assertFalse(game.visual_evidence(evidence, levels))

    def test_physics_requires_all_requested_stages_and_cleanup(self):
        parts = dict(groups=[dict(name="Wheel", nodes=["Hub"])], pivots_enabled=True,
                     colliders_enabled=True, colliders=[{}, {}])
        manifest = dict(parts=parts, levels=[dict(glb_sha256="a", objects=4)])
        evidence = dict(lod0_sha256="a", mesh_count=4, crowd_cleanup=True, collider_count=2,
                        pivots=[dict(name="Wheel", meshes=1)], pivot_count=1,
                        physics_hits=dict(rest=2, rotated=2, restored=2))
        self.assertTrue(game.physics_evidence(evidence, manifest))
        for change in (dict(physics_hits=dict(rest=2)), dict(crowd_cleanup=False),
                       dict(pivot_count=0), dict(lod0_sha256="b"), dict(collider_count=1)):
            self.assertFalse(game.physics_evidence({**evidence, **change}, manifest))
        parts["pivots_enabled"] = False
        evidence.update(physics_hits=dict(rest=2), pivots=[], pivot_count=0)
        self.assertTrue(game.physics_evidence(evidence, manifest))

    def test_profile_requires_matching_fbx_receipt(self):
        with self.assertRaises(SystemExit):
            self.cli("--preset", "unity")
        self.assertEqual(self.invoke.call_args.args[1].name, "game_fbx.py")
        self.assertFalse(self.out.exists())

    def test_bad_protected_names_stop_before_blender(self):
        keep = self.root / "list.json"
        write(keep, ["A typo"])
        with self.assertRaises(SystemExit):
            self.cli("--merge-static", keep)
        self.invoke.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_corrupted_glb_not_published(self):
        def corrupt(*args):
            self.worker(*args)
            if args[-1].name == "check.log":
                (args[-2] / "package/LOD0/model.glb").write_bytes(b"damaged")
        self.invoke.side_effect = corrupt
        with self.assertRaises(SystemExit):
            self.cli()
        self.assertFalse(self.out.exists())
