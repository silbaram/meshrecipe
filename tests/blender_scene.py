# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run with blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P tests/blender_scene.py."""
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import mesh_batch
from records import read, write
import scene_blender as worker
import scene_review
from silhouette import png


def triangle(points):
    attrs = dict(POSITION=b"".join(struct.pack("<3f", *p) for p in points),
                 NORMAL=struct.pack("<3f", 0, 0, 1) * 3)
    return [(None, attrs, [0, 1, 2])]


def test_scene(root):
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[])], nodes=[], meshes=[])
    # Faces intersect near x=-0.5. The right half contains parts of both faces with no intersection.
    parts = {"Shelf": triangle([(-5, -5, 0), (5, -5, 0), (0, 5, 0)]),
             "Blade": triangle([(-5, -5, -5), (5, -5, 5), (0, 5, 1)])}
    # A collapsed face on top of Shelf cannot close a real two-metre gap.
    parts["Collapsed"] = triangle([(0, 0, 0)] * 3)
    parts["Distant"] = triangle([(-5, -5, 2), (5, -5, 2), (0, 5, 2)]) + parts["Collapsed"]
    parts["Threshold"] = triangle([(-5, -5, .1), (5, -5, .1), (0, 5, .1)])
    with (root/"test.glb").open("xb") as stream:
        mesh_batch._write(stream, doc, [], parts, set(parts))
    write(root/"groups.json", dict(Arm=dict(nodes=["Shelf"], center=[0, 0, 0], axis="Y"),
                                   Tip=dict(nodes=["Blade"], center=[1, 0, 0], axis="-Z", parent="Arm")))
    models = dict(a=dict(glb="test.glb", groups="groups.json"), b=dict(glb="test.glb", translation_m=[0, 0, 2]))
    cross = dict(a="a:Shelf", b="a:Blade", tolerance_m=0)
    parallel = dict(a="a:Shelf", b="b:Shelf", tolerance_m=2.01)
    checks = [cross, dict(cross, allow_overlap=True, region_m=dict(min=[-1]*3, max=[1]*3)),
              dict(cross, region_m=dict(min=[1, -2, -2], max=[3, 1, 4])),
              dict(cross, region_m=dict(min=[6]*3, max=[8]*3)), parallel, dict(parallel, tolerance_m=1.99)]
    poses = dict(up={"a:Tip": -60}, down={"a:Tip": 60}, reset={"a:Tip": 0})
    metadata = dict(up=dict(progress=.5, angle_source="game", vertex_deformation_applied=True),
                    reset=dict(progress=.5, angle_source="control", vertex_deformation_applied=False))
    write(root/"request.json", dict(models=models, contacts=checks, poses=poses, pose_metadata=metadata))
    scratch = root/"private"
    scratch.mkdir()
    plan, _ = scene_review.prepare(root/"request.json", scratch)
    assert plan["pose_metadata"] == metadata
    assert plan["poses"]["up"] == {"a:Tip": -60}
    objects = worker.load(plan["models"], scratch)
    original = worker.measure(objects, plan, "original")
    rows = original["contacts"]
    assert [r["status"] for r in rows] == ["overlap", "overlap", "gap", "indeterminate", "near", "gap"], rows
    assert [r["decision"] for r in rows[:2]] == ["review", "allowed_overlap"]
    assert rows[1]["overlap_pairs"] == 1 and len(original["group_overlaps"]) == 1
    assert rows[3]["gap_estimate_m"] is None and rows[4]["gap_estimate_m"] == 2
    for opts in ({}, dict(region_m=dict(min=[-8]*3, max=[8]*3))):
        test = dict(a="a:Shelf", b="a:Distant", tolerance_m=.1, **opts)
        assert worker.contact(objects, test)["gap_estimate_m"] == 2
        assert worker.contact(objects, dict(test, b="a:Collapsed"))["status"] == "indeterminate"
        test["b"] = "a:Threshold"
        assert worker.contact(objects, test)["status"] == "near"
        assert worker.contact(objects, dict(test, tolerance_m=.09999))["status"] == "gap"
    up, down, reset = [worker.measure(objects, plan, pose) for pose in poses]
    without_labels = {k: v for k, v in plan.items() if k != "pose_metadata"}
    assert up == worker.measure(objects, without_labels, "up")
    assert up["group_bounds_m"] != down["group_bounds_m"]
    assert original["group_bounds_m"] == reset["group_bounds_m"]
    assert original["contacts"] == reset["contacts"]
    config = scratch / "plan.json"
    write(config, dict(plan, size=96))
    worker.main(config, root)
    result = read(scratch/"result.json")
    assert result["results"] == [original, up, down, reset]
    for view in ("side", "top"):
        frames = [png(root/f"{i:02d}-{view}.png", alpha_only=True)[-1] for i in range(4)]
        assert all(map(any, frames)) and frames[0] == frames[-1], (view, list(map(sum, frames)))
        assert frames[0] != frames[1], view
    # Child rotation about [1,0,0], followed by parent Y rotation and a placed model.
    plan["models"]["a"].update(scale=2, rotation_deg=[0, 0, -180], translation_m=[-28, -25.6, 0])
    matrix = worker.transforms(plan["models"], {"a:Tip": -90, "a:Arm": 90})["a:Blade"]
    assert (matrix @ Vector((2, 0, 0)) - Vector((-28, -27.6, -2))).length < 1e-5
    assert (matrix @ Vector((1, 0, 0)) - Vector((-28, -25.6, -2))).length < 1e-5
    assert read(root/"request.json")["poses"] == poses


if __name__ == "__main__":
    assert bpy.app.background
    with TemporaryDirectory(prefix="scene-{sample}-") as dirname:
        test_scene(Path(dirname))
    print("Scene GLB placement, clipped contacts and pivot checks passed.")
