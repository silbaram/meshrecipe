"""Infer simple collision volumes and named rotation axes in source glTF Y-up space."""
from collections import defaultdict
import json
import math
from pathlib import Path
import re
from statistics import median
import struct

import mesh_batch
from records import unique_fields


AXES = ([1, 0, 0], [0, 1, 0], [0, 0, 1])
WHEEL = {"wheel", "tire", "tyre", "바퀴", "타이어", "휠"}
HINGE = {"door", "lid", "hatch", "hinge", "문", "뚜껑", "경첩"}
SIDES = {"lf", "fl", "rf", "fr", "lr", "rl", "rr", "front", "rear", "back", "left",
         "right", "l", "r", "좌", "우", "앞", "뒤"}


def load_groups(path: Path) -> dict:
    """Reserve None for automatic inference when --groups was omitted."""
    def unique_keys(pairs):
        result = unique_fields(pairs)
        for key, value in result.items():
            if value is None or (isinstance(value, list) and None in value):
                raise ValueError(f"그룹 JSON에 null을 사용할 수 없습니다. {key}")
        return result

    def invalid_number(value):
        raise ValueError(f"그룹 JSON에 유한한 숫자를 지정하세요. {value}")

    groups = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys,
                        parse_constant=invalid_number)
    if not isinstance(groups, dict):
        raise ValueError("--groups 파일은 그룹 이름과 노드 목록을 담은 JSON 객체여야 합니다.")
    return groups


def _words(name):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    return set(re.findall(r"[^\W_\d]+", text.casefold()))


def _kind(name):
    words = _words(name)
    if words & WHEEL:
        return "wheel"
    if words & {"pan", "yaw", "azimuth", "turntable", "방위각", "회전대"}:
        return "pan"
    if words & {"tilt", "pitch", "elevation", "head", "헤드", "머리"}:
        return "tilt"
    if words & HINGE:
        return "hinge"
    return "generic"


def _points(nodes, names):
    for name in names:
        for _, attrs, indices in nodes[name]:
            for i in set(indices):
                yield struct.unpack_from("<3f", attrs["POSITION"], i * 12)


def _bounds(points):
    it = iter(points)
    lo = list(next(it))
    hi = lo.copy()
    for point in it:
        for i in range(3):
            if point[i] < lo[i]:
                lo[i] = point[i]
            if point[i] > hi[i]:
                hi[i] = point[i]
    return lo, hi


def box_bounds(bounds, names):
    """Exact referenced bounds, including flat axes. Collider padding is separate."""
    lo, hi = _bounds(p for n in names for p in bounds[n])
    return dict(min=lo, max=hi, center=[(a + b) / 2 for a, b in zip(lo, hi)],
                size=[b - a for a, b in zip(lo, hi)])


def _box(bounds, names):
    box = box_bounds(bounds, names)
    return box["center"], box["size"]


def _vector(value, axis=False):
    if axis and isinstance(value, str) and re.fullmatch("[+-]?[xyzXYZ]", value):
        sign = -1 if value.startswith("-") else 1
        return [sign * x for x in AXES["xyz".index(value[-1].lower())]]
    if not (isinstance(value, (list, tuple)) and len(value) == 3
            and all(type(x) in (int, float) and abs(x) <= 3.4e38 for x in value)):
        raise ValueError("회전축과 중심은 유한한 세 좌표로 지정하세요.")
    if not axis:
        return list(value)
    length = math.hypot(*value)
    if not length:
        raise ValueError("회전축의 길이는 0일 수 없습니다.")
    return [x / length for x in value]


def _automatic(bounds):
    """Only infer complete corner assemblies or standalone, unambiguous names."""
    anatomy = WHEEL | {"tread", "carcass", "axle", "hub", "hubcap", "rim", "bead", "cap",
                       "centre", "center", "drain", "knuckle", "lip", "lug", "seat"}
    corners = defaultdict(list)
    for name in bounds:
        prefix = re.match(r"^(lf|fl|rf|fr|lr|rl|rr)(?=[\W_])", name, re.I)
        words = _words(name)
        if (prefix and words & anatomy
                and not words & {"arch", "well", "guard", "door", "lid", "body", "fender", "brake"}):
            corners[prefix[0].upper()].append(name)
    result, used = {}, set()
    for prefix, names in corners.items():
        words = set().union(*map(_words, names))
        if (words & WHEEL and words & {"tread", "carcass", "tire", "tyre"}
                and words & {"axle", "hub", "hubcap", "rim"}):
            result[prefix + " Wheel"] = names
            used.update(names)
    for name in bounds:
        if name in used:
            continue
        words = _words(name) - SIDES
        if words & WHEEL and words <= WHEEL:
            a, b, c = sorted(_box(bounds, [name])[1])
            if 0 < a < .9 * b and b >= .8 * c:
                result[name] = [name]
        elif words in ({"door"}, {"lid"}, {"문"}, {"뚜껑"}):
            result[name] = [name]
    return result


