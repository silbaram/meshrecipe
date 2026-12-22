"""Compare material factors by exact name without editing assets."""
from collections import Counter, defaultdict
from html import escape
import json
import math
from pathlib import Path

import material_check
from records import digest, read, staged_output, write


def arguments(commands):
    p = commands.add_parser("compare-materials", help="여러 audit.json 또는 정적 GLB에서 같은 이름의 재질 대조")
    p.add_argument("--input", type=Path, nargs="+", required=True, help="두 개 이상의 검사 기록 또는 GLB")
    scope = p.add_mutually_exclusive_group()
    scope.add_argument("--name", action="append", help="대조할 재질 이름, 반복 가능")
    scope.add_argument("--all-used", action="store_true", help="한 입력에만 쓰인 재질까지 모두 표시")
    p.add_argument("--out", type=Path, help="HTML과 JSON을 함께 저장할 새 폴더")


def _source(path):
    if path.suffix.lower() == ".glb":
        data = material_check.wire(path)
        return data["values"], data["bindings"], data
    audit = read(path, unique=True)
    if not isinstance(audit, dict) or audit.get("roundtrip", {}).get("passed") is not True:
        raise ValueError(f"재입력 검증을 통과한 audit.json을 지정하세요  {path}")
    material_check.require(audit)
    materials = audit["materials"]
    return materials["glb"], materials["source"]["bindings"], materials


def _vector(values, count):
    if not isinstance(values, list) or len(values) != count or not all(
            type(v) in (int, float) and math.isfinite(v) for v in values):
        raise ValueError("유효한 선형 색상 벡터가 필요합니다.")
    return values


def _factor(row, key):
    value = row[key]
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError(f"재질의 {key} 값은 0에서 1 사이의 숫자여야 합니다.")
    return value


def _labels(paths):
    # Include only as many parent directories as are needed to tell versions apart.
    keys = [p.parent if p.stem in ("audit", "model") else p.with_suffix("") for p in paths]
    counts = Counter(keys)
    keys = [k if counts[k] == 1 else path for k, path in zip(keys, paths)]
    labels = [k.name for k in keys]
    for depth in range(2, max(len(k.parts) for k in keys) + 1):
        repeated = {label for label, n in Counter(labels).items() if n > 1}
        if not repeated:
            break
        labels = ["/".join(k.parts[-depth:]) if label in repeated else label
                  for k, label in zip(keys, labels)]
    return labels


def _differs(samples, field):
    """Compare extrema per channel so the tolerance is independent of input order."""
    if field == "rgba":
        # The usual numeric tolerance must not hide a change across the same mask threshold.
        coverage = {}
        for sample in samples:
            cutoff = sample["alpha_cutoff"]
            if cutoff is not None:
                visible = sample["rgba"][3] >= cutoff
                if coverage.setdefault(cutoff, visible) != visible:
                    return True
    values = [sample[field] for sample in samples]
    channels = zip(*values) if isinstance(values[0], list) else (values,)
    return any(not material_check.equal(min(channel), max(channel)) for channel in channels)


def compare(inputs, names=None, *, all_used=False):
    if all_used and names:
        raise ValueError("--all-used와 --name 중 하나만 지정하세요.")
    paths = [p.resolve(strict=True) for p in inputs]
    if len(set(paths)) != len(paths) or len(paths) < 2:
        raise ValueError("서로 다른 파일을 두 개 이상 지정하세요.")
    models, rows = [], defaultdict(list)
    for index, (path, label) in enumerate(zip(paths, _labels(paths))):
        sha = digest(path)
        try:
            values, bindings, metadata = _source(path)
        except (KeyError, AttributeError, IndexError, TypeError, OverflowError) as err:
            raise ValueError(f"재질 또는 부품 기록 형식 오류  {path}") from err
        if digest(path) != sha:
            raise ValueError(f"비교 중 파일이 변경되었습니다  {path}")
        models.append(dict(label=label, source=str(path), sha256=sha))
        parts = defaultdict(list)
        for part, assigned in bindings.items():
            for name, triangles in assigned.items():
                if name and triangles > 0:
                    parts[name].append(part)
        for name in sorted(parts):
            if names and name not in names:
                continue
            row = values[name]
            rows[name].append(dict(model=index, parts=sorted(parts[name]), rgba=_vector(row["rgba"], 4),
                                   roughness=_factor(row, "roughness"), metallic=_factor(row, "metallic"),
                                   transmission=_factor(row, "transmission"), alpha_mode=metadata["alpha_modes"][name],
                                   alpha_cutoff=metadata.get("alpha_cutoffs", {}).get(name),
                                   emission=_vector(row["emission"], 3),
                                   explicit_emission=metadata.get("emission_presence", {}).get(name)))
    missing = set(names or []) - rows.keys()
    if missing:
        raise ValueError(f"입력에서 찾을 수 없는 재질  {sorted(missing)}")
    materials = {}
    for name, samples in sorted(rows.items()):
        if len(samples) < 2 and not (names or all_used):
            continue
        changed = [k for k in ("rgba", "emission", "roughness", "metallic", "transmission") if _differs(samples, k)]
        # Even a tiny cutoff change can flip a MASK fragment from visible to discarded.
        for key in ("explicit_emission", "alpha_mode", "alpha_cutoff"):
            if len({s[key] for s in samples if s[key] is not None}) > 1:
                changed.append(key)
        materials[name] = dict(differences=changed, samples=samples)
    report = dict(schema=1, color_space="linear", models=models, materials=materials)
    if all_used:
        report["summary"] = dict(used_materials=len(materials),
                                 single_input_materials=sum(len(samples) == 1 for samples in rows.values()))
    return report


