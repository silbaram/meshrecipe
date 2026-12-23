# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Static, texture-free mesh review. Run in a disposable Blender background process."""
import argparse
from itertools import product
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import material_blender
import material_check
from records import anchor_pair, digest
from material_blender import plain_material
from geometry_check import (CONTACT_NOTE, GEOMETRY_NOTE, check_modifiers, compare_locks,
                            contact_checks, flipped_shells, lock_snapshot, meters_per_unit, read_contacts,
                            read_locks, same_geometry, triangle_buffers)


# Directions from the model center to the cameras, in Blender world space.
VIEWS = {"front": [0, -1, 0], "left": [1, 0, 0], "right": [-1, 0, 0],
         "back": [0, 1, 0], "angle": [0.68, -1, 0.35]}


def write_json(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def visible_meshes(layer):
    # A root with no child collections can report is_visible=False after reopening
    # even though the objects linked directly to the scene are visible.
    root = bpy.context.view_layer.layer_collection
    if layer.collection.hide_render or (layer != root and not layer.is_visible):
        return
    for obj in layer.collection.objects:
        if obj.hide_render or not obj.visible_get():
            continue
        if obj.is_instancer:
            raise ValueError(f"Realize instances before review: {obj.name}")
        if obj.type == "MESH":
            yield obj
        elif obj.type not in {"CAMERA", "LIGHT", "EMPTY", "ARMATURE", "LATTICE"}:
            raise ValueError(f"Convert visible {obj.type} to mesh first: {obj.name}")
    for child in layer.children:
        yield from visible_meshes(child)


def material_snapshot(*, imported=False):
    return material_blender.capture(visible_meshes(bpy.context.view_layer.layer_collection), imported=imported)


def snapshot(*, keep_shaders=False):
    """Bake the current view-layer evaluation in world coordinates in a clean scene."""
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    objects = sorted(set(visible_meshes(bpy.context.view_layer.layer_collection)),
                     key=lambda o: o.name_full)
    if not objects:
        raise ValueError("No visible renderable mesh in the active view layer")
    check_modifiers(objects)
    graph = bpy.context.evaluated_depsgraph_get()
    if any(i.is_instance and i.object.type == "MESH" and i.parent and not i.parent.hide_render
           for i in graph.object_instances):
        raise ValueError("Realize generated mesh instances before review")
    # The disposable scene exports in metres. Preserve physical size for millimetre source files.
    scale = meters_per_unit(bpy.context.scene)
    scene = bpy.data.scenes.new("Shape review")
    materials = {}
    for obj in objects:
        evaluated = obj.evaluated_get(graph)
        mesh = bpy.data.meshes.new_from_object(evaluated, depsgraph=graph)
        if not mesh.polygons:
            raise ValueError(f"No evaluated faces: {obj.name}")
        mesh.transform(evaluated.matrix_world)
        if scale != 1.0:
            mesh.transform(Matrix.Scale(scale, 4))
            mesh.update()
        if evaluated.matrix_world.to_3x3().determinant() < 0:
            mesh.flip_normals()
        for index, slot in enumerate(evaluated.material_slots):
            src = slot.material
            if src not in materials:
                materials[src] = src if keep_shaders else plain_material(src)
            mesh.materials[index] = materials[src]
        copy = bpy.data.objects.new(obj.name, mesh)
        copy.rename(obj.name, mode="ALWAYS")
        scene.collection.objects.link(copy)
    bpy.context.window.scene = scene
    bpy.context.view_layer.update()
    return scene


def bounds(points):
    axes = list(zip(*points))
    return {"min": list(map(min, axes)), "max": list(map(max, axes))}


def corners(box):
    return (Vector(p) for p in product(*zip(box["min"], box["max"])))


def audit(scene, geometry=None, *, sides=False):
    """Measure each mesh. GLB splits vertices at seams, so check sides on the source only."""
    rows = []
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        mesh = obj.data
        if geometry is not None:
            # snapshot() has already baked evaluated vertices into world space.
            geometry[obj.name] = triangle_buffers(mesh)
        box = bounds(obj.bound_box)
        if not all(math.isfinite(v) for end in box.values() for v in end):
            raise ValueError(f"Invalid bounds: {obj.name}")
        epsilon = (Vector(box["max"]) - Vector(box["min"])).length_squared * 1e-14
        bm = bmesh.new()
        bm.from_mesh(mesh)
        rows.append(dict(name=obj.name, bounds=box, vertices=len(mesh.vertices),
                         triangles=len(mesh.loop_triangles),
                         non_manifold_edges=sum(not e.is_manifold for e in bm.edges),
                         boundary_edges=sum(e.is_boundary for e in bm.edges),
                         degenerate_triangles=sum(t.area <= epsilon for t in mesh.loop_triangles)))
        if sides:
            rows[-1]["flipped_shells"] = flipped_shells(bm)
        bm.free()
    if not rows:
        raise ValueError("Expected at least one mesh")
    totals = {k: sum(row[k] for row in rows) for k in rows[0] if k not in {"name", "bounds"}}
    box = bounds(p for row in rows for p in row["bounds"].values())
    return dict(objects=len(rows), meshes=rows, bounds=box, **totals)


def rotation(direction):
    return (-Vector(direction)).to_track_quat("-Z", "Y")


def framing(args, source):
    box = source["bounds"]
    center = (Vector(box["min"]) + Vector(box["max"])) / 2
    frame = dict(center=list(center), size=800, views=VIEWS)
    if args.frame:
        frame = json.loads(args.frame.read_text(encoding="utf-8"))
        center = Vector(frame["center"])
        if len(center) != 3 or not all(map(math.isfinite, center)) or frame["views"] != VIEWS:
            raise ValueError("Incompatible frame.json center or view directions")
    if args.size is not None:
        frame["size"] = args.size
    if not isinstance(frame["size"], int) or not 64 <= frame["size"] <= 8192:
        raise ValueError("Image size must be 64 to 8192 pixels")
    offsets = [p - center for row in source["meshes"] for p in corners(row["bounds"])]
    radii, depth = {}, {}
    for name, direction in VIEWS.items():
        inverse = rotation(direction).inverted()
        projected = [inverse @ p for p in offsets]
        radii[name] = max(abs(v) for p in projected for v in p[:2])
        depth[name] = max(abs(p.z) for p in projected)
    scale = frame["ortho_scale"] if args.frame else max(radii.values()) * 2 * args.padding
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("Invalid frame scale or zero-size geometry")
    frame["ortho_scale"] = scale
    risks = [name for name in VIEWS if radii[name] * 2 >= scale or depth[name] >= 3.99 * scale]
    return frame, risks


def render(scene, frame, out, imported=False, alpha=False, *, views=None):
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = scene.render.resolution_y = frame["size"]
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = alpha
    scene.render.image_settings.color_mode = "RGBA" if alpha else "RGB"
    scene.view_settings.view_transform = "AgX"
    scene.world = bpy.data.worlds.new("Studio backdrop")
    scene.world.color = (0.065, 0.078, 0.098)
    scene.display.render_aa = "16"
    shade = scene.display.shading
    shade.light, shade.studio_light, shade.color_type = "STUDIO", "studio.sl", "MATERIAL"
    shade.background_type = "WORLD"
    shade.show_object_outline = False
    shade.show_specular_highlight = True
    shade.show_cavity, shade.cavity_type = True, "BOTH"
    shade.curvature_ridge_factor, shade.curvature_valley_factor = 0.6, 0.8
    scale = frame["ortho_scale"]
    scene.display.matcap_ssao_distance = scale * 0.024
    cam = bpy.data.cameras.new("Review")
    cam.type, cam.ortho_scale = "ORTHO", scale
    distance = scale * 4
    if views is not None:
        # A narrow detail frame may be smaller than an occluding part.
        center = Vector(frame["center"])
        radius = max((obj.matrix_world @ Vector(p) - center).length
                     for obj in scene.objects if obj.type == "MESH" for p in obj.bound_box)
        distance = frame.get("distance", max(distance, radius + scale))
        if not math.isfinite(distance) or distance <= radius + scale * 0.01:
            raise ValueError("Detail camera would clip the model in depth")
    cam.clip_start, cam.clip_end = scale * 0.01, distance * 2.5
    camera = bpy.data.objects.new("Review", cam)
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.rotation_mode = "QUATERNION"
    for name, direction in (VIEWS if views is None else views).items():
        if imported and name != "angle":
            continue
        camera.location = Vector(frame["center"]) + Vector(direction).normalized() * distance
        camera.rotation_quaternion = rotation(direction)
        # Blender expands {templates} even in literal Windows sandbox directories.
        target = out / ("roundtrip.png" if imported else name + ".png")
        scene.render.filepath = str(target).replace("{", "{{").replace("}", "}}")
        if "FINISHED" not in bpy.ops.render.render(write_still=True):
            raise RuntimeError(f"Render failed: {scene.render.filepath}")


def view_hashes(folder):
    return {f"{view}.png": digest(folder / f"{view}.png") for view in VIEWS}


def compare(source, imported, source_geometry=None, imported_geometry=None):
    a, b = source["bounds"], imported["bounds"]
    error = max(abs(x - y) for key in a for x, y in zip(a[key], b[key]))
    tolerance = max(1e-7, max(y - x for x, y in zip(a["min"], a["max"])) * 1e-5)
    delta = imported["triangles"] - source["triangles"]
    before = {row["name"]: row for row in source["meshes"]}
    after = {row["name"]: row for row in imported["meshes"]}
    problems = sorted(before.keys() ^ after.keys())
    failed_geometry = []
    checked = 0
    max_part_error = 0.0
    for name in sorted(before.keys() & after.keys()):
        x, y = before[name], after[name]
        diff = max(abs(p - q) for k in ("min", "max")
                   for p, q in zip(x["bounds"][k], y["bounds"][k]))
        max_part_error = max(max_part_error, diff)
        if source_geometry is not None and imported_geometry is not None:
            checked += 1
            if not same_geometry(source_geometry[name], imported_geometry[name], x["bounds"]):
                failed_geometry.append(name)
        if diff > tolerance or x["triangles"] != y["triangles"] or name in failed_geometry:
            problems.append(name)
    return dict(passed=error <= tolerance and delta == 0 and not problems, imported=imported,
                part_bounds_max_error=max_part_error, mismatched_parts=problems,
                geometry_checked_parts=checked, geometry_mismatched_parts=failed_geometry,
                geometry_note=GEOMETRY_NOTE if checked else "Not checked",
                topology_note="GLB vertex splits at seams can increase boundary counts. "
                              "Use source for manifold checks.",
                bounds_max_error=error, bounds_tolerance=tolerance,
                triangle_delta=delta, triangle_tolerance=0)


def open_blend(path):
    if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False):
        raise RuntimeError(f"Could not open: {path}")
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")


