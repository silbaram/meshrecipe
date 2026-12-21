# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender background GLB material test. Supply -- <new scratch directory>."""
import json
from pathlib import Path
import struct
import sys

import bpy

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "meshrecipe" / "scripts"
sys.path.insert(0, str(ROOT))
import review


# Linear RGBA, metallic and roughness. Leave the other source at Blender defaults.
MATERIALS = {
    "Shell": ((0.18, 0.31, 0.12, 1.0), 0.65, 0.32),
    "Viewport": ((0.24, 0.57, 0.82, 0.42), 0.07, 0.21),
    "Principled": ((0.92, 0.34, 0.13, 0.26), 0.18, 0.41),
    "Invisible": ((0.42, 0.12, 0.84, 0.0), 0.24, 0.67),
}


def check_unsupported_outputs():
    for slot, shader in (("Volume", "ShaderNodeVolumePrincipled"), ("Displacement", "ShaderNodeDisplacement")):
        mat = bpy.data.materials.new(slot)
        tree = mat.node_tree
        tree.links.new(tree.nodes.new(shader).outputs[0], tree.get_output_node("ALL").inputs[slot])
        try:
            review.material_blender.describe(mat)
        except ValueError as exc:
            assert slot in str(exc)
        else:
            raise AssertionError(f"Unsupported {slot} silently dropped")


def make_fixture(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mats = {}
    for name, (rgba, metallic, roughness) in MATERIALS.items():
        mat = mats[name] = bpy.data.materials.new(name)
        if name in {"Shell", "Viewport"}:
            mat.diffuse_color, mat.metallic, mat.roughness = rgba, metallic, roughness
        else:
            inputs = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs
            inputs["Base Color"].default_value = (*rgba[:3], 1.0)
            inputs["Alpha"].default_value = rgba[3]
            inputs["Metallic"].default_value = metallic
            inputs["Roughness"].default_value = roughness

    # Check independent transmission, IOR, culling, and HDR emission on opaque paint.
    shell = mats["Shell"]
    shell.use_backface_culling = True
    inputs = shell.node_tree.nodes.get("Principled BSDF").inputs
    inputs["Emission Color"].default_value = (.6, .4, .1, 1)
    inputs["Emission Strength"].default_value = 4
    inputs["Transmission Weight"].default_value = .36
    inputs["IOR"].default_value = 1.41

    # One quad uses the second slot. Its index count distinguishes it from the shell.
    bpy.ops.mesh.primitive_cube_add()
    base = bpy.context.object
    base.name = "Panel_Viewport"
    base.data.materials.append(mats["Shell"])
    base.data.materials.append(mats["Viewport"])
    base.data.polygons[0].material_index = 1
    for i, name in enumerate(("Principled", "Invisible"), 1):
        obj = base.copy()
        bpy.context.scene.collection.objects.link(obj)
        obj.name = "Panel_" + name
        obj.location.x = 3 * i
        obj.material_slots[1].link = "OBJECT"
        obj.material_slots[1].material = mats[name]
    bpy.context.view_layer.update()
    assert "FINISHED" in bpy.ops.wm.save_as_mainfile(filepath=str(path))


def check_glb(path):
    with path.open("rb") as stream:
        magic, version, total, length, chunk = struct.unpack("<4sIII4s", stream.read(20))
        assert (magic, version, total, chunk) == (b"glTF", 2, path.stat().st_size, b"JSON")
        doc = json.loads(stream.read(length))

    materials = doc["materials"]
    assert sorted(m["name"] for m in materials) == sorted(MATERIALS), materials
    for mat in materials:
        rgba, metallic, roughness = MATERIALS[mat["name"]]
        mode = "OPAQUE" if rgba[3] == 1 else "BLEND"
        if rgba[3] == 0 and mat.get("alphaMode") == "MASK":
            assert mat.get("alphaCutoff", 0.5) > 0
        else:
            assert mat.get("alphaMode", "OPAQUE") == mode, mat
        pbr = mat["pbrMetallicRoughness"]
        values = (*pbr.get("baseColorFactor", [1] * 4), pbr.get("metallicFactor", 1),
                  pbr.get("roughnessFactor", 1))
        expected = (*rgba, metallic, roughness)
        assert all(abs(a - b) < 1e-6 for a, b in zip(values, expected, strict=True)), mat

    shell = next(m for m in materials if m["name"] == "Shell")
    assert not shell.get("doubleSided", False)
    ext = shell["extensions"]
    assert abs(ext["KHR_materials_transmission"]["transmissionFactor"] - .36) < 1e-6
    assert abs(ext["KHR_materials_ior"]["ior"] - 1.41) < 1e-6
    strength = ext["KHR_materials_emissive_strength"]["emissiveStrength"]
    assert all(abs(v * strength - w) < 1e-6 for v, w in zip(shell["emissiveFactor"], (2.4, 1.6, .4)))

    meshes = {n["name"]: doc["meshes"][n["mesh"]] for n in doc["nodes"] if "mesh" in n}
    for name in ("Viewport", "Principled", "Invisible"):
        primitives = meshes["Panel_" + name]["primitives"]
        assert len(primitives) == 2 and all(p.get("mode", 4) == 4 for p in primitives), primitives
        counts = {materials[p["material"]]["name"]: doc["accessors"][p["indices"]]["count"]
                  for p in primitives}
        assert counts == {"Shell": 30, name: 6}, (name, counts)


if __name__ == "__main__":
    assert bpy.app.background
    work = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    work.mkdir()
    blend, out = work / "materials.blend", work / "review"
    check_unsupported_outputs()
    make_fixture(blend)
    sys.argv = ["blender", "--", "--blend", str(blend), "--out", str(out), "--size", "96"]
    review.main()
    check_glb(out / "model.glb")
    audit = json.loads((out / "audit.json").read_text(encoding="utf-8"))
    assert audit["roundtrip"]["passed"] and audit["materials"]["passed"], audit
    assert audit["materials"]["checked_parts"] == 3
    assert audit["materials"]["checked_materials"] == 4

    # Swap two equally sized triangles after import. All material counts and all
    # geometry stay the same. Only the face-level check can detect the change.
    previous = review.snapshot
    def swap():
        scene = previous()
        mesh = scene.objects["Panel_Viewport"].data
        if len(mesh.polygons) == 12:
            a, b = [next(p for p in mesh.polygons if p.material_index == i) for i in (0, 1)]
            a.material_index, b.material_index = 1, 0
            mesh.update()
        return scene
    review.snapshot = swap
    sys.argv = ["blender", "--", "--blend", str(blend), "--out", str(work / "swap"), "--size", "96"]
    try:
        review.main()
        raise AssertionError("Changed face assignments passed")
    except RuntimeError as err:
        assert "GLB round trip failed" in str(err)
    finally:
        review.snapshot = previous
    failed = json.loads((work / "swap/audit.json").read_text(encoding="utf-8"))
    assert not failed["roundtrip"]["passed"] and not failed["materials"]["passed"]
    assert failed["materials"]["mismatches"] == ["Panel_Viewport / triangle material"]
    print("GLB material tests passed")
