"""Collect independent review evidence and bind each verdict to exact candidates."""
from hashlib import sha256
import json

import board
import clash
import material_check
from records import ROUTES, STAGES, VIEWS, delivery_sources, digest, read, result


def collect(job):
    valid, skipped = {}, {}
    for stage in STAGES:
        info = job / stage / "result.json"
        if not info.exists():
            continue
        try:
            valid[stage] = result(job, stage)
        except (OSError, KeyError, ValueError, TypeError) as err:
            valid.pop(stage, None)
            skipped[stage] = str(err)
    if "base" not in valid:
        raise ValueError("유효한 초안이 없습니다. " + skipped.get("base", "초안을 먼저 검증하세요."))
    return valid, skipped


def stage_review(job, stage, requested=()):
    """Read a verified modeling handoff. Selection still requires full evidence()."""
    return stage_summary(stage, result(job, stage), requested)


def stage_summary(stage, verified, requested=()):
    path, label, audit = verified
    source, rt = audit["source"], audit["roundtrip"]
    imported = rt.get("imported", {})
    materials = audit.get("materials") or {}
    rows = {m["name"]: m for m in source["meshes"]}
    report = dict(stage=stage, directory=str(path), label=label,
                  meters_per_unit=audit.get("meters_per_unit"), warnings=audit["warnings"])
    if audit.get("save_notice"):
        report["save_notice"] = audit["save_notice"]
    if requested:
        missing = sorted(set(requested) - rows.keys())
        if missing:
            raise ValueError(f"정확한 메시 이름을 확인하세요  {missing}")
        other = {m["name"]: m for m in imported.get("meshes", [])}
        paint = materials.get("source", {})
        bindings = paint.get("bindings", {})
        locked = set((audit.get("locks") or {}).get("names", []))
        report["meshes"] = {
            name: dict(source=rows[name], imported=other.get(name), locked=name in locked,
                       materials=bindings.get(name)) for name in requested}
        used = {key for name in requested for key in bindings.get(name, {}) if key}
        report["material_values"] = {key: paint["values"][key] for key in sorted(used)}
        return report

    # Use source topology for defects. GLB can legitimately split vertices at seams.
    defects = ("boundary_edges", "non_manifold_edges", "degenerate_triangles", "flipped_shells")
    report.update(
        source={k: v for k, v in source.items() if k != "meshes"},
        frame=audit.get("frame"),
        issues={name: {k: row[k] for k in defects if row.get(k)}
                for name, row in rows.items() if any(row.get(k) for k in defects)},
        roundtrip={k: v for k, v in rt.items() if k != "imported"},
        imported={k: v for k, v in imported.items() if k != "meshes"},
        clipping_risk=audit["clipping_risk"], locks=audit.get("locks"),
        contacts=audit.get("contacts", []), materials=material_check.summary(audit),
        transparent_materials=materials.get("transparent_materials"))
    if (path / "silhouette.json").exists():
        report["silhouette"] = _silhouette_summary(path)
    report["mesh_names"] = list(rows)
    return report


def _silhouette_summary(path):
    scores = read(path / "silhouette.json")
    summary = {k: scores[k] for k in ("base_iou", "refined_iou", "delta", "warnings")}
    summary["views"] = {view: {k: r[k] for k in ("base_iou", "refined_iou", "delta")}
                        for view, r in scores.get("views", {}).items()}
    if "landmarks" in scores:
        anchors = scores["landmarks"]
        metrics = {k: v for k, v in anchors.items() if k != "points"}
        metrics["regressions"] = sum(p["delta_px"] > 0 for p in anchors["points"])
        metrics["worst"] = max(anchors["points"], key=lambda p: p["refined_error_px"])
        summary["landmarks"] = metrics
    return summary


def evidence(job, valid, skipped):
    payload = {s: digest(job / s / "result.json") for s in valid}
    payload["spec"] = digest(job / "job.json")
    if (job / "analysis.md").is_file():
        payload["analysis"] = digest(job / "analysis.md")
    fingerprint = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    summary = {}
    for s, (path, label, audit) in valid.items():
        source, rt = audit["source"], audit["roundtrip"]
        row = dict(directory=str(path), label=label, warnings=audit["warnings"],
                   materials=material_check.summary(audit),
                   triangles=source["triangles"], degenerate=source["degenerate_triangles"],
                   non_manifold=source["non_manifold_edges"], locks=audit.get("locks"),
                   contacts=audit.get("contacts", []), geometry_checked=rt.get("geometry_checked_parts"))
        if (path / "silhouette.json").exists():
            row["silhouette"] = _silhouette_summary(path)
        if (path / "clash.json").exists():
            row["clash"] = clash.summary(read(path / "clash.json"))
        for key in ("save_notice", "aids_notice", "trial_notice"):
            if audit.get(key):
                row[key] = audit[key]
        summary[s] = row
        images = board.found(path / "board")
        if images:
            row["boards"] = images
    return dict(evidence=fingerprint, candidates=summary, excluded=skipped)


