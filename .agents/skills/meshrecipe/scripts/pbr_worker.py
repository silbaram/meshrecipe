# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender background worker for job.py texture. Publish only through the runner."""
import argparse
from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import material_blender
import material_check
import pbr_check
import pbr_maps
import pbr_uv
import review
import targets
import texture
from records import digest, write


def studio(scene, frame):
    """Cycles sees texture and normal links that the solid Workbench review does not."""
    r = scene.render
    r.engine = "CYCLES"
    r.resolution_percentage = 100
    r.resolution_x = r.resolution_y = frame["size"]
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    scene.cycles.samples = 6
    scene.cycles.seed = 42
    scene.cycles.use_denoising = True
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.world = bpy.data.worlds.new("Review")
    scene.world.color = (.16, .18, .20)
    origin = Vector(frame["center"])
    scale = frame["ortho_scale"]

    def place(data, vector):
        obj = bpy.data.objects.new(data.name, data)
        scene.collection.objects.link(obj)
        obj.location = origin + Vector(vector) * scale
        obj.rotation_euler = review.rotation(vector).to_euler()
        return obj

    for xyz, energy, w, h in (((-.6, -.9, 1.35), 42, .95, .72),
                              ((.9, .8, 1.15), 32, .93, .29),
                              ((1.2, -.65, .45), 15, .29, .96)):
        light = bpy.data.lights.new("Softbox", "AREA")
        light.shape = "RECTANGLE"
        light.size, light.size_y = scale * w, scale * h
        light.energy = energy * scale**2
        place(light, xyz)
    cam = bpy.data.cameras.new("Review")
    cam.type, cam.ortho_scale = "ORTHO", scale
    cam.clip_start, cam.clip_end = scale * .01, scale * 10
    scene.camera = place(cam, Vector(frame["views"]["angle"]).normalized() * 4)
    r.filepath = "//preview.png"


def render(scene, path):
    scene.render.filepath = str(path)
    if "FINISHED" not in bpy.ops.render.render(write_still=True):
        raise RuntimeError(f"Renderer failed: {path}")


def open_static(blend):
    review.open_blend(blend)
    visible = set(review.visible_meshes(bpy.context.view_layer.layer_collection))
    if any(o.data.shape_keys or o.data.color_attributes or o.find_armature() for o in visible):
        raise ValueError("정적 단색 메시만 지원합니다. 모프·정점 색상·리그를 확인하세요.")
    return review.material_snapshot()


def prepare(args, plans, out, model_uv=None):
    if model_uv:
        texture.check_model_uv(model_uv, digest(args.blend), args.uv)
    expected = open_static(args.blend)
    missing = plans.keys() - expected["values"].keys()
    if missing:
        raise ValueError(f"사용 중인 재질 이름을 확인하세요  {sorted(missing)} / {sorted(expected['values'])}")
    scene = review.snapshot()
    scene.name = "MeshRecipe PBR"
    # Discard source scenes in this disposable process only. Never save the source.
    for other in list(bpy.data.scenes):
        if other != scene:
            bpy.data.scenes.remove(other)
    bpy.data.orphans_purge(do_recursive=True)
    geo = {}
    source = review.audit(scene, geo)
    faces = material_blender.face_groups(scene)
    frame, risks = review.framing(args, source)
    if risks:
        raise ValueError(f"카메라가 잘릴 수 있습니다  {risks}")
    required = texture.required_layers(model_uv, expected["bindings"])
    uv = pbr_uv.unwrap(scene.objects, mode=args.uv, required=required)
    corners = pbr_check.corners(scene)
    mats = {name: bpy.data.materials[name] for name in expected["values"]}
    maps_dir = out / "maps"
    maps_dir.mkdir()
    paths, sizes = pbr_maps.apply_maps(mats, plans, maps_dir, args.texture_limit)
    hashes = {name: {k: digest(file) for k, file in roles.items()} for name, roles in paths.items()}
    for name, group in plans.items():
        state = expected["values"][name]
        if "base_color" in group:
            state["rgba"][:3] = [1., 1., 1.]
        for key in ("metallic", "roughness"):
            if key in group:
                state[key] = 1.
    studio(scene, frame)
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.region_3d.view_location = frame["center"]
            space.region_3d.view_rotation = review.rotation(frame["views"]["angle"])
            space.region_3d.view_distance = frame["ortho_scale"] * 1.6
            space.shading.type = "MATERIAL"
            space.overlay.show_overlays = False
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(out / "model.blend"),
                                                     relative_remap=False, compress=True):
        raise RuntimeError("Could not save the PBR copy")
    return source, geo, faces, expected, uv, corners, hashes, frame, sizes


