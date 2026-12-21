# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Background tests for the editable part starter. Supply -- <new scratch directory>."""
import json
from pathlib import Path
import runpy
import shutil
import sys

import bpy


ROOT = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "meshrecipe" / "scripts"


def cube(name, x):
    bpy.ops.mesh.primitive_cube_add(location=(x, 0, 0))
    obj = bpy.context.object
    obj.name = name
    return obj


def panel_state():
    bpy.context.view_layer.update()
    panel = bpy.context.scene.objects["Panel"].evaluated_get(bpy.context.evaluated_depsgraph_get())
    return len(panel.data.polygons), tuple(panel.matrix_world.translation)


def fixture(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.file_preview_type = "NONE"
    scene = bpy.context.scene
    panel = cube("Panel", 0)
    cutter = cube("Cutter", 1)
    cutter.scale = (1, 0.25, 0.25)
    tools = bpy.data.collections.new("Tools")
    nested = bpy.data.collections.new("Nested")
    scene.collection.children.link(tools)
    tools.children.link(nested)
    nested.objects.link(cutter)
    scene.collection.objects.unlink(cutter)
    cut = panel.modifiers.new("Cut", "BOOLEAN")
    cut.operation = "DIFFERENCE"
    cut.operand_type = "COLLECTION"
    cut.collection = tools
    parent = cube("Mount", 3)
    panel.parent = cutter.parent = parent
    direct = cube("Direct", 4)
    direct.modifiers.new("Cut", "BOOLEAN").object = cutter
    cube("Hidden", 9).hide_render = True
    other = bpy.data.scenes.new("Other")
    extra = cube("Spare", 10)
    other.collection.objects.link(extra)
    scene.collection.objects.unlink(extra)
    expected = panel_state()
    assert expected[0] > 6 and expected[1] == (3, 0, 0), expected
    assert "FINISHED" in bpy.ops.wm.save_as_mainfile(filepath=str(path))
    return expected


def reuse(work, name, parts, missing=None):
    out = work / (name + ".blend")
    (work / "reuse" / "parts.json").write_text(json.dumps(parts), encoding="utf-8")
    sys.argv = ["blender", "--", "--out", str(out)]
    try:
        runpy.run_path(str(work / "base.py"), run_name="__main__")
    except ValueError as exc:
        assert missing and missing in str(exc), exc
        assert not out.exists()
        return
    assert not missing, f"Accepted {name} without {missing}"
    assert "FINISHED" in bpy.ops.wm.open_mainfile(filepath=str(out), load_ui=False, use_scripts=False)


if __name__ == "__main__":
    assert bpy.app.background
    work = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    work.mkdir()
    (work / "reuse").mkdir()
    shutil.copyfile(ROOT / "reuse_base.py", work / "base.py")
    expected = fixture(work / "reuse" / "model.blend")
    reuse(work, "unknown", ["Missing"], "Missing")
    reuse(work, "parent", ["Cutter"], "Mount")
    reuse(work, "direct", ["Direct"], "Cutter")
    reuse(work, "indirect", ["Panel", "Mount"], "Cutter")
    parts = ["Panel", "Mount", "Cutter"]
    reuse(work, "parts", parts)
    assert set(bpy.data.objects.keys()) == set(parts)
    assert panel_state() == expected
    reuse(work, "whole", [])
    assert set(bpy.data.objects.keys()) == set(parts + ["Hidden", "Direct", "Spare"])
    assert panel_state() == expected
    bpy.data.objects["Cutter"].hide_render = True
    bpy.ops.wm.save_as_mainfile(filepath=str(work / "reuse" / "model.blend"))
    reuse(work, "hidden-cutter", ["Panel", "Mount"])
    assert set(bpy.data.objects.keys()) == set(parts)
    assert bpy.data.objects["Cutter"].hide_render and panel_state() == expected
    print("Part reuse tests passed")
