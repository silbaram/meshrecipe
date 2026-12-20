"""Optional, fixed-sample detail inspection of a job's verified GLB candidates."""
import math
from pathlib import Path
import sys

SLOTS = {"depth": ("rim", "floor"), "fit": ("panel", "seat"), "curve": ("mesh",)}
LABELS = {"pass": "범위 내", "review": "재검토", "unresolved": "측정 불가"}
SIZE = 800


def arguments(commands):
    p = commands.add_parser("surface", help="고정 근접 시점과 광선으로 단계별 GLB의 홈·조립 여유·곡면 검수")
    p.add_argument("--job", type=Path, required=True)
    p.add_argument("--checks", type=Path, required=True, help="근접 검사 JSON (월드 mm 또는 prefix/collection 자동 구도)")
    p.add_argument("--out", type=Path, required=True, help="새 검사 폴더")


def number(n):
    return type(n) in (float, int) and -1e30 < n < 1e30


def vector(p):
    return isinstance(p, list) and len(p) == 3 and all(number(v) for v in p)


def label(s):
    return isinstance(s, str) and bool(s.strip()) and s.isprintable()


def grouped(view):
    return "prefix" in view or "collection" in view


def validate_view(view):
    keys = {"name", "eye", "center_mm", "span_mm"}
    if grouped(view):
        keys.update({"prefix", "collection", "hide_others"})
        if (len(view.keys() & {"prefix", "collection"}) != 1
                or not label(view.get("prefix", view.get("collection")))
                or type(view.get("hide_others", False)) is not bool):
            raise ValueError(f"{view['name']} 부품 접두사 또는 컬렉션 하나와 숨김 설정을 확인하세요.")
    elif set(view) != keys:
        raise ValueError(f"{view['name']}에 center_mm와 span_mm를 지정하세요.")
    if (view.keys() - keys or not vector(view.get("eye")) or not any(view["eye"])
            or ("center_mm" in view and not vector(view["center_mm"]))
            or ("span_mm" in view and (not number(view["span_mm"]) or view["span_mm"] <= 0))):
        raise ValueError(f"{view['name']} 근접 카메라 설정을 확인하세요.")


def validate(plan):
    if not isinstance(plan, dict) or set(plan) != {"views", "checks"}:
        raise ValueError("views와 checks가 모두 필요합니다.")
    for section, rows in plan.items():
        if not isinstance(rows, list) or (not rows and section == "views"):
            raise ValueError(f"{section}에 한 항목 이상이 필요합니다.")
        names = set()
        for row in rows:
            if not isinstance(row, dict) or not label(row.get("name")) or row["name"] in names:
                raise ValueError(f"{section}의 각 항목에 중복 없는 이름을 지정하세요.")
            name = row["name"]
            names.add(name)
            if section == "views":
                validate_view(row)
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
    if not plan["checks"] and not any(map(grouped, plan["views"])):
        raise ValueError("checks에 한 항목 이상이 필요합니다.")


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


def validate_views(plan, views, pinned, meshes):
    if not isinstance(views, list) or len(views) != len(plan["views"]):
        raise ValueError("부품별 카메라 기록 누락")
    cameras = []
    for spec, view in zip(plan["views"], views):
        if not isinstance(view, dict) or view.get("name") != spec["name"]:
            raise ValueError("부품별 시점 불일치")
        cam, selected = view.get("camera"), view.get("meshes")
        if (not isinstance(cam, dict) or cam.get("eye") != spec["eye"]
                or not vector(cam.get("center_mm"))
                or any(k in spec and spec[k] != cam.get(k) for k in ("center_mm", "span_mm"))
                or any(not number(cam.get(k)) or cam[k] <= 0 for k in ("span_mm", "distance_mm"))
                or not isinstance(selected, list) or not selected or not all(label(s) for s in selected)
                or selected != sorted(set(selected)) or not meshes.issuperset(selected)
                or ("collection" not in spec and selected != sorted(
                    m for m in meshes if m.startswith(spec.get("prefix", ""))))
                or type(view.get("clipping_risk")) is not bool):
            raise ValueError(f"{spec['name']} 카메라 또는 부품 목록 불일치")
        cameras.append(cam)
    if pinned is not None and pinned != cameras:
        raise ValueError("초안과 근접 카메라가 다릅니다.")
    return cameras


def report(plan, results):
    text = ["# GLB 근접 형상 검수", "", "같은 월드 좌표에서 각 후보를 다시 불러와 측정했다. "
            "홈 깊이는 첫 점과 나머지 점의 차이, 조립 간격은 판 뒷면에서 받침까지의 거리다. "
            "음의 간격은 지정한 축에서의 겹침을 뜻한다. 곡면은 이웃한 표본 사이의 면 법선 각도를 기록했다.",
            "", "선택한 표본에만 적용된다. 가림이나 누락은 측정 불가로 분리한다. "
            "조립 공차, 표본 사이 결함과 움직임은 별도로 확인한다.", ""]
    if not plan["checks"]:
        text = ["# GLB 부품별 근접 비교", "", "화면만 비교했다. 광선 측정은 수행하지 않았다.", ""]
    if any(map(grouped, plan["views"])):
        text += ["초안의 카메라를 모든 후보에 고정했다. 숨김은 렌더에만 적용했다. "
                 "잘림 가능성은 선택한 메시의 경계 상자로 판단한다.", "",
                 "| 시점 | " + " | ".join(results) + " |", "|---|" + "---|" * len(results)]
        for i, view in enumerate(plan["views"]):
            cells = []
            for stage, item in results.items():
                info = item["views"][i]
                note = " · 잘림 가능성" if info["clipping_risk"] else ""
                cells.append(f"![{stage}]({stage}/{i+1:02d}.png){note}")
            title = view["name"].replace("|", "&#124;")
            if view.get("hide_others"):
                title += " (단독)"
            text.append("| " + " | ".join([title, *cells]) + " |")
        text.append("")
    for stage, item in results.items():
        if not item["rows"]:
            continue
        text += [f"## {stage}", "", "| 항목 | 판정 | 표본 범위 | 근거 |", "|---|---|---|---|"]
        for r in item["rows"]:
            values = r["values"]
            unit = "°" if r["kind"] == "curve" else " mm"
            span = (f"{min(values):.3f} ~ {max(values):.3f}{unit}" if values else "—")
            line = [r["name"], LABELS[r["status"]], span, r["note"]]
            text.append("| " + " | ".join(s.replace("|", "&#124;").replace("\n", " ") for s in line) + " |")
        text.append("")
        if "views" not in item:
            for i, view in enumerate(plan["views"], 1):
                text.append(f"[{view['name']}]({stage}/{i:02d}.png)  ")
        text.append("")
    return "\n".join(text) + "[검사 좌표](checks.json) · [전체 측정값](surface.json)\n"


