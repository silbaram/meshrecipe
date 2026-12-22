"""Check plain glTF material factors and per-part triangle assignments."""
from collections import Counter
import math

from glb_stats import _integer, document

VERSION = 1
TOLERANCE = 1e-5


def factors(material):
    pbr = material.get("pbrMetallicRoughness", {})
    ext = material.get("extensions", {})
    power = ext.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1)
    emission = material.get("emissiveFactor", [0, 0, 0])
    if (type(power) not in (int, float) or not 0 <= power < math.inf
            or not isinstance(emission, list) or len(emission) != 3
            or not all(type(v) in (int, float) and 0 <= v <= 1 for v in emission)):
        raise ValueError("GLB 발광색 또는 강도 오류")
    transmission = ext.get("KHR_materials_transmission", {}).get("transmissionFactor", 0)
    mode = material.get("alphaMode", "OPAQUE")
    rgba = pbr.get("baseColorFactor", [1, 1, 1, 1])
    # Blender can encode a constant zero alpha as a fully clipped MASK.
    if mode == "MASK" and rgba[3] == 0 and material.get("alphaCutoff", .5) > 0:
        mode = "BLEND"
    return dict(rgba=rgba, mode=mode, metallic=pbr.get("metallicFactor", 1),
                roughness=pbr.get("roughnessFactor", 1), double_sided=material.get("doubleSided", False),
                emission=[v * power for v in emission],
                transmission=transmission,
                ior=ext.get("KHR_materials_ior", {}).get("ior", 1.5) if transmission else None)


def _scene_nodes(doc):
    """Follow the default scene only. Other scenes and unused nodes are not displayed."""
    scenes = doc["scenes"]
    if "scene" not in doc and len(scenes) != 1:
        raise ValueError("여러 장면 중 기본 장면이 지정되지 않았습니다.")
    pending = list(reversed(scenes[_integer(doc.get("scene", 0))].get("nodes", [])))
    seen = set()
    while pending:
        i = _integer(pending.pop())
        if i in seen:
            raise ValueError("GLB 장면에 중복 노드 또는 순환 참조가 있습니다.")
        seen.add(i)
        node = doc["nodes"][i]
        pending.extend(reversed(node.get("children", [])))
        yield node


def wire(path):
    """Read the real exported primitives, not a second reconstruction from the blend."""
    doc, _, _ = document(path)
    values, bindings, modes, seen, presence, cutoffs = {}, {}, {}, {}, {}, {}
    for node in _scene_nodes(doc):
        if "mesh" not in node:
            continue
        part = node["name"]
        if not isinstance(part, str) or not part.strip() or part in bindings:
            raise ValueError(f"Invalid or duplicate GLB part {part}")
        counts = Counter()
        for prim in doc["meshes"][_integer(node["mesh"])]["primitives"]:
            if prim.get("mode", 4) != 4:
                raise ValueError("Expected triangles in the static GLB")
            accessor = prim["indices"] if "indices" in prim else prim["attributes"]["POSITION"]
            n = _integer(doc["accessors"][_integer(accessor)]["count"], 1)
            if n % 3:
                raise ValueError("Invalid GLB triangle count")
            name = ""
            if "material" in prim:
                index = _integer(prim["material"])
                mat = doc["materials"][index]
                name = mat["name"]
                if not isinstance(name, str) or not name.strip() or seen.setdefault(name, index) != index:
                    raise ValueError(f"Ambiguous material {name}")
                if name not in values:
                    modes[name] = mat.get("alphaMode", "OPAQUE")
                    if modes[name] not in ("OPAQUE", "MASK", "BLEND"):
                        raise ValueError(f"잘못된 GLB 알파 모드  {name}")
                    if modes[name] == "MASK":
                        cutoff = mat.get("alphaCutoff", .5)
                        if type(cutoff) not in (int, float) or not 0 <= cutoff < math.inf:
                            raise ValueError(f"잘못된 GLB 알파 임곗값  {name}")
                        cutoffs[name] = cutoff
                    values[name] = factors(mat)
                    presence[name] = "emissiveFactor" in mat
            counts[name] += n // 3
        bindings[part] = dict(counts)
    return dict(values=values, bindings=bindings, alpha_modes=modes, alpha_cutoffs=cutoffs, emission_presence=presence)


def equal(a, b):
    if isinstance(a, (tuple, list)):
        return (isinstance(b, (tuple, list)) and len(a) == len(b)
                and all(equal(x, y) for x, y in zip(a, b)))
    if type(a) in (int, float):
        return type(b) in (int, float) and math.isclose(a, b, rel_tol=TOLERANCE, abs_tol=TOLERANCE)
    return type(a) is type(b) and a == b


