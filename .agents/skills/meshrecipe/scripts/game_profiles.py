"""Engine handoff files use package-relative links and a common glTF reference frame."""
from records import read, write


def targets(preset):
    return ("godot", "unity", "unreal") if preset == "all" else ((preset,) if preset else ())


def create(root, manifest, preset):
    profiles = {}
    for engine in targets(preset):
        godot = engine == "godot"
        info = dict(engine=engine, schema=1, root=".", source_sha256=manifest["source_sha256"],
                    format="glb" if godot else "fbx", reference_height=1080,
                    lod_metric="projected_bounding_sphere_diameter", parts_manifest="manifest.json",
                    parts_space="glTF meters Y-up", levels=[])
        if godot:
            info.update(project="Godot/project.godot", adapter="Godot/meshrecipe.gd",
                        mode="combined", physics="Godot/parts.gd", hysteresis=.1)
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
                row["bindings_count"] = len(read(root / receipt)["bindings"])
                row["screen_relative_height_hint" if engine == "unity" else "screen_size_hint"] = min(
                    1., level["min_pixels"]/1080)
            info["levels"].append(row)
        profiles[engine] = f"{engine}.json"
        write(root / profiles[engine], info)
    return profiles
