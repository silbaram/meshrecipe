# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run python -B tests/blender_game_maps.py [scratch_dir] with Blender installed."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from test_mesh_batch import encode, fixture
from test_silhouette import write_png
from job import blender_exe, invoke
import mesh_batch
from records import SCRIPTS, digest, read, write
from silhouette import png


def specimen(root, *, alpha=False):
    doc, data = fixture(pbr=True, mixed=True)
    paint = doc["materials"][0]
    paint.pop("emissiveTexture")
    paint.update(normalTexture=dict(index=2), pbrMetallicRoughness=dict(
        baseColorTexture=dict(index=0), metallicRoughnessTexture=dict(index=1)))
    doc["images"], doc["textures"] = [], []
    maps = [((1024, 64), lambda x, y: bytes([255 * (x % 2)] * 3) + (b"\x80" if alpha else b"")),
            ((384, 48), lambda x, y: b"\xff\x40\xc0"),
            ((768, 96), lambda x, y: b"\x80\x80\xc0")]
    for i, (size, pixel) in enumerate(maps):
        path = root / "input.png"
        write_png(path, size, pixel, mode=6 if alpha and not i else 2)
        blob = path.read_bytes()
        doc["images"].append(dict(bufferView=len(doc["bufferViews"]), mimeType="image/png"))
        doc["textures"].append(dict(source=i))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(data), byteLength=len(blob)))
        data += blob + bytes(-len(blob) % 4)
    doc["buffers"][0]["byteLength"] = len(data)
    source = root / ("alpha.glb" if alpha else "source.glb")
    source.write_bytes(encode(doc, data))
    return source


def verify(root):
    src = specimen(root)
    original = digest(src)
    doc, images, geometry, _, _ = mesh_batch._read(src)
    exe = blender_exe()
    worker = SCRIPTS / "game_maps.py"
    limits = [None, 4096, 2048, 1024, 512, 512, 256]
    jobs = [dict(source=str(src), target=str(root / f"level{i}.glb"), limit=cap)
            for i, cap in enumerate(limits)]
    plan = root / "plan.json"
    write(plan, dict(jobs=jobs))
    invoke(exe, worker, ["--plan", plan], root, root / "build.log")
    for job in jobs:
        target = Path(job["target"])
        report = read(target.with_suffix(".maps.json"))
        level, maps, nodes, _, _ = mesh_batch._read(target)
        assert report["passed"] and report["roundtrip"]["passed"]
        assert report["source_sha256"] == original and report["target_sha256"] == digest(target)
        assert nodes == geometry and mesh_batch._metadata(level) == mesh_batch._metadata(doc)
        assert report["after"]["image_bytes"] == sum(map(len, maps))
        cap = job["limit"] or 1024
        if cap >= 1024:
            assert not report["changed"] and digest(target) == original
            continue
        expected = [[cap, cap // 16], [min(cap, 384), min(cap, 384) // 8], [cap, cap // 8]]
        assert [r["after"] for r in report["images"]] == expected
        assert report["after"]["rgba8_bytes"] == sum(w * h * 4 for w, h in expected)
        assert report["after"]["rgba8_mip_bytes"] < report["before"]["rgba8_mip_bytes"]
        assert report["changed"] == (2 if cap == 512 else 3)
        assert (maps[1] == images[1]) == (cap == 512)
        for i, blob in enumerate(maps):
            path = root / "output.png"
            path.write_bytes(blob)
            w, h, channels, pixels = png(path)
            assert [w, h] == expected[i] and channels == 3
            if i == 0:  # Linear-light filtering of black and white, re-encoded to sRGB.
                assert 186 <= pixels[0] <= 189
            elif i == 1:
                assert pixels[:3] == b"\xff\x40\xc0"
            else:
                assert pixels[2] >= 254  # Renormalized tangent vector.
    assert digest(root / "level4.glb") == digest(root / "level5.glb")
    assert digest(src) == original

    # A rejected resize late in a plan must leave earlier targets unpublished.
    first = root / "first.glb"
    bad = root / "bad.json"
    write(bad, dict(jobs=[dict(source=str(src), target=str(first), limit=512),
                          dict(source=str(specimen(root, alpha=True)), target=str(root / "bad.glb"), limit=256)]))
    for request, label in ((bad, "alpha"), (plan, "exists")):
        try:
            invoke(exe, worker, ["--plan", request], root, root / f"{label}.log")
        except ValueError:
            assert not first.exists() and not (root / "bad.glb").exists()
        else:
            raise AssertionError(label)
    assert digest(src) == original == digest(root / "level0.glb")
    print("LOD map caps, RGB filtering, MR channels, normal vectors, UVs and input preservation passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch_dir", type=Path, nargs="?", default=Path.cwd())
    scratch = parser.parse_args().scratch_dir.resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="maps-", dir=scratch) as folder:
        verify(Path(folder))
