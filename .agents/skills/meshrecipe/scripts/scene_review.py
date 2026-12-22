"""Review static GLBs and named pivot poses in one glTF Y-up scene."""
from pathlib import Path

import game_parts
import mesh_batch
from records import copy, digest, read, staged_output, write
from surface import label, number, vector

SIZE = 800
VIEWS = ("angle", "side", "top")


def arguments(commands):
    p = commands.add_parser("scene", help="정적 GLB 배치, 접합부와 그룹 회전 자세를 같은 카메라로 검수")
    p.add_argument("--spec", type=Path, required=True, help="glTF Y-up 미터 기준 장면 JSON")
    p.add_argument("--out", type=Path, required=True, help="새 검수 폴더")


def _pivots(path, expected):
    manifest = read(path, unique=True)
    if (not isinstance(manifest, dict) or manifest.get("source_sha256") != expected
            or not isinstance(manifest.get("parts"), dict)
            or manifest["parts"].get("pivots_enabled") is not True
            or not isinstance(manifest["parts"].get("groups"), list)):
        raise ValueError("같은 GLB에서 game --pivots로 만든 manifest.json을 지정하세요.")
    groups = {}
    for group in manifest["parts"]["groups"]:
        if (not isinstance(group, dict) or not label(group.get("name")) or group["name"] in groups
                or not {"nodes", "axis", "center", "parent", "kind"} <= group.keys()):
            raise ValueError("피벗 매니페스트의 그룹을 확인하세요.")
        groups[group["name"]] = {k: group[k] for k in ("nodes", "axis", "center", "parent", "kind")}
    return groups


def _model(key, row, index, pin):
    if (not label(key) or ":" in key or not isinstance(row, dict)
            or row.keys() - {"glb", "groups", "pivots", "translation_m", "rotation_deg", "scale"}
            or not vector(row.get("translation_m", [0]*3)) or not vector(row.get("rotation_deg", [0]*3))
            or not number(row.get("scale", 1)) or row.get("scale", 1) <= 0):
        raise ValueError(f"모델 이름, 배치 또는 그룹 설정 오류  {key}")
    if not label(row.get("glb")) or not row["glb"].lower().endswith(".glb"):
        raise ValueError(f"정적 GLB를 지정하세요  {key}")
    sidecars = row.keys() & {"groups", "pivots"}
    if len(sidecars) > 1 or any(not label(row[field]) for field in sidecars):
        raise ValueError(f"groups와 pivots 중 한 가지 JSON 경로만 지정하세요  {key}")
    model = dict(row)
    source, model["glb_sha256"] = pin(row["glb"], f"{index}.glb")
    spec = None
    if sidecars:
        field, = sidecars
        sidecar, model["groups_sha256"] = pin(row[field], f"{index}-{field}.json")
        spec = game_parts.load_groups(sidecar) if field == "groups" else _pivots(sidecar, model["glb_sha256"])
    try:
        doc, _, nodes, _, stats = mesh_batch._read(source)
        groups = game_parts.resolve(doc, nodes, spec)[0] if spec is not None else []
        if spec is not None and not groups:
            raise ValueError(f"그룹 설정이 비었습니다  {key}")
    except (TypeError, KeyError, IndexError, AttributeError) as exc:
        raise ValueError(f"정적 MeshRecipe GLB와 그룹 설정을 확인하세요  {key}") from exc
    return dict(model, triangles=stats["triangles"], nodes=list(nodes), resolved_groups=groups)


def _pose_metadata(metadata, poses):
    """Labels supplied by the game or artist. Only poses contains transform inputs."""
    if not isinstance(metadata, dict) or metadata.keys() - poses.keys():
        raise ValueError("pose_metadata의 키는 original 또는 poses에 있는 자세 이름이어야 합니다.")
    for name, fields in metadata.items():
        if (not isinstance(fields, dict) or not fields
                or fields.keys() - {"progress", "angle_source", "vertex_deformation_applied"}):
            raise ValueError(f"pose_metadata의 진행률, 각도 출처와 정점 변형 여부를 확인하세요  {name}")
        if "progress" in fields and (not number(fields["progress"]) or not 0 <= fields["progress"] <= 1):
            raise ValueError(f"{name}의 progress는 0 이상 1 이하의 수여야 합니다.")
        if "angle_source" in fields and not label(fields["angle_source"]):
            raise ValueError(f"{name}의 angle_source에 각도 출처를 적어 주세요.")
        if "vertex_deformation_applied" in fields and type(fields["vertex_deformation_applied"]) is not bool:
            raise ValueError(f"{name}의 vertex_deformation_applied는 true 또는 false로 지정하세요.")
    return metadata


