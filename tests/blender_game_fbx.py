# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run python -B tests/blender_game_fbx.py [scratch_dir] with Blender installed."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from test_mesh_batch import encode, fixture
from test_silhouette import write_png
from job import blender_exe, invoke
from records import SCRIPTS, digest, read


def sample(root):
    doc, data = fixture(pbr=True, mixed=True)
    doc["nodes"].append(dict(mesh=0, name="Deck copy", translation=[-2.5, 3., -0.25]))
    doc["scenes"][0]["nodes"].append(4)
    paint = doc["materials"][0]
    paint.pop("emissiveTexture")
    paint["pbrMetallicRoughness"] = dict(baseColorTexture=dict(index=0),
                                         metallicRoughnessTexture=dict(index=1))
    paint["normalTexture"] = dict(index=2)
    for colour in (b"\0\x80\x40", b"\x80\x80\xff"):
        path = root / "map.png"
        write_png(path, (2, 2), lambda x, y: colour, mode=2)
        blob = path.read_bytes()
        doc["images"].append(dict(bufferView=len(doc["bufferViews"]), mimeType="image/png"))
        doc["textures"].append(dict(source=len(doc["images"]) - 1))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(data), byteLength=len(blob)))
        data += blob + bytes(-len(blob) % 4)
    doc["buffers"][0]["byteLength"] = len(data)
    return doc, data


