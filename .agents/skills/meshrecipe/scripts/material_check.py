"""Check plain glTF material factors and per-part triangle assignments."""
from collections import Counter
import math

from glb_stats import document

VERSION = 1
TOLERANCE = 1e-5


def factors(material):
    pbr = material.get("pbrMetallicRoughness", {})
    ext = material.get("extensions", {})
    power = ext.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1)
    transmission = ext.get("KHR_materials_transmission", {}).get("transmissionFactor", 0)
    mode = material.get("alphaMode", "OPAQUE")
    rgba = pbr.get("baseColorFactor", [1, 1, 1, 1])
    # Blender can encode a constant zero alpha as a fully clipped MASK.
    if mode == "MASK" and rgba[3] == 0 and material.get("alphaCutoff", .5) > 0:
        mode = "BLEND"
    return dict(rgba=rgba, mode=mode, metallic=pbr.get("metallicFactor", 1),
                roughness=pbr.get("roughnessFactor", 1), double_sided=material.get("doubleSided", False),
                emission=[v * power for v in material.get("emissiveFactor", [0, 0, 0])],
                transmission=transmission,
                ior=ext.get("KHR_materials_ior", {}).get("ior", 1.5) if transmission else None)


def wire(path):
    """Read the real exported primitives, not a second reconstruction from the blend."""
    doc, _, _ = document(path)
    values, bindings, modes, seen = {}, {}, {}, {}
    for node in doc["nodes"]:
        if "mesh" not in node:
            continue
        part = node["name"]
        if part in bindings:
            raise ValueError(f"Duplicate GLB part {part}")
        counts = Counter()
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            if prim.get("mode", 4) != 4:
                raise ValueError("Expected triangles in the static GLB")
            accessor = prim["indices"] if "indices" in prim else prim["attributes"]["POSITION"]
            n = doc["accessors"][accessor]["count"]
            if n % 3:
                raise ValueError("Invalid GLB triangle count")
            name = ""
            if "material" in prim:
                index = prim["material"]
                mat = doc["materials"][index]
                name = mat["name"]
                if not name or seen.setdefault(name, index) != index:
                    raise ValueError(f"Ambiguous material {name}")
                values[name] = factors(mat)
                modes[name] = mat.get("alphaMode", "OPAQUE")
            counts[name] += n // 3
        bindings[part] = dict(counts)
    return dict(values=values, bindings=bindings, alpha_modes=modes)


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
    return dict(version=VERSION, passed=not errors, mismatches=errors,
                checked_materials=len(source["values"]), checked_parts=len(source["bindings"]),
                transparent_materials=transparent, source=source,
                glb=exported["values"], alpha_modes=exported["alpha_modes"], imported=imported["values"])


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
    parts = {m["name"]: m["triangles"] for m in audit["source"]["meshes"]}
    values = source.get("values", {})
    bindings = source.get("bindings", {})
    used = {name for row in bindings.values() for name in row if name}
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