def _checks(spec, models):
    meshes = {k + ":" + n for k, row in models.items() for n in row["nodes"]}
    groups = {k + ":" + g["name"] for k, row in models.items() for g in row["resolved_groups"]}
    poses, pairs = spec.get("poses", {}), spec.get("contacts", [])
    if not isinstance(poses, dict) or "original" in poses or not isinstance(pairs, list):
        raise ValueError("poses는 original을 제외한 자세 이름별 객체, contacts는 목록으로 지정하세요.")
    for name, angles in poses.items():
        if (not label(name) or not isinstance(angles, dict) or not angles or angles.keys() - groups
                or not all(map(number, angles.values()))):
            raise ValueError(f"자세의 모델:그룹 이름과 회전각을 확인하세요  {name}")
    for i, pair in enumerate(pairs):
        if (not isinstance(pair, dict) or pair.keys() - {"a", "b", "tolerance_m", "allow_overlap", "region_m"}
                or any(not label(pair.get(k)) or pair[k] not in meshes for k in ("a", "b"))
                or pair["a"] == pair["b"] or not number(pair.get("tolerance_m")) or pair["tolerance_m"] < 0
                or type(pair.get("allow_overlap", False)) is not bool):
            raise ValueError(f"접합부의 모델:메시 이름과 허용값을 확인하세요  contacts[{i}]")
        if "region_m" in pair:
            box = pair["region_m"]
            if (not isinstance(box, dict) or set(box) != {"min", "max"}
                    or not all(map(vector, box.values()))
                    or any(a >= b for a, b in zip(box["min"], box["max"]))):
                raise ValueError(f"검사 영역의 최솟값과 최댓값을 확인하세요  contacts[{i}]")
    views = spec.get("views", ["side", "top"] if poses else ["angle"])
    if (not isinstance(views, list) or not views or any(v not in VIEWS for v in views)
            or len(set(views)) != len(views)):
        raise ValueError("views는 angle, side, top을 중복 없이 지정하세요.")
    plan = dict(models=models, poses={"original": {}, **poses}, contacts=pairs, views=views, size=SIZE)
    if "pose_metadata" in spec:
        plan["pose_metadata"] = _pose_metadata(spec["pose_metadata"], plan["poses"])
    return plan


def prepare(path, root):
    """Pin every input before starting Blender. Only the temporary copies reach the worker."""
    hashes = {}

    def pin(filename, name):
        src = (path.parent / filename).resolve()
        dst = root / name
        sha = copy(src, dst)
        if hashes.setdefault(src, sha) != sha:
            raise ValueError(f"입력 파일 변경  {src}")
        return dst, sha

    source, _ = pin(path.name, "spec.json")
    spec = read(source, unique=True)
    if (not isinstance(spec, dict) or spec.keys() - {"models", "poses", "pose_metadata", "views", "contacts"}
            or not isinstance(spec.get("models"), dict) or not spec["models"]):
        raise ValueError("장면 JSON의 models에 모델을 한 개 이상 지정하세요.")
    models = {key: _model(key, row, i, pin) for i, (key, row) in enumerate(spec["models"].items())}
    return _checks(spec, models), hashes


