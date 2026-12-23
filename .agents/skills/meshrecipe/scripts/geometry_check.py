# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Static mesh QA for Blender's background review. Never save either input file."""
from array import array
from collections import Counter
from hashlib import sha256
import json
import math
from struct import iter_unpack
from types import SimpleNamespace

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from clash_blender import Part


GEOMETRY_NOTE = (
    "Compare oriented world-space triangles per part, ignoring vertex splits and triangle order. "
    "Per-coordinate tolerance: max(1e-7, part extent * 1e-6, peak absolute coordinate * 2.5e-7). "
    "Does not compare shading normals, UVs or materials across GLB."
)
CONTACT_NOTE = (
    "Reimported GLB, requested pairs only, source world units. BVH surface triangle overlaps "
    "can include touching faces and miss containment or coplanar contact. Without an overlap, "
    "the minimum bidirectional vertex-to-surface distance is a sampled upper bound. "
    "Edge-to-edge gaps can be smaller. This does not certify fit, penetration depth or motion."
)


def flipped_shells(bm):
    """Count closed shells that face inward, or whose faces disagree about which side is out.

    Edge counts stay clean in both cases. Open shells have no inside, so they are not judged.
    A shell entirely inside an outward shell of the same mesh is the wall of a cavity."""
    corners = {}
    for loops in bm.calc_loop_triangles():
        corners.setdefault(loops[0].face, []).append([loop.vert for loop in loops])
    # Bevels and booleans can leave slivers far too small to see.
    speck = 1e-6 * sum(face.calc_area() for face in bm.faces)
    seen, outward, inward, mixed = set(), [], [], 0
    for start in bm.faces:
        if start in seen:
            continue
        seen.add(start)
        shell, closed, agree = [start], True, True
        for face in shell:  # Grows while neighbours are found.
            for edge in face.edges:
                closed = closed and len(edge.link_faces) == 2
                agree = agree and edge.is_contiguous
                for other in edge.link_faces:
                    if other not in seen:
                        seen.add(other)
                        shell.append(other)
        if not closed:
            continue
        triangles = [t for face in shell for t in corners[face]]
        # Measure from the shell itself. Distance from the world origin would add rounding noise.
        origin, area, volume = start.verts[0].co, 0.0, 0.0
        for t in triangles:
            a, b, c = (v.co - origin for v in t)
            area += (b - a).cross(c - a).length / 2
            volume += a.dot(b.cross(c)) / 6
        if area < speck:
            continue
        if not agree:
            mixed += 1
        elif abs(volume) > 1e-6 * area ** 1.5:  # A folded flat sheet has no meaningful side.
            (outward if volume > 0 else inward).append(triangles)
    if not inward:
        return mixed
    walls = [_shell_part(t) for t in outward]
    return mixed + sum(not any(all(wall.contains(v.co) for v in {v for t in shell for v in t}) for wall in walls)
                       for shell in inward)


def _shell_part(triangles):
    index = {}
    rows = [SimpleNamespace(vertices=[index.setdefault(v, len(index)) for v in t]) for t in triangles]
    return Part(SimpleNamespace(vertices=list(index), loop_triangles=rows))


def json_array(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, list):
        raise ValueError(f"Expected a JSON array in {path}")
    return value


def valid_name(name):
    return isinstance(name, str) and bool(name.strip())


def read_locks(path):
    names = json_array(path)
    if not names or not all(map(valid_name, names)) or len(set(names)) != len(names):
        raise ValueError(f"--locks requires a nonempty list of distinct mesh names: {path}")
    return names


def read_contacts(path):
    pairs = json_array(path)
    for i, pair in enumerate(pairs):
        if not isinstance(pair, dict) or set(pair) != {"a", "b", "tolerance"}:
            raise ValueError(f"--contacts entry {i} requires a, b and tolerance: {path}")
        a, b, t = pair["a"], pair["b"], pair["tolerance"]
        if not valid_name(a) or not valid_name(b) or a == b:
            raise ValueError(f"--contacts entry {i} needs two distinct mesh names: {path}")
        if type(t) not in (int, float) or not math.isfinite(t) or t < 0:
            raise ValueError(f"--contacts entry {i} needs a finite, nonnegative tolerance: {path}")
    return pairs