def html(report):
    def vec(v):
        return " · ".join(f"{x:.6g}" for x in v)

    def cell(s):
        if not s:
            return "<td>해당 재질 없음</td>"
        explicit = {None: " (필드 기록 없음)", True: " (명시)", False: " (생략)"}[s["explicit_emission"]]
        alpha = s["alpha_mode"]
        if alpha == "MASK":
            cutoff = s["alpha_cutoff"]
            alpha += " (임곗값 기록 없음)" if cutoff is None else f" (임곗값 {cutoff})"
        return (f'<td>RGBA &nbsp;{vec(s["rgba"])}<br>발광 &nbsp;{vec(s["emission"])}{explicit}'
                f'<br>거칠기 {s["roughness"]:.6g} · 금속성 {s["metallic"]:.6g}'
                f'<br>알파 {alpha} · 투과율 {s["transmission"]:.6g}'
                f'<p>{escape(", ".join(s["parts"]))}</p></td>')

    header = "".join(f'<th>{i+1} · {escape(m["label"])}</th>' for i, m in enumerate(report["models"]))
    fields = dict(rgba="기본색", emission="발광", explicit_emission="발광 필드", roughness="거칠기", metallic="금속성",
                  alpha_mode="알파 모드", alpha_cutoff="알파 임곗값", transmission="투과율")
    lines = []
    for name, values in report["materials"].items():
        cells = {s["model"]: s for s in values["samples"]}
        diff = " · ".join(fields[k] for k in values["differences"])
        flag = f'<strong>{diff} 차이</strong>' if diff else ("비교한 항목 일치" if len(cells) > 1 else "단일 모델")
        body = "".join(cell(cells.get(i)) for i in range(len(report["models"])))
        lines.append(f"<tr><th>{escape(name)}<br>{flag}</th>{body}</tr>")
    content = ("<table><thead><tr><th>재질</th>" + header + "</tr></thead><tbody>" + "".join(lines)
               + "</tbody></table>") if lines else "<p>공통 재질명이 없습니다.</p>"
    if summary := report.get("summary"):
        content = (f'<p>사용 재질 {summary["used_materials"]}개 · 한 파일에서만 사용 '
                   f'{summary["single_input_materials"]}개</p>') + content
    return """<!doctype html><html lang="ko"><meta charset="utf-8"><title>MeshRecipe · 재질 대조</title>
<style>body{margin:3em;color:#17323b;background:#f5f7fa;font:15px/1.7 system-ui}
table{border-collapse:collapse;background:white}td,th{padding:16px;border:1px solid #ccd7dd;vertical-align:top}
th{text-align:left;background:#e7eff0}td{min-width:18em;font-variant-numeric:tabular-nums}
strong{color:#94400c}p{color:#45606d;overflow-wrap:anywhere}</style>
<h1>모델별 재질 대조</h1><p>선형 RGBA, 발광색 × 강도, 거칠기, 금속성, 알파 모드와 투과율을 표시합니다. 기록이 없는 항목은 비교에서 제외합니다. 텍스처 픽셀과 게임 셰이더는 별도로 확인하세요.</p>
""" + content + "</html>"


def run(args):
    report = compare(args.input, args.name, all_used=getattr(args, "all_used", False))
    if args.out:
        with staged_output(args.out, ".materials-compare-") as stage:
            write(stage / "materials.json", report)
            (stage / "index.html").write_text(html(report), encoding="utf-8")
        print(args.out / "index.html")
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
