"""Engine handoff files use package-relative links and a common glTF reference frame."""
from records import SKILL, copy, read, write


# Starting points from the ORBIT-04 sweeps. Never infer an Unreal crossover.
INSTANCE_AT = {"godot": 50, "unity": 50, "unreal": None}
GODOT_FILES = ("project.godot", "main.tscn", "demo.gd", "meshrecipe.gd", "parts.gd",
               "physics_check.gd", "quality.gd")
IMAGE_LIMITS = (256, 512, 1024, 2048, 4096)


def copy_godot(root):
    for name in GODOT_FILES:
        copy(SKILL / "assets" / "godot" / name, root / "Godot" / name)
    copy(SKILL / "LICENSES/Apache-2.0.txt", root / "Godot/MeshRecipe-Apache-2.0.txt")


def placement(engine, copies, instancing="auto", levels=4):
    if type(copies) is not int or copies < 1 or instancing not in ("auto", "on", "off"):
        raise ValueError("배치 수는 1 이상의 정수로, 인스턴싱은 auto/on/off 중 하나로 지정하세요.")
    limit = INSTANCE_AT[engine]
    batch = instancing == "on" or (instancing == "auto" and limit is not None and copies >= limit)
    mode = ("combined" if batch else "lod") if levels > 1 else ("instanced" if batch else "base")
    return dict(copies=copies, instancing=instancing, instance_at=limit, mode=mode)


def targets(preset):
    return ("godot", "unity", "unreal") if preset == "all" else ((preset,) if preset else ())


def create(root, manifest, preset, copies=1, instancing="auto"):
    profiles = {}
    bindings = {}
    for engine in targets(preset):
        godot = engine == "godot"
        info = dict(engine=engine, schema=1, root=".", source_sha256=manifest["source_sha256"],
                    format="glb" if godot else "fbx", reference_height=1080,
                    lod_metric="projected_bounding_sphere_diameter", parts_manifest="manifest.json",
                    parts_space="glTF meters Y-up", levels=[])
        info["placement"] = placement(engine, copies, instancing, len(manifest["levels"]))
        info["mode"] = info["placement"]["mode"]
        if godot:
            info.update(project="Godot/project.godot", adapter="Godot/meshrecipe.gd",
                        physics="Godot/parts.gd", hysteresis=.1)
        else:
            # Thresholds are hints. The native sphere/renderer bounds can differ after import.
            info.update(native_setup_required=True,
                        import_as="LODGroup" if engine == "unity" else "StaticMesh",
                        distance_unit="m" if engine == "unity" else "cm",
                        units_per_source_meter=1 if engine == "unity" else 100,
                        material_channels=dict(metallic="B", **(
                            {"smoothness": "1-G"} if engine == "unity" else {"roughness": "G"})))
        for level in manifest["levels"]:
            fmt = info["format"]
            path = level[fmt]
            row = dict(lod=level["lod"], model=path, sha256=level[fmt+"_sha256"],
                       min_pixels=level["min_pixels"], triangles=level["triangles"])
            if not godot:
                receipt = f"LOD{level['lod']}/fbx.json"
                row["materials"] = receipt
                if receipt not in bindings:
                    bindings[receipt] = len(read(root / receipt)["bindings"])
                row["bindings_count"] = bindings[receipt]
                row["screen_relative_height_hint" if engine == "unity" else "screen_size_hint"] = min(
                    1., level["min_pixels"]/1080)
            info["levels"].append(row)
        profiles[engine] = f"{engine}.json"
        write(root / profiles[engine], info)
    return profiles
