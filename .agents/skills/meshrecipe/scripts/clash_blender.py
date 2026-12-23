# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Find parts that an edit hid or pushed into another part, from two GLBs. Runs in background Blender."""
from collections import Counter
import math
from pathlib import Path
import sys

from mathutils import Vector
from mathutils.bvhtree import BVHTree

SAMPLES = 400
# Fixed oblique directions rarely pass exactly through an edge or along a flat face.
RAYS = [Vector(v).normalized() for v in ((.31, .77, .55), (-.62, .21, .75), (.12, -.91, .39))]
# Four sides, eight oblique directions and the top. A model is rarely judged from straight below.
EYES = [Vector(v).normalized() for v in (
    (0, -1, 0), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, 0, 1),
    *((x, y, z) for x in (.7, -.7) for y in (-1, 1) for z in (.35, -.25)))]


def surface_points(vertices, triangles, count=SAMPLES):
    """Spread repeatable samples evenly over the area, whatever the triangle density."""
    total, steps = 0.0, []
    for a, b, c in triangles:
        total += (vertices[b] - vertices[a]).cross(vertices[c] - vertices[a]).length
        steps.append(total)
    if not total:
        return []
    points, index = [], 0
    for i in range(count):
        target = (i + .5) / count * total
        while steps[index] < target:
            index += 1
        u, v = (i * .7548776662466927) % 1, (i * .5698402909980532) % 1
        if u + v > 1:
            u, v = 1 - u, 1 - v
        a, b, c = (vertices[j] for j in triangles[index])
        points.append(a + (b - a) * u + (c - a) * v)
    return points


class Part:
    def __init__(self, mesh):
        self.vertices = [v.co.copy() for v in mesh.vertices]
        self.triangles = [tuple(t.vertices) for t in mesh.loop_triangles]
        axes = list(zip(*self.vertices))
        self.low, self.high = Vector(map(min, axes)), Vector(map(max, axes))
        self.size = (self.high - self.low).length
        self._tree = self._points = None

    @property
    def tree(self):
        self._tree = self._tree or BVHTree.FromPolygons(self.vertices, self.triangles, all_triangles=True)
        return self._tree

    @property
    def points(self):
        if self._points is None:
            self._points = surface_points(self.vertices, self.triangles)
        return self._points

    def same(self, other):
        return (self.triangles == other.triangles and len(self.vertices) == len(other.vertices)
                and all((a - b).length_squared < 1e-14 for a, b in zip(self.vertices, other.vertices)))

    def near(self, other):
        return all(self.low[i] < other.high[i] and other.low[i] < self.high[i] for i in range(3))

    def _crossings(self, point, ray):
        # Signed crossings stay correct when one object holds several overlapping closed shells.
        count, origin, step = 0, point, max(self.size * 1e-6, 1e-7)
        for _ in range(256):
            hit, normal, _, _ = self.tree.ray_cast(origin, ray)
            if hit is None:
                break
            count += 1 if normal.dot(ray) > 0 else -1
            origin = hit + ray * step
        return count

    def contains(self, point):
        if any(not self.low[i] < point[i] < self.high[i] for i in range(3)):
            return False
        first, second = (self._crossings(point, ray) > 0 for ray in RAYS[:2])
        return first if first == second else self._crossings(point, RAYS[2]) > 0


def buried(part, other):
    """Area share of part hidden inside other, and its deepest sampled point."""
    if not part.near(other):
        return 0.0, 0.0
    inside = [p for p in part.points if other.contains(p)]
    depth = max((other.tree.find_nearest(p)[3] for p in inside), default=0.0)
    return len(inside) / max(1, len(part.points)), depth


def load(path):
    import bpy
    import review
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(path), merge_vertices=False):
        raise ValueError(f"GLB를 불러올 수 없습니다  {path}")
    return {obj.name: Part(obj.data) for obj in review.snapshot().objects if obj.type == "MESH"}


def visible(parts):
    """Per part, the share of its area seen from any direction and what blocks the rest."""
    vertices, triangles, owners = [], [], []
    for name, part in parts.items():
        start = len(vertices)
        vertices.extend(part.vertices)
        triangles.extend(tuple(i + start for i in t) for t in part.triangles)
        owners.extend([name] * len(part.triangles))
    scene = BVHTree.FromPolygons(vertices, triangles, all_triangles=True)
    result = {}
    for name, part in parts.items():
        seen, blockers = 0, Counter()
        for point in part.points:
            normal = part.tree.find_nearest(point)[1]
            origin, hits = point + normal * 2e-5, set()
            for eye in EYES:
                if normal.dot(eye) <= .05:
                    continue
                index = scene.ray_cast(origin, eye)[2]
                if index is None:
                    seen += 1
                    break
                hits.add(owners[index])
            else:
                blockers.update(hits - {name})
        count = max(1, len(part.points))
        result[name] = seen / count, {k: v / count for k, v in blockers.items()}
    return result


def compare(before, after, skip=()):
    """Measure only pairs that include an edited part. Open meshes cannot contain a point."""
    edited = {name for name, part in after.items() if name not in before or not part.same(before[name])}
    old, new = visible(before), visible(after)
    parts = []
    for name in sorted(before.keys() & after.keys()):
        (was, hid), (now, hides) = old[name], new[name]
        if now < was:
            gain = {k: v - hid.get(k, 0) for k, v in hides.items() if v > hid.get(k, 0)}
            parts.append(dict(part=name, before=was, after=now,
                              blocked_by=sorted(gain, key=lambda k: (-gain[k], k))[:3]))
    pairs = []
    names = sorted(before.keys() & after.keys())
    for i, a in enumerate(names):
        for b in names[i+1:]:
            if not (a in edited or b in edited):
                continue
            depths = []
            for source in (after, before):
                sides = [buried(source[x], source[y])[1] for x, y in ((a, b), (b, a)) if y not in skip]
                depths.append(max(sides, default=0.0) * 1000)
                if not depths[0]:
                    break
            if depths[0] and depths[0] > depths[1]:
                pairs.append(dict(a=a, b=b, before_mm=depths[1], after_mm=depths[0]))
    low = [min(p.low[i] for p in after.values()) for i in range(3)]
    high = [max(p.high[i] for p in after.values()) for i in range(3)]
    return dict(edited=sorted(edited), added=sorted(after.keys() - before.keys()),
                removed=sorted(before.keys() - after.keys()), size_mm=math.dist(low, high) * 1000,
                parts=parts, pairs=pairs)


def worker():
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bpy
    import review
    from records import digest, read
    if not bpy.app.background:
        raise ValueError("Blender 백그라운드에서만 실행하세요.")
    plan, out = map(Path, sys.argv[sys.argv.index("--") + 1:])
    plan = read(plan)
    before, after = Path(plan["before"]), Path(plan["after"])
    result = compare(load(before), load(after), set(plan["open"]))
    review.write_json(out, dict(before_sha256=digest(before), after_sha256=digest(after),
                                samples=SAMPLES, open=plan["open"], **result))


if __name__ == "__main__":
    worker()
