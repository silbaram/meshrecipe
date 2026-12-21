# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Opt-in Blender integration test. Run python -B tests/blender_texture.py [scratch_dir]."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"
sys.path.insert(0, str(SCRIPTS))
import job
import material_check
from records import copy, digest, read, write


FIXTURE = """import bpy, sys
from pathlib import Path

bpy.ops.wm.read_factory_settings(use_empty=True)
blend = Path(sys.argv[sys.argv.index("--") + 1])
for i, (name, alpha) in enumerate((("Shell", 1), ("Glass", .45), ("Invisible", 0))):
    bpy.ops.mesh.primitive_cube_add(location=(i * 3, 0, 0), calc_uvs=i != 0)
    obj = bpy.context.object
    obj.name = "Panel_" + name
    if i == 1:
        for loop in obj.data.uv_layers.active.uv:
            loop.vector = 3 * loop.vector
        layers = obj.data.uv_layers
        decal = layers.new(name="DecalUV", do_init=True)
        for loop in decal.uv:
            u, v = loop.vector
            loop.vector = (1-u, 1-v)
        layers.active_index = 0
        layers[0].active_render = True
    mat = bpy.data.materials.new(name)
    obj.data.materials.append(mat)
    sockets = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs
    sockets["Alpha"].default_value = alpha
    sockets["Metallic"].default_value = .217
    sockets["Roughness"].default_value = .413
    if alpha < 1:
        mat.surface_render_method = "BLENDED"

for name, rgb in {"paint": (.15, .4, .1), "tint": (.6, .2, .8), "metal": (.8, .8, .8),
                  "rough": (.3, .3, .3), "normal": (.5, .5, 1.)}.items():
    image = bpy.data.images.new(name, width=4, height=4, alpha=True, is_data=True)
    image.pixels[:] = [*rgb, .2, *rgb, 1.] * 8
    image.filepath_raw = str(blend.parent / (name + ".png"))
    image.file_format = "PNG"
    image.save()
    bpy.data.images.remove(image)
bpy.ops.wm.save_as_mainfile(filepath=str(blend))
"""


