# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Apply explicit PBR maps to flat Principled materials in a disposable Blender scene."""
import bpy
import numpy as np
from mathutils.geometry import area_tri
import targets


def material_tiers(scene, names):
    """Use total world surface per mapped material, regardless of object or material naming."""
    areas = dict.fromkeys(names, 0.)
    if len(areas) > 1:
        for obj in scene.objects:
            if obj.type != "MESH":
                continue
            slots = [s.material.name if s.material else None for s in obj.material_slots]
            if not areas.keys() & set(slots):
                continue
            points = [obj.matrix_world @ v.co for v in obj.data.vertices]
            for tri in obj.data.loop_triangles:
                key = slots[tri.material_index]
                if key in areas:
                    areas[key] += area_tri(*(points[i] for i in tri.vertices))
    return targets.tiers(areas)


def _area_axis(data, count, axis):
    """Integrate source texels over each destination pixel, including fractional edges."""
    src = data.swapaxes(0, axis)
    n = len(src)
    if n == count:
        return data
    result = np.empty((count, *src.shape[1:]), np.float32)
    for j in range(count):
        a, left = divmod(j * n, count)
        b, right = divmod((j + 1) * n, count)
        row = result[j]
        np.sum(src[a:b], axis=0, out=row)
        if left:
            row -= src[a] * (left / count)
        if right:
            row += src[b] * (right / count)
        row *= count / n
    return result.swapaxes(0, axis)