def comparison_lines(scores, stage):
    """Label both inputs explicitly, since the selected model may be the base."""
    labels = {"front": "정면", "left": "좌측면", "right": "우측면", "back": "후면"}
    text = ["", f"입력 마스크 기준 평균 IoU  {scores['base_iou']:.2%} → "
            f"{scores['refined_iou']:.2%} · [시점별 수치](silhouette.json)"]
    if scores.get("views"):
        text += ["", f"| 외곽 IoU | 초안 | {stage} | 변화(%p) |", "|---|---:|---:|---:|"]
        for view, row in scores["views"].items():
            text.append(f"| {labels[view]} | {row['base_iou']:.2%} | {row['refined_iou']:.2%} | "
                        f"{100 * row['delta']:+.2f} |")
    if landmarks := scores.get("landmarks"):
        text += ["", f"기준점 {landmarks['count']}개의 평균 위치 오차는 {landmarks['base_mean_px']:.2f} → "
                 f"{landmarks['refined_mean_px']:.2f} px, 최대 오차는 {landmarks['base_max_px']:.2f} → "
                 f"{landmarks['refined_max_px']:.2f} px이다. 각 마스크에서 부품 경계 상자의 중심을 비교했다.",
                 "", f"| 시점 | 기준점 | 초안(px) | {stage}(px) | 오차 변화(px) |", "|---|---|---:|---:|---:|"]
        for p in landmarks["points"]:
            name = " ".join(p["name"].splitlines()).replace("|", "&#124;")
            text.append(f"| {labels[p['view']]} | {name} | {p['base_error_px']:.2f} | "
                        f"{p['refined_error_px']:.2f} | {p['delta_px']:+.2f} |")
    return text


def decide(args, valid, evidence_data):
    if args.choose == "auto":
        if not any(s in valid for s in ("refined", "retry")):
            raise ValueError("자동 채택에는 보강본이 필요합니다. 초안만 복구하려면 --choose base를 사용하세요.")
        a = read(args.assessment or (args.job / "assessment.json"))
        if not isinstance(a, dict) or a.get("evidence") != evidence_data["evidence"]:
            raise ValueError("검수한 버전이 달라졌습니다. inspect 결과로 다시 검토하세요.")
        if a.get("decision") == "revise":
            raise ValueError(f"보강을 요청한 검수 결과입니다. {a.get('why', '')}")
        if a.get("decision") not in STAGES:
            raise ValueError("검수자가 지정한 단계가 올바르지 않습니다.")
        spec = read(args.job / "job.json")
        required = ROUTES[spec["route"]][-1]
        if a.get("reviewer") not in (required, "local"):
            raise ValueError(f"이 작업의 검수 담당은 {required}입니다. 직접 검수했다면 local로 표시하세요.")
        views = a.get("views")
        if (not isinstance(views, list) or len(views) != len(VIEWS)
                or not all(isinstance(v, str) for v in views) or set(views) != set(VIEWS)):
            raise ValueError("다섯 시점과 GLB 사선을 확인한 검수 결과가 필요합니다.")
        args.choose = a["decision"]
        args.why, args.visual, args.limits = a["why"], a["visual"], a["limits"]
        args.accept_warning = a.get("accept_warning") or args.accept_warning
        reviewer = a["reviewer"]
    else:
        reviewer = "manual"
    if args.choose not in valid:
        raise ValueError(f"검증된 후보를 선택하세요  {sorted(valid)}")
    if not all(isinstance(x, str) and x.strip() for x in (args.why, args.visual, args.limits)):
        raise ValueError("채택 근거, 시각적 검토 결과, 확인 한계를 기록하세요.")
    warnings = list(valid[args.choose][2]["warnings"])
    silhouette = evidence_data["candidates"][args.choose].get("silhouette")
    if silhouette:
        warnings.extend(silhouette["warnings"])
        if silhouette["delta"] < -0.01:
            warnings.append("평균 실루엣 IoU가 초안보다 1%p 넘게 감소했습니다.")
    if warnings and not (isinstance(args.accept_warning, str) and args.accept_warning.strip()):
        raise ValueError("경고 수용 사유가 필요합니다  " + " / ".join(warnings))
    return reviewer, warnings


def comparison_root(stage, valid):
    """A base verdict still shows its latest valid refinement for comparison."""
    if stage != "base":
        return valid[stage][0]
    return next((valid[s][0] for s in ("retry", "refined") if s in valid), None)


def selection(job, *, legacy_stage=None, prepared=None, delivery_hashes=None):
    """Verify the reviewed revision once for both registration and optimization."""
    final = prepared or job / "final"
    record = final / "selection.json"
    valid, skipped = collect(job)
    fingerprint = None
    if record.is_file():
        record_hash = digest(record)
        choice = read(record)
        if not isinstance(choice, dict) or not isinstance(choice.get("evidence"), dict):
            raise ValueError("채택 기록 형식이 잘못되었습니다.")
        stage = choice["stage"]
        if legacy_stage and legacy_stage != stage:
            raise ValueError("최종 채택한 단계만 등록할 수 있습니다.")
        fingerprint = evidence(job, valid, skipped)["evidence"]
        if choice["evidence"].get("evidence") != fingerprint:
            raise ValueError("채택 이후 작업 또는 검증 기록이 변경됐습니다.")
        if delivery_hashes is not None:
            delivery_hashes["selection.json"] = record_hash
    elif legacy_stage and "reviewer" not in read(job / "job.json"):
        stage = legacy_stage
    else:
        raise ValueError("채택 기록이 없습니다. 이전 형식의 작업은 --stage로 채택 단계를 지정하세요.")
    if stage not in valid:
        raise ValueError(f"검증된 채택 단계가 없습니다  {stage}")
    files = delivery_sources(valid[stage][0])
    comparison = comparison_root(stage, valid)
    for name in ("compare.html", "silhouette.json"):
        if comparison and (comparison / name).is_file() and (record.is_file() or (final / name).exists()):
            files[name] = comparison / name
    for name in ("anchors.json", "anchor-pair.json", "compare.html", "silhouette.json"):
        if name not in files and (final / name).exists():
            raise ValueError(f"검수 기록에 없는 {name}이 최종 폴더에 있습니다.")
    for name, src in files.items():
        expected = digest(src)
        if digest(final / name) != expected:
            raise ValueError(f"채택 단계와 최종 파일이 다릅니다  {name}")
        if delivery_hashes is not None:
            delivery_hashes[name] = expected
    return stage, valid, fingerprint