def _round_axis(size):
    """The two radial dimensions of a disk or an axle should agree."""
    def error(i):
        a, b = size[(i + 1) % 3], size[(i + 2) % 3]
        return abs(a - b) / max(a, b) if a or b else 0.
    return min(range(3), key=error)


def _pivot(name, kind, names, bounds, override):
    center, size = _box(bounds, names)

    def matches(words):
        return [n for n in names if _words(n) & words]

    if kind == "wheel":
        # The tire gives the wheel width. The axle and hub determine the axis
        # even if a fastener or an asymmetric tread biases the outer bounds.
        tires = matches({"tread", "tire", "tyre", "carcass", "타이어"})
        center, size = _box(bounds, tires or names)
        anchors = matches({"axle", "hub", "hubcap", "차축", "허브"})
        refs = [_box(bounds, [n])[0] for n in anchors]
        axis = _round_axis(size)
        if len(refs) > 1:
            spread = [max(col) - min(col) for col in zip(*refs)]
            if max(spread) > max(size) * .05:
                axis = spread.index(max(spread))
        if override is not None:
            axis = max(range(3), key=lambda i: abs(override[i]))
        for i in range(3):
            if i != axis and refs:
                center[i] = median(p[i] for p in refs)
        return center, AXES[axis]
    if kind == "pan":
        base = [n for n in names if {"rotary", "seat"} <= _words(n)]
        base = base or matches({"turntable", "bearing", "회전대"})
        return _box(bounds, base or names)[0], AXES[1]
    if kind in {"tilt", "hinge"}:
        pins = matches({"trunnion", "hinge", "경첩"})
        if pins:
            center, span = _box(bounds, pins)
            return center, AXES[_round_axis(span)]
        if kind == "tilt":
            return center, AXES[0]
        # A door swings about a vertical edge. A lid opens along the longer edge.
        lid = (_words(name) | set().union(*map(_words, names))) & {"lid", "뚜껑", "hatch"}
        axis = (0 if size[0] >= size[2] else 2) if lid else 1
        if override is not None:
            axis = max(range(3), key=lambda i: abs(override[i]))
        edge = max((i for i in range(3) if i != axis), key=size.__getitem__)
        center[edge] -= size[edge] / 2
        return center, AXES[axis]
    return center, AXES[1]


def _cylinder(nodes, group, epsilon):
    pivot, axis = group["center"], group["axis"]
    lo, hi, radius = math.inf, -math.inf, 0.
    for p in _points(nodes, group["nodes"]):
        delta = [x - y for x, y in zip(p, pivot)]
        axial = sum(u * v for u, v in zip(delta, axis))
        lo, hi = min(lo, axial), max(hi, axial)
        radius = max(radius, math.hypot(*(d - axial * a for d, a in zip(delta, axis))))
    center = [p + a * (lo + hi) / 2 for p, a in zip(pivot, axis)]
    return dict(group=group["name"], shape="cylinder", center=center, axis=axis,
                radius=max(epsilon, radius), height=max(epsilon, hi - lo))


