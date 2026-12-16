"""Optional, fixed-sample detail inspection of a job's verified GLB candidates."""
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

SLOTS = {"depth": ("rim", "floor"), "fit": ("panel", "seat"), "curve": ("mesh",)}
LABELS = {"pass": "범위 내", "review": "재검토", "unresolved": "측정 불가"}
SIZE = 800


def arguments(commands):
    p = commands.add_parser("surface", help="고정 근접 시점과 광선으로 단계별 GLB의 홈·조립 여유·곡면 검수")
    p.add_argument("--job", type=Path, required=True)
    p.add_argument("--checks", type=Path, required=True, help="Blender 월드 mm 기준 검사 JSON")
    p.add_argument("--out", type=Path, required=True, help="새 검사 폴더")


def number(n):
    return type(n) in (float, int) and -1e30 < n < 1e30


def vector(p):
    return isinstance(p, list) and len(p) == 3 and all(number(v) for v in p)


def label(s):
    return isinstance(s, str) and bool(s.strip()) and s.isprintable()


def validate(plan):
    if not isinstance(plan, dict) or set(plan) != {"views", "checks"}:
        raise ValueError("views와 checks가 모두 필요합니다.")
    for section, rows in plan.items():
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"{section}에 한 항목 이상이 필요합니다.")
        names = set()
        for row in rows:
            if not isinstance(row, dict) or not label(row.get("name")) or row["name"] in names:
                raise ValueError(f"{section}의 각 항목에 중복 없는 이름을 지정하세요.")
            name = row["name"]
            names.add(name)
            if section == "views":
                if (set(row) != {"name", "center_mm", "eye", "span_mm"} or not vector(row["center_mm"])
                        or not vector(row["eye"]) or not any(row["eye"])
                        or not number(row["span_mm"]) or row["span_mm"] <= 0):
                    raise ValueError(f"{name} 근접 카메라 설정을 확인하세요.")
                continue
            kind = row.get("kind")
            if not isinstance(kind, str) or kind not in SLOTS:
                raise ValueError(f"{name}의 kind는 depth, fit, curve 중 하나입니다.")
            extra = {"max_step_deg", "min_turn_deg"} if kind == "curve" else {"range_mm"}
            if set(row) != {"name", "kind", "direction", "points_mm", *SLOTS[kind], *extra}:
                raise ValueError(f"{name} 검사 필드를 확인하세요.")
            if not all(label(row[key]) for key in SLOTS[kind]):
                raise ValueError(f"{name}에는 정확한 메시 이름이 필요합니다.")
            direction, pts = row["direction"], row["points_mm"]
            if (not vector(direction) or not any(direction) or not isinstance(pts, list)
                    or len(pts) < {"fit": 1, "depth": 2, "curve": 3}[kind]
                    or not all(vector(p) for p in pts) or len(set(map(tuple, pts))) != len(pts)):
                raise ValueError(f"{name}의 광선 방향, 시작 좌표와 표본 수를 확인하세요.")
            unit = [d / math.hypot(*direction) for d in direction]
            if any(abs(sum((v-w)*d for v, w, d in zip(pt, pts[0], unit))) > 1e-5 for pt in pts):
                raise ValueError(f"{name} 광선 시작점을 방향에 수직인 한 평면에 놓으세요.")
            if kind == "curve":
                if not all(number(row[k]) and 0 < row[k] <= 180 for k in extra):
                    raise ValueError(f"{name}의 각도는 0도 초과 180도 이하여야 합니다.")
            else:
                limits = row["range_mm"]
                if (not isinstance(limits, list) or len(limits) != 2 or not all(number(v) for v in limits)
                        or limits[0] > limits[1] or (kind == "fit" and row["panel"] == row["seat"])):
                    raise ValueError(f"{name}의 대상과 허용 범위를 확인하세요.")


def validate_rows(plan, rows, name):
    if not isinstance(rows, list) or len(rows) != len(plan["checks"]):
        raise ValueError(f"{name} 검사 파일 불일치")
    for spec, row in zip(plan["checks"], rows):
        count = len(spec["points_mm"]) - int(spec["kind"] != "fit")
        if (not isinstance(row, dict) or row.get("name") != spec["name"] or row.get("kind") != spec["kind"]
                or row.get("status") not in tuple(LABELS) or not isinstance(row.get("note"), str)
                or not isinstance(row.get("values"), list) or not all(number(v) for v in row["values"])
                or (row["status"] != "unresolved" and len(row["values"]) != count)):
            raise ValueError(f"{name} 검사 표본 누락 또는 오류  {spec['name']}")


