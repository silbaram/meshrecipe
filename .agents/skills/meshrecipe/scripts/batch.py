"""Optional final game export. The separate parts remain the editable source."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import budget
import mesh_batch
from records import SCRIPTS, digest, read, require_unused, write


def merge_options(parser):
    parser.add_argument("--merge-static", metavar="JSON|all",
                        help="분리할 노드 이름 목록 파일 또는 모두 고정이면 all")
    parser.add_argument("--merge-by-prefix", action="store_true",
                        help="--merge-static과 함께 사용하면 첫 마침표 앞 이름이 같은 노드끼리만 병합")


def protected(option, job=None):
    """Keep entire named parts. Never interpret an empty or misspelled file as 'all'."""
    keep = set()
    if option != "all":
        names = read(Path(option))
        if (not isinstance(names, list) or not names
                or any(not isinstance(n, str) or not n.strip() for n in names)
                or len(set(names)) != len(names)):
            raise ValueError("분리할 GLB 노드 이름을 중복 없는 JSON 배열로 지정하세요.")
        keep.update(names)
    if job:
        _, _, audit, _ = budget.selected(job)
        visible = {m["name"] for m in audit["source"]["meshes"]}
        keep.update(visible.intersection(budget.plan(audit, "auto")["protected"]))
        if keep - visible:
            raise ValueError(f"채택본에 없는 분리 부품  {sorted(keep - visible)}")
    return keep


def publish(source, out, keep, blender_exe, invoke, *, expected_sha=None, by_prefix=False, groups=None):
    source = source.resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != ".glb":
        raise ValueError("병합할 정적 GLB 파일을 확인하세요.")
    out = out.absolute()
    require_unused(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    original = digest(source)
    if expected_sha is not None and original != expected_sha:
        raise ValueError("앞 단계에서 검증한 GLB와 병합 입력이 다릅니다.")
    with TemporaryDirectory(prefix=".batch-", dir=out.parent) as temp:
        stage = Path(temp) / "verified"
        stage.mkdir()
        target = stage / "model.glb"
        try:
            audit = mesh_batch.merge(source, target, keep, by_prefix=by_prefix, groups=groups)
        except mesh_batch.NoStaticPair as exc:
            print(json.dumps(dict(batch=None, status="skipped", source=str(source), reason=str(exc)),
                             ensure_ascii=False))
            return
        if digest(source) != original:
            raise ValueError("병합 도중 원본 GLB가 변경됐습니다.")
        merged = digest(target)
        check = stage / "roundtrip.json"
        args = ["--source", source, "--merged", target, "--out", check]
        if by_prefix:
            args.append("--by-prefix")
        invoke(blender_exe(), SCRIPTS / "batch_check.py", args, stage, stage / "check.log")
        rt = read(check)
        if by_prefix and any(rt[k].get("prefix_triangles") != audit[k]["prefix_triangles"]
                             for k in ("before", "after")):
            raise ValueError("접두사별 삼각형 수가 Blender 재입력 기록과 다릅니다.")
        if (not rt["passed"] or set(rt["kept"]) != set(audit["kept"]) or not keep.issubset(rt["kept"])
                or any(rt[k]["triangles"] != audit[k]["triangles"] or rt[k]["objects"] != audit[k]["meshes"]
                       for k in ("before", "after"))
                or digest(source) != original or digest(target) != merged):
            raise ValueError("병합 결과의 부품 또는 형상 검증 실패")
        audit.update(source_sha256=original, glb_sha256=merged, roundtrip=rt, passed=True)
        write(stage / "audit.json", audit)
        before, after = audit["before"], audit["after"]
        text = ["# 재질별 고정 메시 병합", "",
                f"독립 부품 {len(audit['kept']):,}개를 유지하고 고정 부품 {len(audit['merged']):,}개를 묶었습니다.",
                f"프리미티브 {before['primitives']:,} → {after['primitives']:,}개 · 삼각형 {after['triangles']:,}개",
                f"GLB {before['bytes']:,} → {after['bytes']:,} 바이트", "",
                "삼각형과 법선, UV, 재질, 내장 이미지 및 Blender 재입력을 확인했습니다.",
                "리깅이나 회전축 생성은 포함되지 않습니다. 실제 드로 콜은 엔진에서 확인하세요.", "",
                "[병합본](model.glb) · [분리 및 병합 목록](audit.json)"]
        if by_prefix:
            text.extend(["", "접두사별 삼각형 수를 병합 전후와 Blender 재입력에서 대조했습니다.",
                         "원본 노드와 결과 노드의 대응은 [audit.json](audit.json)의 `node_map`을 확인하세요."])
        (stage / "report.md").write_text("\n".join(text) + "\n", encoding="utf-8")
        require_unused(out)
        stage.rename(out)
    print(json.dumps(dict(batch=str(out), kept=len(audit["kept"]), before=before, after=after,
                          passed=True), ensure_ascii=False))
