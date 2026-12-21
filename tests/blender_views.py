# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P tests/blender_views.py"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
from records import digest, read, write
import review
from silhouette import png
import surface
import surface_blender


def candidate(folder, shift, plan, pinned):
    folder.mkdir()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    group = bpy.data.collections.new("Garden")
    bpy.context.scene.collection.children.link(group)
    child = bpy.data.collections.new("Leaves")
    group.children.link(child)
    for x, name in [(-1, "Bloom.Left"), (1, "Bloom.Right")]:
        bpy.ops.mesh.primitive_cube_add(size=1, location=(x + shift, 0, 0))
        obj = bpy.context.object
        obj.name = name
        child.objects.link(obj)
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, -4, 0))
    bpy.context.object.name = "Cover"
    # A mesh visible outside the requested collection should not enter it through a hidden branch.
    hidden = bpy.data.collections.new("Hidden")
    group.children.link(hidden)
    hidden.hide_render = True
    hidden.objects.link(bpy.context.object)
    blend = folder / "model.blend"
    glb = folder / "model.glb"
    config = folder / "config.json"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend))
    scene = review.snapshot()
    bounds = review.audit(scene)["bounds"]
    bpy.ops.export_scene.gltf(filepath=str(glb), use_active_scene=True)
    write(config, dict(blend=str(blend), cameras=pinned, bounds=[bounds]))
    hashes = [digest(p) for p in (glb, blend)]
    with patch.object(sys, "argv", ["blender", "--", str(glb), str(plan), str(folder), str(config)]):
        surface_blender.worker()
    item = read(folder / "measurements.json")
    assert [item["glb_sha256"], item["blend_sha256"]] == hashes == [digest(p) for p in (glb, blend)]
    assert item["objects"] == 3 and item["rows"][0]["status"] == "unresolved", item
    assert "Cover" in item["rows"][0]["note"], item
    left, right, context = item["views"]
    assert left["meshes"] == right["meshes"] == ["Bloom.Left", "Bloom.Right"]
    assert left["camera"] == right["camera"] == context["camera"]
    assert left["camera"]["center_mm"] == [0, 0, 0]
    assert abs(left["camera"]["span_mm"] - 3300) < .01
    assert left["clipping_risk"] == bool(shift)
    assert png(folder / "01.png", alpha_only=True) == png(folder / "02.png", alpha_only=True)
    for name, covered in (("01.png", False), ("03.png", True)):
        w, h, _, alpha = png(folder / name, alpha_only=True)
        assert any(alpha) and bool(alpha[(h // 2) * w + w // 2]) == covered
    return [v["camera"] for v in item["views"]]


if __name__ == "__main__":
    assert bpy.app.background
    surface.SIZE = 128
    with TemporaryDirectory() as root:
        root = Path(root).resolve()
        plan = root / "checks.json"
        eye = [0, -1, 0]
        write(plan, dict(views=[
            dict(name="prefix", prefix="Bloom.", eye=eye, hide_others=True),
            dict(name="nested", collection="Garden", eye=eye, hide_others=True),
            dict(name="context", prefix="Bloom.", eye=eye)],
            checks=[dict(name="occluded", kind="depth", rim="Bloom.Left", floor="Bloom.Right",
                         direction=[0, 1, 0], points_mm=[[-800, -6000, 0], [800, -6000, 0]],
                         range_mm=[0, 100])]))
        base = candidate(root / "base", 0, plan, None)
        assert candidate(root / "refined", .25, plan, base) == base
    print("Group views passed")
