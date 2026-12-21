# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender-side correspondence checks for the narrow PBR graph emitted by pbr_maps."""
from hashlib import sha256

import bpy
import numpy as np

import material_blender
from pbr_uv import _buffer, _invalid


def corners(scene):
    """Canonical triangle corner rows, independent of GLB vertex splits and face order."""
    result = {}
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        mesh = obj.data
        if len(mesh.uv_layers) != 1 or not mesh.uv_layers[0].active_render:
            raise ValueError(f"Expected one UV layer: {obj.name}")
        uv = _buffer(mesh.uv_layers[0].uv, "vector", 2)
        loops = _buffer(mesh.loop_triangles, "loops", 3, np.int32)
        if not np.isfinite(uv).all() or _invalid(uv, loops).any():
            raise ValueError(f"Invalid or collapsed UV after saving: {obj.name}")
        verts = _buffer(mesh.vertices, "co", 3)
        ids = _buffer(mesh.loop_triangles, "vertices", 3, np.int32)
        # Preserve the association of UVs with actual 3D corners, including seams.
        points = np.concatenate((verts[ids], uv[loops]), axis=2)
        first = np.lexsort(points[:, :, 2::-1].transpose(2, 0, 1), axis=-1)[:, 0]
        rows = points[np.arange(len(points))[:, None], (first[:, None] + np.arange(3)) % 3]
        key = np.concatenate((rows[:, :, :3].reshape(-1, 9), rows[:, :, 3:].reshape(-1, 6)), axis=1)
        result[obj.name] = key[np.lexsort(key.T[::-1])]
    return result


def compare_uv(before, scene):
    after = corners(scene)
    if before.keys() != after.keys():
        raise ValueError("UV 부품 이름 불일치")
    delta = 0.
    for name, rows in before.items():
        other = after[name]
        if rows.shape != other.shape or not np.array_equal(rows[:, :9], other[:, :9]):
            raise ValueError(f"삼각형 UV 대응 실패  {name}")
        diff = float(np.max(np.abs(rows[:, 9:] - other[:, 9:])))
        # V can be outside 0…1 for tiled textures. Account for float32 rounding on both flips.
        if not np.allclose(rows[:, 9:], other[:, 9:], atol=2e-7, rtol=1.2e-7):
            raise ValueError(f"UV 좌표 변화  {name} / {diff}")
        delta = max(diff, delta)
    return delta


def _factor(socket, pattern, signature):
    """Read a generated link or glTF-imported multiplier. RGB PNG alpha is always 1."""
    if not socket.is_linked:
        raise ValueError(f"이미지 연결 누락  {pattern}")
    link, = socket.links
    node = link.from_node
    if node.type == "MATH" and node.operation in {"MULTIPLY", "SUBTRACT", "LESS_THAN"}:
        if sum(s.is_linked for s in node.inputs[:2]) != 1:
            raise ValueError(f"재질 배율 또는 알파 연결 오류  {pattern}")
        a, b = (_factor(s, pattern, signature) if s.is_linked else s.default_value
                for s in node.inputs[:2])
        return {"MULTIPLY": a*b, "SUBTRACT": a-b, "LESS_THAN": float(a < b)}[node.operation]
    if pattern in ("Blue", "Green"):
        if node.type != "SEPARATE_COLOR" or node.mode != "RGB" or link.from_socket.name != pattern:
            raise ValueError(f"단일 채널 배정 불일치  {pattern}")
        return _factor(node.inputs[0], "Data", signature)
    if pattern == "Normal":
        if (node.type != "NORMAL_MAP" or node.space != "TANGENT"
                or node.inputs["Strength"].is_linked or node.inputs["Strength"].default_value != 1):
            raise ValueError("탄젠트 노멀 연결 오류")
        return _factor(node.inputs["Color"], "Data", signature)
    space = "Non-Color" if pattern == "Data" else "sRGB"
    if (node.type != "TEX_IMAGE" or not node.image or node.inputs["Vector"].is_linked
            or link.from_socket.name != ("Alpha" if pattern == "Alpha" else "Color")
            or node.image.colorspace_settings.name != space or not node.image.packed_file
            or sha256(node.image.packed_file.data).hexdigest() != signature):
        raise ValueError(f"내장 이미지·색 공간 또는 연결 불일치  {pattern} / {node.name}")
    return 1.


def capture(scene, hashes):
    uv_names = {name: set() for name in hashes}
    for obj in scene.objects:
        if obj.type == "MESH":
            for mat in obj.data.materials:
                if mat and mat.name in hashes:
                    uv_names[mat.name].add(obj.data.uv_layers[0].name)

    def describe(mat, *, imported):
        if mat.name not in hashes:
            return material_blender.describe(mat, imported=True)
        # Project only known texture links to their measured constant factors on a scratch copy.
        temp = mat.copy()
        try:
            tree = temp.node_tree
            shader = tree.get_output_node("ALL").inputs["Surface"].links[0].from_node
            for name, role, pattern in (
                ("Base Color", "base_color", "Color"), ("Alpha", "base_color", "Alpha"),
                ("Roughness", "metallic_roughness", "Green"), ("Metallic", "metallic_roughness", "Blue"),
                ("Normal", "normal", "Normal")
            ):
                signature = hashes[mat.name].get(role)
                socket = shader.inputs[name]
                if not signature or (pattern == "Alpha" and not socket.is_linked):
                    continue
                if not socket.is_linked:
                    raise ValueError(f"재질 맵 누락  {mat.name} / {name}")
                factor = _factor(socket, pattern, signature)
                if pattern == "Normal":
                    uv_name = socket.links[0].from_node.uv_map
                    if uv_name and uv_names[mat.name] != {uv_name}:
                        raise ValueError(f"노멀 맵 UV 불일치  {mat.name} / {uv_name}")
                tree.links.remove(socket.links[0])
                if pattern != "Normal":
                    socket.default_value = (factor, factor, factor, 1.) if pattern == "Color" else factor
            return material_blender.describe(temp, imported=True)
        finally:
            bpy.data.materials.remove(temp)
    return material_blender.capture((o for o in scene.objects if o.type == "MESH"),
                                    imported=True, describe_fn=describe)
