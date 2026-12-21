# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender integration test. Run python -B tests/blender_profiles.py [scratch_dir]."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from blender_budget import REFINE, SCRIPTS
from test_silhouette import write_png
import glb_stats
from records import digest, read, result


BASE = """import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_uv_sphere_add(segments=80, ring_count=40)
bpy.context.object.name = "Dense"
bpy.ops.object.shade_smooth()
bpy.ops.mesh.primitive_cube_add(size=.5, location=(1.5, 0, 0))
bpy.context.object.name = "Fixed"
paint = bpy.data.materials.new("Paint")
for obj in bpy.context.scene.objects:
    obj.data.materials.append(paint)
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index("--out") + 1])
"""


def two_materials(source, small, destination):
    """Give the cube a second Paint slot. Optionally supply its own embedded image."""
    doc, length, _ = glb_stats.document(source)
    binary = source.read_bytes()[-length:]
    paint, = doc["materials"]
    cube = deepcopy(paint)
    if not small:
        paint.pop("name", None)
        cube.pop("name", None)
    doc["materials"].append(cube)
    prim, = (prim for mesh in doc["meshes"] for prim in mesh["primitives"]
             if doc["accessors"][prim["indices"]]["count"] == 36)
    prim["material"] = 1
    if small:
        other, size, _ = glb_stats.document(small)
        view = other["bufferViews"][other["images"][0]["bufferView"]]
        start = view.get("byteOffset", 0)
        data = small.read_bytes()[-size:][start:start + view["byteLength"]]
        doc["images"].append(dict(mimeType="image/png", bufferView=len(doc["bufferViews"])))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(binary), byteLength=len(data)))
        doc["textures"].append(dict(source=1))
        cube["pbrMetallicRoughness"]["baseColorTexture"]["index"] = 1
        binary += data + bytes(-len(data) % 4)
        doc["buffers"][0]["byteLength"] = len(binary)
    meta = json.dumps(doc).encode()
    meta += b" " * (-len(meta) % 4)
    header = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(binary), len(meta), b"JSON")
    destination.write_bytes(header + meta + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def test_light(root):
    job, pack, out = root / "job", root / "pack", root / "pbr"

    def cli(action, *args, code=0):
        source = [] if "--glb" in args else ["--job", job]
        cmd = [sys.executable, "-B", SCRIPTS / "job.py", action, *source, *args]
        proc = subprocess.run(cmd, cwd=root, env=dict(os.environ, MESHRECIPE_HOME=str(root)),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == code, (cmd, proc.returncode, proc.stdout.decode("utf-8", "replace"))
        return proc.stdout

    ref = root / "reference.png"
    write_png(ref, (2, 2), lambda x, y: b"\xff" * 4)
    cli("start", "--route", "simple", "--reference", ref, "--reason", "Light profile",
        "--fresh", "--no-library", "--purpose", "light")
    for stage, script, body, flags in [("base", "base.py", BASE, []),
                                       ("refined", "refine.py", REFINE, ["--lock", "Fixed"])]:
        (job / stage / script).write_text(body, encoding="utf-8")
        (job / stage / "handoff.md").write_text("Preserve Fixed.", encoding="utf-8")
        cli("run", "--stage", stage, "--executed-as", "local", "--size", "256", *flags)
    picked = result(job, "refined")[0]
    source = digest(picked / "model.blend")
    cli("finish", "--choose", "refined", "--why", "Preserve the locked cube",
        "--visual", "Sphere and cube", "--limits", "Synthetic fixture")
    light = job / "optimized/light"
    receipt = read(light / "result.json")
    locks = read(light / "review/audit.json")["locks"]
    assert locks["passed"] and locks["names"] == ["Fixed"]
    assert receipt["published"] and receipt["status"] == "met"
    assert 12 < receipt["after_triangles"] <= receipt["budget"] == 5000 < receipt["before_triangles"]
    reduced = light / "model.blend"
    assert digest(reduced) == receipt["hashes"]["model.blend"] != source

    cli("materials", "--provider", "local", "--out", pack)
    plan = read(pack / "plan.json")
    assert plan["source_sha256"] == source and plan["purpose"] == "light"
    assert plan["size"] == plan["texture_limit"] == 1024
    image = pack / "incoming" / plan["items"][0]["file"]
    write_png(image, (2048, 1024), lambda x, y: b"\x84\x92\x5a\xff")
    saved = {p: digest(p) for p in (image, reduced, light / "model.glb", light / "result.json")}
    cli("texture", "--pack", pack, "--out", out, "--size", "128")
    audit = read(out / "audit.json")
    assert audit["passed"] and audit["roundtrip"]["passed"] and audit["uv"]["passed"]
    assert audit["source_sha256"] == saved[reduced] and audit["geometry"]["original_sha256"] == source
    assert audit["source"]["triangles"] == receipt["after_triangles"]
    assert audit["purpose"] == "light" and audit["texture_limit"] == 1024
    size = audit["map_sizes"]["Paint"]["base_color"]
    assert size["before"] == [2048, 1024] and size["after"] == [1024, 512]
    glb = out / "model.glb"
    doc, binary, total = glb_stats.document(glb)
    embedded, = doc["images"]
    offset = doc["bufferViews"][embedded["bufferView"]].get("byteOffset", 0)
    assert struct.unpack_from(">II", glb.read_bytes(), total - binary + offset + 16) == (1024, 512)

    # Override the material pack. This object's original is inside the new limit.
    close = root / "close"
    cli("optimize", "--pack", pack, "--purpose", "detail", "--out", close, "--size", "128")
    detail = read(close / "audit.json")
    assert detail["source_sha256"] == source and detail["geometry"]["status"] == "already_within"
    assert detail["map_sizes"]["Paint"]["base_color"]["after"] == [2048, 1024]
    saved[close / "model.glb"] = digest(close / "model.glb")
    cli("optimize", "--glb", close / "model.glb", "--purpose", "light", "--out", root / "fail", code=2)
    assert not (root / "fail").exists()
    repack = root / "repacked"
    cli("optimize", "--glb", close / "model.glb", "--purpose", "standard", "--out", repack,
        "--merge-static", "all")
    packed = read(repack / "audit.json")
    batch = read(repack / "merged/audit.json")
    assert batch["passed"] and batch["roundtrip"]["passed"] and batch["kept"] == []
    assert batch["before"]["primitives"] == 2 and batch["after"]["primitives"] == 1
    assert batch["after"]["triangles"] == packed["triangles"] and batch["checks"]["image_bytes_equal"]
    assert digest(repack / "model.glb") == batch["source_sha256"]
    assert packed["triangles"] == receipt["before_triangles"] and packed["roundtrip"]["passed"]
    assert packed["images"][0]["after"] == [1024, 512] and packed["after_glb"]["bytes"] < packed["before_glb"]["bytes"]
    cli("optimize", "--glb", glb, "--purpose", "hero", "--out", root / "unchanged")
    assert digest(root / "unchanged/model.glb") == digest(glb)
    assert (out / "report.md").is_file() and (repack / "report.md").is_file()

    for label, second_image, expected in [
        ("shared", None, [[1024, 512]]),
        ("duplicate", glb, [[1024, 512], [512, 256]]),
    ]:
        fixture = root / f"{label}.glb"
        two_materials(close / "model.glb", second_image, fixture)
        saved[fixture] = digest(fixture)
        cli("optimize", "--glb", fixture, "--purpose", "standard", "--out", root / label,
            "--merge-static", "all")
        merged = read(root / label / "merged/audit.json")
        assert merged["passed"] and merged["roundtrip"]["after"]["materials"] == 2
        audited = read(root / label / "audit.json")
        assert audited["roundtrip"]["image_bindings"] == 2
        assert [row["after"] for row in audited["images"]] == expected, audited["images"]

    # A stale derivative must fail before creating a texture output or falling back to final.
    previous = reduced.read_bytes()
    try:
        reduced.write_bytes(previous + b"changed")
        error = cli("texture", "--pack", pack, "--out", root / "invalid", code=2)
        assert b"model.blend" in error and not (root / "invalid").exists()
    finally:
        reduced.write_bytes(previous)
    assert all(digest(p) == sha for p, sha in saved.items())
    assert digest(picked / "model.blend") == digest(job / "final/model.blend") == source
    assert digest(picked / "review/model.glb") == digest(job / "final/model.glb")
    print("Light profile passed", receipt["before_triangles"], "->", receipt["after_triangles"],
          "triangles,", size["before"], "->", size["after"], "px, tampered derivative rejected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch_dir", type=Path, nargs="?", default=Path.cwd())
    scratch = parser.parse_args().scratch_dir.resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="profile-", dir=scratch) as tmp:
        test_light(Path(tmp))
