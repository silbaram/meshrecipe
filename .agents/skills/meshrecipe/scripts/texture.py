"""Opt-in PBR derivation. Keep texture-free job receipts and the source untouched."""
from hashlib import sha256
import json
import re
import struct
from pathlib import Path, PureWindowsPath

import budget
import glb_stats
import targets
from records import SCRIPTS, STAGES, checked_spec, digest, read, require_unused, staged_output, verify, write

MAPS = ("base_color", "roughness", "metallic", "normal")


def unique(pairs):
    data = {}
    for key, val in pairs:
        if key in data:
            raise ValueError(f"중복된 재질 또는 키  {key}")
        data[key] = val
    return data


def recipes(path):
    """Return only the files for inventory checks. Application uses the complete plan."""
    return read_plan(path)[0]


def read_plan(path):
    if path is None:
        return {}, None
    path = path.resolve(strict=True)
    raw = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if (not isinstance(raw, dict) or raw.keys() - {"materials", "model_uv"}
            or not isinstance(raw.get("materials"), dict) or not raw["materials"]):
        raise ValueError("materials에 재질 이름별 맵을 하나 이상 지정하세요.")
    uv = raw.get("model_uv")
    if "model_uv" in raw:
        if (not isinstance(uv, dict) or set(uv) != {"source_sha256", "slots"}
                or not isinstance(uv["source_sha256"], str) or not re.fullmatch("[0-9a-f]{64}", uv["source_sha256"])
                or not isinstance(uv["slots"], dict) or not uv["slots"]
                or uv["slots"].keys() - raw["materials"].keys()
                or any(not isinstance(name, str) or not name.strip() for name in uv["slots"].values())):
            raise ValueError("전용 UV의 모델 해시와 재질별 UV 이름을 확인하세요.")
    for name, group in raw["materials"].items():
        if not name.strip() or not isinstance(group, dict) or not group or set(group).difference(MAPS):
            raise ValueError(f"재질 이름 또는 맵 종류 오류  {name!r}  {MAPS}")
        for channel, rel in group.items():
            if (not isinstance(rel, str) or not rel.strip() or ":" in rel
                    or PureWindowsPath(rel).anchor or ".." in PureWindowsPath(rel).parts):
                raise ValueError(f"{name} / {channel}에 재질 폴더 안의 상대 경로를 쓰세요.")
            file = (path.parent / rel).resolve()
            if (not file.is_relative_to(path.parent) or not file.is_file()
                    or file.suffix.lower() not in {".png", ".jpg", ".jpeg"}):
                raise ValueError(f"로컬 PNG 또는 JPEG 파일을 확인하세요  {name} / {rel}")
            group[channel] = file
    return raw["materials"], uv


def check_model_uv(uv, source_sha, mode):
    if uv and uv["source_sha256"] != source_sha:
        raise ValueError("전용 UV에 등록된 모델과 실제 적용 대상이 다릅니다.")
    if uv and mode == "replace":
        raise ValueError("전용 UV가 지정된 재질에는 --uv replace를 사용할 수 없습니다.")


def required_layers(uv, bindings):
    """A derived mesh exports one UV set. Resolve requirements from faces actually in use."""
    if not uv:
        return {}
    slots, required, found = uv["slots"], {}, set()
    for obj, counts in bindings.items():
        used = {slot for slot, count in counts.items() if count and slot in slots}
        layers = {slots[slot] for slot in used}
        if len(layers) > 1:
            raise ValueError(f"{obj} 메시에서 서로 다른 전용 UV를 요청했습니다  {sorted(layers)}")
        if layers:
            required[obj] = layers.pop()
            found.update(used)
    if slots.keys() - found:
        raise ValueError(f"전용 UV를 사용할 재질이 없습니다  {sorted(slots.keys() - found)}")
    return required