def resize(pixels, role, limit, tier=0, *, consume=False, cap=None):
    """Filter encoded RGBA. A caller owning a fresh decode can reuse its storage."""
    if cap is None:
        cap = targets.map_limit(role, limit, tier)
    h, w = pixels.shape[:2]
    if cap is None or max(w, h) <= cap:
        return pixels
    scale = cap / max(w, h)
    # Filter color in linear light. Scalar and vector maps already contain linear data.
    if role == "base_color":
        if not consume:
            pixels = pixels.copy()
        for tile in np.array_split(pixels[..., :3], max(1, h // 128)):
            tile[:] = np.where(tile <= .04045, tile / 12.92, ((tile + .055) / 1.055) ** 2.4)
    data = _area_axis(pixels, max(1, round(scale * h)), 0)
    data = _area_axis(data, max(1, round(scale * w)), 1)
    rgb = data[..., :3]
    if role == "base_color":
        np.clip(rgb, 0, 1, out=rgb)
        for tile in np.array_split(rgb, max(1, len(rgb) // 128)):
            tile[:] = np.where(tile <= .0031308, tile * 12.92, 1.055 * tile ** (1 / 2.4) - .055)
    elif role == "normal":
        rgb -= .5
        lengths = np.linalg.norm(rgb, axis=2)
        rgb /= np.maximum(lengths[..., None], 1e-6)
        rgb[lengths < 1e-6] = (0, 0, 1)
        rgb[:] = rgb * .5 + .5
    return np.ascontiguousarray(data)


def _read(path):
    # Read encoded RGB values without applying a transfer curve or premultiplying by alpha.
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
        image.alpha_mode = "CHANNEL_PACKED"
        w, h = image.size
        if not w or not h or image.channels != 4:
            raise ValueError(f"Cannot decode texture: {path}")
        pixels = np.empty((h, w, 4), np.float32)
        image.pixels.foreach_get(pixels.ravel())
        pixels[:, :, 3] = 1
        return pixels, image.is_float
    finally:
        bpy.data.images.remove(image)


def _metallic_roughness(maps):
    """Use red from each scalar input. Neutral white allows exact factors for missing maps."""
    pixels = None
    high = False
    for role, channel in (("roughness", 1), ("metallic", 2)):
        if role in maps:
            src, is_float = _read(maps[role])
            if pixels is None:
                pixels = np.ones_like(src)
            elif pixels.shape != src.shape:
                raise ValueError("Roughness and metallic maps must have the same dimensions")
            pixels[:, :, channel] = src[:, :, 0]
            high |= is_float
            del src
    return pixels, high


def _save_rgb(path, pixels, high):
    # Neither base color nor data maps should change material opacity on GLB import.
    h, w = pixels.shape[:2]
    image = bpy.data.images.new("PBR RGB", width=w, height=h, alpha=False,
                                is_data=True, float_buffer=high)
    try:
        image.pixels.foreach_set(pixels.ravel())
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        bpy.data.images.remove(image)


def _texture(tree, path, location, space):
    # Reopening gives the glTF exporter a clean FILE image with the original PNG bytes.
    image = bpy.data.images.load(str(path), check_existing=False)
    image.colorspace_settings.name = space
    image.pack()
    image.filepath_raw = ""
    image.packed_files[0].filepath = ""
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.location = location
    tex.image = image
    return tex.outputs["Color"]


def _connect(tree, shader, maps, paths):
    link = tree.links.new
    x, y = shader.location
    if "base_color" in paths:
        color = _texture(tree, paths["base_color"], (x - 730, y + 260), "sRGB")
        link(color, shader.inputs["Base Color"])
        tree.nodes.active = color.node
    if "metallic_roughness" in paths:
        mr = _texture(tree, paths["metallic_roughness"], (x - 730, y - 70), "Non-Color")
        split = tree.nodes.new("ShaderNodeSeparateColor")
        split.location = (x - 430, y - 70)
        split.mode = "RGB"
        link(mr, split.inputs["Color"])
        for role, channel in (("Roughness", "Green"), ("Metallic", "Blue")):
            value = split.outputs[channel]
            if role.lower() not in maps:
                # Linking both channels prevents Blender from repacking the PNG on export.
                factor = tree.nodes.new("ShaderNodeMath")
                factor.location = (x - 215, y - 60)
                factor.operation = "MULTIPLY"
                factor.label = role + " factor"
                factor.inputs[1].default_value = shader.inputs[role].default_value
                link(value, factor.inputs[0])
                value = factor.outputs[0]
            link(value, shader.inputs[role])
    if "normal" in paths:
        color = _texture(tree, paths["normal"], (x - 730, y - 400), "Non-Color")
        normal = tree.nodes.new("ShaderNodeNormalMap")
        normal.location = (x - 420, y - 400)
        normal.space = "TANGENT"
        link(color, normal.inputs["Color"])
        link(normal.outputs["Normal"], shader.inputs["Normal"])


def apply_maps(materials, recipes, workdir, limit=None):
    """Return PNG paths and dimensions by exact material name and glTF image role."""
    outputs, sizes = {}, {}
    tiers = material_tiers(bpy.context.scene, recipes) if limit else {}
    for i, name in enumerate(sorted(recipes), 1):
        tree = materials[name].node_tree
        shader = tree.get_output_node("ALL").inputs["Surface"].links[0].from_node
        maps = recipes[name]
        paths = {}
        sizes[name] = {}
        for role in ("base_color", "metallic_roughness", "normal"):
            path = workdir / f"pbr_{i:03}_{role}.png"
            if role in maps:
                pixels, high = _read(maps[role])
            elif role == "metallic_roughness" and ("metallic" in maps or "roughness" in maps):
                pixels, high = _metallic_roughness(maps)
            else:
                continue
            tier = tiers.get(name, 0)
            reduced = resize(pixels, role, limit, tier, consume=True)
            keys = ("metallic", "roughness") if role == "metallic_roughness" else (role,)
            sizes[name][role] = dict(before=list(pixels.shape[1::-1]), after=list(reduced.shape[1::-1]),
                                     tier=tier, limit=targets.map_limit(role, limit, tier),
                                     bytes_in=sum(maps[k].stat().st_size for k in keys if k in maps))
            del pixels
            _save_rgb(path, reduced, high)
            del reduced
            sizes[name][role]["bytes_out"] = path.stat().st_size
            paths[role] = path
        _connect(tree, shader, maps, paths)
        outputs[name] = paths
    return outputs, sizes