def check_modifiers(objects):
    conflicts = []
    for obj in objects:
        for mod in obj.modifiers:
            name = f"{obj.name} / {mod.name}"
            if mod.show_viewport != mod.show_render:
                conflicts.append(f"{name}: show_viewport={mod.show_viewport}, show_render={mod.show_render}")
            elif mod.show_viewport and hasattr(mod, "render_levels") and mod.levels != mod.render_levels:
                conflicts.append(f"{name}: levels={mod.levels}, render_levels={mod.render_levels}")
    if conflicts:
        raise ValueError("Viewport/render modifier mismatch. Match both visibility switches and "
                         "subdivision levels, or apply the intended effect on a copy before review.\n"
                         + "\n".join(conflicts))


def values(collection, key, fmt="i", width=1):
    data = array(fmt, [0]) * (len(collection) * width)
    if data:
        collection.foreach_get(key, data)
    return data


def triangle_buffers(mesh):
    # Compact independent buffers survive Blender's factory reset between export and import.
    return values(mesh.vertices, "co", "f", 3), values(mesh.loop_triangles, "vertices", "i", 3)


def oriented_triangles(buffers):
    coords, indices = buffers
    vertices = list(iter_unpack("3f", coords))
    for i, j, k in iter_unpack("3i", indices):
        a, b, c = vertices[i], vertices[j], vertices[k]
        # Cyclic shifts preserve winding. Sorting the three corners would lose it.
        yield min((a, b, c), (b, c, a), (c, a, b))


def center(triangle):
    return tuple(sum(axis) / 3 for axis in zip(*triangle))


def close_triangle(left, right, tol):
    for shift in range(3):
        if all(abs(x - y) <= tol for n, point in enumerate(left)
               for x, y in zip(point, right[(n + shift) % 3])):
            # Do not allow the tolerance to reverse a small but nondegenerate face.
            a, b, c = map(Vector, left)
            u, v, w = map(Vector, right)
            return (b - a).cross(c - a).dot((v - u).cross(w - u)) >= 0
    return False


def same_geometry(source, imported, bounds):
    if len(source[1]) != len(imported[1]):
        return False
    if source == imported:
        return True
    # Match exact occurrences first. Only round-off residuals need a spatial lookup.
    diff = Counter(oriented_triangles(source))
    diff.subtract(oriented_triangles(imported))
    if not any(diff.values()):
        return True
    extent = max(b - a for a, b in zip(bounds["min"], bounds["max"]))
    peak = max(abs(v) for side in bounds.values() for v in side)
    tol = max(1e-7, extent * 1e-6, peak * 2.5e-7)
    remaining = -diff
    candidates = list(remaining)
    index = KDTree(len(candidates))
    for i, triangle in enumerate(candidates):
        index.insert(center(triangle), i)
    index.balance()
    for triangle in (+diff).elements():
        # The centroid tests proximity only. Check all corners and consume each match once.
        nearby = index.find_range(center(triangle), 3 * tol)
        for _, i, _ in sorted(nearby, key=lambda hit: hit[2]):
            other = candidates[i]
            if remaining[other] and close_triangle(triangle, other, tol):
                remaining[other] -= 1
                break
        else:
            return False
    return True


def digest(*buffers):
    h = sha256()
    for data in buffers:
        h.update(len(data).to_bytes(8, "little"))
        h.update(data)
    return h.hexdigest()


def socket_value(socket):
    value = getattr(socket, "default_value", None)
    if value is None or isinstance(value, (str, int, float)):
        return value
    if isinstance(value, bpy.types.ID):
        return value.name_full
    return tuple(value)


def material_state(material):
    """Plain material parameters and node defaults/links, not external image contents."""
    if material is None:
        return None
    tree = material.node_tree
    nodes, links = (), ()
    if tree:
        nodes = sorted((n.name, n.bl_idname, n.mute,
                        tuple(socket_value(s) for s in n.inputs),
                        tuple(socket_value(s) for s in n.outputs)) for n in tree.nodes)
        links = sorted((l.from_node.name, l.from_socket.identifier,
                        l.to_node.name, l.to_socket.identifier) for l in tree.links)
    return (material.name_full, tuple(material.diffuse_color), tuple(material.specular_color),
            material.metallic, material.roughness, material.specular_intensity,
            material.use_backface_culling, material.surface_render_method, nodes, links)


