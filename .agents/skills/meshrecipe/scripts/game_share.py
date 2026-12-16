"""Share translated copies of static MeshRecipe meshes without merging scene nodes."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import shutil
import struct

import glb_stats
import mesh_batch
from mesh_batch import _check
from records import digest


# Compare world-space values at actual ordered corners. Permit only float32
# rounding of translated positions. Even unused UV sets must match exactly.
POSITION_EPS = 2e-7
ZERO = (0.0, 0.0, 0.0)


def _material_ids(doc):
    # Keep artist-authored names distinct. Texture bindings, all parameters,
    # extensions and extras participate in the key.
    seen = {}
    ids = {None: None}
    for index, mat in enumerate(doc.get("materials", [])):
        key = json.dumps(mat, sort_keys=True, allow_nan=False)
        ids[index] = seen.setdefault(key, index)
    return ids


def _layout(rows, ids):
    return tuple((ids[mat], tuple(attrs), len(attrs["POSITION"]), len(ix)) for mat, attrs, ix in rows)


def _translation(first, second):
    a, b = first[1]["POSITION"].cast("f"), second[1]["POSITION"].cast("f")
    i, j = first[2][0] * 3, second[2][0] * 3
    # Test the actual float32 offset an engine can store.
    try:
        packed = struct.pack("<3f", *(b[j + k] - a[i + k] for k in range(3)))
    except OverflowError:
        return None
    return struct.unpack("<3f", packed)


def _differences(first, second, shift):
    """Return None for a different shape, otherwise the mismatched attributes."""
    changed = set()
    for (_, attrs, ix), (_, other, iy) in zip(first, second):
        a, b = attrs["POSITION"].cast("f"), other["POSITION"].cast("f")
        for i, j in zip(ix, iy):
            for k in range(3):
                if abs(a[3 * i + k] + shift[k] - b[3 * j + k]) > POSITION_EPS:
                    return None
        for key in attrs.keys() - {"POSITION"}:
            width = mesh_batch.ATTR[key][1]
            if any(attrs[key][i * width:(i + 1) * width] != other[key][j * width:(j + 1) * width]
                   for i, j in zip(ix, iy)):
                changed.add(key)
    return changed


def _plan(nodes, ids):
    buckets = defaultdict(list)
    links = {}
    groups = defaultdict(list)
    skipped = Counter()
    for name, rows in nodes.items():
        candidates = buckets[_layout(rows, ids)]
        nearest = None
        for master in candidates:
            shift = _translation(nodes[master][0], rows[0])
            if shift is None:
                continue
            diff = _differences(nodes[master], rows, shift)
            if diff is None:
                continue
            if diff:
                if nearest is None or len(diff) < len(nearest):
                    nearest = diff
                continue
            links[name] = master, shift
            groups[master].append(name)
            break
        else:
            candidates.append(name)
            if nearest:
                skipped["+".join(sorted(nearest))] += 1
    return links, [dict(master=name, nodes=[name, *copies]) for name, copies in groups.items()], dict(skipped)


def _compact(doc, images, nodes, links):
    """Rebuild only the index tables. Attribute, index and image bytes are copied intact."""
    out = dict(doc, nodes=[], meshes=[], accessors=[], bufferViews=[])
    parts = []
    views, accessors = {}, {}
    size = 0

    def view(ref, data):
        nonlocal size
        if ref in views:
            return views[ref]
        views[ref] = len(parts)
        parts.append(data)
        out["bufferViews"].append(dict(doc["bufferViews"][ref], byteOffset=size))
        size += len(data) + (-len(data) % 4)
        return views[ref]

    def accessor(ref, data):
        if ref in accessors:
            return accessors[ref]
        old = doc["accessors"][ref]
        accessors[ref] = len(out["accessors"])
        out["accessors"].append(dict(old, bufferView=view(old["bufferView"], data)))
        return accessors[ref]

    if images:
        out["images"] = [dict(im, bufferView=view(im["bufferView"], data))
                         for im, data in zip(doc["images"], images)]
    masters = {}
    for node in doc["nodes"]:
        name = node["name"]
        if name in links:
            continue
        mesh = doc["meshes"][node["mesh"]]
        prims = []
        for prim, (_, attrs, ix) in zip(mesh["primitives"], nodes[name]):
            refs = {k: accessor(prim["attributes"][k], raw) for k, raw in attrs.items()}
            prims.append(dict(prim, attributes=refs, indices=accessor(prim["indices"], ix.cast("B"))))
        masters[name] = len(out["meshes"])
        out["meshes"].append(dict(mesh, primitives=prims))
    for node in doc["nodes"]:
        master, shift = links.get(node["name"], (node["name"], ZERO))
        item = dict(node, mesh=masters[master])
        if shift != ZERO:
            item["translation"] = list(shift)
        out["nodes"].append(item)
    out["buffers"] = [dict(doc["buffers"][0], byteLength=size)]
    return out, parts


def _write(stream, doc, parts):
    meta = json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    meta += b" " * (-len(meta) % 4)
    size = doc["buffers"][0]["byteLength"]
    stream.write(struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + size, len(meta), b"JSON"))
    stream.write(meta)
    stream.write(struct.pack("<I4s", size, b"BIN\0"))
    for data in parts:
        stream.write(data)
        stream.write(bytes(-len(data) % 4))


def _validate(path, original, expected, parts, images, nodes, ids):
    doc, size, total = glb_stats.document(path)
    _check(doc == expected and mesh_batch._metadata(doc) == mesh_batch._metadata(original),
           "공유 메시의 노드, 변환 또는 재질 검증 실패")
    with path.open("rb") as stream:
        stream.seek(total - size)
        data = memoryview(stream.read(size))

    def view(index):
        v = doc["bufferViews"][index]
        start = v.get("byteOffset", 0)
        return data[start:start + v["byteLength"]]

    def accessor(ref):
        return view(doc["accessors"][ref]["bufferView"])

    _check(all(view(i) == part for i, part in enumerate(parts)), "공유 메시의 버퍼 검증 실패")
    _check(images == [view(im["bufferView"]) for im in doc.get("images", [])],
           "공유 메시의 내장 이미지 검증 실패")
    for node in doc["nodes"]:
        rows = []
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            attrs = {k: accessor(ref) for k, ref in prim["attributes"].items()}
            index = prim["indices"]
            fmt = {5123: "H", 5125: "I"}[doc["accessors"][index]["componentType"]]
            rows.append((prim.get("material"), attrs, accessor(index).cast(fmt)))
        source = nodes[node["name"]]
        _check(_layout(rows, ids) == _layout(source, ids)
               and _differences(rows, source, node.get("translation", ZERO)) == set(),
               "공유 메시의 월드 좌표, 삼각형 순서, 법선 또는 UV 검증 실패")


def share(source: Path, dest: Path) -> dict:
    """Write to a new path only. Preserve the input byte-for-byte if no copies match."""
    created = False
    try:
        doc, images, nodes, _, before = mesh_batch._read(source)
        ids = _material_ids(doc)
        links, groups, skipped = _plan(nodes, ids)
        with dest.open("xb") as stream:
            created = True
            if links:
                out, parts = _compact(doc, images, nodes, links)
                _write(stream, out, parts)
            else:
                with source.open("rb") as src:
                    shutil.copyfileobj(src, stream)
        after = glb_stats.measure(dest)
        if links:
            _validate(dest, doc, out, parts, images, nodes, ids)
        else:
            _check(digest(source) == digest(dest), "공유 대상이 없는 원본 GLB 복사 검증 실패")
        return dict(groups=groups, duplicate_nodes=len(links), meshes_before=len(nodes),
                    meshes_after=len(nodes) - len(links), bytes_before=before["bytes"],
                    bytes_after=after["bytes"], shape_candidates=len(links) + sum(skipped.values()),
                    skipped_by_attribute=skipped, passed=True)
    except BaseException as exc:
        if created:
            dest.unlink(missing_ok=True)
        if isinstance(exc, (KeyError, TypeError, IndexError, AttributeError, struct.error, OverflowError)):
            raise ValueError(f"GLB 필드 또는 참조 오류 ({exc})") from exc
        raise
