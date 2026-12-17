"""Build metadata for the isolated Unity and Unreal projects from verified inputs."""
import hashlib
import json
import pathlib
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SOURCE = ROOT / "SourceModel"
DEST = ROOT / "EngineTests/MeshRecipeUnity/Assets"


def read_glb(path):
    blob = path.read_bytes()
    if blob[:4] != b'glTF' or blob[16:20] != b'JSON' or struct.unpack_from('<I',blob,8)[0] != len(blob):
        raise ValueError("Invalid LOD0 GLB")
    length = struct.unpack_from("<I", blob, 12)[0]
    return json.loads(blob[20:20 + length])


def main():
    manifest = json.loads((SOURCE / "manifest.json").read_text(encoding="utf-8"))
    if hashlib.sha256((SOURCE / "LOD0/model.glb").read_bytes()).hexdigest() != manifest["levels"][0]["glb_sha256"]:
        raise ValueError("LOD0 differs from the manifest")
    gltf = read_glb(SOURCE / "LOD0/model.glb")
    meshes = DEST / "MeshRecipe"
    levels = manifest["levels"]
    if len(levels) != 4 or any(r["material_set"] != 0 or int(r["min_pixels"]) != r["min_pixels"] for r in levels):
        raise ValueError("Desktop verification requires four integer thresholds and one shared texture set")
    for i, row in enumerate(levels):
        if i != row["lod"] or hashlib.sha256((meshes / f"LOD{i}/model.fbx").read_bytes()).hexdigest() != row["fbx_sha256"]:
            raise ValueError(f"Incorrect LOD{i} FBX")
    bindings = json.loads((meshes / "LOD0/fbx.json").read_text(encoding="utf-8"))["bindings"]
    material_rows = []
    for material in gltf["materials"]:
        pbr = material.get("pbrMetallicRoughness", {})
        bound = bindings.get(material["name"], {})
        if any(binding.get("uv", 0) != 0 for binding in bound.values()):
            raise ValueError("The native test shaders use the first UV channel")
        strength = material.get("extensions", {}).get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1)
        material_rows.append({
            "name": material["name"],
            "base_color": pbr.get("baseColorFactor", [1, 1, 1, 1]),
            "metallic": pbr.get("metallicFactor", 1),
            "roughness": pbr.get("roughnessFactor", 1),
            "emission": [value*strength for value in material.get("emissiveFactor", [0, 0, 0])],
            "alpha_mode": material.get("alphaMode", "OPAQUE"),
            "alpha_cutoff": material.get("alphaCutoff", 0.5),
            "double_sided": material.get("doubleSided", False),
            "albedo_path": bound.get("base_color", {}).get("file", ""),
            "normal_path": bound.get("normal", {}).get("file", ""),
            "mr_path": bound.get("metallic_roughness", {}).get("file", ""),
        })
    config = dict(manifest)
    policies = [json.loads((SOURCE / f"{name}.json").read_text(encoding="utf-8"))["placement"]
                for name in ("unity", "unreal")]
    copies = policies[0]["copies"]
    if not (type(copies) is int and 1 <= copies <= 100 and policies[1]["copies"] == copies):
        raise ValueError("Expected matching placement counts from 1 to 100")
    config.update(recommended_copies=copies, recommended_mode=policies[0]["mode"], unreal_mode=policies[1]["mode"])
    config.setdefault("parts", {"groups": [], "colliders": []})
    if not config["parts"].get("pivots_enabled", True):
        config["parts"]["groups"] = []
        for row in config["parts"]["colliders"]:
            row["group"] = ""
    config["materials"] = material_rows
    config["node_names"] = [node["name"] for node in gltf["nodes"] if "mesh" in node]
    config["node_metadata"] = []
    for node in gltf["nodes"]:
        if "mesh" not in node:
            continue
        positions = [gltf["accessors"][primitive["attributes"]["POSITION"]]
            for primitive in gltf["meshes"][node["mesh"]]["primitives"]]
        if any(k in node for k in ("children", "matrix", "rotation", "scale", "skin")):
            raise ValueError("Expected flat, translated meshes")
        delta = node.get("translation", [0, 0, 0])
        lo = [delta[axis]+min(accessor["min"][axis] for accessor in positions) for axis in range(3)]
        hi = [delta[axis]+max(accessor["max"][axis] for accessor in positions) for axis in range(3)]
        config["node_metadata"].append({"name": node["name"], "center": [(a+b)/2 for a,b in zip(lo,hi)], "min": lo, "max": hi})
    config["source_manifest_sha256"] = hashlib.sha256((SOURCE / "manifest.json").read_bytes()).hexdigest()
    config["source_root"] = meshes.relative_to(ROOT).as_posix()
    config["results_root"] = "Runs/Unity"
    config["parts"]["colliders"] = [dict(row, axis=row.get("axis", [0, 1, 0]),
        size=row.get("size", [0, 0, 0]), radius=row.get("radius", 0), height=row.get("height", 0))
        for row in config["parts"]["colliders"]]
    from unreal_import import preflight
    preflight(config, ROOT)
    encoded = json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False)
    (ROOT / "EngineTests/asset-config.json").write_text(encoded, encoding="utf-8")
    if "--metadata-only" in sys.argv:
        print("Common asset metadata updated without changing either test project.")
        return
    (DEST / "Resources").mkdir(parents=True, exist_ok=True)
    (DEST / "Resources/asset-config.json").write_text(encoded, encoding="utf-8")
    print(json.dumps({"materials": len(material_rows), "nodes": len(config["node_names"]),
        "shared_fbx_levels": 4, "source_manifest_sha256": config["source_manifest_sha256"]}))


if __name__ == "__main__":
    main()