def inspect_glb(path, expected, sizes=None):
    """Verify texture bindings and original encoded bytes inside the GLB, without external URIs."""
    try:
        return _inspect_maps(path, expected, sizes)
    except (IndexError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("GLB 이미지 또는 UV 참조 오류") from exc


def _inspect_maps(path, expected, sizes):
    doc, binary, size, stats = glb_stats.measured_document(path)
    used = doc["buffers"][0]["byteLength"]
    integer = glb_stats._integer
    signatures, assigned, dimensions = {}, {}, {}
    with path.open("rb") as stream:
        for i, img in enumerate(doc.get("images", [])):
            if "uri" in img or img.get("mimeType") != "image/png":
                raise ValueError("GLB에는 내장 PNG만 허용합니다.")
            view = doc["bufferViews"][integer(img["bufferView"])]
            pos, length = integer(view.get("byteOffset", 0)), integer(view["byteLength"], 1)
            if integer(view["buffer"]) != 0 or pos + length > used:
                raise ValueError("GLB 이미지 범위 오류")
            stream.seek(size - binary + pos)
            data = stream.read(length)
            signatures[i] = sha256(data).hexdigest()
            if sizes is not None:
                if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
                    raise ValueError("GLB PNG 형식 오류")
                dimensions[i] = list(struct.unpack_from(">II", data, 16))
    for mat in doc.get("materials", []):
        pbr = mat.get("pbrMetallicRoughness", {})
        for key, ref in (("base_color", pbr.get("baseColorTexture")),
                         ("metallic_roughness", pbr.get("metallicRoughnessTexture")),
                         ("normal", mat.get("normalTexture"))):
            if ref is None:
                continue
            if integer(ref.get("texCoord", 0)) != 0 or ref.get("extensions") or ref.get("scale", 1) != 1:
                raise ValueError(f"GLB 텍스처 좌표 또는 배율 오류  {mat['name']} / {key}")
            texture = doc["textures"][integer(ref["index"])]
            source = integer(texture["source"])
            if sizes is not None:
                entry = sizes[mat["name"]][key]
                actual = dimensions[source]
                if (actual != entry["after"] or any(x > y for x, y in zip(actual, entry["before"]))
                        or (entry["limit"] and max(actual) > entry["limit"])):
                    raise ValueError(f"내장 이미지 해상도 불일치  {mat['name']} / {key}")
            assigned.setdefault(mat["name"], {})[key] = signatures[source]
    if assigned != expected:
        raise ValueError("GLB 재질별 이미지 연결 또는 내장 이미지 해시 불일치")
    for mesh in doc["meshes"]:
        for row in mesh["primitives"]:
            attrs = row["attributes"]
            if "TEXCOORD_0" not in attrs:
                raise ValueError("GLB TEXCOORD_0 누락")
            count = glb_stats.float_attribute_count(doc, attrs["TEXCOORD_0"], used, "TEXCOORD_0")
            if count != doc["accessors"][attrs["POSITION"]]["count"]:
                raise ValueError("GLB UV 형식 또는 개수 오류")
    return dict(**stats, embedded_images=len(signatures), maps=assigned)


def purpose_args(parser):
    parser.add_argument("--purpose", choices=targets.PURPOSES, help="용도별 삼각형 예산과 텍스처 상한")
    parser.add_argument("--texture-limit", type=int, choices=targets.TEXTURE_LIMITS, help="기본색 긴 변 상한(px)")


def settings(args, spec=None):
    """Explicit options win. Jobs created before joint optimization stay opt-in."""
    if spec is None:
        spec = checked_spec(args.job.resolve(strict=True)) if args.job else {}
    saved = spec.get("optimization", {})
    purpose = getattr(args, "purpose", None)
    limit = getattr(args, "texture_limit", None)
    if purpose is None and (saved.get("texture_limit") is not None or getattr(args, "command", None) == "optimize"):
        purpose = spec.get("purpose")
    if limit is None and purpose == spec.get("purpose"):
        limit = saved.get("texture_limit")
    return purpose, targets.texture_limit(purpose, limit)


def geometry_request(args, spec, purpose):
    """A map-size override alone must never activate a triangle reduction."""
    request = getattr(args, "tri_budget", None) or spec.get("tri_budget")
    if purpose or getattr(args, "command", None) == "optimize" or type(request) is int:
        return request if request is not None else ("auto" if purpose else None)
    # For pre-profile jobs, texture --job used the final model. Keep that behavior
    # until the user supplies a purpose. A standalone --tri-budget auto is intentional.
    return None if spec.get("purpose") else request


def output_spec(args):
    """Protect all source revisions, the geometry cache and the library from new outputs."""
    if not args.job:
        return {}
    job = args.job.resolve(strict=True)
    spec = checked_spec(job)
    destination = args.out.resolve()
    protected = [(job / name).resolve() for name in (*STAGES, "final", "optimized")]
    if spec.get("library"):
        protected.append(Path(spec["library"]).resolve())
    if any(destination.is_relative_to(folder) for folder in protected):
        raise ValueError("작업 단계, final, optimized, 라이브러리 밖에 재질 결과를 저장하세요.")
    return spec


def map_args(p, required):
    kind = p.add_mutually_exclusive_group(required=required)
    kind.add_argument("--manifest", type=Path, help="재질별 PNG/JPEG 맵을 지정한 JSON")
    kind.add_argument("--pack", type=Path, help="materials에서 만든 계획과 incoming 폴더가 있는 경로")
    if required:
        kind.add_argument("--uv-only", action="store_true", help="텍스처를 붙이지 않고 UV만 준비")
    p.add_argument("--uv", choices=("auto", "keep", "replace"), default="auto")
    p.add_argument("--size", type=int, default=800, help="검수 렌더 크기")


def arguments(commands):
    p = commands.add_parser("texture", help="정적 모델에서 UV 또는 PBR 재질을 적용한 사본을 만들고 GLB를 검사합니다.")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--blend", type=Path, help="단색 Principled 모델")
    src.add_argument("--job", type=Path, help="채택본 final/model.blend가 있는 작업 폴더")
    purpose_args(p)
    map_args(p, True)
    p.add_argument("--out", type=Path, required=True, help="아직 존재하지 않는 새 출력 폴더")


def summary(stage, audit):
    """Keep geometry costs separate from encoded map sizes in the delivery report."""
    if "images" in audit:
        rows = audit["images"]
        count = audit["triangles"]
        first, last = audit["before_glb"]["bytes"], audit["after_glb"]["bytes"]
        model = f"형상 유지 · 삼각형 {count:,}개"
        size = f"GLB {first / 2**20:.2f} → {last / 2**20:.2f} MiB"
    else:
        rows = [entry for maps in audit["map_sizes"].values() for entry in maps.values()]
        count = audit["source"]["triangles"]
        geo = audit["geometry"]
        model = f"삼각형 {geo['before']:,} → {count:,}개" if geo else f"형상 유지 · 삼각형 {count:,}개"
        if geo and len(geo.get("attempts", [])) > 1:
            model += " · 감축 목표 " + " → ".join(f"{row['percent']}%" for row in geo["attempts"])
        size = f"결과 GLB {audit['glb']['bytes'] / 2**20:.2f} MiB"
    changed = sum(row["before"] != row["after"] for row in rows)
    limit = audit["texture_limit"]
    label = f"기본색 상한 {limit:,}px" if limit else "해상도 유지"
    text = [f"# MeshRecipe · {audit['purpose'] or '사용자 지정'}", "", model, "", size, "",
            f"{label} · 내장 이미지 {len(rows)}장 중 {changed}장 축소", "",
            "Blender GLB 재입력 검사 통과 · [검사 기록](audit.json) · [결과 GLB](model.glb)"]
    (stage / "report.md").write_text("\n".join(text) + "\n", encoding="utf-8")


def repack(args, blender_exe, invoke):
    """A finished GLB has no trustworthy part locks. Check its geometry budget, never decimate it."""
    src = args.glb.resolve(strict=True)
    if not args.out or not src.is_file() or src.suffix.lower() != ".glb":
        raise ValueError("내장 이미지가 있는 GLB와 --out 새 폴더가 필요합니다.")
    if args.manifest or args.pack or args.uv != "auto" or args.size != 800:
        raise ValueError("--glb는 기존 UV와 이미지만 사용합니다.")
    if args.tri_budget == "auto" and args.purpose not in targets.PROPS:
        raise ValueError("비율 감축은 --job에서만 지원합니다. GLB는 소품 용도 또는 숫자 상한을 지정하세요.")
    purpose, limit = settings(args)
    if not limit:
        raise ValueError("--purpose 또는 --texture-limit이 필요합니다.")
    cap = args.tri_budget if isinstance(args.tri_budget, int) else None
    if cap is None and purpose in targets.PROPS:
        cap = targets.PROPS[purpose].triangles
    out = args.out.absolute()
    require_unused(out)
    original = digest(src)
    with staged_output(out, ".images-") as stage:
        options = ["--source", src, "--out", stage, "--limit", limit]
        if cap:
            options += ["--budget", cap]
        invoke(blender_exe(), SCRIPTS / "glb_images.py", options, stage, stage / "build.log")
        audit = read(stage / "audit.json")
        if (not audit["passed"] or not audit["roundtrip"]["passed"] or digest(src) != original
                or original != audit["source_sha256"] or digest(stage / "model.glb") != audit["glb_sha256"]
                or (cap and audit["triangles"] > cap) or audit["limit"] != limit
                or any(max(row["after"]) > targets.map_limit(row["role"], limit, row["tier"])
                       for row in audit["images"])):
            raise ValueError("GLB 텍스처 검증 실패 또는 파일 변경")
        audit.update(purpose=purpose, texture_limit=limit)
        summary(stage, audit)
        write(stage / "audit.json", audit, replace=True)
    print(out)
    print(json.dumps(dict(purpose=purpose, geometry="unchanged", triangles=audit["triangles"], texture_limit=limit,
                          images=len(audit["images"]), before=audit["before_glb"]["bytes"],
                          after=audit["after_glb"]["bytes"], passed=True), ensure_ascii=False))
    return audit["glb_sha256"]


def _check_maps(report, plans, hashes):
    """Match every requested input to the worker's receipt and each exported image role."""
    inputs = {name: {key: hashes[file] for key, file in group.items()} for name, group in plans.items()}
    if report.get("inputs") != inputs:
        raise ValueError("재질별 원본 이미지가 요청과 다릅니다.")
    roles = {name: {"metallic_roughness" if k in ("metallic", "roughness") else k for k in group}
             for name, group in plans.items()}
    maps = report["glb"]["maps"]
    if (not isinstance(maps, dict) or maps.keys() != roles.keys()
            or any(not isinstance(maps[name], dict) or maps[name].keys() != keys for name, keys in roles.items())):
        raise ValueError("GLB의 재질별 맵 종류가 요청과 다릅니다.")


def run(args, blender_exe, invoke, *, expected_sha=None):
    blend = (args.blend or args.job / "final/model.blend").resolve(strict=True)
    if not blend.is_file() or blend.suffix.lower() != ".blend" or not 64 <= args.size <= 4096:
        raise ValueError("입력 .blend와 렌더 크기(64~4096)를 확인하세요.")
    out = args.out.absolute()
    if out.exists() or out.is_symlink():
        raise ValueError(f"이미 존재하는 경로입니다  {out}")
    spec = output_spec(args)
    purpose, limit = settings(args, spec)
    plans, uv = read_plan(args.manifest)
    original = blend
    geometry = None
    if args.job:
        job = args.job.resolve(strict=True)
        request = geometry_request(args, spec, purpose)
        if request is not None:
            blend, verified_sha, geometry = budget.for_texture(job, request, purpose, blender_exe, invoke)
        else:
            _, picked, _, _ = budget.selected(job)
            if digest(picked / "model.blend") != digest(original):
                raise ValueError("채택 이후 원본이 변경되었습니다.")
    inputs = {blend, original, *(file for group in plans.values() for file in group.values())}
    options = ["--blend", blend, "--uv", args.uv, "--size", args.size]
    if limit:
        options += ["--texture-limit", limit]
    if args.manifest:
        inputs.add(args.manifest.resolve())
        options += ["--manifest", args.manifest.resolve()]
    hashes = {path: digest(path) for path in inputs}
    check_model_uv(uv, hashes[blend], args.uv)
    if ((expected_sha and hashes[original] != expected_sha)
            or (geometry and (hashes[blend] != verified_sha or hashes[original] != geometry["original_sha256"]))):
        raise ValueError("원본 모델이 변경되었습니다.")
    with staged_output(out, ".texture-") as stage:
        invoke(blender_exe(), SCRIPTS / "pbr_worker.py", [*options, "--out", stage], stage, stage / "build.log")
        report = read(stage / "audit.json")
        _check_maps(report, plans, hashes)
        verify(stage, report["artifacts"])
        if (report["source_sha256"] != hashes[blend]
                or any(section.get("passed") is not True for section in
                       (report, report["roundtrip"], report["materials"], report["uv"]))
                or report["texture_limit"] != limit
                or report["uv"].get("required_layers") != required_layers(uv, report["materials"]["source"]["bindings"])
                or (geometry and report["source"]["triangles"] != geometry["after"])
                or report["uv"]["objects"] != report["source"]["objects"]
                or not {"model.glb", "model.blend", "angle.png", "roundtrip.png"} <= report["artifacts"].keys()
                or any(digest(path) != val for path, val in hashes.items())):
            raise ValueError("UV·재질 검사 실패 또는 파일 변경")
        report.update(purpose=purpose, geometry=geometry)
        summary(stage, report)
        write(stage / "audit.json", report, replace=True)
    print(out)
    print(json.dumps(dict(objects=report["source"]["objects"], triangles=report["source"]["triangles"],
                          images=report["glb"]["embedded_images"], purpose=purpose, texture_limit=limit,
                          glb_bytes=report["glb"]["bytes"], passed=True), ensure_ascii=False))
    return report["artifacts"]["model.glb"]
