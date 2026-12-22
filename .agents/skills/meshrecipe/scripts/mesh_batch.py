"""Lossless batching of untransformed, indexed MeshRecipe GLBs (no Blender dependency)."""
from array import array
from collections import defaultdict
from hashlib import sha256
import math
from pathlib import Path
import struct
import sys

import glb_stats
from glb_stats import _integer
from material_check import factors


ATTR = {"POSITION": ("VEC3", 12), "NORMAL": ("VEC3", 12),
        "TEXCOORD_0": ("VEC2", 8), "TEXCOORD_1": ("VEC2", 8)}
EXT = {"KHR_materials_emissive_strength", "KHR_materials_ior", "KHR_materials_transmission"}
STATIC = "MeshRecipe Static"


class NoStaticPair(ValueError):
    """Fewer than two eligible meshes remain after all exclusions."""


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _materials(doc):
    # Missing primitive.material means the implicit opaque, untextured glTF material.
    layers, separate = {None: set()}, set()
    for tex in doc.get("textures", []):
        _check(not tex.get("extensions") and _integer(tex["source"]) < len(doc["images"])
               and ("sampler" not in tex or _integer(tex["sampler"]) < len(doc["samplers"])),
               "내장 이미지 또는 샘플러 참조 오류")
    for i, mat in enumerate(doc.get("materials", [])):
        mode = mat.get("alphaMode", "OPAQUE")
        ext = mat.get("extensions", {})
        _check(mode in ("OPAQUE", "MASK", "BLEND") and ext.keys() <= EXT, "지원하지 않는 재질")
        transmission = ext.get("KHR_materials_transmission", {})
        # Use the same fully clipped MASK exception as the material audit.
        if factors(mat)["mode"] == "BLEND" or transmission.get("transmissionFactor", 0):
            separate.add(i)
        layers[i] = set()
        for block in (mat, mat.get("pbrMetallicRoughness", {}), transmission):
            for key, ref in block.items():
                if key.endswith("Texture"):
                    uv = _integer(ref.get("texCoord", 0))
                    _check(uv <= 1 and not ref.get("extensions")
                           and _integer(ref["index"]) < len(doc["textures"]), "텍스처 또는 UV 참조 오류")
                    layers[i].add(f"TEXCOORD_{uv}")
    return layers, separate