def report(data):
    def safe(name):
        return "".join(c if c.isalnum() or c in " .:-" else f"&#{ord(c)};" for c in name)

    def pose_label(meta):
        progress = f"{meta['progress'] * 100:.8g}%" if "progress" in meta else "미지정"
        source = safe(meta.get("angle_source", "미지정"))
        deformed = {True: "적용", False: "미적용", None: "미지정"}[meta.get("vertex_deformation_applied")]
        return f"진행률 {progress} · 각도 출처 {source} · 게임 정점 변형 {deformed}"

    views = data["views"]
    metadata = data.get("pose_metadata", {})
    columns = ["자세", *(["입력한 자세 정보"] if metadata else []), *views]
    lines = ["# 장면과 회전 자세 검수", "", "glTF Y-up · 미터 · 전체 자세에 고정한 정투영 카메라",
             "", "| " + " | ".join(columns) + " |", "|" + "---|"*len(columns)]
    for row in data["results"]:
        images = [f"![{v}]({row['images'][v]})" for v in views]
        cells = [safe(row["name"])]
        if metadata:
            cells.append(pose_label(metadata.get(row["name"], {})))
        lines.append("| " + " | ".join([*cells, *images]) + " |")
    if metadata:
        lines += ["", "진행률과 게임의 정점 변형 여부는 입력한 정보다. 검수에는 지정한 회전각만 적용한다. "
                  "진행률과 각도의 관계, 정점 변형은 게임에서 확인한다."]
    for row in data["results"]:
        if not row["contacts"] and len(data["poses"]) == 1:
            continue
        lines += ["", "## " + safe(row["name"]), ""]
        for r in row["contacts"]:
            gap = "미측정" if r["gap_estimate_m"] is None else f"{r['gap_estimate_m']:.6g} m"
            box = r.get("region_m")
            region = f" · 영역 {box['min']} ~ {box['max']} m" if box else ""
            hits = f" · 교차 후보 {r['overlap_pairs']}쌍" if r["overlap_pairs"] else ""
            lines.append(f"- {safe(r['a'])} ↔ {safe(r['b'])} · {r['status']} · 간격 {gap} "
                         f"· 허용 {r['tolerance_m']:g} m · {r['decision']}{hits}{region}")
        if len(data["poses"]) > 1:
            lines.append(f"- 확인할 그룹 간 겹침 {len(row['group_overlaps'])}쌍 · 전체 목록은 scene.json 참조")
            for pair in row["group_overlaps"][:5]:
                lines.append(f"  - {safe(pair['a'])} ↔ {safe(pair['b'])} ({pair['overlap_pairs']})")
    lines += ["", "겹침은 삼각형 표면 교차 후보로, 맞닿음이 포함될 수 있고 내부 포함과 같은 평면은 놓칠 수 있다. "
              "간격은 양방향 정점에서 상대 표면까지 잰 최솟값의 상한 추정이다. "
              "결합면 전체, 관통 깊이, 자세 사이의 운동은 별도 검토한다.",
              "", "[배치·회전축·측정 기록](scene.json)", ""]
    return "\n".join(lines)


def run(args, blender_exe, invoke):
    from silhouette import png
    out = args.out.absolute()
    with staged_output(out, ".scene-") as stage:
        root = stage.parent
        spec = args.spec.resolve()
        plan, hashes = prepare(spec, root)
        config = root / "plan.json"
        write(config, plan)
        signature = digest(config)
        invoke(blender_exe(), Path(__file__).with_name("scene_blender.py").resolve(),
               [config, stage], root, root / "scene.log")
        result = read(root / "result.json")
        if (digest(config) != signature or result.get("plan_sha256") != signature
                or [r["name"] for r in result["results"]] != list(plan["poses"])):
            raise ValueError("장면 검수 기록 불일치")
        images = {}
        for i, row in enumerate(result["results"]):
            if row["name"] in plan.get("pose_metadata", {}):
                row["pose_metadata"] = plan["pose_metadata"][row["name"]]
            checks = row["contacts"]
            if (len(checks) != len(plan["contacts"])
                    or any(any(actual.get(k) != v for k, v in expected.items())
                           for actual, expected in zip(checks, plan["contacts"]))):
                raise ValueError("접합 검사 기록 누락")
            row["images"] = {}
            for view in plan["views"]:
                path = stage / f"{i:02d}-{view}.png"
                w, h, _, alpha = png(path, alpha_only=True)
                if (w, h) != (SIZE, SIZE) or not any(alpha):
                    raise ValueError(f"장면 이미지 크기 또는 구도를 확인하세요  {path.name}")
                images[path.name] = digest(path)
                row["images"][view] = path.name
        for path, sha in hashes.items():
            if digest(path) != sha:
                raise ValueError(f"검수 도중 입력 파일 변경  {path}")
        data = dict(plan, **result, image_sha256=images, spec_sha256=hashes[spec],
                    coordinate_system="glTF Y-up metres")
        write(stage / "scene.json", data)
        (stage / "report.md").write_text(report(data), encoding="utf-8")
    print(out / "report.md")