def mesh_state(obj, cache):
    mesh = obj.data
    slots = []
    for slot in obj.material_slots:
        if slot.material not in cache:
            cache[slot.material] = material_state(slot.material)
        slots.append((slot.link, cache[slot.material]))
    return dict(
        vertices=digest(values(mesh.vertices, "co", "f", 3)),
        edges=digest(values(mesh.edges, "vertices", "i", 2)),
        faces=digest(values(mesh.polygons, "loop_start"), values(mesh.loops, "vertex_index")),
        normals=digest(values(mesh.corner_normals, "vector", "f", 3)),
        materials=(slots, digest(values(mesh.polygons, "material_index"))),
    )


def meters_per_unit(scene):
    """Match the scale used to bake Blender world coordinates into a metric GLB."""
    units = scene.unit_settings
    return units.scale_length if units.system != "NONE" else 1.0


def lock_snapshot(names, renderable):
    """Read both editable data and evaluated effects before the review snapshot renames IDs."""
    graph = bpy.context.evaluated_depsgraph_get()
    scale = meters_per_unit(bpy.context.scene)
    cache, result = {}, {}
    for name in names:
        obj = bpy.context.view_layer.objects.get(name)
        if obj is None or obj.type != "MESH":
            continue
        evaluated = obj.evaluated_get(graph)
        state = mesh_state(obj, cache)
        state.update({"evaluated_" + k: v for k, v in mesh_state(evaluated, cache).items()})
        state["world_transform"] = tuple(tuple(row) for row in evaluated.matrix_world)
        state["meters_per_unit"] = scale
        state["modifiers"] = [(m.type, m.show_viewport, m.show_render) for m in obj.modifiers]
        # Include collection-level render exclusions even when the mesh itself stays visible.
        state["visibility"] = (obj.visible_get(), obj.hide_render, obj in renderable)
        result[name] = state
    return result


def compare_locks(baseline, names, original, current):
    missing_baseline = [n for n in names if n not in original]
    missing_refined = [n for n in names if n not in current]
    checked = [n for n in names if n in original and n in current]
    changes = []
    for name in checked:
        fields = [k for k, value in original[name].items() if value != current[name][k]]
        if fields:
            changes.append(dict(name=name, fields=fields))
    return dict(baseline=str(baseline), passed=not (missing_baseline or missing_refined or changes),
                checked=len(checked), names=names, missing_baseline=missing_baseline,
                missing_refined=missing_refined, changed=changes,
                note="Exact active-layer mesh, evaluated geometry, world matrix, unit scale and plain material "
                     "comparison at saved frames. Excludes animation, external files and shader behavior.")


def contact_checks(scene, pairs, *, unit_scale=1.0):
    """Use the requested units. A source unit spans unit_scale units in the snapshot."""
    cache = {}

    def tree(mesh):
        if mesh not in cache:
            cache[mesh] = BVHTree.FromPolygons([v.co[:] for v in mesh.vertices],
                                               [t.vertices[:] for t in mesh.loop_triangles],
                                               all_triangles=True)
        return cache[mesh]

    def gap(mesh, target):
        return min((d for v in mesh.vertices if (d := target.find_nearest(v.co)[3]) is not None),
                   default=math.inf)

    rows = []
    for pair in pairs:
        a, b = (scene.objects.get(pair[k]) for k in ("a", "b"))
        status, count, estimate = "missing", None, None
        if a and b and a.type == b.type == "MESH":
            m, n = a.data, b.data
            left, right = tree(m), tree(n)
            count = len(left.overlap(right))
            if count:
                status, estimate = "overlap", 0.0
            else:
                distance = min(gap(m, right), gap(n, left))
                if math.isfinite(distance):
                    estimate = distance / unit_scale
                    status = "gap" if estimate > pair["tolerance"] else "near"
                else:
                    status = "indeterminate"
        rows.append(dict(pair, status=status, overlap_pairs=count, gap_estimate=estimate))
    return rows
