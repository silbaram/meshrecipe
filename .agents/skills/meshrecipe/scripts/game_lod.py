# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender worker. Every level is evaluated independently from the same source."""
import argparse
from collections import Counter
from math import ceil
from pathlib import Path
import sys

import bpy
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import batch_check
from lighten import Surface
import mesh_batch
from records import read, write
from pbr_uv import _areas, _buffer as array_of


def edge_counts(surface):
    """Boundary and non-manifold edges on the welded surface before UV splitting."""
    edges = Counter((min(i, j), max(i, j)) for a, b, c in surface.faces
                    for i, j in ((a, b), (b, c), (c, a)))
    return sum(n == 1 for n in edges.values()), sum(n > 2 for n in edges.values())


def reduced(obj, original, graph, tolerance, base_surface, max_error, quality):
    """Keep the original part if a collapse loses a surface or breaks local bounds."""
    mesh = obj.evaluated_get(graph).data
    faces = mesh.loop_triangles
    if not faces or len(faces) >= sum(len(row[2]) // 3 for row in original):
        return None
    # LOD output counts split vertices directly from the packed attributes below.
    candidate = Surface(obj, graph, count_corners=False)
    if (base_surface.euler != candidate.euler or any(
            actual > before for actual, before in zip(edge_counts(candidate), base_surface.edges_before))):
        quality["topology_rejections"] += 1
        return None
    if (base_surface.distance_to(candidate, max_error) > max_error or
            candidate.distance_to(base_surface, max_error) > max_error):
        quality["distance_rejections"] += 1
        return None
    points = array_of(mesh.vertices, "co", 3)[:, (0, 2, 1)]
    points[:, 2] *= -1  # Blender Z-up -> glTF Y-up
    triangles = array_of(faces, "loops", 3, np.int32)
    slots = array_of(faces, "material_index", 1, np.int32).ravel()
    if set(slots) != set(range(len(original))):
        return None
    normals = array_of(mesh.corner_normals, "vector", 3)[:, (0, 2, 1)]
    normals[:, 2] *= -1
    vertex = array_of(mesh.loops, "vertex_index", 1, np.int32).ravel()
    data = {"POSITION": points[vertex], "NORMAL": normals}
    for i, layer in enumerate(mesh.uv_layers):
        uv = array_of(layer.uv, "vector", 2)
        uv[:, 1] = 1 - uv[:, 1]
        data[f"TEXCOORD_{i}"] = uv
    rows = []
    for i, (material, attrs, indices) in enumerate(original):
        corners = triangles[slots == i].ravel()
        if len(corners) < min(12, len(indices)) or not data.keys() >= attrs.keys():
            return None
        xyz = data["POSITION"][corners]
        base = np.frombuffer(attrs["POSITION"], "<f4").reshape(-1, 3)
        span = np.linalg.norm(np.ptp(base, axis=0))
        if max(abs(xyz.min(0) - base.min(0)).max(), abs(xyz.max(0) - base.max(0)).max()) > tolerance * span:
            return None
        a, b, c = xyz.astype(np.float64).reshape(-1, 3, 3).transpose(1, 0, 2)
        direction = normals[corners].reshape(-1, 3, 3).mean(axis=1)
        if ((np.cross(b - a, c - a) * direction).sum(1) <= 0).any():
            return None
        for key in attrs.keys() - {"POSITION", "NORMAL"}:
            original_uv = np.frombuffer(attrs[key], "<f4").reshape(-1, 2)
            signs = set(np.sign(_areas(data[key], corners.reshape(-1, 3))))
            # A primitive containing both UV windings cannot be validated by sign alone.
            if len(signs) != 1 or 0 in signs or signs != set(np.sign(_areas(original_uv, np.asarray(indices).reshape(-1, 3)))):
                return None
        # Index unique corners, not just positions. UV islands and hard edges can split a vertex.
        packed = np.column_stack([data[key][corners] for key in attrs])
        if not np.isfinite(packed).all() or (np.linalg.norm(normals[corners], axis=1) < .95).any():
            return None
        _, first, ix = np.unique(packed, axis=0, return_index=True, return_inverse=True)
        rows.append((material, {k: data[k][corners[first]].tobytes() for k in attrs}, ix.ravel().tolist()))
    return rows


def geometry(nodes):
    parts = []
    for rows in nodes.values():
        for _, attrs, indices in rows:
            xyz = np.frombuffer(attrs["POSITION"], "<f4").reshape(-1, 3)
            parts.append(xyz[np.asarray(indices)].reshape(-1, 3, 3))
    return np.concatenate(parts).astype(np.float64)


def mask(xy, size):
    """Binary projected triangle union. Sample at pixel centres, same frame at every level."""
    rows = [0] * size
    tri = xy.reshape(-1, 3, 2)
    lo = np.ceil(tri[:, :, 1].min(1) - .5).astype(int).clip(0, size)
    hi = np.ceil(tri[:, :, 1].max(1) - .5).astype(int).clip(0, size)
    for points, start, end in zip(tri[hi > lo].tolist(), lo[hi > lo].tolist(), hi[hi > lo].tolist()):
        edges = []
        for (x, y), (u, v) in zip(points, points[1:] + points[:1]):
            if y != v:
                edges.append((min(y,v), max(y,v), x, y, (u-x)/(v-y)))
        for row in range(start, end):
            h = row + .5
            hits = [x + (h-y)*s for a,b,x,y,s in edges if a <= h < b]
            if len(hits) == 2:
                left, right = max(0, ceil(min(hits)-.5)), min(size, ceil(max(hits)-.5))
                if right > left:
                    rows[row] |= ((1 << (right-left)) - 1) << left
    return rows


VIEWS = {"front": [[1,0,0],[0,1,0]], "side": [[0,0,1],[0,1,0]],
         "top": [[1,0,0],[0,0,1]], "oblique": [[.8,0,-.6],[-.36,.8,-.48]]}


def measure(nodes, center, radius, reference=None):
    points = geometry(nodes).reshape(-1, 3)
    size = 192
    results = {}
    for name, axes in VIEWS.items():
        rows = mask((points - center) @ np.array(axes).T * ((size-4)/(2*radius)) + size/2, size)
        if reference is None:
            results[name] = rows
        else:
            pairs = list(zip(reference[name], rows))
            union = sum((a | b).bit_count() for a,b in pairs)
            results[name] = sum((a & b).bit_count() for a,b in pairs) / union if union else 1.
    return results


def trial(objects, reducers, nodes, accepted, surfaces, level, setting, radius):
    """For a rejected part try milder ratios, always evaluating from LOD0."""
    result = dict(accepted)
    pending = set(reducers)
    quality = dict(topology_rejections=0, distance_rejections=0, milder_parts=0)
    tolerance = (.025, .045, .075)[level - 1]
    saved = 0
    for fraction in (0., .2, .46, .72):
        if not pending:
            break
        for name in pending:
            modifier, count = reducers[name]
            modifier.ratio = max(setting + (1 - setting) * fraction, 8 / count)
        bpy.context.view_layer.update()
        graph = bpy.context.evaluated_depsgraph_get()
        for name in sorted(pending):
            obj = objects[name]
            before = sum(len(row[2]) for row in accepted[name])
            if 3 * len(obj.evaluated_get(graph).data.loop_triangles) >= before:
                pending.remove(name)
                continue
            surface = surfaces[name]
            extent = np.linalg.norm(np.subtract(surface.box["max"], surface.box["min"]))
            limit = min(extent * tolerance, (.005, .012, .028)[level - 1] * radius)
            rows = reduced(obj, nodes[name], graph, tolerance, surface, limit, quality)
            if rows:
                quality["milder_parts"] += int(fraction > 0)
                result[name] = rows
                pending.remove(name)
                saved += 1
    return result, saved, quality


def generate(source, root, ratios):
    doc, images, nodes, transparent, stats = mesh_batch._read(source)
    xyz = geometry(nodes).reshape(-1, 3)
    lo, hi = xyz.min(0), xyz.max(0)
    center, radius = (lo + hi) / 2, float(np.linalg.norm(hi - lo) / 2)
    if not radius > 0:
        raise ValueError("빈 바운딩 박스입니다.")
    reference = measure(nodes, center, radius)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source), merge_vertices=True, import_merge_material_slots=False)
    objects = {obj.name: obj for obj in bpy.context.scene.objects if obj.type == 'MESH'}
    if objects.keys() != nodes.keys():
        raise ValueError("Blender에서 부품 이름이 변경되었습니다.")
    eligible = {}
    for name, obj in objects.items():
        count = len(obj.data.loop_triangles)
        if count > 12 and name not in transparent:
            # Exporters split vertices at UV islands and hard normals. Collapse
            # the joined shell, otherwise adjacent faces can pull apart.
            weld = obj.modifiers.new("Join coincident corners", 'WELD')
            weld.merge_threshold = radius * 1e-8
            eligible[name] = count
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    surfaces = {name: Surface(objects[name], graph, count_corners=False) for name in eligible}
    reducers = {}
    for name, count in eligible.items():
        if surfaces[name].count != count:
            continue
        surfaces[name].edges_before = edge_counts(surfaces[name])
        modifier = objects[name].modifiers.new("Independent LOD", 'DECIMATE')
        modifier.use_collapse_triangulate = True
        reducers[name] = (modifier, count)
    previous = stats["triangles"]
    accepted = nodes
    levels = [dict(triangles=previous, ratio=1., iou=dict.fromkeys(VIEWS, 1.))]
    attempts = []
    for level, ratio in enumerate(ratios[1:], 1):
        minimum = (.98, .96, .93)[level - 1]
        ceiling = levels[-1].get("setting", 1.)
        for attempt in range(5):
            setting = ratio + (ceiling - ratio) * attempt / 5
            result, saved, quality = trial(objects, reducers, nodes, accepted, surfaces, level, setting, radius)
            count = sum(len(ix) // 3 for rows in result.values() for _,_,ix in rows)
            iou = measure(result, center, radius, reference)
            print("LOD", level, setting, count, iou, flush=True)
            below = [view for view, score in iou.items() if score < minimum]
            passed = count < previous and not below
            attempts.append(dict(lod=level, attempt=attempt+1, requested_ratio=ratio, setting=setting,
                                 triangles=count, previous_triangles=previous, actual_ratio=count/stats["triangles"],
                                 iou=iou, minimum_iou=minimum, below_minimum=below, passed=passed))
            if passed:
                break
        else:
            totals = mesh_batch.node_triangles(accepted)
            write(root / "lod-failure.json", dict(failed_lod=level, attempts=attempts,
                  last_passed=dict(lod=level-1, triangles=previous, node_triangles=totals)))
            raise ValueError(f"LOD{level} 감축 또는 윤곽 검사 실패 ({count}개 / {previous}개, IoU {iou}, 하한 {minimum}). 비율을 조절하세요.")
        with (root / f"level{level}.glb").open("xb") as stream:
            mesh_batch._write(stream, doc, images, result, set(result))
        levels.append(dict(triangles=count, ratio=count/stats["triangles"], reduced_parts=saved, quality=quality,
                           iou=iou, minimum_iou=minimum, setting=setting, attempts=attempt+1))
        previous = count
        accepted = result
    write(root / "geometry.json", dict(center=center.tolist(), radius=radius, floor_y=float(lo[1]), levels=levels))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if not bpy.app.background:
        raise ValueError("백그라운드 Blender 전용입니다.")
    plan = read(args.plan)
    root = args.plan.parent
    if "source" in plan:
        generate(Path(plan["source"]), root, plan["ratios"])
    else:
        for path in map(Path, plan["verify"]):
            report = {}
            batch_check.inspect(path, report, by_prefix=plan.get("by_prefix", False))
            write(path.with_name("glb.json"), dict(passed=True, **report))


if __name__ == "__main__":
    main()
