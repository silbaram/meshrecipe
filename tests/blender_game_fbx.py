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
    for row in report["textures"]:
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
    print("FBX reimport passed, including an instance, two UV layers, PBR sidecars and existing output protection")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch_dir", type=Path, nargs="?", default=Path.cwd())
    scratch = parser.parse_args().scratch_dir.resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="fbx-", dir=scratch) as folder:
        verify(Path(folder))