def differences(source, other, *, reduced=False):
    errors = []
    a, b = source["values"], other["values"]
    for name in sorted(a.keys() | b.keys()):
        if name not in a or name not in b:
            errors.append(f"material {name}")
            continue
        for field, value in a[name].items():
            if field not in b[name] or not equal(value, b[name][field]):
                errors.append(f"{name} / {field}")
    a, b = source["bindings"], other["bindings"]
    for part in sorted(a.keys() | b.keys()):
        if part not in a or part not in b:
            errors.append(f"part {part}")
        elif a[part] != b[part]:
            # Optimizer skips multi-slot parts. Only single-material face counts can change.
            if not (reduced and len(a[part]) == 1 and a[part].keys() == b[part].keys()):
                errors.append(f"{part} / material assignment")
    return errors


def compare(source, exported, imported, face_errors):
    errors = [f"{stage} / {issue}" for stage, state in (("GLB", exported), ("import", imported))
              for issue in differences(source, state)]
    errors.extend(f"{name} / triangle material" for name in face_errors)
    transparent = sorted(name for name, row in source["values"].items() if row["rgba"][3] < 1)
    report = dict(version=VERSION, passed=not errors, mismatches=errors,
                checked_materials=len(source["values"]), checked_parts=len(source["bindings"]),
                transparent_materials=transparent, source=source,
                glb=exported["values"], alpha_modes=exported["alpha_modes"], imported=imported["values"])
    if "emission_presence" in exported:
        report["emission_presence"] = exported["emission_presence"]
    if exported.get("alpha_cutoffs"):
        report["alpha_cutoffs"] = exported["alpha_cutoffs"]
    return report


def check_alpha(values, modes):
    """Cross-check raw GLB modes, including the fully clipped MASK exception."""
    if not isinstance(modes, dict) or modes.keys() != values.keys():
        raise ValueError("GLB 알파 모드 기록 누락")
    transparent = []
    fields = factors({}).keys()
    for name, row in values.items():
        if (not isinstance(row, dict) or row.keys() != fields
                or not isinstance(row["rgba"], list) or len(row["rgba"]) != 4):
            raise ValueError(f"단색 재질 입력 누락  {name}")
        alpha = row["rgba"][3]
        if type(alpha) not in (int, float) or not 0 <= alpha <= 1:
            raise ValueError(f"잘못된 알파 값  {name}")
        expected = "BLEND" if alpha < 1 else "OPAQUE"
        if row["mode"] != expected or (modes[name] != expected and not (alpha == 0 and modes[name] == "MASK")):
            raise ValueError(f"GLB 알파 모드 불일치  {name}")
        if alpha < 1:
            transparent.append(name)
    return sorted(transparent)


def require(audit, *, legacy=False):
    if legacy and "materials" not in audit:
        return
    check = audit.get("materials") or {}
    source = check.get("source") or {}
    meshes = audit["source"]["meshes"]
    parts = {m["name"]: m["triangles"] for m in meshes}
    values = source.get("values", {})
    bindings = source.get("bindings", {})
    if (len(parts) != len(meshes) or len(parts) != audit["source"]["objects"]
            or any(type(n) is not int or n < 0 for n in parts.values())
            or not isinstance(bindings, dict)
            or any(not isinstance(row, dict) or any(type(n) is not int or n < 0 for n in row.values())
                   for row in bindings.values())):
        raise ValueError("부품 목록 또는 재질별 삼각형 수가 올바르지 않습니다.")
    used = {name for row in bindings.values() for name in row if name}
    if "alpha_cutoffs" in check:
        cutoffs = check["alpha_cutoffs"]
        # Solid-color audits only permit MASK for a fully clipped, zero-alpha material.
        modes = check.get("alpha_modes")
        if (not isinstance(cutoffs, dict) or not isinstance(modes, dict)
                or cutoffs.keys() != {name for name, mode in modes.items() if mode == "MASK"}
                or any(type(v) not in (int, float) or not 0 < v < math.inf for v in cutoffs.values())):
            raise ValueError("GLB 알파 임곗값 기록 불일치")
    if "emission_presence" in check:
        reported = check["emission_presence"]
        if (not isinstance(reported, dict) or reported.keys() != values.keys()
                or any(type(flag) is not bool or (not flag and any(check["glb"][name]["emission"]))
                       for name, flag in reported.items())):
            raise ValueError("GLB 발광 필드 기록 불일치")
    if (check.get("version") != VERSION or check.get("passed") is not True or check.get("mismatches") != []
            or check.get("checked_parts") != audit["source"]["objects"]
            or check.get("checked_materials") != len(values) or used != values.keys()
            or check.get("transparent_materials") != check_alpha(values, check.get("alpha_modes"))
            or {k: sum(v.values()) for k, v in bindings.items()} != parts
            or any(not isinstance(check.get(stage), dict)
                   or differences(source, dict(values=check[stage], bindings=bindings))
                   for stage in ("glb", "imported"))):
        raise ValueError("GLB 단색 재질·투명도 검증 실패 또는 검사 누락")


def summary(audit):
    check = audit.get("materials")
    if not check:
        return "미검증"
    if not check.get("passed"):
        return "실패"
    return f"통과 · 재질 {check['checked_materials']}개 · 알파 투명 {len(check['transparent_materials'])}개"
