# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Private Blender background worker for scene_review. Never save an imported scene."""
from itertools import combinations, count
import math
from pathlib import Path
import sys

import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import review
from records import digest, read


# Keep all placement, pivot and measurement math in glTF. Only render in Blender coordinates.
TO_BLENDER = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
TO_GLTF = TO_BLENDER.transposed()
DIRECTIONS = {"angle": review.VIEWS["angle"], "side": [0, -1, 0], "top": [0, 0, 1]}


def load(models, root):
    if not bpy.app.background:
        raise ValueError("Blender 백그라운드에서만 실행하세요.")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    reserved = {n for model in models.values() for n in model["nodes"]}
    ids = (f"Scene-{i}" for i in count() if f"Scene-{i}" not in reserved)
    objects = {}
    for i, (key, model) in enumerate(models.items()):
        path = root / f"{i}.glb"
        if digest(path) != model["glb_sha256"]:
            raise ValueError(f"GLB 변경  {key}")
        before = set(bpy.data.objects)
        if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(path), merge_vertices=False):
            raise ValueError(f"GLB 입력 실패  {key}")
        incoming = set(bpy.data.objects) - before
        if (any(o.type != "MESH" or o.parent for o in incoming)
                or {o.name for o in incoming} != set(model["nodes"])
                or sum(len(o.data.loop_triangles) for o in incoming) != model["triangles"]):
            raise ValueError(f"GLB 재입력 결과의 이름 또는 삼각형 수 불일치  {key}")
        for obj in incoming:
            objects[key + ":" + obj.name] = obj
            # Free original names before importing the next file, even for repeated GLBs.
            obj.name = next(ids)
    return objects


def transforms(models, angles):
    result = {}
    for key, model in models.items():
        offset = Matrix.Translation(model.get("translation_m", [0]*3))
        rotation = Euler(tuple(map(math.radians, model.get("rotation_deg", [0]*3))), "XYZ")
        base = offset @ rotation.to_matrix().to_4x4() @ Matrix.Scale(model.get("scale", 1), 4)
        result.update({key + ":" + node: base for node in model["nodes"]})
        parents = {"": base}
        for group in model["resolved_groups"]:
            name, pivot = group["name"], Vector(group["center"])
            angle = math.radians(angles.get(key + ":" + name, 0))
            world = parents[group["parent"]]
            if angle:
                local = Matrix.Translation(pivot) @ Matrix.Rotation(angle, 4, Vector(group["axis"]))
                world = world @ local @ Matrix.Translation(-pivot)
            parents[name] = world
            result.update({key + ":" + node: world for node in group["nodes"]})
    return result


def clip(triangle, box):
    """Clip against all six planes so a long triangle cannot report a hit outside the region."""
    poly = triangle
    for axis in range(3):
        for key, sign in (("min", 1), ("max", -1)):
            edge = box[key][axis]
            out = []
            for start, end in zip(poly[-1:] + poly[:-1], poly):
                a, b = sign * (start[axis] - edge), sign * (end[axis] - edge)
                if a * b < 0:
                    out.append(start.lerp(end, a / (a - b)))
                if b >= 0:
                    out.append(end)
            if len(out) < 3:
                return
            poly = out
    for i in range(1, len(poly) - 1):
        a, b, c = poly[0], poly[i], poly[i + 1]
        if (b - a).cross(c - a).length_squared:
            yield a, b, c


def surface(objects, names, region=None):
    points, faces, source = [], [], []
    for name in names:
        obj = objects[name]
        world = TO_GLTF @ obj.matrix_world
        vertices = [world @ v.co for v in obj.data.vertices]
        if region is None:
            offset = len(points)
            points.extend(vertices)
            faces.extend(tuple(offset + i for i in tri.vertices) for tri in obj.data.loop_triangles if tri.area > 0)
            continue
        for index, t in enumerate(obj.data.loop_triangles):
            if not t.area:
                continue
            for face in clip([vertices[i] for i in t.vertices], region):
                n = len(points)
                points.extend(face)
                faces.append((n, n + 1, n + 2))
                source.append(index)
    tree = BVHTree.FromPolygons(points, faces, all_triangles=True) if faces else None
    if region is None:
        # Unreferenced points and collapsed faces cannot serve as contact samples.
        points = [points[i] for i in {i for f in faces for i in f}]
    return points, tree, source


