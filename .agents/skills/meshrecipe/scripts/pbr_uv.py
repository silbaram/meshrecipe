# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""UV0 for repeating PBR textures on disposable, world-space review snapshots.

Smart Project packs each part independently. Parts can reuse the same UV area.
No global overlap, lightmap, seam continuity or distortion guarantee.
"""
import hashlib
import math

import bpy
import numpy as np
from mathutils import Matrix, Vector


def _buffer(items, field, width, dtype=np.float32):
    data = np.empty((len(items), width), dtype=dtype)
    items.foreach_get(field, data.ravel())
    return data


def _areas(uv, loops):
    """Signed double areas using stored float32 coordinates and float64 arithmetic."""
    a, b, c = uv[loops].astype(np.float64).transpose(1, 0, 2)
    p, q = b - a, c - a
    return p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]


def _invalid(uv, loops, *, positive=False):
    # Test Blender, glTF's V flip and Blender re-import rounding. A fixed area
    # cutoff would reject valid triangles on very small bevels.
    v = uv.copy()
    failed = np.zeros(len(loops), dtype=bool)
    for step in range(3):
        areas = _areas(v, loops)
        failed |= ((-areas if step == 1 else areas) <= 0) if positive else (areas == 0)
        v[:, 1] = 1 - v[:, 1]
    return failed


def _existing(mesh, loops, required=None):
    # Render UV controls unqualified image nodes. Preserve its name, pins and
    # coordinates, even when the user selected another map in the UV editor.
    layers = mesh.uv_layers
    layer = layers.get(required) if required else next((l for l in layers if l.active_render), layers.active)
    if layer is None:
        return None, "missing UV"
    uv = _buffer(layer.uv, "vector", 2)
    if not np.isfinite(uv).all():
        return None, "non-finite UV"
    if _invalid(uv, loops).any():
        return None, "collapsed UV triangles"
    return layer.name, uv


def _project(obj, margin):
    """Run edit mode only on a temporary mesh. Never rebuild the source normals."""
    mesh = obj.data.copy()
    temp = bpy.data.objects.new(".PBR projection", mesh)
    bpy.context.scene.collection.objects.link(temp)
    try:
        while mesh.uv_layers:
            mesh.uv_layers.remove(mesh.uv_layers[0])
        # Center and normalize small or distant parts for the operator's float math.
        lo, hi = Vector(obj.bound_box[0]), Vector(obj.bound_box[6])
        width = max(hi - lo)
        if not math.isfinite(width) or width <= 0:
            raise ValueError(f"{obj.name}: invalid mesh bounds")
        mesh.transform(Matrix.Translation(-(lo + hi) / 2))
        mesh.transform(Matrix.Scale(4 / width, 4))
        temp.select_set(True)
        bpy.context.view_layer.objects.active = temp
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.reveal()
        bpy.ops.mesh.select_all(action="SELECT")
        status = bpy.ops.uv.smart_project(angle_limit=math.radians(52), area_weight=0.5,
                                           correct_aspect=False, scale_to_bounds=False,
                                           margin_method="FRACTION", island_margin=margin)
        bpy.ops.object.mode_set(mode="OBJECT")
        if "FINISHED" not in status or not mesh.uv_layers.active:
            raise ValueError(f"{obj.name}: Smart UV Project failed")
        if not np.array_equal(_buffer(mesh.loops, "vertex_index", 1, np.int32),
                              _buffer(obj.data.loops, "vertex_index", 1, np.int32)):
            raise ValueError(f"{obj.name}: projection changed face corner order")
        uv = _buffer(mesh.uv_layers.active.uv, "vector", 2)
        if not np.isfinite(uv).all():
            raise ValueError(f"{obj.name}: projection returned non-finite UV")
        return uv.clip(0, 1)
    finally:
        if temp.mode == "EDIT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.data.objects.remove(temp, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def _repair(mesh, uv, loops, margin):
    """Allocate separate convex charts for folded or collapsed face projections."""
    bad = np.flatnonzero(_invalid(uv, loops, positive=True))
    if not bad.size:
        return 0
    indices = sorted({mesh.loop_triangles[int(i)].polygon_index for i in bad})
    # Reserve a strip under the existing pack. A convex polygon keeps all
    # original triangles usable without changing Blender's tessellation.
    columns = math.ceil(math.sqrt(len(indices) * 10))
    rows = math.ceil(len(indices) / columns)
    cell = min(0.025, (1 - 2 * margin) / columns)
    height = rows * cell + margin
    uv *= 1 - height
    uv[:, 1] += height
    for i, index in enumerate(indices):
        face = mesh.polygons[index]
        theta = np.arange(face.loop_total) * (math.tau / face.loop_total)
        center = np.array((i % columns, i // columns)) + 0.5
        uv[face.loop_indices] = margin + cell * (
            center + 0.4 * np.column_stack((np.cos(theta), np.sin(theta))))
    return len(indices)


def unwrap(objects, mode="auto", margin=0.003, *, required=None):
    """Give each unique snapshot mesh one usable render layer for TEXCOORD_0.

    auto keeps usable render UVs, keep requires them and replace regenerates all.
    Secondary maps are discarded on these derived meshes. Margin is the nominal
    unit-tile gap at packing time, before density normalization.
    """
    objects = list(objects)
    required = required or {}
    if required and (mode == "replace" or required.keys() - {o.name for o in objects}):
        raise ValueError("전용 UV의 대상 메시와 유지 방식을 확인하세요.")
    if mode not in {"auto", "keep", "replace"}:
        raise ValueError("UV mode must be auto, keep or replace")
    if not 0 <= margin < 0.25:
        raise ValueError("UV margin must be in [0, 0.25)")
    if not objects or len({o.data for o in objects}) != len(objects) or bpy.context.mode != "OBJECT":
        raise ValueError("UVs require unique snapshot meshes in object mode")
    plans = {}
    densities = {}
    selection = bpy.context.selected_objects
    active = bpy.context.view_layer.objects.active
    try:
        for obj in selection:
            obj.select_set(False)
        for obj in objects:
            mesh = obj.data
            if not mesh.loop_triangles:
                raise ValueError(f"{obj.name}: no triangles to unwrap")
            loops = _buffer(mesh.loop_triangles, "loops", 3, np.int32)
            pinned = required.get(obj.name)
            name, uv = _existing(mesh, loops, pinned) if mode != "replace" else (None, None)
            if name is None:
                if pinned:
                    raise ValueError(f"{obj.name} 전용 UV를 유지할 수 없습니다  {pinned} ({uv})")
                if mode == "keep":
                    raise ValueError(f"{obj.name}: {uv} (UV mode keep)")
                uv = _project(obj, margin)
                area = _buffer(mesh.loop_triangles, "area", 1).sum(dtype=np.float64)
                if not math.isfinite(area) or area <= 0:
                    raise ValueError(f"{obj.name}: invalid mesh surface area")
                densities[obj] = math.sqrt(abs(_areas(uv, loops)).sum() / (2 * area))
            plans[obj] = (name, uv, loops)
    finally:
        for obj in selection:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = active

    target = min((d for d in densities.values() if d > 0), default=None)
    repaired = {}
    low, high = np.full(2, np.inf), np.full(2, -np.inf)
    triangles = 0
    for obj, (name, uv, loops) in plans.items():
        if name is None:
            # Match large panels. Leave at least 1/16 tile to small hardware
            # and vary its sample position deterministically to avoid repetition.
            if target and densities[obj] > target:
                scale = max(1 / 16, target / densities[obj])
                seed = hashlib.blake2s(obj.name.encode(), digest_size=2).digest()
                offset = margin + (1 - 2 * margin) * np.array(list(seed)) / 255
                uv[:] = uv * scale + offset * (1 - scale)
            count = _repair(obj.data, uv, loops, margin)
            if count:
                repaired[obj.name] = count
            if _invalid(uv, loops).any() or uv.min() < 0 or uv.max() > 1:
                raise ValueError(f"{obj.name}: invalid generated UV after chart repair")
        low, high = np.minimum(low, uv.min(axis=0)), np.maximum(high, uv.max(axis=0))
        triangles += len(loops)

    removed = 0
    for obj, (name, uv, _) in plans.items():
        layers = obj.data.uv_layers
        removed += max(0, len(layers) - 1)
        for key in [layer.name for layer in layers if layer.name != name]:
            layers.remove(layers[key])
        if name is None:
            layer = layers.new(name="UVMap", do_init=False)
            layer.uv.foreach_set("vector", uv.ravel())
        layers.active_index = 0
        layers[0].active_render = True
        obj.data.update()
    return dict(mode=mode, required_layers=required, margin=margin, objects=len(objects), generated=len(densities),
                kept=len(objects) - len(densities), triangles=triangles, degenerate_triangles=0,
                bounds=dict(min=low.tolist(), max=high.tolist()), removed_extra_layers=removed,
                target_uv_per_meter=target, repaired_faces=repaired,
                note="Independent part packs for tileable PBR. UV overlap is not tested.")
