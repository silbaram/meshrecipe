"""Static LOD packages with self-contained GLBs and optional engine adapters."""
import json
from hashlib import sha256
import math
import subprocess
from pathlib import Path

import batch
import game_parts
import game_profiles
import game_share
import glb_stats
import mesh_batch
from game_evidence import physics_evidence, valid_report, visual_evidence
from game_profiles import GODOT_FILES, IMAGE_LIMITS
from records import SCRIPTS, digest, read, require_unused, staged_output, write

RATIOS = (1., .5, .225, .09)
PIXELS = (480, 210, 80)
TEXTURE_LIMITS = {"desktop": (2048, 1024, 512, 256), "mobile": (512, 512, 256, 256)}


def arguments(commands):
    p = commands.add_parser("game", help="정적 GLB에서 검증한 LOD와 게임 엔진용 패키지 생성")
    p.add_argument("--glb", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--ratios", type=float, nargs="+", default=RATIOS, help="1부터 감소하는 1~4단계 감축 설정")
    p.add_argument("--pixels", type=float, nargs="+", help="화면상 지름 하한, 마지막 0 포함")
    batch.merge_options(p)
    p.add_argument("--fbx", action="store_true", help="단계별 FBX도 생성하고 Blender 재입력 검사")
    p.add_argument("--godot", action="store_true", help="Godot 4 데모와 측정 프로젝트 포함")
    p.add_argument("--verify-godot", type=Path, metavar="EXE", help="Godot 실행 파일로 화면·전환·물리 검사 후 발행")
    p.add_argument("--preset", choices=("godot", "unity", "unreal", "all"), help="엔진별 패키지와 가져오기 설정")
    profiles = " (--preset 또는 Godot 출력에서만 사용)"
    p.add_argument("--copies", type=int, default=1, help="장면에서 예상하는 동일 모델 배치 수" + profiles)
    p.add_argument("--instancing", choices=("auto", "on", "off"), default="auto",
                   help="엔진별 인스턴싱 기본값 또는 수동 지정" + profiles)
    p.add_argument("--groups", type=Path, help="가동부별 노드 목록 및 선택적 축과 중심 힌트 JSON")
    p.add_argument("--pivots", action="store_true", help="가동부별 회전 중심 계산")
    p.add_argument("--colliders", action="store_true", help="고정 충돌체와 가동부별 상자·원통 생성")
    policy = p.add_mutually_exclusive_group()
    policy.add_argument("--texture-profile", choices=tuple(TEXTURE_LIMITS), help="LOD별 내장 PBR 해상도 상한")
    policy.add_argument("--texture-limits", nargs="+", type=int, help="LOD별 긴 변 상한, 미지정 시 원본 유지")


def map_limits(args):
    limits = args.texture_limits
    if args.texture_profile:
        limits = TEXTURE_LIMITS[args.texture_profile][:len(args.ratios)]
    if limits and (len(limits) != len(args.ratios) or any(n not in IMAGE_LIMITS for n in limits)
                   or any(a < b for a, b in zip(limits, limits[1:]))):
        raise ValueError("LOD 수와 같은 개수로 256~4096의 2의 거듭제곱 상한을 같거나 작게 지정하세요.")
    return limits


def _run_plan(exe, invoke, temp, script, step, data, *, filename=None):
    plan = temp / (filename or f"{step}.json")
    write(plan, data)
    invoke(exe, SCRIPTS / script, ["--plan", plan], temp, temp / f"{step}.log")


def resize_levels(inputs, limits, exe, invoke, temp):
    jobs = [dict(source=str(src), target=str(temp / f"maps{i}.glb"), limit=limit)
            for i, (src, limit) in enumerate(zip(inputs, limits, strict=True))]
    _run_plan(exe, invoke, temp, "game_maps.py", "maps", dict(jobs=jobs))
    return [Path(job["target"]) for job in jobs]


def thresholds(ratios, pixels):
    if not 1 <= len(ratios) <= 4 or ratios[0] != 1 or not all(
            0 < b < a for a, b in zip(ratios, ratios[1:])):
        raise ValueError("비율은 1부터 시작하여 양수로 감소하는 1~4개 값이어야 합니다.")
    if pixels is None:
        pixels = [*PIXELS[:len(ratios)-1], 0]
    if len(pixels) != len(ratios) or pixels[-1] != 0 or not all(
            math.isfinite(a) and a > b for a, b in zip(pixels, pixels[1:])):
        raise ValueError("화면 지름은 LOD 수만큼 감소하는 값이며 마지막은 0이어야 합니다.")
    return pixels


def inspect_source(path, *, by_prefix=False):
    doc, images, nodes, _, stats = mesh_batch._read(path)
    slots = {k: [(mat, tuple(attrs)) for mat, attrs, _ in rows] for k, rows in nodes.items()}
    if by_prefix:
        stats["prefix_triangles"] = mesh_batch.prefix_triangles(mesh_batch.node_triangles(nodes))
    return mesh_batch._metadata(doc), images, slots, stats


def verify_godot(stage, executable):
    """Run only the packaged adapter. Bind both checks to the exact export."""
    signature = digest(stage / "manifest.json")
    checks = stage / "Checks"
    jobs = [(["--disable-vsync", "--", "quality", checks / "visual"], checks / "visual/quality.json")]
    manifest = read(stage / "manifest.json")
    if "parts" in manifest:
        jobs.append((["--headless", "--script", "res://physics_check.gd", "--", checks / "physics.json"],
                     checks / "physics.json"))
    checks.mkdir()
    for flags, report in jobs:
        cmd = [executable, "--path", stage / "Godot", "--audio-driver", "Dummy", "--log-file",
               checks / (report.stem + ".log"), *flags]
        try:
            result = subprocess.run(cmd, cwd=stage, timeout=180, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"Godot 검사 시간 초과  {report.name}") from exc
        data = read(report) if report.is_file() else {}
        if result.returncode or not valid_report(report.stem, data, manifest, signature):
            data = data if isinstance(data, dict) else {}
            issues = [item for key in ("views", "switch_pairs") if isinstance(data.get(key), list)
                      for item in data[key] if isinstance(item, dict) and item.get("passed") is not True]
            details = issues[:2] or data.get("error") or result.stdout[-700:].decode("utf-8", "replace") or "검사 기록 누락 또는 불일치"
            raise ValueError(f"Godot 검증 실패  {report.name}  {details}")
    if digest(stage / "manifest.json") != signature or any(
            digest(stage / row["glb"]) != row["glb_sha256"] for row in manifest["levels"]):
        raise ValueError("Godot 검사 중 매니페스트 또는 GLB가 변경되었습니다.")


def _part_plan(args, source, slots):
    keep = None if args.merge_static is None else batch.protected(args.merge_static)
    parts_plan = None
    groups = None
    if args.pivots or args.colliders:
        groups = game_parts.load_groups(args.groups) if args.groups else None
        parts_plan = game_parts.plan(source, groups, args.colliders, args.pivots)
        if keep is not None:
            keep.update(n for g in parts_plan["groups"] for n in g["nodes"])
            if groups is None and args.merge_by_prefix:
                groups = {g["name"]: g["nodes"] for g in parts_plan["groups"]}
    if keep and keep - slots.keys():
        raise ValueError(f"누락된 부품  {sorted(keep - slots.keys())}")
    return parts_plan, keep, groups


def _mapped_textures(source, target, limit, folder, expected):
    report = read(target.with_suffix(".maps.json"))
    if not (report["passed"] and report["source_sha256"] == digest(source)
            and report["target_sha256"] == digest(target) and report["limit"] == limit):
        raise ValueError(f"{folder.name} 텍스처 파일 불일치")
    meta, blobs, slots, stats = inspect_source(target)
    if (meta, slots, stats["triangles"]) != expected:
        raise ValueError(f"{folder.name} 텍스처 변경 후 재질 또는 형상 정보 불일치")
    write(folder / "maps.json", report)
    return blobs, report["after"]["rgba8_mip_bytes"]


def _pack_mesh(raw, folder, keep, merged, *, by_prefix, groups):
    if keep is not None:
        try:
            report = mesh_batch.merge(raw, merged, keep, by_prefix=by_prefix, groups=groups)
            raw = merged
        except mesh_batch.NoStaticPair as error:
            report = dict(skipped=str(error))
        write(folder / "batch.json", report)
    path = folder / "model.glb"
    shared = game_share.share(raw, path)
    if not shared["passed"]:
        raise ValueError(f"{folder.name} 메시 공유 검증 실패")
    write(folder / "sharing.json", shared)
    return path, shared


def _verify_exports(stage, levels, fbx_enabled, exe, invoke, temp):
    outputs = [str(stage / level["glb"]) for level in levels]
    _run_plan(exe, invoke, temp, "game_lod.py", "check",
              dict(verify=outputs, by_prefix="prefix_triangles" in levels[0]))
    if fbx_enabled:
        invoke(exe, SCRIPTS / "game_fbx.py",
               ["--glb", *outputs, "--out", *(Path(p).parent for p in outputs)], temp, temp / "fbx.log")
    for entry in levels:
        path = stage / entry["glb"]
        folder = path.parent
        reports = [read(folder / "glb.json")]
        if "prefix_triangles" in entry and reports[0].get("prefix_triangles") != entry["prefix_triangles"]:
            raise ValueError(f"{folder.name} GLB 재입력 후 접두사별 삼각형 수 불일치")
        if fbx_enabled:
            fbx = read(folder / "fbx.json")
            if fbx["source_sha256"] != entry["glb_sha256"] or fbx["fbx_sha256"] != digest(folder / "model.fbx"):
                raise ValueError("FBX 입력 또는 출력 해시 불일치")
            entry.update(fbx=f"{folder.name}/model.fbx", fbx_sha256=fbx["fbx_sha256"])
            reports.append(fbx)
        if digest(path) != entry["glb_sha256"] or not all(
                result["passed"] and all(result[key] == entry[key] for key in ("triangles", "objects"))
                for result in reports):
            raise ValueError(f"{folder.name} 재입력 검사 실패")


def _save_failure(out, failure, original, parts_plan, *, by_prefix):
    """Retain diagnostics outside the discarded stage, never a failed package."""
    report = read(failure)
    last = report["last_passed"]
    groups = parts_plan["groups"] if parts_plan else []
    totals = last.pop("node_triangles")
    last.update(game_parts.group_counts(totals, groups, last["triangles"]))
    if by_prefix:
        last["prefix_triangles"] = mesh_batch.prefix_triangles(totals)
    report.update(schema=1, published=False, source_sha256=original)
    index = 1
    while True:
        suffix = "" if index == 1 else f"-{index}"
        path = out.with_name(f"{out.name}.lod-failure{suffix}.json")
        try:
            write(path, report)
            return path
        except FileExistsError:
            index += 1


def build(args, exe, invoke, temp, stage):
    source = args.glb.resolve(strict=True)
    original = digest(source)
    pixels = thresholds(args.ratios, args.pixels)
    metadata, images, slots, stats = inspect_source(source)
    names = [mat.get("name") for mat in (metadata[0][0] or [])]
    parts_plan, keep, groups = _part_plan(args, source, slots)
    try:
        _run_plan(exe, invoke, temp, "game_lod.py", "lod", dict(source=str(source), ratios=args.ratios),
                  filename="plan.json")
    except ValueError as exc:
        failure = temp / "lod-failure.json"
        if not failure.is_file():
            raise
        try:
            if digest(source) != original:
                raise ValueError("작업 도중 원본 파일이 변경되었습니다.")
            path = _save_failure(args.out.absolute(), failure, original, parts_plan,
                                 by_prefix=args.merge_by_prefix)
        except (OSError, ValueError, KeyError) as error:
            raise ValueError(f"{exc}\nLOD 진단 저장 실패  {error}") from exc
        raise ValueError(f"{exc}\nLOD 진단  {path}") from exc
    geometry = read(temp / "geometry.json")
    manifest = dict(schema=1, source_sha256=original, source_stats=stats,
                    center=geometry["center"], floor_y=geometry["floor_y"],
                    radius=geometry["radius"], cell_size=geometry["radius"]*20,
                    shared_materials=bool(names and all(names) and len(set(names)) == len(names)),
                    levels=[])
    inputs = [source, *(temp / f"level{i}.glb" for i in range(1, len(args.ratios)))]
    limits = map_limits(args)
    mapped = resize_levels(inputs, limits, exe, invoke, temp) if limits and images else None
    material_sets = {}
    resident = {}
    if limits:
        manifest["texture_limits"] = list(limits)
    previous = stats["triangles"] + 1
    for i, (ratio, minimum, audit) in enumerate(zip(args.ratios, pixels, geometry["levels"], strict=True)):
        name = f"LOD{i}"
        folder = stage / name
        folder.mkdir()
        raw = inputs[i]
        meta, blobs, parts, measured = inspect_source(raw, by_prefix=args.merge_by_prefix)
        count = measured["triangles"]
        if not (0 < count < previous and count == audit["triangles"] and slots == parts
                and meta == metadata and images == blobs):
            raise ValueError(f"{name} 단계별 삼각형·부품·재질·이미지 검사 실패")
        previous = count
        if mapped:
            blobs, mip_bytes = _mapped_textures(raw, mapped[i], limits[i], folder, (metadata, slots, count))
            raw = mapped[i]
        key = tuple(sha256(b).digest() for b in blobs)
        set_id = material_sets.setdefault(key, len(material_sets))
        if mapped:
            resident[set_id if manifest["shared_materials"] else i] = mip_bytes
        path, shared = _pack_mesh(raw, folder, keep, temp / f"batch{i}.glb",
                                 by_prefix=args.merge_by_prefix, groups=groups)
        doc, _, _, storage = glb_stats.measured_document(path)
        entry = dict(lod=i, glb=f"{name}/model.glb", glb_sha256=digest(path), min_pixels=minimum,
                     material_set=set_id,
                     requested_ratio=ratio, **audit, objects=shared["meshes_before"],
                     meshes=shared["meshes_after"], **storage)
        if args.merge_by_prefix:
            # LODs reduce independently. Compare each export to its own pre-merge geometry.
            entry["prefix_triangles"] = measured["prefix_triangles"]
        if parts_plan:
            entry.update(game_parts.triangle_counts(doc, parts_plan["groups"], count))
            if i == 0:
                indices = {doc["nodes"][ref]["name"]: j for j, ref in enumerate(doc["scenes"][0]["nodes"])}
                for group in parts_plan["groups"]:
                    group["node_indices"] = [indices[n] for n in group["nodes"]]
        manifest["levels"].append(entry)
    manifest["reuse_material_sets"] = manifest["shared_materials"]
    manifest["shared_materials"] = manifest["shared_materials"] and len(material_sets) == 1
    if mapped:
        initial = read(stage / "LOD0" / "maps.json")["before"]["rgba8_mip_bytes"]
        total = sum(resident.values())
        manifest["texture_memory"] = dict(source_set_rgba8_mips=initial,
                                          resident_sets=len(resident), resident_rgba8_mips=total,
                                          exceeds_source_set=total > initial)
    if parts_plan:
        parts_plan["group_triangles_include_children"] = False
        manifest["parts"] = parts_plan
    _verify_exports(stage, manifest["levels"], args.fbx, exe, invoke, temp)
    if args.godot:
        game_profiles.copy_godot(stage)
    if args.preset:
        manifest["profiles"] = game_profiles.create(stage, manifest, args.preset, args.copies, args.instancing)
    if args.godot:
        manifest["placement"] = game_profiles.placement("godot", args.copies, args.instancing, len(manifest["levels"]))
    if digest(source) != original:
        raise ValueError("작업 도중 원본 파일이 변경되었습니다.")
    write(stage / "manifest.json", manifest)
    if args.verify_godot:
        verify_godot(stage, args.verify_godot)
    return [level["triangles"] for level in manifest["levels"]]


def run(args, blender_exe, invoke):
    engines = game_profiles.targets(args.preset)
    game_profiles.placement("godot", args.copies, args.instancing)
    if not (engines or args.godot or args.verify_godot) and (args.copies != 1 or args.instancing != "auto"):
        raise ValueError("--copies와 --instancing은 --preset 또는 Godot 출력에 사용하세요.")
    if args.verify_godot:
        args.verify_godot = args.verify_godot.resolve(strict=True)
        if not args.verify_godot.is_file():
            raise ValueError("Godot 실행 파일을 지정하세요.")
        args.godot = True
    args.godot = args.godot or "godot" in engines
    args.fbx = args.fbx or bool({"unity", "unreal"}.intersection(engines))
    if args.groups and not (args.pivots or args.colliders):
        raise ValueError("--groups에는 --pivots 또는 --colliders를 함께 지정하세요.")
    map_limits(args)
    out = args.out.absolute()
    require_unused(out)
    if not args.glb.is_file() or args.glb.suffix.lower() != ".glb":
        raise ValueError("정적 GLB 파일을 지정하세요.")
    thresholds(args.ratios, args.pixels)
    with staged_output(out, ".game-", "package") as stage:
        try:
            counts = build(args, blender_exe(), invoke, stage.parent, stage)
        except (TypeError, IndexError, AttributeError, OverflowError) as exc:
            raise ValueError(f"입력 파일 또는 검사 결과 형식 오류  {exc}") from exc
    print(json.dumps(dict(manifest=str(out / "manifest.json"), triangles=counts,
                          fbx=args.fbx, godot=args.godot), ensure_ascii=False))
