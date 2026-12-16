"""Static LOD packages with self-contained GLBs and optional engine adapters."""
import json
from hashlib import sha256
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import batch
import game_parts
import game_profiles
import game_share
import glb_stats
import mesh_batch
from records import SKILL, SCRIPTS, copy, digest, read, write

RATIOS = (1., .5, .225, .09)
PIXELS = (480, 210, 80)
GODOT_FILES = ("project.godot", "main.tscn", "demo.gd", "meshrecipe.gd", "parts.gd",
               "physics_check.gd", "quality.gd")
TEXTURE_LIMITS = {"desktop": (2048, 1024, 512, 256), "mobile": (512, 512, 256, 256)}


def arguments(commands):
    p = commands.add_parser("game", help="정적 GLB에서 검증한 LOD와 게임 엔진용 패키지 생성")
    p.add_argument("--glb", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--ratios", type=float, nargs="+", default=RATIOS, help="1부터 감소하는 1~4단계 감축 설정")
    p.add_argument("--pixels", type=float, nargs="+", help="화면상 지름 하한, 마지막 0 포함")
    p.add_argument("--merge-static", metavar="JSON|all", help="병합에서 제외할 노드명 배열 파일, 전부 고정이면 all")
    p.add_argument("--fbx", action="store_true", help="단계별 FBX도 생성하고 Blender 재입력 검사")
    p.add_argument("--godot", action="store_true", help="Godot 4 데모와 측정 프로젝트 포함")
    p.add_argument("--verify-godot", type=Path, metavar="EXE", help="Godot 실행 파일로 화면·전환·물리 검사 후 발행")
    p.add_argument("--preset", choices=("godot", "unity", "unreal", "all"), help="엔진별 패키지와 가져오기 설정")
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
    if limits and (len(limits) != len(args.ratios) or any(n not in (256, 512, 1024, 2048, 4096) for n in limits)
                   or any(a < b for a, b in zip(limits, limits[1:]))):
        raise ValueError("LOD 수와 같은 개수로 256~4096의 2의 거듭제곱 상한을 같거나 작게 지정하세요.")
    return limits


def resize_levels(inputs, limits, exe, invoke, temp):
    plan = temp / "maps.json"
    jobs = [dict(source=str(src), target=str(temp / f"maps{i}.glb"), limit=limit)
            for i, (src, limit) in enumerate(zip(inputs, limits, strict=True))]
    write(plan, dict(jobs=jobs))
    invoke(exe, SCRIPTS / "game_maps.py", ["--plan", plan], temp, temp / "maps.log")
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


def inspect_source(path):
    doc, images, nodes, _, stats = mesh_batch._read(path)
    slots = {k: [(mat, tuple(attrs)) for mat, attrs, _ in rows] for k, rows in nodes.items()}
    return mesh_batch._metadata(doc), images, slots, stats


def visual_evidence(data, levels):
    """Require one passing sample per view and level, even if the summary says OK."""
    camera = data["camera"]
    order = list(range(len(levels))) + list(range(len(levels)-2, -1, -1))
    if (data["level_sha256"] != [level["glb_sha256"] for level in levels]
            or camera["passed"] is not True or camera["boundaries_passed"] is not True
            or camera["samples"] != 241 or camera["order"] != order
            or [(t["from"], t["to"]) for t in camera["transitions"]] != list(zip(order, order[1:]))
            or any(t["passed"] is not True for t in camera["transitions"])):
        return False
    expected = {(v, i) for v in range(3) for i in range(1, len(levels))}
    for key, index in (("views", "lod"), ("switch_pairs", "to")):
        rows = data[key]
        if not isinstance(rows, list) or len(rows) != len(expected):
            return False
        if {(r["view"], r[index]) for r in rows} != expected:
            return False
        if any(r["passed"] is not True or r["valid"] is not True for r in rows):
            return False
    return all(r["from"] == r["to"] - 1 and
               math.isclose(r["diameter"], levels[r["from"]]["min_pixels"], rel_tol=1e-6)
               for r in data["switch_pairs"])


def physics_evidence(data, manifest):
    parts = manifest["parts"]
    groups = parts["groups"] if parts["pivots_enabled"] else []
    count = len(parts["colliders"]) if parts["colliders_enabled"] else 0
    stages = ("rest", "rotated", "restored") if groups else ("rest",)
    level = manifest["levels"][0]
    return (data["lod0_sha256"] == level["glb_sha256"] and data["mesh_count"] == level["objects"]
            and data["pivot_count"] == len(groups) == len(data["pivots"])
            and {p["name"]: p["meshes"] for p in data["pivots"]} ==
                {g["name"]: len(g["nodes"]) for g in groups}
            and data["collider_count"] == count and data["physics_hits"] == dict.fromkeys(stages, count)
            and data["crowd_cleanup"] is True)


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
        try:
            valid = (not result.returncode and data["passed"] is True and data["manifest_sha256"] == signature
                     and data["source_sha256"] == manifest["source_sha256"]
                     and (visual_evidence(data, manifest["levels"]) if report.stem == "quality"
                          else physics_evidence(data, manifest)))
        except (KeyError, IndexError, TypeError, ValueError):
            valid = False
        if not valid:
            data = data if isinstance(data, dict) else {}
            issues = [item for key in ("views", "switch_pairs") if isinstance(data.get(key), list)
                      for item in data[key] if isinstance(item, dict) and item.get("passed") is not True]
            details = issues[:2] or data.get("error") or result.stdout[-700:].decode("utf-8", "replace") or "검사 기록 누락 또는 불일치"
            raise ValueError(f"Godot 검증 실패  {report.name}  {details}")
    if digest(stage / "manifest.json") != signature or any(
            digest(stage / row["glb"]) != row["glb_sha256"] for row in manifest["levels"]):
        raise ValueError("Godot 검사 중 매니페스트 또는 GLB가 변경되었습니다.")


def build(args, exe, invoke, temp, stage):
    source = args.glb.resolve(strict=True)
    original = digest(source)
    pixels = thresholds(args.ratios, args.pixels)
    metadata, images, slots, stats = inspect_source(source)
    names = [mat.get("name") for mat in (metadata[0][0] or [])]
    keep = None if args.merge_static is None else batch.protected(args.merge_static)
    parts_plan = None
    if args.pivots or args.colliders:
        groups = game_parts.load_groups(args.groups) if args.groups else None
        parts_plan = game_parts.plan(source, groups, args.colliders, args.pivots)
        if keep is not None:
            keep.update(n for g in parts_plan["groups"] for n in g["nodes"])
    if keep and keep - slots.keys():
        raise ValueError(f"누락된 부품  {sorted(keep - slots.keys())}")
    plan = temp / "plan.json"
    write(plan, dict(source=str(source), ratios=args.ratios))
    invoke(exe, SCRIPTS / "game_lod.py", ["--plan", plan], temp, temp / "lod.log")
    geometry = read(temp / "geometry.json")
    manifest = dict(schema=1, source_sha256=original, source_stats=stats,
                    center=geometry["center"], floor_y=geometry["floor_y"],
                    radius=geometry["radius"], cell_size=geometry["radius"]*20,
                    shared_materials=bool(names and all(names) and len(set(names)) == len(names)),
                    levels=[])
    outputs = []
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
        meta, blobs, parts, measured = inspect_source(raw)
        count = measured["triangles"]
        if not (0 < count < previous and count == audit["triangles"] and slots == parts
                and meta == metadata and images == blobs):
            raise ValueError(f"{name} 단계별 삼각형·부품·재질·이미지 검사 실패")
        previous = count
        if mapped:
            report = read(mapped[i].with_suffix(".maps.json"))
            if not (report["passed"] and report["source_sha256"] == digest(raw)
                    and report["target_sha256"] == digest(mapped[i]) and report["limit"] == limits[i]):
                raise ValueError(f"{name} 텍스처 파일 불일치")
            raw = mapped[i]
            mapped_meta, blobs, layout, metrics = inspect_source(raw)
            if mapped_meta != meta or layout != slots or metrics["triangles"] != count:
                raise ValueError(f"{name} 텍스처 변경 후 재질 또는 형상 정보 불일치")
            write(folder / "maps.json", report)
        key = tuple(sha256(b).digest() for b in blobs)
        set_id = material_sets.setdefault(key, len(material_sets))
        if mapped:
            resident[set_id if manifest["shared_materials"] else i] = report["after"]["rgba8_mip_bytes"]
        if keep is not None:
            merged = temp / f"batch{i}.glb"
            try:
                report = mesh_batch.merge(raw, merged, keep)
                raw = merged
            except mesh_batch.NoStaticPair as error:
                report = dict(skipped=str(error))
            write(folder / "batch.json", report)
        path = folder / "model.glb"
        shared = game_share.share(raw, path)
        if not shared["passed"]:
            raise ValueError(f"{name} 메시 공유 검증 실패")
        write(folder / "sharing.json", shared)
        entry = dict(lod=i, glb=f"{name}/model.glb", glb_sha256=digest(path), min_pixels=minimum,
                     material_set=set_id,
                     requested_ratio=ratio, **audit, objects=shared["meshes_before"],
                     meshes=shared["meshes_after"], **glb_stats.measure(path))
        outputs.append(str(path))
        manifest["levels"].append(entry)
    manifest["reuse_material_sets"] = manifest["shared_materials"]
    manifest["shared_materials"] = manifest["shared_materials"] and len(material_sets) == 1
    if mapped:
        initial = read(stage / "LOD0" / "maps.json")["before"]["rgba8_mip_bytes"]
        manifest["texture_memory"] = dict(source_set_rgba8_mips=initial,
                                          resident_sets=len(resident), resident_rgba8_mips=sum(resident.values()),
                                          exceeds_source_set=sum(resident.values()) > initial)
    if parts_plan:
        doc = glb_stats.document(Path(outputs[0]))[0]
        indices = {doc["nodes"][ref]["name"]: i for i, ref in enumerate(doc["scenes"][0]["nodes"])}
        for group in parts_plan["groups"]:
            group["node_indices"] = [indices[n] for n in group["nodes"]]
        manifest["parts"] = parts_plan
    check = temp / "check.json"
    write(check, dict(verify=outputs))
    invoke(exe, SCRIPTS / "game_lod.py", ["--plan", check], temp, temp / "check.log")
    if args.fbx:
        invoke(exe, SCRIPTS / "game_fbx.py",
               ["--glb", *outputs, "--out", *(Path(p).parent for p in outputs)], temp, temp / "fbx.log")
    for entry in manifest["levels"]:
        path = stage / entry["glb"]
        folder = path.parent
        report = read(folder / "glb.json")
        if args.fbx:
            fbx = read(folder / "fbx.json")
            if fbx["source_sha256"] != entry["glb_sha256"] or fbx["fbx_sha256"] != digest(folder / "model.fbx"):
                raise ValueError("FBX 입력 또는 출력 해시 불일치")
            entry.update(fbx=f"{folder.name}/model.fbx", fbx_sha256=fbx["fbx_sha256"])
        if digest(path) != entry["glb_sha256"] or not all(
                result["passed"] and all(result[key] == entry[key] for key in ("triangles", "objects"))
                for result in ([report, fbx] if args.fbx else [report])):
            raise ValueError(f"{folder.name} 재입력 검사 실패")
    if args.godot:
        for name in GODOT_FILES:
            copy(SKILL / "assets" / "godot" / name, stage / "Godot" / name)
    if args.preset:
        manifest["profiles"] = game_profiles.create(stage, manifest, args.preset)
    if digest(source) != original:
        raise ValueError("작업 도중 원본 파일이 변경되었습니다.")
    write(stage / "manifest.json", manifest)
    if args.verify_godot:
        verify_godot(stage, args.verify_godot)
    return [level["triangles"] for level in manifest["levels"]]


def run(args, blender_exe, invoke):
    engines = game_profiles.targets(args.preset)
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
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    if not args.glb.is_file() or args.glb.suffix.lower() != ".glb":
        raise ValueError("정적 GLB 파일을 지정하세요.")
    thresholds(args.ratios, args.pixels)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".game-", dir=out.parent) as tmp:
        temp = Path(tmp)
        stage = temp / "package"
        stage.mkdir()
        try:
            counts = build(args, blender_exe(), invoke, temp, stage)
        except (TypeError, IndexError, AttributeError, OverflowError) as exc:
            raise ValueError(f"입력 파일 또는 검사 결과 형식 오류  {exc}") from exc
        if out.exists() or out.is_symlink():
            raise FileExistsError(out)
        stage.rename(out)
    print(json.dumps(dict(manifest=str(out / "manifest.json"), triangles=counts,
                          fbx=args.fbx, godot=args.godot), ensure_ascii=False))
