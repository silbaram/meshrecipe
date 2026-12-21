# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sample a world-space review.snapshot() of the imported GLB, without editing it."""
import math

from mathutils import Vector
from mathutils.bvhtree import BVHTree


def collection_members(views):
    """Capture names in the verified edit file before the flattened GLB is imported."""
    import bpy
    import review
    result = {v["collection"]: set() for v in views if "collection" in v}
    root = bpy.context.view_layer.layer_collection
    pending = [root]
    # A mesh may have another, visible link outside a hidden collection branch.
    while pending:
        layer = pending.pop()
        if layer.collection.hide_render or (layer != root and not layer.is_visible):
            continue
        members = result.get(layer.collection.name)
        if members is not None:
            members.update(obj.name for obj in review.visible_meshes(layer))
        pending.extend(layer.children)
    for name, members in result.items():
        if not members:
            raise ValueError(f"보이는 메시가 있는 컬렉션을 확인하세요  {name}")
    return result


def frame_views(scene, views, collections, options):
    """Fit a padded orthographic square around the selected world-space boxes once."""
    import review
    meshes = {obj.name: obj for obj in scene.objects if obj.type == "MESH"}
    pinned = options["cameras"]
    frames = []
    for index, view in enumerate(views):
        if "collection" in view:
            selected = collections[view["collection"]]
        else:
            selected = {name for name in meshes if name.startswith(view.get("prefix", ""))}
        if not selected or selected - meshes.keys():
            raise ValueError(f"{view['name']}에 해당하는 GLB 메시를 확인하세요.")
        corners = [Vector(p) for name in selected for p in meshes[name].bound_box]
        spec = pinned[index] if pinned is not None else view
        if "center_mm" in spec:
            center_mm = spec["center_mm"]
        else:
            center_mm = [(min(axis) + max(axis)) * 500 for axis in zip(*corners)]
        center = Vector([v / 1000 for v in center_mm])
        eye = view["eye"]
        inverse = review.rotation([d / math.hypot(*eye) for d in eye]).inverted()
        required = max(abs(v) for p in corners for v in (inverse @ (p - center))[:2]) * 2000
        span = spec.get("span_mm", required * 1.1)
        if not math.isfinite(span) or span <= 0:
            raise ValueError(f"{view['name']}의 경계 또는 카메라 폭을 확인하세요.")
        # The camera must clear even a long, off-center assembly in a tight view.
        radius = max((p - center).length for box in options["bounds"] for p in review.corners(box))
        distance = spec.get("distance_mm", max(4 * span, radius * 1001 + span))
        camera = dict(center_mm=center_mm, eye=eye, span_mm=span, distance_mm=distance)
        frames.append(dict(name=view["name"], camera=camera, meshes=sorted(selected),
                           clipping_risk=required >= span))
    return frames


class _Unresolved(Exception):
    """The requested surface cannot be identified on this ray."""


def _closed(vertices, triangles):
    # GLB can duplicate a vertex at a normal or UV seam. Weld exact positions in
    # this test only. Each directed edge needs exactly one reverse occurrence.
    edges = set()
    for i, j, k in triangles:
        a, b, c = vertices[i], vertices[j], vertices[k]
        for u, v in ((a, b), (b, c), (c, a)):
            if u == v or (u, v) in edges:
                return False
            edges.add((u, v))
    return bool(edges) and all((v, u) in edges for u, v in edges)


