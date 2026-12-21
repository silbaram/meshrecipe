# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender adapter for flat, constant Principled materials. No shader baking."""
from array import array
from collections import Counter
import math

import bpy

from geometry_check import same_geometry, triangle_buffers


def describe(mat, *, imported=False):
    tree = mat.node_tree
    out = tree.get_output_node("ALL") if tree else None
    links = out.inputs["Surface"].links if out else ()
    node = links[0].from_node if links else None
    if (tree or imported) and not node:
        raise ValueError(f"{mat.name}: 단색 검사에 필요한 Surface 연결이 없습니다.")
    if out:
        for socket in out.inputs:
            if socket.name != "Surface" and socket.is_linked:
                raise ValueError(f"{mat.name}: {socket.name} 연결은 단색 GLB 검사 범위 밖입니다.")
    if node and (node.type != "BSDF_PRINCIPLED" or node.mute or any(x.is_linked for x in node.inputs)):
        raise ValueError(f"{mat.name}: 연결된 재질 노드는 단색 GLB 검사 범위 밖입니다.")
    sockets = node.inputs if node else {}

    def value(name, fallback):
        return sockets[name].default_value if name in sockets else fallback

    # Older jobs may have authored only viewport values. Read the actual shader
    # unconditionally after import so the fallback cannot conceal a broken GLB.
    def resolved(name, viewport, default):
        v = value(name, viewport)
        return viewport if not imported and v == default and viewport != default else v

    color = value("Base Color", mat.diffuse_color)
    rgb = list(color[:3])
    if not imported and all(abs(v - .8) < 1e-7 for v in rgb):
        rgb = list(mat.diffuse_color[:3])
    fallback = mat.diffuse_color[3] if mat.diffuse_color[3] != 1 else color[3]
    alpha = resolved("Alpha", fallback, 1.0)
    metal = resolved("Metallic", mat.metallic, 0.0)
    rough = value("Roughness", mat.roughness)
    if not imported and rough == .5 and not math.isclose(mat.roughness, .4, abs_tol=1e-7):
        rough = mat.roughness
    emission = value("Emission Color", (0, 0, 0, 1))
    strength = value("Emission Strength", 0)
    transmission = value("Transmission Weight", 0)
    return dict(rgba=[*rgb, alpha], metallic=metal, roughness=rough,
                mode="BLEND" if alpha < 1 else "OPAQUE", double_sided=not mat.use_backface_culling,
                emission=[v * strength for v in emission[:3]], transmission=transmission,
                ior=value("IOR", 1.5) if transmission else None)


def plain_material(src):
    if src is None:
        return None
    state = describe(src)
    mat = bpy.data.materials.new(src.name)
    mat.rename(src.name, mode="ALWAYS")
    target = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs
    rgba = state["rgba"]
    mat.diffuse_color = rgba
    target["Base Color"].default_value = (*rgba[:3], 1)
    target["Alpha"].default_value = rgba[3]
    mat.use_backface_culling = not state["double_sided"]
    if rgba[3] < 1:
        mat.surface_render_method = "BLENDED"
    mat.metallic = target["Metallic"].default_value = state["metallic"]
    mat.roughness = target["Roughness"].default_value = state["roughness"]
    if state["transmission"]:
        target["Transmission Weight"].default_value = state["transmission"]
        target["IOR"].default_value = state["ior"]
    if any(state["emission"]):
        power = max(1.0, *state["emission"])
        target["Emission Color"].default_value = (*(v / power for v in state["emission"]), 1)
        target["Emission Strength"].default_value = power
    return mat


def capture(objects, *, imported=False, describe_fn=describe):
    """Record what is actually assigned to evaluated faces before any conversion."""
    values, bindings = {}, {}
    graph = bpy.context.evaluated_depsgraph_get()
    for obj in sorted(set(objects), key=lambda o: o.name):
        ev = obj.evaluated_get(graph)
        slots = ev.material_slots
        used = Counter(t.material_index for t in ev.data.loop_triangles)
        counts = Counter()
        for index, count in used.items():
            mat = slots[index].material if index < len(slots) else None
            if mat and mat.name not in values:
                values[mat.name] = describe_fn(mat, imported=imported)
            counts[mat.name if mat else ""] += count
        bindings[obj.name] = dict(counts)
    return dict(values=values, bindings=bindings)


def face_groups(scene):
    """Additional triangle correspondence check for multi-material world-space meshes."""
    groups = {}
    for obj in scene.objects:
        if obj.type != "MESH" or len(obj.material_slots) < 2:
            continue
        names = [s.material.name if s.material else "" for s in obj.material_slots]
        by_material = {}
        coords, _ = triangle_buffers(obj.data)
        for t in obj.data.loop_triangles:
            name = names[t.material_index] if t.material_index < len(names) else ""
            if name not in by_material:
                by_material[name] = (coords, array("i"))
            by_material[name][1].extend(t.vertices)
        if len(by_material) > 1:
            groups[obj.name] = by_material
    return groups


def changed_faces(a, b, source):
    boxes = {m["name"]: m["bounds"] for m in source["meshes"]}
    return [k for k in sorted(a.keys() | b.keys())
            if k not in a or k not in b or a[k].keys() != b[k].keys()
            or any(not same_geometry(buf, b[k][name], boxes[k]) for name, buf in a[k].items())]
