"""Godot report checks shared by the exporter and the standalone desktop package.

Keep this module independent of Blender and the installed project.
"""
import math


def lod_order(count):
    return list(range(count)) + list(range(count-2, -1, -1))


def visual_evidence(data, levels):
    """Require one passing sample per view and level, even if the summary says OK."""
    camera = data["camera"]
    order = lod_order(len(levels))
    if (data["level_sha256"] != [level["glb_sha256"] for level in levels]
            or camera["passed"] is not True or camera["boundaries_passed"] is not True
            or camera["samples"] != 241 or camera["order"] != order
            or [(t["from"], t["to"]) for t in camera["transitions"]] != list(zip(order, order[1:]))
            or any(t["passed"] is not True for t in camera["transitions"])):
        return False
    expected = {(v, i) for v in range(3) for i in range(1, len(levels))}
    for key, index in (("views", "lod"), ("switch_pairs", "to")):
        rows = data[key]
        if not isinstance(rows, list) or len(rows) != len(expected):
            return False
        if {(r["view"], r[index]) for r in rows} != expected:
            return False
        if any(r["passed"] is not True or r["valid"] is not True for r in rows):
            return False
    return all(r["from"] == r["to"] - 1 and
               math.isclose(r["diameter"], levels[r["from"]]["min_pixels"], rel_tol=1e-6)
               for r in data["switch_pairs"])


def physics_evidence(data, manifest):
    parts = manifest["parts"]
    groups = parts["groups"] if parts["pivots_enabled"] else []
    count = len(parts["colliders"]) if parts["colliders_enabled"] else 0
    stages = ("rest", "rotated", "restored") if groups else ("rest",)
    level = manifest["levels"][0]
    return (data["lod0_sha256"] == level["glb_sha256"] and data["mesh_count"] == level["objects"]
            and data["pivot_count"] == len(groups) == len(data["pivots"])
            and {p["name"]: p["meshes"] for p in data["pivots"]} ==
                {g["name"]: len(g["nodes"]) for g in groups}
            and data["collider_count"] == count and data["physics_hits"] == dict.fromkeys(stages, count)
            and data["crowd_cleanup"] is True)


def valid_report(kind, data, manifest, signature):
    try:
        if (data["passed"] is not True or data["manifest_sha256"] != signature
                or data["source_sha256"] != manifest["source_sha256"]):
            return False
        if kind == "quality":
            return visual_evidence(data, manifest["levels"])
        return kind == "physics" and physics_evidence(data, manifest)
    except (KeyError, IndexError, TypeError, ValueError):
        return False
