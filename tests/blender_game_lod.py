# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run python -B tests/blender_game_lod.py [scratch_dir] with Blender installed."""
import argparse
from math import sqrt
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from test_mesh_batch import PNG, encode, fixture
import glb_stats
import mesh_batch
from records import SCRIPTS, digest, read, write


def source_glb(root):
    """A sloped grid, two translated wheels, fixed trim and transparent glass."""
    seed = root / "seed.glb"
    seed.write_bytes(encode(*fixture(pbr=True)))
    doc, images, nodes, _, _ = mesh_batch._read(seed)
    n = 16
    xyz, uv, ix = bytearray(), bytearray(), []
    for j in range(n + 1):
        for i in range(n + 1):
            u, v = i / n, j / n
            xyz.extend(struct.pack("<3f", -(u + v) / 4, u, v))
            uv.extend(struct.pack("<2f", u, 1 - v))
            if i < n and j < n:
                a = j * (n + 1) + i
                b = a + n + 1
                ix.extend((a, a + 1, b, b, a + 1, b + 1))
    normal = struct.pack("<3f", *(k / sqrt(18) for k in (4, 1, 1)))
    nodes["Deck"] = [(0, dict(POSITION=xyz, NORMAL=normal * (n + 1)**2,
                              TEXCOORD_0=uv, TEXCOORD_1=uv), ix)]
    mat, attrs, ix = nodes["Wheel"][0]
    other = dict(attrs, POSITION=struct.pack("<9f", 4, 0, 0, 4, 1, 0, 4, 0, 1))
    nodes["Wheel R"] = [(mat, other, ix)]
    source = root / "fixture.glb"
    with source.open("xb") as stream:
        mesh_batch._write(stream, doc, images, nodes, set(nodes))
    return source


def check(root):
    source = source_glb(root)
    before = digest(source)
    out, keep = root / "package", root / "keep.json"
    write(keep, ["Wheel", "Wheel R"])
    cmd = [sys.executable, "-B", SCRIPTS / "job.py", "game", "--glb", source,
           "--merge-static", keep, "--pixels", "360", "180", "60", "0"]
    env = dict(os.environ, MESHRECIPE_HOME=str(root))
    subprocess.run([*cmd, "--out", out], cwd=root, env=env, check=True)
    manifest = read(out / "manifest.json")
    levels = manifest["levels"]
    assert digest(source) == before == manifest["source_sha256"]
    assert [row["min_pixels"] for row in levels] == [360, 180, 60, 0]
    counts = [row["triangles"] for row in levels]
    assert counts[0] == 516 and all(a > b > 0 for a, b in zip(counts, counts[1:])), counts
    materials = glb_stats.document(source)[0]["materials"]
    for i, row in enumerate(levels):
        path = out / row["glb"]
        assert row["lod"] == i and digest(path) == row["glb_sha256"]
        assert min(row["iou"].values()) >= row.get("minimum_iou", 1)
        doc = glb_stats.document(path)[0]
        names = {node["name"]: node for node in doc["nodes"]}
        assert set(names) == {"Wheel", "Wheel R", "Glass", mesh_batch.STATIC}
        assert names["Wheel"]["mesh"] == names["Wheel R"]["mesh"]
        assert names["Wheel R"]["translation"] == [3, 0, 0]
        assert set(read(path.parent / "batch.json")["merged"]) == {"Deck", "Trim"}
        assert doc["materials"] == materials and path.read_bytes().count(PNG) == 1
        for name, node in names.items():
            prim, = doc["meshes"][node["mesh"]]["primitives"]
            assert prim["material"] == (1 if name == "Glass" else 0)
            assert {"TEXCOORD_0", "TEXCOORD_1"} <= prim["attributes"].keys()
        report = read(path.parent / "glb.json")
        assert report["passed"] and report["objects"] == 4 and row["meshes"] == 3
        assert report["triangles"] == report["uv_triangles"] == counts[i]
    write(keep, ["Unknown wheel"], replace=True)
    rejected = root / "rejected"
    result = subprocess.run([*cmd, "--out", rejected], cwd=root, env=env, capture_output=True)
    assert result.returncode == 2 and b"Unknown wheel" in result.stderr
    assert not rejected.exists() and digest(source) == before
    print("LOD integration passed", counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch_dir", type=Path, nargs="?", default=Path.cwd())
    scratch = parser.parse_args().scratch_dir.resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="lod-", dir=scratch) as tmp:
        check(Path(tmp))
