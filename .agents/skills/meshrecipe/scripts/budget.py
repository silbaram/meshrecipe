"""Optional triangle ceilings for verified MeshRecipe selections."""
import argparse
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import quality_gate
import glb_stats
import material_check
import targets
from records import SCRIPTS, VIEWS, checked_spec, copy, digest, file_in, read, verify, verify_review_hashes, write
import silhouette


def parse(value):
    if value == "auto":
        return value
    if len(value) > 19 or not value.isascii() or not value.isdecimal() or not 0 < int(value) <= 2**63 - 1:
        raise argparse.ArgumentTypeError("삼각형 예산은 양의 정수 또는 auto입니다.")
    return int(value)


def plan(audit, request, purpose=None):
    locked = set((audit.get("locks") or {}).get("names", []))
    contacts = {row[key] for row in audit.get("contacts", []) for key in ("a", "b")}
    keep = locked | contacts
    rows = {m["name"]: m["triangles"] for m in audit["source"]["meshes"]}
    # Locks can also cover hidden cutters that are absent from the visible GLB.
    if contacts - rows.keys() or (locked - rows.keys() and not (audit.get("locks") or {}).get("passed")):
        raise ValueError("보존할 부품이 채택본에 없습니다.")
    fixed = sum(rows[k] for k in keep & rows.keys())
    total = audit["source"]["triangles"]
    if total != sum(rows.values()) or total < 1:
        raise ValueError("부품별 삼각형 집계가 다릅니다.")
    return dict(request=request, before_triangles=total, protected=sorted(keep),
                protected_triangles=fixed, frame=audit["frame"],
                **targets.limits(total, fixed, request, purpose))


def selected(job):
    spec = checked_spec(job)
    stage, valid, fingerprint = quality_gate.selection(job)
    root, _, audit = valid[stage]
    return spec, root, audit, fingerprint


def _check_plan(record, expected, goals):
    keys = ("request", "purpose", "priority", "before_triangles", "protected", "protected_triangles",
            "source_sha256", "evidence")
    if (any(record.get(k) != expected[k] for k in keys)
            or (record.get("target_percent"), record.get("budget")) not in goals):
        raise ValueError("경량화 기록과 현재 채택본 또는 예산이 다릅니다.")


def _cache_folder(job, expected):
    """Leave interrupted Blender runs intact. Never skip a completed or altered receipt."""
    request, purpose = expected["request"], expected["purpose"]
    schedule = list(reduction_steps(expected))
    key = targets.folder_name(request, purpose)
    attempt = 0
    while True:
        folder = job / "optimized" / (f"{key}-retry-{attempt}" if attempt else key)
        receipt = folder / "result.json"
        if folder.resolve() != folder or receipt.resolve() != receipt:
            raise ValueError("경량본 폴더 또는 검증 기록이 다른 위치를 가리킵니다.")
        if not folder.exists():
            return folder
        legacy = receipt.exists()
        if legacy:
            old = read(receipt)
            # A pre-retry rejection cannot serve as a cache hit. Preserve its evidence
            # and run the full policy once in a sibling. Never retry a changed receipt.
            if not (request == "auto" and purpose in targets.PRESETS and "attempts" not in old
                    and old.get("published") is False and old.get("status") in {"rejected", "over_budget", "unchanged"}):
                return folder
            verify(folder, old["hashes"])
            if "trial/plan.json" not in old["hashes"]:
                raise ValueError("이전 경량화 실패 기록에 계획이 없습니다.")
            _check_plan(old, expected, schedule[:1])
        plan_file = folder / "trial/plan.json"
        if (plan_file.resolve() != plan_file or not plan_file.is_file()
                or any((folder / filename).exists() for filename in ("model.blend", "model.glb"))):
            raise ValueError(f"경량화 기록이 없는 폴더입니다. 기존 파일을 확인하세요  {folder}")
        _check_plan(read(plan_file), expected, schedule[:1] if legacy else schedule)
        attempt += 1