def report(plan, results):
    text = ["# GLB 근접 형상 검수", "", "같은 월드 좌표에서 각 후보를 다시 불러와 측정했다. "
            "홈 깊이는 첫 점과 나머지 점의 차이, 조립 간격은 판 뒷면에서 받침까지의 거리다. "
            "음의 간격은 지정한 축에서의 겹침을 뜻한다. 곡면은 이웃한 표본 사이의 면 법선 각도를 기록했다.",
            "", "선택한 표본에만 적용된다. 가림이나 누락은 측정 불가로 분리한다. "
            "조립 공차, 표본 사이 결함과 움직임은 별도로 확인한다.", ""]
    for stage, item in results.items():
        text += [f"## {stage}", "", "| 항목 | 판정 | 표본 범위 | 근거 |", "|---|---|---|---|"]
        for r in item["rows"]:
            values = r["values"]
            unit = "°" if r["kind"] == "curve" else " mm"
            span = (f"{min(values):.3f} ~ {max(values):.3f}{unit}" if values else "—")
            line = [r["name"], LABELS[r["status"]], span, r["note"]]
            text.append("| " + " | ".join(s.replace("|", "&#124;").replace("\n", " ") for s in line) + " |")
        text.append("")
        for i, view in enumerate(plan["views"], 1):
            text.append(f"[{view['name']}]({stage}/{i:02d}.png)  ")
        text.append("")
    return "\n".join(text) + "[검사 좌표](checks.json) · [전체 측정값](surface.json)\n"


def run(args, blender_exe, invoke):
    import quality_gate
    from silhouette import png
    from records import checked_spec, copy, digest, read, write
    job, out = args.job.resolve(), args.out.absolute()
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    checked_spec(job)
    versions, skipped = quality_gate.collect(job)
    if skipped:
        raise ValueError(f"후보 검증 기록을 확인하세요  {skipped}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".surface-", dir=out.parent) as folder:
        root = Path(folder)
        stage = root / "report"
        checks = stage / "checks.json"
        copy(args.checks, checks)
        plan = read(checks)
        validate(plan)
        signature = digest(checks)
        exe = blender_exe()
        results = {}
        for name, (path, _, audit) in versions.items():
            source = path / "review/model.glb"
            expected = read(path.parent / "result.json")["hashes"]["review/model.glb"]
            if digest(source) != expected:
                raise ValueError(f"{name} GLB 변경")
            target = stage / name
            target.mkdir()
            invoke(exe, Path(__file__).resolve(), [source, checks, target], root, root / f"{name}.log")
            item = read(target / "measurements.json")
            if (not isinstance(item, dict) or item.get("glb_sha256") != expected
                    or item.get("checks_sha256") != signature or digest(source) != expected
                    or item.get("objects") != audit["source"]["objects"]):
                raise ValueError(f"{name} 검사 파일 불일치")
            validate_rows(plan, item.get("rows"), name)
            item["images"] = {}
            for i in range(1, len(plan["views"]) + 1):
                image = target / f"{i:02d}.png"
                w, h, _, alpha = png(image, alpha_only=True)
                if (w, h) != (SIZE, SIZE) or not any(alpha):
                    raise ValueError(f"{name} 근접 화면 크기 또는 구도를 확인하세요  {image.name}")
                item["images"][image.name] = digest(image)
            results[name] = item
        if digest(checks) != signature or digest(args.checks) != signature:
            raise ValueError("검사 도중 기준 파일이 변경됐습니다.")
        checked_spec(job)
        for name, (path, _, _) in versions.items():
            if digest(path / "review/model.glb") != results[name]["glb_sha256"]:
                raise ValueError(f"검사 도중 {name} GLB 변경")
        write(stage / "surface.json", results)
        (stage / "report.md").write_text(report(plan, results), encoding="utf-8")
        if out.exists() or out.is_symlink():
            raise FileExistsError(out)
        stage.rename(out)
    print(out / "report.md")
    for name, item in results.items():
        print(name, {s: sum(r["status"] == s for r in item["rows"]) for s in LABELS})


def worker():
    import bpy
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import review
    import surface_probe
    from records import read, digest
    if not bpy.app.background:
        raise ValueError("Blender 백그라운드에서만 실행하세요.")
    source, checks, out = map(Path, sys.argv[sys.argv.index("--")+1:])
    plan = read(checks)
    validate(plan)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(source), merge_vertices=False):
        raise ValueError("검증 GLB를 다시 불러올 수 없습니다.")
    scene = review.snapshot()
    rows = surface_probe.measure(scene, plan["checks"])
    review.write_json(out / "measurements.json", dict(rows=rows, objects=len(scene.objects),
                      glb_sha256=digest(source), checks_sha256=digest(checks), blender=bpy.app.version_string))
    for i, view in enumerate(plan["views"], 1):
        center = [v/1000 for v in view["center_mm"]]
        frame = dict(size=SIZE, center=center, ortho_scale=view["span_mm"]/1000)
        length = math.hypot(*view["eye"])
        eye = [v / length for v in view["eye"]]
        review.render(scene, frame, out, alpha=True, views={f"{i:02d}": eye})


if __name__ == "__main__":
    worker()