class _Surfaces:
    def __init__(self, scene, panels):
        self.trees = {}
        self.meshes = {}
        self.open_panels = set()
        for obj in scene.objects:
            if obj.type != "MESH" or not obj.data.polygons:
                continue
            vertices = [v.co[:] for v in obj.data.vertices]
            triangles = [t.vertices[:] for t in obj.data.loop_triangles]
            if obj.name in panels and not _closed(vertices, triangles):
                self.open_panels.add(obj.name)
            self.meshes[obj.name] = obj.data
            self.trees[obj.name] = BVHTree.FromPolygons(vertices, triangles, all_triangles=True)

    def hit(self, name, origin, direction, *, inside=None, visible=False):
        tree = self.trees.get(name)
        if tree is None:
            raise _Unresolved(f"{name} 메시 없음")
        start = origin if inside is None else inside
        point, normal, index, distance = tree.ray_cast(start, direction)
        if point is None:
            raise _Unresolved(f"{name} 교점 없음")
        # Account for Blender's float32 coordinates when leaving a face or
        # resolving near-ties. Avoid choosing a triangle arbitrarily on a crease.
        eps = max(1e-7, max(map(abs, start)) * 5e-7, distance * 5e-7)
        if not math.isfinite(distance) or distance <= eps or not all(map(math.isfinite, point)):
            raise _Unresolved(f"{name} 교점 거리 불명확")
        cosine = math.fsum(n * d for n, d in zip(normal, direction))
        if not math.isfinite(cosine) or (cosine if inside is not None else -cosine) <= 1e-5:
            raise _Unresolved(f"{name} 면 방향 또는 입사각 확인 필요")
        if any(n.dot(normal) < 1 - 1e-6 for _, n, _, _ in tree.find_nearest_range(point, eps)):
            raise _Unresolved(f"{name} 모서리 또는 겹친 면에 걸림")
        if visible:
            for other, candidate in self.trees.items():
                if other == name:
                    continue
                hit = candidate.ray_cast(origin, direction)[3]
                if hit is not None and hit <= distance + eps:
                    raise _Unresolved(f"{other}에 가려지거나 겹친 {name}")
        # BVH selects the triangle in float32. Intersect its plane in double
        # precision from the original ray, including for the panel exit.
        mesh = self.meshes[name]
        vertex = mesh.vertices[mesh.loop_triangles[index].vertices[0]].co
        depth = math.fsum((v - o) * n for v, o, n in zip(vertex, origin, normal)) / cosine
        beyond = Vector([o + (depth + eps) * d for o, d in zip(origin, direction)])
        return depth, normal, beyond

    def gap(self, panel, seat, origin, direction):
        if panel in self.open_panels:
            raise _Unresolved(f"{panel} 외피가 열렸거나 면 방향이 일치하지 않음")
        # Cast against the named pair independently. The seat normally lies
        # behind the panel, but a negative gap puts its front inside the panel.
        entry, _, inside = self.hit(panel, origin, direction)
        back, _, outside = self.hit(panel, origin, direction, inside=inside)
        if self.trees[panel].ray_cast(outside, direction)[0] is not None:
            raise _Unresolved(f"{panel} 교차 구간이 여러 개임")
        front, _, _ = self.hit(seat, origin, direction)
        if front <= entry + 1e-7:
            raise _Unresolved(f"{seat} 앞면이 {panel} 앞면보다 앞에 있거나 겹침")
        return (front - back) * 1000


def _angle(a, b):
    return math.degrees(math.atan2(a.cross(b).length, a.dot(b)))


def _measure(surfaces, check):
    kind = check["kind"]
    # Normalize before conversion to float32 so even very small or large
    # multiples of a direction produce identical rays.
    length = math.hypot(*check["direction"])
    direction = tuple(d / length for d in check["direction"])
    samples = []
    for index, point in enumerate(check["points_mm"], 1):
        origin = tuple(v / 1000 for v in point)
        try:
            if kind == "fit":
                value = surfaces.gap(check["panel"], check["seat"], origin, direction)
            elif kind == "depth":
                name = check["rim" if index == 1 else "floor"]
                value = surfaces.hit(name, origin, direction, visible=True)[0]
            else:
                value = surfaces.hit(check["mesh"], origin, direction, visible=True)[1]
        except _Unresolved as exc:
            return dict(status="unresolved", values=[], note=f"{index}번 표본에서 {exc}")
        samples.append(value)

    if kind == "curve":
        values = [_angle(a, b) for a, b in zip(samples, samples[1:])]
        # End-to-end turn prevents a zigzag of almost flat facets from passing
        # by accumulating many small, mutually cancelling changes.
        turn = _angle(samples[0], samples[-1])
        required, limit = check["min_turn_deg"], check["max_step_deg"]
        maximum = max(values)
        ok = turn >= required * (1 - 1e-5) and maximum <= limit * (1 + 1e-5)
        note = f"양 끝 법선 차이 {turn:.2f}° (최소 {required:g}°), 이웃 간 최대 허용 {limit:g}°"
        if maximum > limit * (1 + 1e-5):
            i = values.index(maximum) + 1
            note += f", {i}~{i+1}번 급변"
        details = dict(turn_deg=turn, max_step_deg=maximum)
    else:
        values = samples if kind == "fit" else [(hit - samples[0]) * 1000 for hit in samples[1:]]
        low, high = check["range_mm"]
        minimum, maximum = min(values), max(values)
        start = 1 if kind == "fit" else 2  # The first depth ray is the reference.
        issues = []
        if minimum < low - 1e-4:
            issues.append(f"{values.index(minimum) + start}번 하한 미달")
        if maximum > high + 1e-4:
            issues.append(f"{values.index(maximum) + start}번 상한 초과")
        ok = not issues
        note = ", ".join([f"허용 {low:g}~{high:g} mm", *issues])
        details = dict(min_mm=minimum, max_mm=maximum)
    return dict(status="pass" if ok else "review", values=values, note=note, details=details)


def measure(scene, checks):
    """Return ordered results for validated checks. Distances are signed mm."""
    if not checks:
        return []
    surfaces = _Surfaces(scene, {c["panel"] for c in checks if c["kind"] == "fit"})
    return [dict(name=c["name"], kind=c["kind"], **_measure(surfaces, c)) for c in checks]