def for_texture(job, request, purpose, blender_exe, invoke):
    """Only reuse a verified derivative of this exact selection. Never weaken a failed cap."""
    _, picked, audit, evidence = selected(job)
    expected = plan(audit, request, purpose)
    original = digest(picked / "model.blend")
    expected.update(source_sha256=original, evidence=evidence)
    folder = _cache_folder(job, expected)
    if not folder.exists() and not optimize(job, request, folder, blender_exe, invoke, purpose):
        raise SystemExit(3)
    result = read(folder / "result.json")
    schedule = list(reduction_steps(expected))
    _check_plan(result, expected, schedule[:1])
    before = expected["before_triangles"]
    summary = dict(request=request, purpose=purpose, budget=expected["budget"], before=before,
                   folder=folder.relative_to(job).as_posix(),
                   after=result["after_triangles"], status=result["status"], original_sha256=original)
    attempts = result.get("attempts", [])
    if (not isinstance(attempts, list) or len(attempts) > len(schedule)
            or ("attempts" in result and result["published"] and not attempts)
            or any(not isinstance(a, dict) or (a.get("percent"), a.get("budget")) != schedule[i]
                   for i, a in enumerate(attempts))
            or any(a.get("status") not in {"unchanged", "over_budget", "rejected"} for a in attempts[:-1])
            or attempts and (attempts[-1].get("status") != result["status"]
                             or attempts[-1].get("triangles") != summary["after"])):
        raise ValueError("감축 시도 기록과 최종 결과가 다릅니다.")
    # A pre-retry success has no attempts array and exactly one original plan.
    plans = [f"rejected-{row['percent']}/trial/plan.json" for row in attempts[:-1]] + ["trial/plan.json"]
    for i, key in enumerate(plans):
        if key not in result["hashes"]:
            raise ValueError("감축 계획의 검증 해시가 없습니다.")
        _check_plan(read(file_in(folder, key)), expected, schedule[i:i+1])
    if attempts:
        summary["attempts"] = attempts
    if (result["status"] == "already_within" and result["published"] is False
            and summary["after"] == before <= expected["budget"]):
        verify(folder, {"trial/plan.json": result["hashes"]["trial/plan.json"]})
        return job / "final/model.blend", original, summary
    if result["published"] is not True or result["status"] not in {"met", "within_range"}:
        raise ValueError(f"발행한 경량본이 없습니다. {folder / 'report.md'} 확인 후 새 경로로 재시도하세요.")
    required = {"model.blend", "model.glb", "review/model.glb", "trial/model.blend",
                "review/audit.json", "trial/plan.json", "trial/changes.json"}
    hashes = result["hashes"]
    if (not required.issubset(hashes) or hashes["trial/model.blend"] != hashes["model.blend"]
            or hashes["review/model.glb"] != hashes["model.glb"]):
        raise ValueError("경량본과 검증한 모델의 해시가 다르거나 누락됐습니다.")
    verify(folder, result["hashes"])
    reduced = read(folder / "review/audit.json")
    verify_review_hashes(reduced, hashes)
    validate(audit, reduced, expected, read(folder / "trial/changes.json"))
    after = reduced["source"]["triangles"]
    status, _ = verdict(expected, after, glb_stats.measure(picked / "review/model.glb"),
                        glb_stats.measure(folder / "model.glb"))
    if (not reduced["roundtrip"]["passed"] or not 0 < after < before or after != summary["after"]
            or status != result["status"] or (folder / "model.blend").resolve() != folder / "model.blend"):
        raise ValueError("경량본 검증 또는 예산 불일치")
    return folder / "model.blend", result["hashes"]["model.blend"], summary