def verify(root):
    doc, data = sample(root)
    source = root / "source.glb"
    source.write_bytes(encode(doc, data))
    original = digest(source)
    out = root / "result"
    out.mkdir()
    args = ["--glb", source, "--out", out]
    exe = blender_exe()
    worker = SCRIPTS / "game_fbx.py"
    invoke(exe, worker, args, root, root / "build.log")
    report = read(out / "fbx.json")
    assert report["passed"] and all(report["checks"].values())
    assert report["source_sha256"] == original == digest(source)
    assert report["fbx_sha256"] == digest(out / "model.fbx")
    for count in (report["before"], report["after"]):
        assert count["triangles"] == count["uv_triangles"] == 6
        assert count["objects"] == 5 and count["meshes"] == 4 and count["materials"] == 2
    assert report["metrics"]["embedded_images"] == 2
    assert report["metrics"]["max_uv_error"] == 0
    assert report["checks"]["normal_directions"]
    # Compare identical geometry with a deliberately reversed corner normal in Blender.
    negative = root / "reversed.py"
    negative.write_text("""
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.environ['MESHRECIPE_SCRIPTS'])
import game_fbx, numpy as np
def geometry(z):
    row = (np.zeros((3, 3)), np.zeros((3, 2)), ['mat'], np.array([[0,0,1], [0,0,1], [0,0,z]]))
    return {'Triangle': row}, set(), {}, {}
try:
    game_fbx.compare(geometry(1), geometry(-1))
except ValueError as exc:
    assert '법선' in str(exc)
else:
    raise AssertionError('A flipped normal was accepted')
""", encoding="utf-8")
    invoke(exe, negative, [], root, root / "reversed.log")
    assert {t["role"] for t in report["textures"]} == {"base_color", "metallic_roughness", "normal"}
    raw = (out / "model.fbx").read_bytes()
    assert report["smoothing"] == "FACE" and b"LayerElementSmoothing" in raw
    assert report["export_tangents"] is False and report["tangent_check"] == "requires_one_uv"
    assert all(p.encode("utf-8") not in raw for p in (str(root), root.as_posix()))
    for row in report["textures"]:
        if row["embedded"]:
            assert row["file"].encode("utf-8") in raw.replace(b"\\", b"/")
        assert report["bindings"]["paint"][row["role"]] == dict(file=row["file"], uv=0)
        assert row["embedded"] == (row["role"] != "metallic_roughness")
        assert digest(out / row["file"]) == row["sha256"]
    hashes = {p: digest(p) for p in out.rglob("*") if p.is_file()}
    try:
        invoke(exe, worker, args, root, root / "refused.log")
    except ValueError:
        assert b"FileExistsError" in (root / "refused.log").read_bytes()
    else:
        raise AssertionError("Existing FBX output should be protected")
    assert all(digest(p) == sha for p, sha in hashes.items())
    # A bad later LOD must not leave a valid-looking partial set. Then retry
    # the same batch with a plain GLB to detect material carryover from PBR.
    plain = root / "plain.glb"
    plain.write_bytes(b"broken")
    dirs = [root / "LOD0", root / "LOD1"]
    for folder in dirs:
        folder.mkdir()
    batch = ["--glb", source, plain, "--out", *dirs]
    try:
        invoke(exe, worker, batch, root, root / "partial.log")
    except ValueError:
        assert b"plain.glb" in (root / "partial.log").read_bytes()
        assert all(not list(folder.iterdir()) for folder in dirs)
    else:
        raise AssertionError("Broken second level should fail the batch")
    plain.write_bytes(encode(*fixture()))
    # An ordinary single-UV mesh must also take the positive tangent path.
    one_uv = root / "single.glb"
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            primitive["attributes"].pop("TEXCOORD_1")
    one_uv.write_bytes(encode(doc, data))
    single = root / "single"
    single.mkdir()
    batch = ["--glb", source, plain, one_uv, "--out", *dirs, single]
    invoke(exe, worker, batch, root, root / "batch.log")
    assert read(single / "fbx.json")["export_tangents"] is True
    # Exercise the same exporter with a missing Mikk corner on each mesh.
    repair = root / "repair.py"
    repair.write_text("""
import os, sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, os.environ['MESHRECIPE_SCRIPTS'])
import game_fbx as f, numpy as np
from io_scene_fbx import parse_fbx
points = np.eye(3)
points[:, 2] = 0
normals = np.tile([0., 0., 1.], (3, 1))
uv = points[:, :2].copy()
for sign in (1, -1):
    uv[1, 1] = sign
    t, b = f.corner_basis(points, uv, normals, np.array([0]))
    assert np.allclose(t, [[1, 0, 0]]) and np.allclose(b, [[0, sign, 0]])
assert f.corner_basis(points, uv * 0, normals, np.array([0])) is None
assert f.corner_basis(points * 0, uv, normals, np.array([0])) is None
real_buffer = f._buffer
def missing(items, field, width, *args):
    data = real_buffer(items, field, width, *args)
    if field == "tangent":
        data[0] = 0
    return data
f._buffer = missing
src, target = map(Path, sys.argv[sys.argv.index('--') + 1:])
report = f.export(src, target)
assert report['tangent_check'] == 'repaired' and report['repaired_corners'] == report['meshes']
tree, _ = parse_fbx.parse(str(target/'model.fbx'))
def vectors(elem):
    if elem.id in (b'Tangents', b'Binormals'):
        yield np.asarray(elem.props[0]).reshape(-1, 3)
    for child in elem.elems:
        yield from vectors(child)
layers = list(vectors(tree))
assert len(layers) == 2 * report['meshes']
assert all(np.allclose(np.linalg.norm(v, axis=1), 1., atol=1e-5) for v in layers)
""", encoding="utf-8")
    fixed = root / "fixed"
    fixed.mkdir()
    invoke(exe, repair, [one_uv, fixed], root, root / "repair.log")
    assert b"LayerElementTangent" in (single / "model.fbx").read_bytes()
    for folder, src in zip(dirs, (source, plain)):
        receipt = read(folder / "fbx.json")
        assert receipt["passed"] and receipt["source_sha256"] == digest(src)
        assert receipt["fbx_sha256"] == digest(folder / "model.fbx")
        assert receipt["textures"] == (report["textures"] if src == source else [])
        assert (folder / "model.fbm").exists() == (src == source)
    print("FBX reimport passed, including an instance, two UV layers, PBR sidecars and existing output protection")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch_dir", type=Path, nargs="?", default=Path.cwd())
    scratch = parser.parse_args().scratch_dir.resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="fbx-", dir=scratch) as folder:
        verify(Path(folder))