def verify_scene(scene, before, geo, faces, corners, hashes):
    evaluated = {}
    actual = review.audit(scene, evaluated)
    result = review.compare(before, actual, geo, evaluated)
    if not result["passed"]:
        raise ValueError(f"형상 검증 실패  {result['mismatched_parts'][:10]}")
    errors = material_blender.changed_faces(faces, material_blender.face_groups(scene), before)
    if errors:
        raise ValueError(f"면별 재질 배정 오류  {errors}")
    return result, pbr_check.compare_uv(corners, scene), pbr_check.capture(scene, hashes)


def main():
    parser = argparse.ArgumentParser()
    for name in ("blend", "out", "manifest"):
        parser.add_argument("--" + name, type=Path, required=name != "manifest")
    parser.add_argument("--uv", required=True)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--texture-limit", type=int, choices=targets.TEXTURE_LIMITS)
    parser.set_defaults(padding=1.12, frame=None)
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    out = args.out
    if not bpy.app.background or any(file.name != "build.log" for file in out.iterdir()):
        raise ValueError("새 출력 폴더에서 job.py texture를 실행하세요.")
    plans, model_uv = texture.read_plan(args.manifest)
    source, geo, faces, expected, uv, corners, hashes, frame, sizes = prepare(args, plans, out, model_uv)
    review.open_blend(out / "model.blend")
    scene = bpy.context.scene
    _, blend_error, saved = verify_scene(scene, source, geo, faces, corners, hashes)
    issues = material_check.differences(expected, saved)
    if issues:
        raise ValueError(f"저장한 재질 불일치  {issues}")
    glb = out / "model.glb"
    if "FINISHED" not in bpy.ops.export_scene.gltf(
            filepath=str(glb), export_format="GLB", use_active_scene=True, export_texcoords=True,
            export_animations=False, export_image_format="AUTO", export_skins=False,
            export_morph=False, export_vertex_color="NONE"):
        raise RuntimeError("GLB export failed")
    stats = texture.inspect_glb(glb, hashes, sizes)
    exported = material_check.wire(glb)
    render(scene, out / "angle.png")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(glb), merge_vertices=False):
        raise RuntimeError("GLB import failed")
    scene = review.snapshot(keep_shaders=True)
    result, glb_error, received = verify_scene(scene, source, geo, faces, corners, hashes)
    check = material_check.compare(expected, exported, received, [])
    if not check["passed"]:
        raise ValueError(f"GLB 재질 불일치  {check['mismatches'][:10]}")
    studio(scene, frame)
    render(scene, out / "roundtrip.png")
    uv.update(passed=True, blend_max_error=blend_error, roundtrip_max_error=glb_error,
              absolute_tolerance=2e-7, relative_tolerance=1.2e-7)
    artifacts = {file.relative_to(out).as_posix(): digest(file)
                 for file in out.rglob("*") if file.is_file() and file.name != "build.log"}
    report = dict(passed=True, blender=bpy.app.version_string, source_sha256=digest(args.blend),
                  source=source, roundtrip=result, uv=uv, materials=check, glb=stats,
                  texture_limit=args.texture_limit, map_sizes=sizes,
                  inputs={name: {key: digest(file) for key, file in maps.items()}
                          for name, maps in plans.items()}, artifacts=artifacts, frame=frame)
    material_check.require(report)
    write(out / "audit.json", report)


if __name__ == "__main__":
    main()
