"""Apply a uniform image edge cap per static LOD, preserving the original GLB mesh buffers."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import batch_check
import glb_images
import glb_stats
from glb_images import check
from records import copy, digest, read, write


LIMITS = (256, 512, 1024, 2048, 4096)


def stats(path, rows, side):
    """Estimate uncompressed RGBA8 per image. Include all mips through 1x1."""
    base = mips = edge = 0
    for row in rows:
        w, h = row[side]
        edge = max(edge, w, h)
        base += w * h * 4
        while True:
            mips += w * h * 4
            if w == h == 1:
                break
            w, h = max(1, w // 2), max(1, h // 2)
    return dict(bytes=path.stat().st_size, images=len(rows), max_edge=edge,
                image_bytes=sum(r[side + "_bytes"] for r in rows),
                rgba8_bytes=base, rgba8_mip_bytes=mips)


def process(src, dst, limit, cache):
    original = digest(src)
    glb_stats.measure(src)  # Verify the GLB is self-contained before asking Blender to read it.
    doc, parts = glb_images.views(src)
    rows = []
    if doc.get("images"):
        bindings, objects = glb_images.inspect(doc)
        source = glb_images.source_images(src, objects, bindings, doc, parts)
        for index, image in enumerate(doc["images"]):
            slot = image["bufferView"]
            row = bindings[index]
            data = parts[slot]
            before = row["before"]
            cap = limit or max(before)
            row.update(index=index, limit=limit, after=before, before_bytes=len(data), mime=image["mimeType"])
            if max(before) > cap:
                # Bypass material-area tiers. The command's cap applies identically to all three maps.
                key = (row["source_sha256"], row["role"], row["mime"], cap)
                if key not in cache:
                    data = glb_images.resize(bytes(data), row["mime"], row, limit, dst.parent, cap=cap)
                    cache[key] = data, row["after"]
                data, row["after"] = cache[key]
                parts[slot] = data
            after = row["after"]
            check(max(after) == min(cap, max(before)) and all(0 < a <= b for a, b in zip(after, before)),
                  f"LOD 이미지 상한 또는 해상도 오류  {index}")
            row.update(changed=after != before, after_bytes=len(data), sha256=sha256(data).hexdigest())
            check(row["changed"] or row["source_sha256"] == row["sha256"], "그대로 유지할 이미지가 변경됐습니다.")
            rows.append(row)
    changed = sum(row["changed"] for row in rows)
    if changed:
        glb_images.pack(dst, doc, parts)
    else:
        copy(src, dst)
    # pack only updates byte offsets and lengths. Every non-image buffer and all
    # material, UV, sampler and accessor declarations must survive byte-for-byte.
    check(glb_images.views(dst) == (doc, parts), "LOD GLB 재질 또는 버퍼 검증 실패")
    if rows:
        verification = glb_images.reimport(dst, objects, rows, source)
        triangles = sum(n * count for (n, _), count in objects.items())
    else:
        verification = {}
        batch_check.inspect(dst, verification)
        verification.update(passed=True, image_bindings=0)
        triangles = verification["triangles"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    check(original == digest(src), "LOD 텍스처 작업 중 원본 GLB가 변경됐습니다.")
    return dict(passed=True, source_sha256=original, target_sha256=digest(dst), limit=limit,
                triangles=triangles, changed=changed, images=rows, before=stats(src, rows, "before"),
                after=stats(dst, rows, "after"), roundtrip=verification)


def planned(jobs):
    check(isinstance(jobs, list) and jobs, "LOD 이미지 작업 목록이 비었습니다.")
    outputs = set()
    for job in jobs:
        src, target = Path(job["source"]), Path(job["target"])
        limit = job.get("limit")
        check(limit is None or type(limit) is int and limit in LIMITS, f"LOD 이미지 상한 오류  {limit}")
        check(src.is_absolute() and target.is_absolute() and src.is_file() and target.parent.is_dir()
              and src.suffix.lower() == target.suffix.lower() == ".glb", "입출력 GLB 절대 경로를 확인하세요.")
        target = target.parent.resolve() / target.name
        for path in (target, target.with_suffix(".maps.json")):
            if path in outputs or path.exists() or path.is_symlink():
                raise FileExistsError(path)
            outputs.add(path)
        yield src.resolve(), target, limit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    check(bpy.app.background, "백그라운드 Blender 전용입니다.")
    jobs = list(planned(read(args.plan)["jobs"]))
    # Validate the entire plan first. No target is created when a later resize fails.
    with ExitStack() as work:
        pending, cache = [], {}
        for src, target, limit in jobs:
            # Mobile levels often share one cap. Retain only that cap's compressed images.
            if pending and limit != pending[-1][2]["limit"]:
                cache.clear()
            folder = Path(work.enter_context(TemporaryDirectory(dir=target.parent)))
            dst = folder / "model.glb"
            pending.append((dst, target, process(src, dst, limit, cache)))
        for dst, target, report in pending:
            copy(dst, target)
            write(target.with_suffix(".maps.json"), report)


if __name__ == "__main__":
    main()
