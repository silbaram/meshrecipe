"""Read-only input for a refinement worker, separate from the final QA verdict."""
import json
import math
import tomllib

import board
import quality_gate
import silhouette
import surface
from records import (REFERENCE_VIEWS, ROUTES, SKILL, VIEWS, checked_spec, digest,
                     file_in, read, result, verify)

# Avoid sending very long generated scripts when only a few objects need editing.
INLINE_BYTES = 32 * 1024


def _text(path):
    return path.read_text(encoding="utf-8-sig")


def _closeups(folder, hashes, meshes, selected, images):
    folder = folder.resolve()
    checks = file_in(folder, "checks.json")
    plan = read(checks, unique=True)
    surface.validate(plan)
    results = read(file_in(folder, "surface.json"))
    saved = results.get("base") if isinstance(results, dict) else None
    raw = read(file_in(folder, "base/measurements.json"))
    names = [f"{i:02}.png" for i in range(1, len(plan["views"]) + 1)]
    if (not isinstance(saved, dict) or not isinstance(raw, dict)
            or raw != {k: v for k, v in saved.items() if k != "images"}
            or not isinstance(saved.get("images"), dict) or set(saved["images"]) != set(names)
            or saved.get("glb_sha256") != hashes["review/model.glb"] or saved.get("objects") != len(meshes)
            or saved.get("checks_sha256") != digest(checks)):
        raise ValueError("초안과 근접 검수 결과가 일치하지 않습니다.")
    # Reorganizing Blender collections can leave the flattened GLB byte-identical.
    if (any("collection" in v for v in plan["views"])
            and saved.get("blend_sha256") != hashes["model.blend"]):
        raise ValueError("컬렉션을 확인한 편집본과 현재 초안이 다릅니다.")
    surface.validate_rows(plan, saved.get("rows"), "base")
    probes = {check[key] for check in plan["checks"] for key in surface.SLOTS[check["kind"]]}
    summary = dict(checks=str(checks), rows=saved["rows"], missing=sorted(probes - meshes.keys()))
    if any(map(surface.grouped, plan["views"])):
        views = saved.get("views")
        surface.validate_views(plan, views, None, set(meshes))
        # Manual closeups cover the whole scene. Limit the brief to explicit part selections.
        for spec, view in zip(plan["views"], views):
            if surface.grouped(spec):
                probes.update(view["meshes"])
        summary["clipping_risk"] = [view["name"] for view in views if view["clipping_risk"]]
    verify(folder, {"base/" + name: saved["images"][name] for name in names})
    images.extend(str(folder / "base" / name) for name in names)
    selected.update(probes.intersection(meshes))
    return summary


def brief(job, requested=(), ground_z=None, details=None):
    """Collect the verified base once. Never execute, rewrite or truncate its code."""
    receipt = job / "base/result.json"
    before = digest(receipt)
    spec = checked_spec(job)
    verified = result(job, "base")
    run, _, audit = verified
    summary = quality_gate.stage_summary("base", verified)
    summary.pop("mesh_names")
    hashes = read(receipt)["hashes"]
    if "budget.json" in hashes:
        summary["budget"] = read(run / "budget.json")
    meshes = {m["name"]: m for m in audit["source"]["meshes"]}
    selected = set(requested).union(summary["issues"])
    for pair in summary["contacts"]:
        selected.update((pair["a"], pair["b"]))
    inputs = spec.get("inputs", {})
    if "masks/landmarks.json" in inputs:
        views = [v for v in REFERENCE_VIEWS if f"masks/{v}.png" in inputs]
        marks = silhouette.load_landmarks(job / "masks/landmarks.json", views)
        summary["landmarks"] = marks
        for points in marks.values():
            for point in points:
                selected.update(point["nodes"])
    if ground_z is not None:
        if not math.isfinite(ground_z):
            raise ValueError("지면 높이는 유한한 미터 값이어야 합니다.")
        # Blender stores bounds in float32. A point at -1 mm may round just below it.
        limit = ground_z - .001
        low = [name for name, row in meshes.items()
               if (z := row["bounds"]["min"][2]) < limit
               and not math.isclose(z, limit, rel_tol=1e-7, abs_tol=1e-9)]
        summary["below_ground"] = dict(z_m=ground_z, tolerance_m=.001, names=low)
        selected.update(low)
    images = [str(file_in(job, name)) for name in spec["references"]]
    images.extend(str(run / "review" / f"{view}.png") for view in VIEWS)
    if details is not None:
        summary["surface"] = _closeups(details, hashes, meshes, selected, images)
    if boards := board.found(run / "board"):
        summary["boards"] = boards
    missing = sorted(selected - meshes.keys())
    if missing:
        raise ValueError(f"초안에 없는 메시 이름  {missing}")
    summary["bounds_m"] = {name: meshes[name]["bounds"] for name in sorted(selected)}

    role = ROUTES[spec["route"]][2]
    rules = tomllib.loads(_text(SKILL / "roles" / f"{role}.toml"))
    script = run / "base.py"
    source = dict(path=str(script), size_bytes=script.stat().st_size)
    if source["size_bytes"] <= INLINE_BYTES:
        source["text"] = _text(script)
    analysis = file_in(job, "analysis.md")
    data = dict(role=role, instructions=rules["developer_instructions"],
                modeling=_text(SKILL / "references/modeling.md"),
                spec={k: v for k, v in spec.items() if k not in
                      {"library", "matches", "catalog_matches", "catalog_review", "catalog_more"}},
                analysis=_text(analysis) if analysis.is_file() else None,
                handoff=_text(run / "handoff.md"), review=summary, images=images,
                source=source, base_receipt_sha256=before)
    if digest(receipt) != before:
        raise ValueError("인계 중 초안이 변경됐습니다.")
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