def _read(path, *, allow_instances=False):
    """Rows are mesh-local. Only read-only inspection accepts shared, translated nodes."""
    doc, size, total, stats = glb_stats.measured_document(path)
    _check(sys.byteorder == "little" and array("I").itemsize == 4, "지원하지 않는 바이트 순서")
    _check(len(doc["scenes"]) == 1 and _integer(doc.get("scene", 0)) == 0
           and not doc["scenes"][0].get("extensions")
           and not any(doc.get(k) for k in ("animations", "skins", "cameras", "extensions"))
           and (set(doc.get("extensionsUsed", [])) | set(doc.get("extensionsRequired", []))) <= EXT,
           "지원하지 않는 확장, 애니메이션, 스킨, 카메라 또는 다중 장면입니다.")
    roots = [_integer(i) for i in doc["scenes"][0]["nodes"]]
    refs = [_integer(n["mesh"]) for n in doc["nodes"]]
    _check(sorted(roots) == list(range(len(doc["nodes"])))
           and sorted(set(refs) if allow_instances else refs) == list(range(len(doc["meshes"]))),
           "모든 노드가 독립된 루트 메시여야 합니다. 계층 또는 인스턴스는 지원하지 않습니다.")
    with path.open("rb") as f:
        f.seek(total - size)
        body = memoryview(f.read(doc["buffers"][0]["byteLength"]))

    def view(index, target):
        v = doc["bufferViews"][_integer(index)]
        start = _integer(v.get("byteOffset", 0))
        end = start + _integer(v["byteLength"], 1)
        _check(_integer(v["buffer"]) == 0 and start % 4 == 0 and end <= len(body)
               and v.get("target", target) == target and "byteStride" not in v and not v.get("extensions"),
               "단일 내장 버퍼의 연속된 bufferView가 필요합니다.")
        return body[start:end]

    def accessor(index, key):
        a = doc["accessors"][_integer(index)]
        n = _integer(a["count"], 1)
        _check(_integer(a.get("byteOffset", 0)) == 0 and not a.get("normalized")
               and not a.get("extensions") and "sparse" not in a, "지원하지 않는 GLB 접근자")
        if key == "indices":
            data = view(a["bufferView"], 34963)
            fmt = {5123: "H", 5125: "I"}.get(_integer(a["componentType"]))
            _check(fmt and a["type"] == "SCALAR" and n % 3 == 0
                   and len(data) == n * struct.calcsize("<" + fmt), "16/32비트 삼각형 인덱스 오류")
            return data.cast(fmt)
        data = view(a["bufferView"], 34962)
        kind, width = ATTR[key]
        _check(_integer(a["componentType"]) == 5126 and a["type"] == kind and len(data) == n * width
               and all(map(math.isfinite, data.cast("f"))), f"{key} 속성 형식 또는 범위 오류")
        return data

    images = []
    for im in doc.get("images", []):
        _check("uri" not in im and im["mimeType"] in ("image/png", "image/jpeg"),
               "내장 PNG/JPEG 이미지만 지원합니다.")
        images.append(view(im["bufferView"], None))
    required, transparent = _materials(doc)
    nodes, by_mesh = {}, {}
    vertices = 0
    for index in roots:
        node = doc["nodes"][index]
        name = node.get("name")
        _check(isinstance(name, str) and name.strip(), f"노드 이름 누락  nodes[{index}]")
        _check(name not in nodes, f"중복된 노드 이름  {name}  nodes[{index}]")
        if allow_instances and "translation" in node:
            shift = node["translation"]
            _check(node.keys() == {"mesh", "name", "translation"} and isinstance(shift, list)
                   and len(shift) == 3 and all(type(v) in (int, float) and abs(v) <= 3.4e38 for v in shift),
                   f"노드의 평행 이동만 지원합니다. {name}")
        else:
            _check(node.keys() == {"mesh", "name"}, "변환, 자식 또는 추가 속성이 있는 노드는 지원하지 않습니다.")
        ref = node["mesh"]
        if ref in by_mesh:
            nodes[name] = by_mesh[ref]
            continue
        mesh = doc["meshes"][ref]
        _check(mesh.keys() <= {"name", "primitives"}, "지원하지 않는 메시 속성")
        nodes[name] = by_mesh[ref] = []
        for p in mesh["primitives"]:
            _check(p.keys() <= {"material", "attributes", "indices", "mode"} and _integer(p.get("mode", 4)) == 4
                   and "indices" in p, "인덱스 삼각형만 지원합니다.")
            mat = _integer(p["material"]) if "material" in p else None
            keys = p["attributes"].keys()
            _check(mat in required and ({"POSITION", "NORMAL"} | required[mat]) <= keys <= ATTR.keys()
                   and ("TEXCOORD_1" not in keys or "TEXCOORD_0" in keys), "재질 또는 정점 속성 오류")
            attrs = {k: accessor(p["attributes"][k], k) for k in ATTR if k in keys}
            ix = accessor(p["indices"], "indices")
            n = len(attrs["POSITION"]) // 12
            _check(all(len(data) == n * ATTR[k][1] for k, data in attrs.items())
                   and max(ix) < min(n, (1 << (ix.itemsize * 8)) - 1), "정점 수 또는 인덱스 범위 오류")
            nodes[name].append((mat, attrs, ix))
            vertices += n
    _check(vertices == stats["vertices"], "POSITION을 공유하는 프리미티브는 지원하지 않습니다.")
    # Vertex storage is per mesh. Visible triangles and transparency are per placement.
    separate = {name for name, rows in nodes.items() if any(mat in transparent for mat, _, _ in rows)}
    triangles = sum(len(ix) // 3 for rows in nodes.values() for _, _, ix in rows)
    stats.update(nodes=len(nodes), meshes=len(doc["meshes"]), triangles=triangles,
                 materials=len(doc.get("materials", [])), images=len(images))
    return doc, images, nodes, separate, stats


def node_triangles(nodes):
    """Count all indexed primitives once per node, including shared meshes."""
    return {name: sum(len(ix) // 3 for _, _, ix in rows) for name, rows in nodes.items()}


def prefix_triangles(counts):
    """Mirror first-dot lookups even for ambiguous names kept out of the merge."""
    totals = defaultdict(int)
    for name, count in counts.items():
        prefix, dot, _ = name.partition(".")
        if dot and prefix:
            totals[prefix] += count
    return dict(totals)


def _targets(nodes, keep, owners, group_names):
    """Map only the nodes to merge. All other names are preserved verbatim."""
    if owners is None:
        _check(STATIC not in nodes, f"병합용 노드 이름이 이미 있습니다. {STATIC}")
        return {name: STATIC for name in nodes if name not in keep}
    from group_inspect import _branch
    # Unresolved nodes have no owner and cannot become merge candidates.
    groups = defaultdict(list)
    for name, owner in owners.items():
        if name not in keep:
            groups[owner].append(name)
    # A .001 suffix would still fall under a protected child such as Tern.Static.Hinge.
    reserved = {_branch(name) for name in nodes}
    reserved.update(_branch(alias) for alias in group_names)
    targets = {}
    for prefix, eligible in groups.items():
        if len(eligible) < 2:
            continue
        label = f"{prefix}.Static"
        number = 0
        while _branch(label) in reserved:
            number += 1
            label = f"{prefix}.Static_{number:03d}"
        targets.update(dict.fromkeys(eligible, label))
    return targets


def _write(stream, doc, images, nodes, keep, targets=None):
    out = dict(doc, nodes=[], meshes=[], accessors=[], bufferViews=[])
    roots = []
    out["scenes"] = [dict(doc["scenes"][0], nodes=roots)]
    body = bytearray()

    def append(data, target=None):
        body.extend(bytes(-len(body) % 4))
        v = dict(buffer=0, byteOffset=len(body), byteLength=len(data))
        if target:
            v["target"] = target
        out["bufferViews"].append(v)
        body.extend(data)
        return len(out["bufferViews"]) - 1

    names = {node["name"]: doc["meshes"][node["mesh"]].get("name") for node in doc["nodes"]}

    def add_mesh(name, groups):
        roots.append(len(roots))
        out["nodes"].append(dict(name=name, mesh=len(out["meshes"])))
        prims = []
        mesh = dict(primitives=prims)
        label = names.get(name, name)
        if label is not None:
            mesh["name"] = label
        out["meshes"].append(mesh)
        for group in groups:
            mat, first, _ = group[0]
            n = sum(len(attrs["POSITION"]) // 12 for _, attrs, _ in group)
            ix = array("H" if n <= 65535 else "I")
            offset = 0
            for _, attrs, indices in group:
                ix.extend(offset + i for i in indices)
                offset += len(attrs["POSITION"]) // 12
            refs = {}
            for key in first:
                data = b"".join(attrs[key] for _, attrs, _ in group)
                a = dict(bufferView=append(data, 34962), componentType=5126, count=n, type=ATTR[key][0])
                if key == "POSITION":
                    xyz = memoryview(data).cast("f")
                    a.update(min=[min(xyz[i::3]) for i in range(3)], max=[max(xyz[i::3]) for i in range(3)])
                refs[key] = len(out["accessors"])
                out["accessors"].append(a)
            prim = {} if mat is None else {"material": mat}
            prim.update(attributes=refs, indices=len(out["accessors"]))
            prims.append(prim)
            out["accessors"].append(dict(bufferView=append(ix.tobytes(), 34963), type="SCALAR",
                                         componentType=5123 if ix.itemsize == 2 else 5125, count=len(ix)))

    if images:
        out["images"] = [dict(im, bufferView=append(data)) for im, data in zip(doc["images"], images)]
    grouped = defaultdict(lambda: defaultdict(list))
    for name, rows in nodes.items():
        if name in keep:
            add_mesh(name, [[row] for row in rows])
        else:
            target = STATIC if targets is None else targets[name]
            for row in rows:
                grouped[target][row[0]].append(row)
    for target, materials in grouped.items():
        _check(len({tuple(attrs) for group in materials.values() for _, attrs, _ in group}) == 1,
               "고정 메시 간 UV 구성이 다릅니다.")
        add_mesh(target, materials.values())
    out["buffers"] = [dict(byteLength=len(body))]
    stream.writelines(glb_stats.encoded_chunks(out, (body,)))


def _corners(nodes, targets):
    """Hash each ordered triangle corner independently of accessor IDs and index widths."""
    hashes = defaultdict(sha256)
    for name, rows in nodes.items():
        for mat, attrs, ix in rows:
            h = hashes[targets.get(name, name), mat, tuple(attrs)]
            layout = [(data, ATTR[key][1]) for key, data in attrs.items()]
            for i in ix:
                for data, width in layout:
                    h.update(data[i * width:(i + 1) * width])
    return {key: h.digest() for key, h in hashes.items()}


def _metadata(doc):
    return ([doc.get(k) for k in ("materials", "textures", "samplers", "extensionsUsed", "extensionsRequired")],
            [{k: v for k, v in im.items() if k != "bufferView"} for im in doc.get("images", [])])


def merge(source: Path, dest: Path, keep: set[str], *, by_prefix=False, groups=None) -> dict:
    """Write a new GLB. Re-open and compare it to the original before returning."""
    created = False
    try:
        doc, images, nodes, separate, before = _read(source)
        missing = keep - nodes.keys()
        _check(not missing, f"보존할 노드를 찾을 수 없습니다. {sorted(missing)}")
        owners = None
        if by_prefix:
            from group_inspect import merge_membership
            owners, protected = merge_membership(nodes, groups or {})
            keep = keep | protected
        targets = _targets(nodes, keep | separate, owners, groups or ())
        if len(targets) < 2:
            raise NoStaticPair("같은 접두사로 병합할 고정 메시가 없습니다." if by_prefix else
                               "병합할 고정 메시가 두 개 미만입니다.")
        keep = nodes.keys() - targets.keys()
        with dest.open("xb") as stream:
            created = True
            _write(stream, doc, images, nodes, keep, targets)
        out, blobs, result, _, after = _read(dest)
        _check(result.keys() == keep | set(targets.values()) and all(len(result[k]) == len(nodes[k]) for k in keep),
               "보존 노드 검증 실패")
        _check(all(before[k] == after[k] for k in ("vertices", "triangles", "materials", "images"))
               and _corners(nodes, targets) == _corners(result, {}), "재질별 삼각형, 법선 또는 UV 검증 실패")
        _check(_metadata(doc) == _metadata(out) and images == blobs, "재질 또는 내장 이미지 검증 실패")
        checks = dict(ordered_corners_equal=True, corners_compared=3 * after["triangles"],
                      winding_equal=True, materials_equal=True, image_bytes_equal=True, kept_nodes_equal=True)
        audit = dict(before=before, after=after, kept=[n for n in nodes if n in keep],
                     merged=[n for n in nodes if n in targets], checks=checks)
        if by_prefix:
            audit["node_map"] = {n: targets.get(n, n) for n in nodes}
            output_owners, _ = merge_membership(result, groups or {})
            for name, target in audit["node_map"].items():
                _check(owners.get(name) == output_owners.get(target)
                       and (name == target or name in owners and name not in protected),
                       f"병합 후 그룹 소속 변경  {name} → {target}")
            checks["group_membership_equal"] = True
            for stats, rows in ((before, nodes), (after, result)):
                stats["prefix_triangles"] = prefix_triangles(node_triangles(rows))
            _check(before["prefix_triangles"] == after["prefix_triangles"], "접두사별 삼각형 수 불일치")
            checks["prefix_triangles_equal"] = True
        return audit
    except BaseException as exc:
        if created:
            dest.unlink(missing_ok=True)
        if isinstance(exc, (KeyError, TypeError, IndexError, AttributeError, struct.error, OverflowError)):
            raise ValueError(f"GLB 필드 또는 참조 오류 ({exc})") from exc
        raise
