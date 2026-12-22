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


def check_prefix_export(root, source, env, counts):
    doc, images, nodes, _, _ = mesh_batch._read(source)
    names = {"Deck": "Island.Deck", "Trim": "Island.Trim", "Wheel": "Drift.L",
             "Wheel R": "Drift.R", "Glass": "Island.Glass"}
    labelled = {names[k]: rows for k, rows in nodes.items()}
    raw = root / "prefixed.glb"
    with raw.open("xb") as stream:
        mesh_batch._write(stream, doc, images, labelled, set(labelled))
    cmd = [sys.executable, "-B", SCRIPTS / "job.py"]
    aliases = root / "aliases.json"
    write(aliases, {"Island.Static": ["Island.Glass"]})
    flags = ["--merge-static", "all", "--merge-by-prefix", "--groups", aliases]
    out, optimized = root / "prefix-game", root / "prefix-optimized"
    subprocess.run([*cmd, "game", "--glb", raw, *flags, "--pivots", "--out", out], cwd=root, env=env, check=True)
    levels = read(out / "manifest.json")["levels"]
    for row, total in zip(levels, counts, strict=True):
        folder = (out / row["glb"]).parent
        expected = {"Island": total - 2, "Drift": 2}
        assert row["prefix_triangles"] == read(folder / "glb.json")["prefix_triangles"] == expected
        batch = read(folder / "batch.json")
        assert batch["kept"] == ["Island.Glass"]
        assert batch["node_map"]["Island.Deck"] == "Island.Static_001"
        assert row["group_triangles"] == {"Island.Static": 1}
    subprocess.run([*cmd, "optimize", "--glb", raw, *flags, "--out", optimized], cwd=root, env=env, check=True)
    assert read(optimized / "audit.json")["node_map"]["Island.Deck"] == "Island.Static_001"
    out = root / "second-pass"
    subprocess.run([*cmd, "game", "--glb", optimized / "model.glb", *flags, "--pivots", "--out", out, "--ratios", "1"],
                   cwd=root, env=env, check=True)
    assert "skipped" in read(out / "LOD0/batch.json")
    assert read(out / "LOD0/glb.json")["prefix_triangles"] == levels[0]["prefix_triangles"]

    # A stalled reduction must retain the last accepted prefix and pivot totals independently.
    failed = root / "prefix-stalled"
    result = subprocess.run([*cmd, "game", "--glb", raw, *flags, "--pivots", "--out", failed,
                             "--ratios", "1", ".5", ".4999999999"], cwd=root, env=env, capture_output=True)
    assert result.returncode == 2 and not failed.exists(), result.stderr
    last = read(root / "prefix-stalled.lod-failure.json")["last_passed"]
    assert last["lod"] == 1
    for key in ("triangles", "group_triangles", "body_triangles", "prefix_triangles"):
        assert last[key] == levels[1][key]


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
    check_prefix_export(root, source, env, counts)
    # The adjacent ratios round to the same Blender float. LOD2 cannot beat LOD1.
    groups = root / "groups.json"
    write(groups, {"Chassis": ["Deck", "Trim"], "Axle": ["Wheel", "Wheel R"]})
    stalled = root / "stalled"
    result = subprocess.run([*cmd[:6], "--groups", groups, "--pivots", "--ratios", "1", ".5", ".4999999999",
                             "--out", stalled], cwd=root, env=env, capture_output=True)
    assert result.returncode == 2 and not stalled.exists(), result.stderr
    failure = read(root / "stalled.lod-failure.json")
    assert not failure["published"] and failure["source_sha256"] == before and failure["failed_lod"] == 2
    last = failure["last_passed"]
    assert last["lod"] == 1 and last["triangles"] == counts[1]
    assert set(last["group_triangles"]) == {"Chassis", "Axle"}
    assert sum(last["group_triangles"].values()) + last["body_triangles"] == counts[1]
    assert failure["attempts"][-6]["passed"]
    for n, attempt in enumerate(failure["attempts"][-5:], 1):
        assert attempt["attempt"] == n and attempt["lod"] == 2 and not attempt["passed"]
        assert attempt["minimum_iou"] == .96 and set(attempt["iou"]) == {"front", "side", "top", "oblique"}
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
