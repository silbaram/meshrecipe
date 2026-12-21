# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional Blender integration. Run python -B tests/blender_parts.py [--blender PATH]."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"
sys.path.insert(0, str(SCRIPTS))
from job import blender_exe


PART = """import bpy

def build(width, bolt_count):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(2, 0, 0))
    body = bpy.context.object
    body.name, body.dimensions = "Body", (width, 10, 6)
    for i in range(bolt_count):
        bpy.ops.mesh.primitive_cube_add(size=2, location=(2 + i*4, 0, 4.1))
        bpy.context.object.name = f"Bolt_{i}"
"""
SPEC = {
    "mount": {"unit": "mm", "origin": [2, 0, 0], "axis": "Z"},
    "parameters": {"width": {"type": "number", "default": 20, "min": 16, "max": 28},
                   "bolt_count": {"type": "integer", "default": 1, "min": 1, "max": 2}},
    "checks": {"size_mm": [20, 10, 8.1], "size_params": {"0": "width"}, "tolerance_mm": .01,
               "counts": {"Bolt_": "bolt_count"},
               "contacts": [{"a": "Body", "b": "Bolt_0", "tolerance": .12}]},
}


def run(root, blender):
    def package(folder, body=PART, spec=SPEC):
        path = root / folder
        path.mkdir()
        (path / "part.py").write_text(body, encoding="utf-8")
        (path / "manifest.json").write_text(json.dumps(spec), encoding="utf-8")
        return dict(path=str(path), name=folder)

    def invoke(script, *args, failure=False):
        command = [blender, "-b", "--factory-startup", "--disable-autoexec",
                   "--python-exit-code", "1", "-P", script, "--", *args]
        result = subprocess.run(command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert bool(result.returncode) == failure, result.stdout.decode("utf-8", "replace")

    def sample(name, instances, error=None):
        recipe = root / (name + ".json")
        out = root / name
        recipe.write_text(json.dumps({"instances": instances}), encoding="utf-8")
        args = (SCRIPTS / "part_worker.py", "--recipe", recipe, "--out", out)
        invoke(*args, failure=bool(error))
        report = json.loads((out / "audit.json").read_text(encoding="utf-8"))
        assert report["passed"] == (not error), report
        if error:
            assert error in report["error"], report
        else:
            files = {n: (out / n).read_bytes() for n in ("audit.json", "model.blend", "model.glb", "angle.png")}
            assert all(files.values()) and files["angle.png"].startswith(b"\x89PNG")
            invoke(*args, failure=True)
            assert all((out / n).read_bytes() == value for n, value in files.items())
        return report

    left = package("Left")
    right = dict(left, name="Right", location=[50, 0, 0], rotation=[0, 0, 90])
    altered = dict(left, name="Altered", location=[-50, 0, 0], params={"width": 26, "bolt_count": 2})
    report = sample("assembly", [left, right, altered])
    a, b, c = report["instances"]
    assert a["signature"] == b["signature"] != c["signature"]
    sample("wrong_signature", [dict(left, expected_signature=c["signature"])], "verified signature")
    assert c["counts"] == {"Bolt_": 2} and c["size_mm"][0] == 26
    assert abs(b["world_bbox_mm"][0][0] - 45) < .001 and abs(b["world_bbox_mm"][1][1] - 10) < .001
    assert report["locks"]["passed"] and report["locks"]["checked"] == 7
    assert report["reimport"]["passed"] and report["reimport"]["geometry_checked_parts"] == 7
    assert abs(report["reimport"]["bounds"]["max"][0] - .055) < 1e-6
    assert len(report["contacts"]) == 3 and all(p["status"] == "near" for p in report["contacts"])

    # Reopen the actual editable file, inspect parenting, then insert via the library API.
    separated = package("Separated", spec=dict(SPEC, checks={
        "contacts": [{"a": "Body", "b": "Bolt_0", "tolerance": .05}]}))
    script = root / "inspect_model.py"
    script.write_text(f"""import bpy, sys
sys.path.insert(0, {str(SCRIPTS)!r})
from part_worker import instantiate
bpy.ops.wm.open_mainfile(filepath={str(root / "assembly/model.blend")!r}, use_scripts=False)
assert abs(bpy.context.scene.unit_settings.scale_length - .001) < 1e-8
assert bpy.data.objects['Left__Body'].parent == bpy.data.objects['Left']
assert bpy.data.objects['Right__Body'].users_collection == (bpy.data.collections['Right'],)
entry = instantiate({dict(left, name='Extra', location=[100, 0, 0])!r})
assert entry['signature'] == {a['signature']!r} and len(bpy.data.objects) == 13
bpy.context.scene.unit_settings.scale_length = 1
try:
    instantiate({dict(left, name='WrongScale')!r})
except ValueError as exc:
    assert "millimetre" in str(exc)
else:
    raise AssertionError("Accepted a metre-scale scene")
assert len(bpy.data.objects) == 13
bpy.context.scene.unit_settings.scale_length = .001
assert entry['contacts'][0]['status'] == "near"
try:
    instantiate({separated!r})
except ValueError as exc:
    assert "separated contact" in str(exc)
else:
    raise AssertionError("Accepted separated surfaces during insertion")
""", encoding="utf-8")
    invoke(script)

    tamper = package("Tamper", PART + "    bpy.data.objects['Left__Body'].location.x += 1\n")
    report = sample("tamper_test", [left, tamper], "locked")
    assert report["locks"]["changed"][0]["name"] == "Left__Body"
    sample("invalid", [dict(left, params={"width": 40})], "Invalid parameter")
    sample("noninteger", [dict(left, params={"bolt_count": True})], "Invalid parameter")
    sample("missing", [package("Empty", "def build(**kw): pass\n")], "visible")
    sample("open", [package("Plane", "import bpy\ndef build(**kw): bpy.ops.mesh.primitive_plane_add()\n")],
           "non-manifold")
    duplicate = package("Duplicate", PART + "    bpy.ops.object.duplicate()\n")
    sample("duplicate_test", [duplicate], "Duplicate surface")
    # Same outward normal, coplanar top faces with different boundaries and tessellation.
    contained = package("Contained", PART.replace("4.1", "2"))
    sample("contained_test", [contained], "Duplicate surface")
    partial = package("Partial", PART.replace("2 + i*4, 0, 4.1", "12.5, 0, 2"))
    sample("partial_test", [partial], "Duplicate surface")
    # Contact at x=12: opposite sides coincide and coplanar top faces only share an edge.
    touching = package("Touching", PART.replace("2 + i*4, 0, 4.1", "13, 0, 2"), dict(SPEC, checks={}))
    sample("touching_test", [touching])
    sample("wrong_width", [package("Size", PART.replace("(width, 10", "(width+1, 10"))], "size_mm")
    sample("wrong_count", [package("Count", PART.replace("Bolt_", "Screw_"))], "expected 1")
    print("Part tests passed: placement, bounds, signature, contacts, GLB, locks and invalid inputs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path)
    parser.add_argument("scratch_dir", nargs="?", type=Path)
    args = parser.parse_args()
    if args.scratch_dir:
        args.scratch_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="parts-", dir=args.scratch_dir) as directory:
        run(Path(directory).resolve(), args.blender or blender_exe())
