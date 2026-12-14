"""Collect independent review evidence and bind each verdict to exact candidates."""
from hashlib import sha256
import json

import material_check
from records import STAGES, VIEWS, digest, read, result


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
            scores = read(path / "silhouette.json")
            row["silhouette"] = {k: scores[k] for k in ("base_iou", "refined_iou", "delta", "warnings")}
        summary[s] = row
    return dict(evidence=fingerprint, candidates=summary, excluded=skipped)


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
        required = "qa_high" if spec["route"] == "precision" else "qa_medium"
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


def selection(job, *, legacy_stage=None):
    """Verify the reviewed revision once for both registration and optimization."""
    final = job / "final"
    record = final / "selection.json"
    valid, skipped = collect(job)
    fingerprint = None
    if record.is_file():
        choice = read(record)
        if not isinstance(choice, dict) or not isinstance(choice.get("evidence"), dict):
            raise ValueError("채택 기록 형식이 잘못되었습니다.")
        stage = choice["stage"]
        if legacy_stage and legacy_stage != stage:
            raise ValueError("최종 채택한 단계만 등록할 수 있습니다.")
        fingerprint = evidence(job, valid, skipped)["evidence"]
        if choice["evidence"].get("evidence") != fingerprint:
            raise ValueError("채택 이후 작업 또는 검증 기록이 변경됐습니다.")
    elif legacy_stage and "reviewer" not in read(job / "job.json"):
        stage = legacy_stage
    else:
        raise ValueError("채택 기록이 없습니다. 이전 형식의 작업은 --stage로 채택 단계를 지정하세요.")
    if stage not in valid:
        raise ValueError(f"검증된 채택 단계가 없습니다  {stage}")
    root = valid[stage][0]
    for src in (root / "model.blend", *(root / "review" / n for n in
                                        ("model.glb", "audit.json", "angle.png"))):
        if digest(final / src.name) != digest(src):
            raise ValueError(f"채택 단계와 최종 파일이 다릅니다  {src.name}")
    return stage, valid, fingerprint