def test_texture(root):
    def cli(out, *args, code=0, source=None):
        cmd = [sys.executable, "-B", SCRIPTS / "job.py", "texture", "--blend", source or blend,
               "--out", out, "--size", "128", *args]
        proc = subprocess.run(cmd, cwd=root, env=dict(os.environ, MESHRECIPE_HOME=str(root)),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == code, (cmd, proc.returncode, proc.stdout.decode("utf-8", "replace"))

    blend, manifest = root / "input.blend", root / "maps.json"
    fixture = root / "fixture.py"
    fixture.write_text(FIXTURE, encoding="utf-8")
    job.invoke(job.blender_exe(), fixture, [blend], root, root / "fixture.log")
    write(manifest, {"materials": {
        "Shell": {"base_color": "paint.png", "metallic": "metal.png",
                  "roughness": "rough.png", "normal": "normal.png"},
        "Glass": {"base_color": "tint.png", "roughness": "rough.png"},
        "Invisible": {"metallic": "metal.png"},
    }})
    sources = {p: digest(p) for p in (blend, manifest, *root.glob("*.png"))}
    out = root / "pbr"
    cli(out, "--manifest", manifest)
    audit = read(out / "audit.json")
    assert audit["passed"] and audit["materials"]["passed"] and audit["roundtrip"]["passed"]
    uv = audit["uv"]
    assert uv["passed"] and (uv["generated"], uv["kept"]) == (1, 2), uv
    assert max(uv["bounds"]["max"]) > 1  # Repeating UVs survive auto and GLB import.
    glb = audit["glb"]
    assert glb["embedded_images"] == 6, glb
    assert set(glb["maps"]["Shell"]) == {"base_color", "metallic_roughness", "normal"}
    assert set(glb["maps"]["Glass"]) == {"base_color", "metallic_roughness"}
    assert set(glb["maps"]["Invisible"]) == {"metallic_roughness"}
    # Input map alpha must not change opacity. Unmapped factors stay exact.
    values = material_check.wire(out / "model.glb")["values"]
    assert abs(values["Glass"]["rgba"][3] - .45) < 1e-6 and values["Invisible"]["rgba"][3] == 0
    assert abs(values["Glass"]["metallic"] - .217) < 1e-6
    assert abs(values["Invisible"]["roughness"] - .413) < 1e-6
    assert values["Shell"]["metallic"] == values["Shell"]["roughness"] == 1

    # A pinned layer may differ from the active render UV. Confirm the saved coordinates.
    pinned = root / "pinned.json"
    pin = dict(source_sha256=digest(blend), slots={"Glass":"DecalUV"})
    write(pinned, dict(read(manifest), model_uv=pin))
    cli(root / "pinned", "--manifest", pinned)
    check = read(root / "pinned/audit.json")
    assert check["uv"]["required_layers"] == {"Panel_Glass":"DecalUV"}
    assert check["passed"] and check["roundtrip"]["passed"]
    inspect = root / "uv_check.py"
    inspect.write_text("""import bpy, sys
coords = []
for path in sys.argv[sys.argv.index("--")+1:]:
    bpy.ops.wm.open_mainfile(filepath=path)
    layers = bpy.data.objects["Panel_Glass"].data.uv_layers
    coords.append([tuple(loop.vector) for loop in layers["DecalUV"].uv])
assert layers["DecalUV"].active_render and coords[0] == coords[1]
""", encoding="utf-8")
    job.invoke(job.blender_exe(), inspect, [blend, root / "pinned/model.blend"], root, root / "uv_check.log")
    cli(root / "replace-pin", "--manifest", pinned, "--uv", "replace", code=2)
    write(pinned, dict(read(manifest), model_uv=dict(pin, slots={"Glass":"MissingUV"})), replace=True)
    cli(root / "missing-pin", "--manifest", pinned, code=2)
    assert not (root / "missing-pin").exists() and not (root / "replace-pin").exists()

    saved = {p: digest(p) for p in out.rglob("*") if p.is_file()}
    cli(out, "--manifest", manifest, code=2)
    assert all(digest(p) == checksum for p, checksum in saved.items())
    cli(root / "missing", "--uv-only", "--uv", "keep", code=2)
    invalid = root / "unknown.json"
    write(invalid, {"materials": {"Unknown": {"normal": "normal.png"}}})
    cli(root / "unknown", "--manifest", invalid, code=2)
    assert not (root / "missing").exists() and not (root / "unknown").exists()
    cli(root / "uv", "--uv-only", "--uv", "replace")
    bare = read(root / "uv/audit.json")
    assert bare["passed"] and bare["uv"]["generated"] == 3 and bare["glb"]["embedded_images"] == 0
    # A UV-only copy stores meshes directly in the root scene collection.
    cli(root / "kept", "--manifest", manifest, "--uv", "keep", source=root / "uv/model.blend")
    kept = read(root / "kept/audit.json")
    assert kept["uv"]["kept"] == 3 and kept["glb"]["maps"] == glb["maps"]
    # Web handoff from a real static blend. Only the opaque shell should be proposed.
    pack = root / "web"
    subprocess.run([sys.executable, "-B", SCRIPTS / "job.py", "materials", "--blend", blend,
                    "--provider", "chatgpt", "--out", pack], cwd=root, check=True)
    plan = read(pack / "plan.json")
    assert [item["name"] for item in plan["items"]] == ["Shell"]
    assert plan["source_sha256"] == digest(blend)
    copy(root / "paint.png", pack / "incoming" / plan["items"][0]["file"])
    cli(root / "wrong-input", "--pack", pack, code=2, source=root / "uv/model.blend")
    assert not (root / "wrong-input").exists()
    cli(root / "returned", "--pack", pack)
    returned = read(root / "returned/audit.json")
    assert returned["passed"] and returned["inputs"] == {"Shell": {"base_color": digest(root / "paint.png")}}
    factors = material_check.wire(root / "returned/model.glb")["values"]
    assert abs(factors["Shell"]["metallic"] - .217) < 1e-6
    assert abs(factors["Shell"]["roughness"] - .413) < 1e-6
    assert abs(factors["Glass"]["rgba"][3] - .45) < 1e-6 and factors["Invisible"]["rgba"][3] == 0
    assert all(digest(p) == checksum for p, checksum in sources.items())
    print("PBR, UV, GLB and input preservation tests passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch_dir", type=Path, nargs="?", default=Path.cwd())
    scratch = parser.parse_args().scratch_dir.resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="texture-", dir=scratch) as tmp:
        test_texture(Path(tmp))
