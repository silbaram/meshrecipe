"""Build trusted, self-contained mesh parts in a disposable Blender process (1 BU = 1 mm)."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import math
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import geometry_check as geometry
import material_blender
import material_check
import review


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def vector(value):
    if not isinstance(value, list) or len(value) != 3 or not all(map(number, value)):
        raise ValueError(f"Expected three finite numbers: {value}")
    return value


def parameters(spec, overrides):
    if not isinstance(overrides, dict) or overrides.keys() - spec.keys():
        raise ValueError(f"Unknown part parameters: {overrides}")
    result = {}
    for key, rule in spec.items():
        value = overrides.get(key, rule["default"])
        if (rule["type"] not in {"number", "integer"} or not number(value)
                or (rule["type"] == "integer" and type(value) is not int)
                or not rule["min"] <= value <= rule["max"]):
            raise ValueError(f"Invalid parameter {key}={value!r}: {rule}")
        result[key] = value
    return result


def validate(row, checks, names):
    params = row["params"]
    for prefix, count in checks.get("counts", {}).items():
        expected = params[count] if isinstance(count, str) else count
        actual = sum(n.startswith(prefix) for n in names)
        row["counts"][prefix] = actual
        if actual != expected:
            raise ValueError(f"{row['name']} {prefix}: expected {expected}, got {actual}")
    if "size_mm" in checks:
        target = vector(checks["size_mm"]).copy()
        for axis, key in checks.get("size_params", {}).items():
            if axis not in {"0", "1", "2"}:
                raise ValueError(f"Invalid size_params axis: {axis}")
            target[int(axis)] = params[key]
        tol = checks.get("tolerance_mm", 1.0)
        row.update(target_mm=target, tolerance_mm=tol)
        if not number(tol) or tol < 0 or any(abs(x - y) > tol for x, y in zip(target, row["size_mm"])):
            raise ValueError(f"{row['name']} size_mm: expected {target} +/- {tol}, got {row['size_mm']}")


class Surfaces:
    """Triangle broad phase. Blender BVH.overlap can miss fully coplanar triangles."""
    def __init__(self, buffers, name):
        coords = np.frombuffer(buffers[0], dtype=np.float32).reshape(-1, 3)
        indices = np.frombuffer(buffers[1], dtype=np.int32).reshape(-1, 3)
        self.name = name
        self.xyz = points = coords[indices].astype(np.float64)
        self.lo = points.min(axis=1)
        self.hi = points.max(axis=1)
        self.minimum, self.maximum = self.lo.min(axis=0), self.hi.max(axis=0)
        self.normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
        lengths = np.linalg.norm(self.normals, axis=1)
        if np.any(lengths <= np.sum((self.maximum - self.minimum)**2) * 2e-14):
            raise ValueError(f"{name}: degenerate triangle")
        self.normals /= lengths[:, None]

    def inside_bounds(self, other, eps):
        return np.flatnonzero(np.all((self.lo <= other.maximum + eps)
                                     & (self.hi >= other.minimum - eps), axis=1))


def overlapping(a, b, eps):
    """Positive interior overlap only. Both triangles must straddle all supporting edges."""
    def crosses(p, q):
        normal = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        inward = np.cross(normal[:, None], np.roll(p, -1, axis=1) - p)
        offsets = q[:, None] - p[:, :, None]
        distance = np.einsum("nei,nevi->nev", inward, offsets)
        return (distance.max(axis=2) > eps * np.linalg.norm(inward, axis=2)).all(axis=1)

    return (crosses(a, b) & crosses(b, a)).any()


def check_surfaces(a, b):
    # Scale tolerance to the precision of Blender float32 coordinates, in millimetres.
    eps = max(1e-6, max(np.max(np.abs(x)) for x in
                        (a.minimum, a.maximum, b.minimum, b.maximum)) * 3e-7)
    if np.any(a.minimum > b.maximum + eps) or np.any(b.minimum > a.maximum + eps):
        return
    left, right = a.inside_bounds(b, eps), b.inside_bounds(a, eps)
    if not len(left) or not len(right):
        return
    # Sweep along the longest shared axis, culling disjoint intervals per triangle block.
    axis = np.argmax(np.minimum(a.maximum, b.maximum) - np.maximum(a.minimum, b.minimum))
    left = left[np.argsort(a.lo[left, axis])]
    right = right[np.argsort(b.lo[right, axis])]
    starts = b.lo[right, axis]
    for start in range(0, len(left), 128):
        chunk = left[start:start+128]
        stop = np.searchsorted(starts, a.hi[chunk, axis].max() + eps, side="right")
        subset = right[:stop]
        subset = subset[b.hi[subset, axis] >= a.lo[chunk, axis].min() - eps]
        mask = np.ones((len(chunk), len(subset)), dtype=bool)
        for dim in range(3):
            mask &= a.lo[chunk, dim, None] <= b.hi[subset, dim] + eps
            mask &= a.hi[chunk, dim, None] >= b.lo[subset, dim] - eps
        i, j = mask.nonzero()
        i, j = chunk[i], subset[j]
        if a is b:
            unique = i < j
            i, j = i[unique], j[unique]
        same = np.einsum("ij,ij->i", a.normals[i], b.normals[j]) > 1 - 1e-8
        i, j = i[same], j[same]
        if not len(i):
            continue
        p, q = a.xyz[i], b.xyz[j]
        # Both planes matter when one triangle is much larger than the other.
        near = (np.abs(np.einsum("nvi,ni->nv", q - p[:, :1], a.normals[i])) <= eps).all(axis=1)
        near &= (np.abs(np.einsum("nvi,ni->nv", p - q[:, :1], b.normals[j])) <= eps).all(axis=1)
        if near.any() and overlapping(p[near], q[near], eps):
            raise ValueError(f"Duplicate surface: {a.name} / {b.name}")


def measure(objects, row):
    """Measure evaluated, unplaced meshes. Hash geometry independently of instance name/order."""
    graph = bpy.context.evaluated_depsgraph_get()
    hashes, boxes, surfaces = [], [], []
    for obj in objects:
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.to_mesh()
        try:
            mesh.transform(evaluated.matrix_world)
            if not mesh.polygons or not all(math.isfinite(c) for v in mesh.vertices for c in v.co):
                raise ValueError(f"{obj.name}: empty mesh or invalid coordinates")
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                if (any(not v.is_manifold for v in bm.verts)
                        or any(not e.is_manifold or not e.is_contiguous for e in bm.edges)):
                    raise ValueError(f"{obj.name}: open, non-manifold or inconsistent winding")
            finally:
                bm.free()
            boxes.append(review.bounds(v.co[:] for v in mesh.vertices))
            row["triangles"] += len(mesh.loop_triangles)
            buffers = geometry.triangle_buffers(mesh)
            hashes.append(geometry.digest(*buffers))
            current = Surfaces(buffers, obj.name)
            surfaces.append(current)
            for other in surfaces:
                check_surfaces(current, other)
        finally:
            evaluated.to_mesh_clear()
    box = review.bounds(p for b in boxes for p in b.values())
    row.update(size_mm=[b - a for a, b in zip(box["min"], box["max"])],
               signature=sha256("".join(sorted(hashes)).encode()).hexdigest(),
               duplicate_faces=0, non_manifold_edges=0)


def require_mm_scene():
    units = bpy.context.scene.unit_settings
    if units.system != "METRIC" or not math.isclose(units.scale_length, .001, rel_tol=1e-6):
        raise ValueError("Part insertion requires one Blender unit per millimetre")


def build(instance, audit, contacts):
    require_mm_scene()
    name, path = instance["name"], Path(instance["path"])
    if (not geometry.valid_name(name) or not path.is_absolute()
            or any(name == row["name"] for row in audit["instances"])):
        raise ValueError(f"Invalid or duplicate instance name, or non-absolute path: {instance}")
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8-sig"))
    mount, checks = manifest["mount"], manifest.get("checks", {})
    if mount["unit"] != "mm" or mount["axis"] not in {"X", "Y", "Z"}:
        raise ValueError(f"Invalid mount: {mount}")
    origin = Vector(vector(mount["origin"]))
    params = parameters(manifest.get("parameters", {}), instance.get("params", {}))
    row = dict(name=name, params=params, counts={}, triangles=0, mount=mount,
               location=vector(instance.get("location", [0, 0, 0])),
               rotation=vector(instance.get("rotation", [0, 0, 0])))
    audit["instances"].append(row)
    scene = bpy.context.scene
    before = set(bpy.data.objects)
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = None
    # This runs Python. The caller must authenticate and review the package beforehand.
    namespace = runpy.run_path(str(path / "part.py"), run_name="meshrecipe_part")
    namespace["build"](**params)
    require_mm_scene()
    bpy.context.view_layer.update()
    if scene != bpy.context.scene or not before.issubset(bpy.data.objects):
        raise ValueError(f"{name}: build() replaced the scene or removed a locked instance")
    objects = sorted(set(bpy.data.objects) - before, key=lambda o: o.name)
    if not objects or any(o.type != "MESH" or o.name not in scene.objects or o.is_instancer
                          or o.hide_render or not o.visible_get() or o.parent for o in objects):
        raise ValueError(f"{name}: build() must create visible, unparented mesh objects")
    names = [o.name for o in objects]
    row["meshes"] = len(objects)
    measure(objects, row)
    if "expected_signature" in instance:
        defaults = {key: rule["default"] for key, rule in manifest.get("parameters", {}).items()}
        if params == defaults and row["signature"] != instance["expected_signature"]:
            raise ValueError(f"{name}: default geometry differs from its verified signature")
    validate(row, checks, names)
    collection = bpy.data.collections.new(name)
    scene.collection.children.link(collection)
    root = bpy.data.objects.new(name, None)
    collection.objects.link(root)
    if root.name != name or collection.name != name:
        raise ValueError(f"Instance name collision or truncation: {name}")
    root.location = row["location"]
    root.rotation_euler = tuple(map(math.radians, row["rotation"]))
    root.empty_display_size = max(row["size_mm"]) / 8
    root["signature"] = row["signature"]
    root["params"] = json.dumps(params, sort_keys=True)
    prefix = name + "__"
    for obj, original in zip(objects, names):
        obj.name = prefix + original
        if obj.name != prefix + original:
            raise ValueError(f"Mesh name collision or truncation: {prefix + original}")
        for owner in obj.users_collection:
            owner.objects.unlink(obj)
        collection.objects.link(obj)
        obj.parent = root
        obj.matrix_parent_inverse = Matrix.Translation(-origin)
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    bounds = review.bounds((ev.matrix_world @ v.co)[:]
                           for ev in (obj.evaluated_get(graph) for obj in objects)
                           for v in ev.data.vertices)
    row["world_bbox_mm"] = [bounds["min"], bounds["max"]]
    for pair in checks.get("contacts", []):
        a, b, tolerance = pair["a"], pair["b"], pair["tolerance"]
        if a not in names or b not in names or a == b or not number(tolerance) or tolerance < 0:
            raise ValueError(f"{name}: invalid contact {pair}")
        contacts.append(dict(a=prefix + a, b=prefix + b, tolerance=tolerance))
    return [o.name for o in objects]


def insertion_contacts(pairs):
    """Snapshot only the declared contact surfaces in world space, without touching originals."""
    graph = bpy.context.evaluated_depsgraph_get()
    snapshot = SimpleNamespace(objects={})
    with ExitStack() as copies:
        for name in sorted({pair[key] for pair in pairs for key in ("a", "b")}):
            obj = bpy.context.scene.objects[name].evaluated_get(graph)
            mesh = obj.to_mesh()
            copies.callback(obj.to_mesh_clear)
            mesh.transform(obj.matrix_world)
            snapshot.objects[name] = SimpleNamespace(type="MESH", data=mesh)
        return geometry.contact_checks(snapshot, pairs)


def require_contacts(checked):
    if any(pair["status"] not in {"near", "overlap"} for pair in checked):
        raise ValueError("Missing or separated contact surfaces")


def instantiate(instance):
    """Insert one reviewed part into an existing 1-BU-per-mm scene.

    No file I/O besides loading the part. This checks the local mesh and previously
    placed geometry, including declared contacts. Use the worker CLI for GLB and previews.
    """
    names = [obj.name for obj in bpy.context.scene.objects if obj.type == "MESH"]
    before = review.protected_state(names)
    report = {"instances": []}
    contacts = []
    build(instance, report, contacts)
    if contacts:
        checked = insertion_contacts(contacts)
        report["instances"][0]["contacts"] = checked
        require_contacts(checked)
    locks = geometry.compare_locks("before insertion", names, before, review.protected_state(names))
    if not locks["passed"]:
        raise ValueError("Part insertion changed a protected mesh")
    return report["instances"][0]


def render(scene, out, bounds):
    center = (Vector(bounds["min"]) + Vector(bounds["max"])) / 2
    direction = Vector((.72, -1, .72)).normalized()
    rotation = review.rotation(direction)
    radius = max(abs(c) for obj in scene.objects for v in obj.data.vertices
                 for c in (rotation.inverted() @ (v.co - center))[:2])
    scale = radius * 2.25
    cam = bpy.data.cameras.new("Preview")
    cam.type, cam.ortho_scale = "ORTHO", scale
    cam.clip_start, cam.clip_end = scale * .001, scale * 12
    camera = bpy.data.objects.new("Preview", cam)
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.rotation_euler = rotation.to_euler()
    camera.location = center + direction * scale * 5
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 6
    scene.cycles.max_bounces = 3
    scene.cycles.use_denoising = True
    scene.world = bpy.data.worlds.new("Soft grey studio")
    scene.world.color = (.17, .2, .25)
    for pos, energy, width in [((-2, -3, 4), 410, 3), ((3, -1, 2), 140, 3), ((-1, 3, 2), 260, 2)]:
        data = bpy.data.lights.new("Softbox", "AREA")
        data.energy, data.size = energy * scale**2, width * scale
        light = bpy.data.objects.new("Softbox", data)
        scene.collection.objects.link(light)
        light.location = center + Vector(pos) * scale
        light.rotation_euler = review.rotation(pos).to_euler()
    scene.render.resolution_x = scene.render.resolution_y = 640
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(out / "angle.png")
    if "FINISHED" not in bpy.ops.render.render(write_still=True):
        raise RuntimeError("Preview render failed")


def verify(out, audit, groups, contacts):
    expected = review.material_snapshot()
    scene = review.snapshot()
    before = {}
    source = review.audit(scene, before)
    if source["degenerate_triangles"] or source["non_manifold_edges"]:
        raise ValueError("Degenerate or non-manifold evaluated geometry")
    boxes = {obj["name"]: obj["bounds"] for obj in source["meshes"]}
    for row, group in zip(audit["instances"], groups):
        bounds = review.bounds(p for name in group for p in boxes[name].values())
        for key, expected_mm in zip(("min", "max"), row["world_bbox_mm"]):
            if not all(math.isclose(v * 1000, ref, rel_tol=1e-6, abs_tol=1e-4)
                       for v, ref in zip(bounds[key], expected_mm)):
                raise ValueError(f"{row['name']}: incorrect placement or millimetre conversion")
    faces = material_blender.face_groups(scene)
    glb = out / "model.glb"
    result = bpy.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", use_active_scene=True,
                                       export_animations=False, export_image_format="NONE",
                                       export_skins=False, export_morph=False, export_vertex_color="NONE")
    if "FINISHED" not in result:
        raise RuntimeError("GLB export failed")
    wire = material_check.wire(glb)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(glb), merge_vertices=False):
        raise RuntimeError("GLB import failed")
    received = review.material_snapshot(imported=True)
    scene = review.snapshot()
    after = {}
    imported = review.audit(scene, after)
    changes = material_blender.changed_faces(faces, material_blender.face_groups(scene), source)
    materials = material_check.compare(expected, wire, received, changes)
    result = review.compare(source, imported, before, after)
    result.pop("imported")
    result.update(unit="m", meshes=imported["objects"], triangles=imported["triangles"],
                  bounds=imported["bounds"], materials={k: materials[k] for k in
                           ("passed", "checked_materials", "mismatches")})
    result["passed"] &= materials["passed"]
    audit["reimport"] = result
    if not result["passed"]:
        raise ValueError(f"GLB geometry or material mismatch: {result}")
    if contacts:
        pairs = [dict(pair, tolerance=pair["tolerance"] / 1000) for pair in contacts]
        checked = geometry.contact_checks(scene, pairs)
        for pair in checked:
            pair["tolerance"] *= 1000
            if pair["gap_estimate"] is not None:
                pair["gap_estimate"] *= 1000
        audit.update(contacts=checked, contact_note=geometry.CONTACT_NOTE + " Values reported in mm.")
        require_contacts(checked)
    render(scene, out, imported["bounds"])


def run(recipe, out, audit):
    instances = recipe["instances"]
    if not isinstance(instances, list) or not instances:
        raise ValueError("At least one instance required")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    units = bpy.context.scene.unit_settings
    units.system, units.scale_length, units.length_unit = "METRIC", .001, "MILLIMETERS"
    groups, contacts, protected = [], [], {}
    for instance in instances:
        group = build(instance, audit, contacts)
        groups.append(group)
        protected.update(review.protected_state(group))
    names = [name for group in groups for name in group]
    locks = geometry.compare_locks("after individual builds", names, protected, review.protected_state(names))
    audit["locks"] = locks
    if not locks["passed"]:
        raise ValueError("A build changed a locked mesh, transform, visibility or material")
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(out / "model.blend")):
        raise RuntimeError("Saving Blender model failed")
    verify(out, audit, groups, contacts)
    audit["passed"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if not bpy.app.background or not args.recipe.is_absolute() or not args.out.is_absolute():
        parser.error("Use background Blender and absolute input/output paths")
    args.out.mkdir(parents=True, exist_ok=False)
    audit = dict(passed=False, instances=[], unit="mm", blender=bpy.app.version_string,
                 surface_check="Within each instance, test same-facing coplanar triangles for "
                               "positive interior overlap. Opposite contact and general solid "
                               "intersections between instances are outside this test.")
    try:
        run(json.loads(args.recipe.read_text(encoding="utf-8-sig")), args.out, audit)
    except Exception as exc:
        audit["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        review.write_json(args.out / "audit.json", audit)


if __name__ == "__main__":
    main()
