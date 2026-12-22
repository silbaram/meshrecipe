# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end anchor selection and inheritance. Run with Python, Blender on PATH or BLENDER_EXE."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from test_silhouette import write_png
from records import SCRIPTS, digest, read, result, verify_anchors
import library

BASE = """
import bpy,sys
bpy.ops.wm.read_factory_settings(use_empty=True)
if SOURCE:
    assert 'FINISHED' in bpy.ops.import_scene.gltf(filepath=SOURCE)
else:
    bpy.ops.mesh.primitive_cube_add(size=800)
    bpy.context.object.data.materials.append(bpy.data.materials.new('Bronze'))
units = bpy.context.scene.unit_settings
units.system, units.scale_length = 'METRIC', SCALE
def empty(name, position, parent=None):
    obj = bpy.data.objects.new(name,None)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    obj.location = tuple(x/SCALE for x in position)
    return obj
origin = empty("Boat.Waterline", (-22,-5,0))
empty("Boat.Stern", (-1.62,0,0), origin)
empty("Unselected", (10,2,3))
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index('--out')+1])
"""
REFINE = """
import bpy,sys
bpy.ops.wm.open_mainfile(filepath=sys.argv[sys.argv.index('--base')+1])
bpy.data.objects["Boat.Stern"].location.x -= .50/bpy.context.scene.unit_settings.scale_length
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index('--out')+1])
"""


def check(root, source=None):
    path = root / "anchor-job"

    def command(action, *rest):
        args = [sys.executable, "-B", str(SCRIPTS / "job.py"), action, "--job", str(path), *rest]
        subprocess.run(args, check=True)

    ref = root / "anchor-test.png"
    write_png(ref, (4, 4), lambda x, y: bytes((10, 20, 30, 255)))
    command("start", "--route", "simple", "--reference", str(ref),
            "--fresh", "--no-library", "--reason", "anchor regression")
    script = f"SOURCE={str(source.resolve()) if source else None!r}\nSCALE={1 if source else .001}\n" + BASE
    for stage, filename, body in (("base","base.py",script), ("refined","refine.py",REFINE)):
        folder = path / stage
        (folder / filename).write_text(body, encoding="utf-8")
        (folder / "handoff.md").write_text("Measure only the named Empties.", encoding="utf-8")
        flags = ["--anchor", "Boat.Waterline", "--anchor", "Boat.Stern"] if stage == "base" else []
        command("run", "--stage", stage, "--executed-as", "local", "--size", "192", *flags)
        version, _, audit = result(path, stage)
        data = read(version / "review/anchors.json")
        assert data["glb_sha256"] == digest(version / "review/model.glb")
        manifest = version / "review/anchor-pair.json"
        pair = verify_anchors(manifest)
        assert read(folder / "result.json")["hashes"]["review/anchor-pair.json"] == digest(manifest)
        if stage == "base":
            base_pair = pair
            base_anchors = version / "review/anchors.json"
        else:
            assert pair["version"] != base_pair["version"]
            print("Same GLB after moving the anchor:", data["glb_sha256"] == base_pair["hashes"]["model.glb"])
            try:
                verify_anchors(manifest, anchors=base_anchors)
            except ValueError as err:
                assert "anchors.json" in str(err), err
            else:
                raise AssertionError("An older anchor file passed with the selected release manifest")
        pos = data["positions"]
        assert set(pos) == {"Boat.Waterline","Boat.Stern"}
        assert all(m["name"] not in pos for m in audit["source"]["meshes"])
        for n, x in (("Boat.Waterline", -22), ("Boat.Stern", -23.62 if stage == "base" else -24.12)):
            assert max(abs(a-b) for a,b in zip(pos[n], [x,0,5])) < 1e-5, pos
        print(stage, json.dumps(pos))
    command("finish", "--choose", "refined", "--why", "regression fixture", "--visual", "anchor-only change",
            "--limits", "synthetic empty locations", "--no-library", "--no-suggest",
            "--accept-warning", "source geometry kept for anchor test")
    assert read(path / "final/anchors.json") == data
    assert digest(path / "final/model.glb") == data["glb_sha256"]
    assert verify_anchors(path / "final/anchor-pair.json", version=pair["version"]) == pair
    catalog = root / "library"
    item = library.register(catalog, path)
    receipt = library.read_entry(catalog, item)
    assert receipt["hashes"]["anchors.json"] == digest(path / "final/anchors.json")
    assert read(library.item_dir(catalog, item) / "anchors.json") == data
    assert receipt["hashes"]["anchor-pair.json"] == digest(path / "final/anchor-pair.json")
    assert verify_anchors(library.item_dir(catalog, item) / "anchor-pair.json", version=pair["version"]) == pair
    print("Anchor export, final receipt and library registration passed")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path)
    p.add_argument("--source", type=Path, help="Optional static MeshRecipe GLB")
    args = p.parse_args()
    if args.out:
        args.out.mkdir()
        check(args.out, args.source)
    else:
        with TemporaryDirectory() as tmp:
            check(Path(tmp), args.source)
