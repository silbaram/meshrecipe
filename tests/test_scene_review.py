"""Scene plan, input pinning and publication tests without Blender or external models."""
from argparse import ArgumentParser
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
from records import digest, read, write
import scene_review
from test_game_parts import fixture
from test_silhouette import write_png


class SceneReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.src = self.root / "source.glb"
        fixture(self.src, {"A": [(0, 1)]*3, "B": [(1, 2)]*3})
        self.hints = {"Wing": dict(nodes=["B"], center=[0, 1, 0], axis="-Z", parent="Body"),
                      "Body": ["A"]}
        write(self.root / "groups.json", self.hints)
        self.models = dict(left=dict(glb=self.src.name, groups="groups.json"),
                           right=dict(glb=self.src.name, rotation_deg=[0, 0, -180], translation_m=[1, 2, 3]))
        self.pair = dict(a="left:A", b="right:A", tolerance_m=.01,
                         region_m=dict(min=[-1]*3, max=[1]*3), allow_overlap=True)
        self.spec = dict(models=self.models, contacts=[self.pair], poses={"접기": {"left:Wing": -66}})
        parser = ArgumentParser()
        scene_review.arguments(parser.add_subparsers())
        self.args = parser.parse_args(["scene", "--spec", str(self.root/"scene.json"),
                                      "--out", str(self.root/"result")])

    def prepare(self, spec):
        write(self.args.spec, spec, replace=True)
        with TemporaryDirectory() as temp:
            return scene_review.prepare(self.args.spec, Path(temp))[0]

    def test_namespace_parent_order_and_manifest_binding(self):
        plan = self.prepare(self.spec)
        self.assertEqual(plan["views"], ["side", "top"])
        self.assertEqual(list(plan["poses"]), ["original", "접기"])
        body, wing = plan["models"]["left"]["resolved_groups"]
        self.assertEqual(body["name"], wing["parent"])
        self.assertEqual(wing["axis"], [0, 0, -1])
        parts = dict(pivots_enabled=True, groups=[body, wing])
        manifest = self.root/"manifest.json"
        self.models["left"] = dict(glb=self.src.name, pivots=manifest.name)
        write(manifest, dict(source_sha256="0"*64, parts=parts))
        with self.assertRaises(ValueError):
            self.prepare(self.spec)
        write(manifest, dict(source_sha256=digest(self.src), parts=parts), replace=True)
        self.assertEqual(self.prepare(self.spec)["models"]["left"]["resolved_groups"], [body, wing])
        self.assertEqual(self.prepare(dict(models=self.models))["views"], ["angle"])

    def test_reject_invalid_or_ambiguous_specs_before_render(self):
        bad = [dict(models={}), dict(views=["../angle"]), dict(views=["side", "side"]),
               dict(poses={"original": {"left:Wing": 0}}), dict(poses={"up": {"right:Wing": 2}}),
               dict(poses={"bad": {"left:Wing": False}}), dict(unknown={})]
        for change in (dict(a="right:A"), dict(a="A"), dict(tolerance_m=-1), dict(allow_overlap="yes"),
                       dict(region_m=dict(min=[0]*3, max=[0]*3)), dict(tolerance_m=float("inf"))):
            bad.append(dict(contacts=[dict(self.pair, **change)]))
        for change in (dict(scale=0), dict(translation_m=[0, 1, True]), dict(rotation_deg=[1, 2]),
                       dict(scale=True), dict(pivots="groups.json")):
            bad.append(dict(models=dict(self.models, left=dict(self.models["left"], **change))))
        for change in bad:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.prepare(dict(self.spec, **change))
        self.args.spec.write_text('{"models":{},"models":{}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "중복"):
            scene_review.prepare(self.args.spec, self.root / "scratch")

    def test_conflicting_inputs_rejected_before_reading_sidecars(self):
        self.models["left"]["pivots"] = "missing.json"
        with self.assertRaisesRegex(ValueError, "groups.*pivots"):
            self.prepare(self.spec)

    def test_pose_metadata_checked_before_render(self):
        for meta in [[], None, {"unknown": {"progress": .5}}, {"접기": {}},
                     {"접기": {"unsupported": 1}}, {"접기": {"progress": False}},
                     {"접기": {"progress": -.01}}, {"접기": {"progress": 1.1}},
                     {"접기": {"angle_source": " "}}, {"접기": {"angle_source": 1}},
                     {"접기": {"vertex_deformation_applied": 1}}, {"접기": {"vertex_deformation_applied": None}}]:
            with self.subTest(meta=meta), self.assertRaises(ValueError):
                self.prepare(dict(self.spec, pose_metadata=meta))
        meta = {"original": dict(progress=1), "접기": dict(progress=0)}
        self.assertEqual(self.prepare(dict(self.spec, pose_metadata=meta))["pose_metadata"], meta)

    def test_game_progress_never_drives_pose_angles(self):
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.object(scene_review, "SIZE", 2))
        poses = dict(half_angle={"left:Wing": -33}, game_half={"left:Wing": -41.25})
        metadata = dict(half_angle=dict(angle_source="half <angle>|", vertex_deformation_applied=False),
                        game_half=dict(progress=.5, angle_source="game", vertex_deformation_applied=True))
        write(self.args.spec, dict(models=self.models, poses=poses, pose_metadata=metadata, views=["side"]))

        def invoke(exe, script, args, root, log):
            config, stage = args
            plan = read(config)
            self.assertEqual(plan["poses"], {"original": {}, **poses})
            rows = []
            for i, name in enumerate(plan["poses"]):
                rows.append(dict(name=name, contacts=[], group_overlaps=[]))
                write_png(stage / f"{i:02d}-side.png", (2, 2), lambda *_: bytes([1, 2, 3, 255]))
            write(root / "result.json", dict(plan_sha256=digest(config), results=rows))

        scene_review.run(self.args, lambda: "blender", invoke)
        data = read(self.args.out / "scene.json")
        self.assertEqual(data["pose_metadata"], metadata)
        self.assertEqual(data["results"][2]["pose_metadata"], metadata["game_half"])
        self.assertNotIn("progress", data["results"][1]["pose_metadata"])
        self.assertEqual(data["poses"]["game_half"]["left:Wing"], -41.25)
        report = (self.args.out / "report.md").read_text(encoding="utf-8")
        self.assertEqual(report.count("진행률 50%"), 1)
        self.assertIn("게임 정점 변형 미적용", report)
        self.assertIn("각도 출처 game · 게임 정점 변형 적용", report)
        self.assertIn("half &#60;angle&#62;&#124;", report)
        self.assertIn("지정한 회전각만 적용", report)
        self.assertNotIn("<angle>", report)

    def test_atomic_output_no_source_glbs_no_overwrite(self):
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.object(scene_review, "SIZE", 2))
        write(self.args.spec, dict(models=self.models))

        def invoke(exe, script, args, root, log):
            config, stage = args
            self.assertEqual(digest(root / "0.glb"), digest(self.src))
            self.assertNotEqual(self.src.resolve(), root / "0.glb")
            row = dict(name="original", contacts=[], group_overlaps=[])
            write(root / "result.json", dict(plan_sha256=digest(config), results=[row]))
            if problem == "missing":
                return
            write_png(stage / "00-angle.png", (2, 2), lambda *_: bytes([1, 2, 3, 255]))
            if problem == "changed":
                self.args.spec.write_text("{}", encoding="utf-8")

        for problem in ("missing", "changed"):
            with self.assertRaises((ValueError, OSError)):
                scene_review.run(self.args, lambda: "blender", invoke)
            self.assertFalse(self.args.out.exists())
        problem = None
        write(self.args.spec, dict(models=self.models), replace=True)
        scene_review.run(self.args, lambda: "blender", invoke)
        self.assertEqual({p.name for p in self.args.out.iterdir()}, {"scene.json", "report.md", "00-angle.png"})
        self.assertEqual(read(self.args.out / "scene.json")["models"]["left"]["glb_sha256"], digest(self.src))
        with self.assertRaises(FileExistsError):
            scene_review.run(self.args, lambda: "blender", invoke)


if __name__ == "__main__":
    unittest.main()