def anchor_positions(names, scale):
    """Read evaluated Empty origins before snapshot() discards the parent hierarchy."""
    if not names:
        return {}
    graph = bpy.context.evaluated_depsgraph_get()
    points = {}
    for name in names:
        obj = bpy.context.view_layer.objects.get(name)
        if not name.strip() or name in points or not obj or obj.type != "EMPTY":
            raise ValueError(f"Expected a unique Empty in this view layer: {name!r}")
        x, y, z = obj.evaluated_get(graph).matrix_world.translation
        points[name] = [value * scale for value in (x, z, -y)]
        if not all(map(math.isfinite, points[name])):
            raise ValueError(f"Invalid anchor position: {name}")
    return points


def protected_state(names):
    renderable = set(visible_meshes(bpy.context.view_layer.layer_collection))
    return lock_snapshot(names, renderable)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blend", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--frame", type=Path)
    parser.add_argument("--size", type=int)
    parser.add_argument("--padding", type=float, default=1.1)
    parser.add_argument("--alpha", action="store_true", help="Write transparent RGBA review PNGs")
    parser.add_argument("--baseline", type=Path, help="Original .blend for --locks")
    parser.add_argument("--locks", type=Path, help="JSON array of exact protected mesh names")
    parser.add_argument("--contacts", type=Path, help="JSON array of {a, b, tolerance} pairs in world units")
    parser.add_argument("--anchor", action="append", default=[], help="Exact Empty name, repeatable. Writes anchors.json in glTF metres.")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if not 1.01 <= args.padding <= 3:
        parser.error("--padding must be between 1.01 and 3")
    if not bpy.app.background:
        parser.error("Use --background in a disposable Blender process")
    if args.blend.suffix.lower() != ".blend" or not args.blend.is_file():
        parser.error("--blend must name an existing .blend file")
    if bool(args.baseline) != bool(args.locks):
        parser.error("Use --baseline and --locks together")
    if args.baseline and (args.baseline.suffix.lower() != ".blend" or not args.baseline.is_file()):
        parser.error("--baseline must name an existing .blend file")
    try:
        names = read_locks(args.locks) if args.locks else []
        pairs = read_contacts(args.contacts) if args.contacts else []
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    out = args.out.absolute()
    if out.exists():
        parser.error("--out must be a new directory")
    blend = args.blend.resolve()
    locks = None
    if names:
        baseline = args.baseline.resolve()
        open_blend(baseline)
        original = protected_state(names)
    blend_hash = digest(blend)
    open_blend(blend)
    if names:
        locks = compare_locks(baseline, names, original, protected_state(names))
        if not locks["passed"]:
            # Persist the diagnosis even if every object has been deleted.
            out.mkdir(parents=True)
            write_json(out / "audit.json", dict(blend=str(blend), blender=bpy.app.version_string,
                       locks=locks, roundtrip=None, contacts=[], warnings=["Protected mesh mismatch"]))
            problems = {k: locks[k] for k in ("missing_baseline", "missing_refined", "changed") if locks[k]}
            check_modifiers(visible_meshes(bpy.context.view_layer.layer_collection))
            raise RuntimeError(f"Protected mesh mismatch: {problems}. See {out / 'audit.json'}")
    expected = material_snapshot()
    scale = meters_per_unit(bpy.context.scene)
    positions = anchor_positions(args.anchor, scale)
    scene = snapshot()
    source_faces = material_blender.face_groups(scene)
    source_geometry = {}
    source = audit(scene, source_geometry, sides=True)
    frame, risks = framing(args, source)
    out.mkdir(parents=True)
    write_json(out / "frame.json", frame)
    glb = str(out / "model.glb")
    bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB", use_active_scene=True,
                              export_animations=False, export_image_format="NONE",
                              export_skins=False, export_morph=False, export_vertex_color="NONE")
    glb_hash = digest(Path(glb))
    exported = material_check.wire(out / "model.glb")
    render(scene, frame, out, alpha=args.alpha)
    images = view_hashes(out)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=glb, merge_vertices=False):
        raise RuntimeError(f"Could not reimport: {glb}")
    received = material_snapshot(imported=True)
    scene = snapshot()
    face_errors = material_blender.changed_faces(source_faces, material_blender.face_groups(scene), source)
    materials = material_check.compare(expected, exported, received, face_errors)
    imported_geometry = {}
    imported = audit(scene, imported_geometry)
    result = compare(source, imported, source_geometry, imported_geometry)
    del source_geometry, imported_geometry
    contacts = contact_checks(scene, pairs, unit_scale=scale)
    warnings = [f"Source {k}: {source[k]}" for k in ("non_manifold_edges", "degenerate_triangles")
                if source[k]]
    if source["flipped_shells"]:
        names = [row["name"] for row in source["meshes"] if row["flipped_shells"]]
        more = f" and {len(names) - 5} more" if len(names) > 5 else ""
        warnings.append(f"Source flipped_shells: {source['flipped_shells']} in {', '.join(names[:5])}{more}")
    if risks:
        warnings.append("Frame may clip geometry in: " + ", ".join(risks))
    if not result["passed"]:
        warnings.append(f"Round-trip names, bounds, triangle count or geometry mismatch: "
                        f"{result['mismatched_parts']}")
    if not materials["passed"]:
        result["passed"] = False
        warnings.append(f"GLB material mismatch: {materials['mismatches'][:5]}")
    for row in contacts:
        if row["status"] != "near":
            warnings.append(f"Check GLB contact {row['a']} / {row['b']}: {row['status']} "
                            f"(BVH pairs {row['overlap_pairs']}, sampled gap {row['gap_estimate']})")
    render(scene, frame, out, imported=True, alpha=args.alpha)
    images["roundtrip.png"] = digest(out / "roundtrip.png")
    if digest(blend) != blend_hash or digest(Path(glb)) != glb_hash:
        raise RuntimeError("The Blender source or exported GLB changed during review")
    write_json(out / "audit.json", dict(blend=str(blend), blender=bpy.app.version_string,
               blend_sha256=blend_hash, glb_sha256=glb_hash, image_sha256=images,
               frame=frame, clipping_risk=risks, source=source, roundtrip=result, materials=materials, warnings=warnings,
               alpha=args.alpha, locks=locks, contacts=contacts, contact_note=CONTACT_NOTE,
               meters_per_unit=scale))
    print(f"Review: {out} | Round trip passed: {result['passed']} | Warnings: {warnings}")
    if not result["passed"]:
        raise RuntimeError("GLB round trip failed. See audit.json")
    if positions:
        write_json(out / "anchors.json", dict(schema=1, coordinate_system="glTF", up_axis="Y", unit="m",
                   glb_sha256=glb_hash, positions=positions))
        write_json(out / "anchor-pair.json", anchor_pair(glb_hash, digest(out / "anchors.json")))


if __name__ == "__main__":
    main()