def group_nodes(name, entry, *, used=None):
    """Validate membership before expanding a draft, independently of parent order."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("비어 있는 그룹 이름입니다.")
    hints = entry if isinstance(entry, dict) else {"nodes": entry}
    names = hints.get("nodes")
    if (hints.keys() - {"nodes", "center", "axis", "kind", "parent"}
            or not isinstance(names, list) or not names or not all(isinstance(n, str) and n.strip() for n in names)):
        raise ValueError(f"그룹 설정과 노드 목록을 확인하세요. {name}")
    if "kind" in hints and hints["kind"] not in ("wheel", "pan", "tilt", "hinge", "generic"):
        raise ValueError(f"지원하지 않는 그룹 종류입니다. {name}")
    if used is not None:
        for node in names:
            if node in used:
                raise ValueError(f"{name} 그룹에 중복된 노드가 있습니다. {node}")
            used.add(node)
    return names


def group_hierarchy(requested):
    """Resolve kinds and default parents without requiring geometry from the old GLB."""
    used, result = set(), []
    for name, entry in requested.items():
        names = group_nodes(name, entry, used=used)
        hints = entry if isinstance(entry, dict) else {}
        kind = hints.get("kind", _kind(name))
        if "kind" not in hints and kind == "generic":
            labels = set().union(*map(_words, names))
            if labels & WHEEL and not labels & {"arch", "well", "guard"}:
                kind = "wheel"
            elif labels & {"trunnion", "tilt"}:
                kind = "tilt"
            elif {"rotary", "seat"} <= labels:
                kind = "pan"
            elif labels & HINGE:
                kind = "hinge"
        result.append(dict(name=name, kind=kind, nodes=names))
    pans = [g["name"] for g in result if g["kind"] == "pan"]
    for group in result:
        entry = requested[group["name"]]
        parent = pans[0] if group["kind"] == "tilt" and len(pans) == 1 else ""
        group["parent"] = entry.get("parent", parent) if isinstance(entry, dict) else parent
    return result, used


def parent_order(result, *, implicit_roots=()):
    ordered, known = [], {"", *implicit_roots}
    while len(ordered) < len(result):
        ready = [g for g in result if g["name"] not in known and isinstance(g["parent"], str)
                 and g["parent"] in known]
        if not ready:
            raise ValueError("상위 그룹 참조 오류 또는 순환 관계입니다.")
        ordered.extend(ready)
        known.update(g["name"] for g in ready)
    return ordered


def _groups(requested, bounds, indices):
    result, used = group_hierarchy(requested)
    for group in result:
        name, names = group["name"], group["nodes"]
        entry = requested[name]
        hints = entry if isinstance(entry, dict) else {}
        for node in names:
            if node not in bounds:
                raise ValueError(f"{name} 그룹에서 노드를 찾을 수 없습니다. {node}")
        override = _vector(hints["axis"], axis=True) if "axis" in hints else None
        center, axis = _pivot(name, group["kind"], names, bounds, override)
        group.update(node_indices=[indices[n] for n in names],
                     center=_vector(hints.get("center", center)), axis=override or list(axis))
    return parent_order(result), bounds.keys() - used


def resolve(doc, nodes, groups):
    """Resolve direct memberships and source-space pivots for inspection and export."""
    indices = {n["name"]: i for i, n in enumerate(doc["nodes"])}
    bounds, local = {}, {}
    for name in nodes:
        node = doc["nodes"][indices[name]]
        mesh = node["mesh"]
        if mesh not in local:
            local[mesh] = _bounds(_points(nodes, [name]))
        bounds[name] = local[mesh]
        if "translation" in node:
            bounds[name] = [[x + t for x, t in zip(p, node["translation"])] for p in local[mesh]]
    requested = _automatic(bounds) if groups is None else groups
    parts, body = _groups(requested, bounds, indices)
    return parts, body, bounds


def triangle_counts(doc, groups, expected):
    """Count every primitive once per scene node, even for shared meshes."""
    mesh_counts = [sum(doc["accessors"][p["indices"]]["count"] // 3 for p in mesh["primitives"])
                   for mesh in doc["meshes"]]
    roots = [doc["nodes"][i] for i in doc["scenes"][0]["nodes"]]
    return group_counts({node["name"]: mesh_counts[node["mesh"]] for node in roots}, groups, expected)


def group_counts(node_triangles, groups, expected):
    """Reconcile per-node totals from either an exported GLB or an accepted LOD trial."""
    remaining = node_triangles.copy()
    counts = {}
    for group in groups:
        try:
            counts[group["name"]] = sum(remaining.pop(n) for n in group["nodes"])
        except KeyError as exc:
            raise ValueError(f"그룹 노드 누락 또는 중복  {exc}") from exc
    body = sum(remaining.values())
    if sum(counts.values()) + body != expected:
        raise ValueError("그룹과 미분류 노드의 삼각형 합계가 전체와 다릅니다.")
    return dict(group_triangles=counts, body_triangles=body)


def plan(source: Path, groups: dict | None, colliders: bool, pivots: bool) -> dict:
    """Resolve source-space pivots once, before any LOD reduction or static batching."""
    if groups is not None and not isinstance(groups, dict):
        raise ValueError("그룹은 이름과 노드 목록으로 구성된 JSON 객체여야 합니다.")
    doc, _, nodes, _, _ = mesh_batch._read(source)
    parts, body, bounds = resolve(doc, nodes, groups)
    if pivots and not parts:
        raise ValueError("--pivots에 필요한 가동부가 없습니다. --groups로 가동부를 지정하세요.")
    shapes = []
    if colliders:
        # Flat meshes still need a nonzero collision thickness.
        epsilon = max(1e-6, max(_box(bounds, bounds)[1]) * 1e-5)

        def box(group, names):
            center, size = _box(bounds, names)
            return dict(group=group, shape="box", center=center, size=[max(x, epsilon) for x in size])

        if body:
            shapes.append(box("", body))
        for group in parts:
            shapes.append(_cylinder(nodes, group, epsilon) if group["kind"] == "wheel"
                          else box(group["name"], group["nodes"]))
    return dict(groups=parts if pivots or colliders else [], colliders=shapes,
                pivots_enabled=pivots, colliders_enabled=colliders, automatic=groups is None)
