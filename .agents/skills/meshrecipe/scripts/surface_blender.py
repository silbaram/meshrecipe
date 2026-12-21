# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measure and render surface checks in a background Blender process."""
import math
from pathlib import Path
import sys


def worker():
    import bpy
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import review
    import surface_probe
    import surface
    from records import read, digest
    if not bpy.app.background:
        raise ValueError("Blender 백그라운드에서만 실행하세요.")
    source, checks, out, *config = map(Path, sys.argv[sys.argv.index("--")+1:])
    plan = read(checks, unique=True)
    surface.validate(plan)
    options = read(config[0]) if config else {}
    details = {}
    collections = {}
    if "blend" in options:
        blend = Path(options["blend"])
        details["blend_sha256"] = digest(blend)
        review.open_blend(blend)
        collections = surface_probe.collection_members(plan["views"])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(source), merge_vertices=False):
        raise ValueError("검증 GLB를 다시 불러올 수 없습니다.")
    scene = review.snapshot()
    rows = surface_probe.measure(scene, plan["checks"])
    count = len(scene.objects)
    if options:
        details["views"] = surface_probe.frame_views(scene, plan["views"], collections, options)
    for i, view in enumerate(plan["views"]):
        if options:
            info = details["views"][i]
            selected = set(info["meshes"])
            for obj in scene.objects:
                if obj.type == "MESH":
                    obj.hide_render = view.get("hide_others", False) and obj.name not in selected
            view = info["camera"]
        center = [v/1000 for v in view["center_mm"]]
        frame = dict(size=surface.SIZE, center=center, ortho_scale=view["span_mm"]/1000)
        if options:
            frame["distance"] = view["distance_mm"]/1000
        length = math.hypot(*view["eye"])
        eye = [v / length for v in view["eye"]]
        review.render(scene, frame, out, alpha=True, views={f"{i+1:02d}": eye})
    review.write_json(out / "measurements.json", dict(rows=rows, objects=count, **details,
                      glb_sha256=digest(source), checks_sha256=digest(checks), blender=bpy.app.version_string))


if __name__ == "__main__":
    worker()