def contact(objects, pair):
    region = pair.get("region_m")
    (a, left, ai), (b, right, bi) = (surface(objects, [pair[k]], region) for k in ("a", "b"))
    status, decision, hits, gap = "indeterminate", "unresolved", None, None
    if left and right:
        overlaps = left.overlap(right)
        # Several clipped triangles can originate from a single face pair.
        hits = len({(ai[i], bi[j]) for i, j in overlaps}) if region else len(overlaps)
        if hits:
            gap, status = 0., "overlap"
            decision = "allowed_overlap" if pair.get("allow_overlap") else "review"
        else:
            nearest = min((d for points, tree in ((a, right), (b, left)) for p in points
                           if (d := tree.find_nearest(p)[3]) is not None), default=math.inf)
            if math.isfinite(nearest):
                gap = nearest
                # BVH distances have float32 precision, unlike JSON tolerances.
                limit = pair["tolerance_m"]
                within = gap <= limit or math.isclose(gap, limit, rel_tol=2**-23)
                status, decision = ("near", "within_tolerance") if within else ("gap", "review")
    return dict(pair, status=status, decision=decision, overlap_pairs=hits, gap_estimate_m=gap)


def apply_pose(objects, plan, angles):
    for key, matrix in transforms(plan["models"], angles).items():
        objects[key].matrix_world = TO_BLENDER @ matrix @ TO_GLTF
    bpy.context.view_layer.update()


def measure(objects, plan, name):
    apply_pose(objects, plan, plan["poses"][name])
    overlaps, bounds = [], {}
    if len(plan["poses"]) > 1:
        for key, model in plan["models"].items():
            trees = {}
            for group in model["resolved_groups"]:
                label = key + ":" + group["name"]
                points, trees[label], _ = surface(objects, [key + ":" + n for n in group["nodes"]])
                if not points:
                    raise ValueError(f"검사할 면이 없는 그룹입니다  {label}")
                bounds[label] = review.bounds(points)
            for a, b in combinations(trees, 2):
                if hits := trees[a].overlap(trees[b]):
                    overlaps.append(dict(a=a, b=b, overlap_pairs=len(hits)))
    return dict(name=name, group_bounds_m=bounds, group_overlaps=overlaps,
                contacts=[contact(objects, pair) for pair in plan["contacts"]])


def main(config, out):
    plan = read(config)
    objects = load(plan["models"], config.parent)
    views = {k: DIRECTIONS[k] for k in plan["views"]}
    results, corners = [], []
    for name in plan["poses"]:
        results.append(measure(objects, plan, name))
        corners.extend(o.matrix_world @ Vector(p) for o in objects.values() for p in o.bound_box)
    box = review.bounds(corners)
    center = (Vector(box["min"]) + Vector(box["max"])) / 2
    inverse = [review.rotation(d).inverted() for d in views.values()]
    radius = max(abs(v) for q in inverse for p in corners for v in (q @ (p - center))[:2])
    if not 0 < radius < math.inf:
        raise ValueError("카메라 범위를 확인하세요.")
    span = radius * 2.2
    distance = max(span * 4, max((p - center).length for p in corners) + span)
    frame = dict(size=plan["size"], center=list(center), ortho_scale=span, distance=distance)
    for i, angles in enumerate(plan["poses"].values()):
        apply_pose(objects, plan, angles)
        review.render(bpy.context.scene, frame, out.resolve(), alpha=True,
                      views={f"{i:02d}-{v}": d for v, d in views.items()})
    camera = dict(center_m=list(TO_GLTF @ center), span_m=span, distance_m=distance,
                  eyes={k: list(TO_GLTF @ Vector(d).normalized()) for k, d in views.items()})
    review.write_json(config.parent / "result.json", dict(plan_sha256=digest(config),
                      blender=bpy.app.version_string, camera=camera, results=results))


if __name__ == "__main__":
    main(*map(Path, sys.argv[sys.argv.index("--")+1:]))