def validate(original, new, config, changes):
    """Round-trip equality alone cannot tell whether simplification lost geometry."""
    before, after = original["source"], new["source"]
    if "source_materials" in changes or "materials" in original or "materials" in new:
        material_check.require(new)
        source_materials = changes.get("source_materials")
        if source_materials is None:
            raise ValueError("원본 재질 검사 누락")
        if "materials" in original:
            material_check.require(original)
            if material_check.differences(original["materials"]["source"], source_materials):
                raise ValueError("채택본 재질 검증 기록이 다릅니다.")
        errors = material_check.differences(source_materials, new["materials"]["source"], reduced=True)
        if errors:
            raise ValueError(f"경량화 전후 재질 변경  {errors[:3]}")
    rt = new["roundtrip"]
    if (not rt["passed"] or rt["geometry_checked_parts"] != before["objects"]
            or rt["triangle_delta"] != 0 or new["clipping_risk"] or new["frame"] != config["frame"]):
        raise ValueError("GLB 형상, 카메라 또는 부품 수 불일치")
    locks = new.get("locks") or {}
    expected_locks = sorted(set(config["protected"]) | set(changes.get("kept", [])))
    if expected_locks and (not locks.get("passed") or locks["names"] != expected_locks):
        raise ValueError("보호 부품 불일치")
    if any(row["status"] != "near" for row in new["contacts"]):
        raise ValueError("접합부 간격 검증 실패")

    def pairs(audit):
        return [(r["a"], r["b"], r["tolerance"]) for r in audit.get("contacts", [])]

    if pairs(new) != pairs(original):
        raise ValueError("접합부 검사 누락")
    a = {m["name"]: m for m in before["meshes"]}
    b = {m["name"]: m for m in after["meshes"]}
    edits = {row["name"]: row for row in changes["changed"]}
    if (len(b) != after["objects"] or len(a) != before["objects"]
            or len(b) != len(after["meshes"]) or len(a) != len(before["meshes"])
            or sum(m["triangles"] for m in b.values()) != after["triangles"]):
        raise ValueError("부품 중복 또는 집계 오류")
    if (a.keys() != b.keys() or set(edits) - a.keys() or len(edits) != len(changes["changed"])
            or set(edits).intersection(expected_locks)
            or any(row["before"] != a[name]["triangles"] or not 0 < row["after"] < row["before"]
                   for name, row in edits.items())):
        raise ValueError("부품 이름 또는 변경 범위 불일치")
    if not 0 < after["triangles"] < before["triangles"]:
        raise ValueError("감축 효과가 없습니다.")
    for name, old in a.items():
        row = b[name]
        expected = edits[name]["after"] if name in edits else old["triangles"]
        if row["triangles"] != expected or row["triangles"] > old["triangles"]:
            raise ValueError(f"예상하지 못한 삼각형 수 변경  {name}")
        if any(row[k] for k in ("non_manifold_edges", "boundary_edges", "degenerate_triangles")):
            raise ValueError(f"열린 경계, 비다양체 또는 퇴화 삼각형  {name}")
        error = max(abs(x-y) for k in ("min","max") for x,y in zip(old["bounds"][k],row["bounds"][k]))
        limit = min(1.25 * changes["pixel_size"], .012 * math.dist(old["bounds"]["min"], old["bounds"]["max"]))
        if error > limit:
            raise ValueError(f"부품 경계 허용치 초과  {name}")


def measure(work, review):
    scores = {}
    for view in VIEWS[:-1]:
        a, b = (silhouette.load_mask(p / (view + ".png"), "alpha") for p in (work / "baseline", review))
        if (a.w, a.h) != (b.w, b.h):
            raise ValueError("렌더 크기가 다릅니다.")
        scores[view] = silhouette.iou(a.pixels, b)
    return scores


def stage_info(audit, spec, glb):
    """Show modelers the current cost and protected floor while they can still revise."""
    config = plan(audit, spec["tri_budget"], spec.get("purpose"))
    blocked = set(config["protected"])
    editable = [(m["triangles"], m["name"]) for m in audit["source"]["meshes"]
                if m["name"] not in blocked]
    return dict(purpose=config["purpose"], priority=config["priority"], glb=glb_stats.measure(glb),
                texture_limit=spec.get("optimization", {}).get("texture_limit"),
                triangles=config["before_triangles"], protected=config["protected_triangles"],
                target=config["budget"], largest_editable=sorted(editable, reverse=True)[:5])


def verdict(config, after, original, reduced):
    """The explicit numeric ceiling is strict. Preset bands are advisory targets."""
    saved = config["before_triangles"] - after
    preset = config["priority"] == "purpose"
    if preset and saved > config["max_save"]:
        return "rejected", "용도별 최대 감축률을 넘어 원본을 유지합니다."
    if after > config["budget"] and (not preset or saved < config["min_save"]):
        return "over_budget", "검증된 후보가 목표에 미달해 원본을 유지합니다."
    if config["priority"] != "absolute" and (
            reduced["vertices"] > original["vertices"] or reduced["bytes"] > original["bytes"]):
        return "rejected", "GLB 정점 수 또는 용량이 증가해 자동 경량본을 발행하지 않습니다."
    if after > config["budget"]:
        return "within_range", "중앙 목표에 못 미쳤지만 용도별 허용 범위와 형상 검사를 통과했습니다."
    return "met", "예산과 형상 검사를 통과한 별도 경량본을 저장했습니다."