def run(args, blender_exe, invoke):
    import quality_gate
    from silhouette import png
    from records import checked_spec, copy, digest, read, require_unused, staged_output, write
    job, out = args.job.resolve(), args.out.absolute()
    require_unused(out)
    checked_spec(job)
    versions, skipped = quality_gate.collect(job)
    if skipped:
        raise ValueError(f"후보 검증 기록을 확인하세요  {skipped}")
    with staged_output(out, ".surface-", "report") as stage:
        root = stage.parent
        checks = stage / "checks.json"
        signature = copy(args.checks, checks)
        plan = read(checks, unique=True)
        validate(plan)
        exe = blender_exe()
        results = {}
        groups = any(map(grouped, plan["views"]))
        collections = any("collection" in v for v in plan["views"])
        cameras = None
        inputs = {}
        for name, (path, _, audit) in versions.items():
            source = path / "review/model.glb"
            hashes = read(path.parent / "result.json")["hashes"]
            expected = hashes["review/model.glb"]
            inputs[source] = expected
            if digest(source) != expected:
                raise ValueError(f"{name} GLB 변경")
            target = stage / name
            target.mkdir()
            params = [source, checks, target]
            if groups:
                # Only depth clearance uses all candidates. Fit center and width on base alone.
                options = dict(cameras=cameras, bounds=[a["source"]["bounds"] for _, _, a in versions.values()])
                if collections:
                    blend = path / "model.blend"
                    inputs[blend] = hashes["model.blend"]
                    if digest(blend) != inputs[blend]:
                        raise ValueError(f"{name} 편집본 변경")
                    options["blend"] = str(blend)
                config = root / f"{name}.json"
                write(config, options)
                params.append(config)
            invoke(exe, Path(__file__).resolve(), params, root, root / f"{name}.log")
            item = read(target / "measurements.json")
            if (not isinstance(item, dict) or item.get("glb_sha256") != expected
                    or item.get("checks_sha256") != signature
                    or item.get("objects") != audit["source"]["objects"]):
                raise ValueError(f"{name} 검사 파일 불일치")
            validate_rows(plan, item.get("rows"), name)
            if collections and item.get("blend_sha256") != hashes["model.blend"]:
                raise ValueError(f"{name} 컬렉션 편집본 불일치")
            if groups:
                meshes = {m["name"] for m in audit["source"]["meshes"]}
                cameras = validate_views(plan, item.get("views"), cameras, meshes)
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
        for path, expected in inputs.items():
            if digest(path) != expected:
                raise ValueError(f"검사 도중 파일 변경  {path}")
        write(stage / "surface.json", results)
        (stage / "report.md").write_text(report(plan, results), encoding="utf-8")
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
    source, checks, out, *config = map(Path, sys.argv[sys.argv.index("--")+1:])
    plan = read(checks, unique=True)
    validate(plan)
    options = read(config[0]) if config else {}
    details = {}
    collections = {}
    if "blend" in options:
        blend = Path(options["blend"])
        details["blend_sha256"] = digest(blend)
        review.open_blend(blend)
        collections = surface_probe.collection_members(plan["views"])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(source), merge_vertices=False):
        raise ValueError("검증 GLB를 다시 불러올 수 없습니다.")
    scene = review.snapshot()
    rows = surface_probe.measure(scene, plan["checks"])
    count = len(scene.objects)
    if options:
        details["views"] = surface_probe.frame_views(scene, plan["views"], collections, options)
    for i, view in enumerate(plan["views"]):
        if options:
            info = details["views"][i]
            selected = set(info["meshes"])
            for obj in scene.objects:
                if obj.type == "MESH":
                    obj.hide_render = view.get("hide_others", False) and obj.name not in selected
            view = info["camera"]
        center = [v/1000 for v in view["center_mm"]]
        frame = dict(size=SIZE, center=center, ortho_scale=view["span_mm"]/1000)
        if options:
            frame["distance"] = view["distance_mm"]/1000
        length = math.hypot(*view["eye"])
        eye = [v / length for v in view["eye"]]
        review.render(scene, frame, out, alpha=True, views={f"{i+1:02d}": eye})
    review.write_json(out / "measurements.json", dict(rows=rows, objects=count, **details,
                      glb_sha256=digest(source), checks_sha256=digest(checks), blender=bpy.app.version_string))


if __name__ == "__main__":
    worker()