def reduction_steps(info):
    """A preset permits softer targets within its range. Explicit ceilings never move."""
    yield info.get("target_percent"), info["budget"]
    if info["priority"] != "purpose":
        return
    before = info["before_triangles"]
    adjustable = before - info["protected_triangles"]
    last = info["budget"]
    for percent in range(info["target_percent"] - 5, max(0, info["range_percent"][0] - 1), -5):
        goal = before - max(info["min_save"], adjustable * percent // 100)
        if last < goal < before:
            yield percent, goal
            last = goal


def _archive(work, review, percent):
    """Leave the root plan readable even if Windows interrupts a move."""
    folder = work.parent / f"rejected-{percent}"
    if any(p.resolve() != p for p in (work, review, work / "plan.json")):
        raise ValueError("경량화 후보 폴더 경로가 바뀌었습니다.")
    folder.mkdir()
    copy(work / "plan.json", folder / "trial/plan.json")
    for path in list(work.iterdir()):
        if path.name != "plan.json":
            path.rename(folder / "trial" / path.name)
    if review.exists():
        review.rename(folder / "review")
        path = folder / "review/audit.json"
        if path.is_file() and path.resolve() == path:
            audit = read(path)
            if "blend" in audit:
                audit["blend"] = str(folder / "trial/model.blend")
                write(path, audit, replace=True)


def output_folder(job, spec, destination):
    folder = destination.resolve()
    if spec.get("library") and folder.is_relative_to(Path(spec["library"]).resolve()):
        raise ValueError("원본 라이브러리 밖의 출력 경로를 선택하세요.")
    if folder.is_relative_to(job) and not folder.is_relative_to(job / "optimized"):
        raise ValueError("작업 내부 출력은 optimized 아래에만 저장합니다.")
    return folder


def optimize(job, request, out, blender_exe, invoke, purpose=None):
    """Never modify final, its source stages, or the library. Publish the receipt last."""
    spec, picked, original, evidence = selected(job)
    info = plan(original, request, purpose)
    if purpose and purpose == spec.get("purpose"):
        info["texture_limit"] = targets.texture_limit(purpose, spec.get("optimization", {}).get("texture_limit"))
    folder = output_folder(job, spec, out or job / "optimized" / targets.folder_name(request, purpose))
    if (info["protected_triangles"] < info["budget"] < info["before_triangles"]
            and ("{" in str(folder) or "}" in str(folder))):
        raise ValueError("Blender 렌더 경로에 중괄호를 사용할 수 없습니다. --out으로 새 폴더를 지정하세요.")
    if out is None and not folder.is_relative_to(job / "optimized"):
        raise ValueError("기본 경량본 경로가 작업 폴더 밖을 가리킵니다.")
    folder.mkdir(exist_ok=False, parents=True)
    work = folder / "trial"
    work.mkdir()
    info.update(source_sha256=digest(picked / "model.blend"), evidence=evidence)
    write(work / "plan.json", info)
    before, budget = info["before_triangles"], info["budget"]
    outcome = dict(info, after_triangles=before, silhouette_iou={}, attempts=[])

    def complete(status, message):
        outcome.update(status=status, reason=message)
        after = outcome["after_triangles"]
        emitted = status in {"met", "within_range"}
        outcome["published"] = emitted
        editable = before - info["protected_triangles"]
        pct = (before - after) / editable if editable else 0
        outcome["adjustable_reduction"] = pct
        outcome["total_reduction"] = 1 - after / before
        name = "경량본" if emitted else "미채택 후보" if after != before else "원본"
        report = [f"# 삼각형 예산 · {spec.get('title', job.name)}", "", message, ""]
        if purpose:
            report += [f"사용 목적  {info['label']} · {purpose}", ""]
        if info["priority"] == "purpose":
            lo, hi = info["range_percent"]
            report += [f"보호 부품 외 {info['target_percent']}% 감축 목표 · 허용 범위 {lo}~{hi}%"]
        elif info["priority"] == "absolute":
            report += [f"사용자 지정 상한 {budget:,}개를 우선 적용했습니다."]
        elif info["priority"] == "prop":
            report += ["원래 형상을 유지합니다. 2만 개 이상은 제작 참고치입니다." if purpose == "hero"
                       else f"소품 한 개당 총 삼각형 상한 {budget:,}개"]
        else:
            report += ["기본 자동 모드 · 보호 부품 외 30% 감축 목표"]
        report += ["", f"목표 {budget:,}개 · 보호 {info['protected_triangles']:,}개 · 보호 외 {editable:,}개",
                   "", f"채택본 {before:,} → {name} {after:,}개 (전체 {1-after/before:.2%} 감축, 보호 외 {pct:.2%})",
                   "", "원본과 라이브러리는 유지했습니다. 수치는 정적 메시 기준입니다."]
        if len(outcome["attempts"]) > 1:
            report += ["", "## 감축률 재시도", ""]
            for row in outcome["attempts"]:
                report.append(f"- 목표 {row['percent']}% · 후보 {row['triangles']:,}개 · {row['status']} · {row['reason']}")
        if "after_glb" in outcome:
            a, b = outcome["before_glb"], outcome["after_glb"]
            report += ["", "| GLB | 채택본 | " + name + " | 변화율 |", "| --- | ---: | ---: | ---: |"]
            notes = []
            for k, label in (("vertices", "저장 정점"), ("bytes", "용량 (바이트)"), ("primitives", "프리미티브")):
                report.append(f"| {label} | {a[k]:,} | {b[k]:,} | {b[k]/a[k]-1:+.2%} |")
                if b[k] > a[k]:
                    notes.append(f"{label} 증가")
            outcome["cost_warnings"] = notes
            report += ["", "저장 정점은 중복 참조를 한 번만 센 POSITION 항목입니다. 실제 게임 성능은 측정하지 않았습니다."]
            if notes:
                report += ["", "주의 · " + " · ".join(notes)]
        if "material_review" in outcome:
            report += ["", "경량 후보의 단색 재질·투명도  " + outcome["material_review"]]
        if outcome["silhouette_iou"]:
            report += ["", "## 채택본 대비 외곽 일치도", ""]
            report += [f"- {v}  {s:.3%}" for v,s in outcome["silhouette_iou"].items()]
        if (folder / "compare.html").is_file():
            report += ["", "[6시점 비교](compare.html) · [검증 기록](review/audit.json)"]
        (folder / "report.md").write_text("\n".join(report)+"\n", encoding="utf-8")
        hashes = {p.relative_to(folder).as_posix(): digest(p) for p in folder.rglob("*")
                  if p.is_file() and p.suffix not in {".log", ".blend1"}}
        if emitted:
            # The comparison can take time. Only promote the exact files Blender reviewed.
            if hashes["review/audit.json"] != review_sha:
                raise ValueError("경량 후보의 검수 기록이 변경되었습니다.")
            hashes["model.blend"] = hashes["trial/model.blend"]
            hashes["model.glb"] = hashes["review/model.glb"]
            verify_review_hashes(read(review / "audit.json"), hashes)
            for source in (work / "model.blend", review / "model.glb"):
                if copy(source, folder / source.name) != hashes[source.name]:
                    raise ValueError(f"경량본 복사 중 파일이 변경되었습니다. {source.name}")
        outcome["hashes"] = hashes
        write(folder / "result.json", outcome)
        print(f"{status}  {before:,} → {after:,} / {budget:,}  {message}\n{folder}")
        return status in {"already_within", "met", "within_range"}

    if request == "auto" and info["priority"] != "prop" and budget >= before:
        return complete("unchanged", "보존 대상 외에 줄일 수 있는 삼각형이 없습니다.")
    if before <= budget:
        return complete("already_within", "기존 채택본이 예산 안에 있어 그대로 사용합니다.")
    if info["protected_triangles"] >= budget:
        return complete("unchanged", "보호 부품만으로 예산을 채워 원본을 유지합니다.")
    exe = blender_exe()
    review = folder / "review"
    for percent, goal in reduction_steps(info):
        if outcome["attempts"]:
            previous = outcome["attempts"][-1]["percent"]
            _archive(work, review, previous)
            trial = dict(info, budget=goal, target_percent=percent)
            # Don't immediately accept the same coarse bevel that failed QA.
            # Leave the preset band intact when judging the new result.
            for row in outcome["attempts"]:
                if row["status"] == "rejected" and row["triangles"] < goal:
                    trial["max_save"] = min(trial["max_save"], before - row["triangles"] - 1)
            write(work / "plan.json", trial, replace=True)
            print(f"감축 재시도  {previous}% → {percent}% · 원본에서 다시 계산")
        metrics = dict(after_triangles=before, silhouette_iou={})
        status, message = _candidate(picked, original, info, work, review, exe, invoke, metrics)
        _, current, _, fingerprint = selected(job)
        if current != picked or fingerprint != evidence or digest(picked / "model.blend") != info["source_sha256"]:
            raise ValueError("경량화 도중 원본 검증 기록이 변경됐습니다.")
        outcome["attempts"].append(dict(percent=percent, budget=goal, status=status,
                                        triangles=metrics["after_triangles"], reason=message))
        if status in {"met", "within_range"}:
            break
    outcome.update(metrics)
    if "after_glb" not in outcome or status == "rejected":
        return complete(status, message)
    review_sha = digest(review / "audit.json")
    # Both comparisons use the same alpha background, even for RGB-only jobs.
    baseline = work / "baseline"
    copy(picked / "review/roundtrip.png", baseline / "roundtrip.png")
    if "image_sha256" in original:
        # The five alpha views are new. Only the round-trip image comes from the selection.
        images = read(work / "changes.json")["baseline_image_sha256"]
        images["roundtrip.png"] = original["image_sha256"]["roundtrip.png"]
        write(baseline / "audit.json", dict(original, image_sha256=images, alpha=True))
    else:
        copy(picked / "review/audit.json", baseline / "audit.json")
    subprocess.run([sys.executable, "-B", str(SCRIPTS / "compare.py"),
                    "--base", str(baseline), "--refined", str(review),
                    "--reference", str(job / spec["reference"]), "--labels", "채택본", "경량 후보",
                    "--out", str(folder / "compare.html")], check=True)
    return complete(status, message)


def _candidate(picked, original, info, work, review, exe, invoke, outcome):
    """Start each trial from the selection. Evaluate using the original limits."""
    with TemporaryDirectory(dir=work) as scratch:
        src = Path(scratch) / "source.blend"
        copy(picked / "model.blend", src)
        invoke(exe, SCRIPTS / "lighten.py", ["--source", src, "--work", work], work, work / "build.log")
        if digest(src) != info["source_sha256"]:
            raise ValueError("경량화 입력 사본이 변경됐습니다.")
    changes = read(work / "changes.json")
    if not changes["changed"]:
        return "unchanged", "표면 오차 기준 안에서 줄일 수 있는 부품이 없습니다."
    args = ["--blend", work / "model.blend", "--out", review, "--alpha",
            "--frame", picked / "review/frame.json"]
    keep = sorted(set(info["protected"]) | set(changes["kept"]))
    if keep:
        write(work / "locks.json", keep)
        args += ["--baseline", picked / "model.blend", "--locks", work / "locks.json"]
    if (picked / "contacts.json").exists():
        args += ["--contacts", picked / "contacts.json"]
    try:
        invoke(exe, SCRIPTS / "review.py", args, work, work / "review.log")
    except ValueError:
        if not (review / "audit.json").is_file():
            raise
        failed = read(review / "audit.json")
        if "source" in failed:
            outcome["after_triangles"] = failed["source"]["triangles"]
        elif all("before" in row and "after" in row for row in changes["changed"]):
            outcome["after_triangles"] -= sum(row["before"] - row["after"] for row in changes["changed"])
        if (failed.get("materials") or {}).get("passed") is False:
            return "rejected", "GLB 재질·투명도 검사 실패"
        if any((failed.get(k) or {}).get("passed") is False for k in ("locks", "roundtrip")):
            return "rejected", "잠금 또는 GLB 재입력 검사 실패"
        raise
    audit = read(review / "audit.json")
    for side, file in (("before", picked / "review/model.glb"), ("after", review / "model.glb")):
        outcome[side + "_glb"] = glb_stats.measure(file)
        outcome[side + "_glb_bytes"] = outcome[side + "_glb"]["bytes"]
    outcome["after_triangles"] = audit["source"]["triangles"]
    try:
        material_check.require(audit)
        validate(original, audit, info, changes)
        outcome["material_review"] = material_check.summary(audit)
    except ValueError as exc:
        return "rejected", f"검사 실패로 원본을 유지합니다. {exc}"
    scores = measure(work, review)
    outcome["silhouette_iou"] = scores
    if min(scores.values()) < .995:
        return "rejected", "채택본 대비 시점별 외곽 일치도 99.5% 미달"
    return verdict(info, outcome["after_triangles"], outcome["before_glb"], outcome["after_glb"])
