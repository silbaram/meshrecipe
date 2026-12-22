"""Prepare an offline material handoff. No provider SDK, account, or network access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import budget
import material_check
import material_suggest
import targets
from records import SKILL, SCRIPTS, copy, digest, read, require_unused, staged_output, write
import texture

CHOICES = {
    "blender": "Blender 자체 재질", "free-pbr": "무료 외부 PBR",
    "chatgpt": "ChatGPT 웹", "nano-banana": "Google Nano Banana 웹",
    "other": "기타 이미지 생성 AI", "local": "보유한 텍스처", "skip": "재질 작업 생략",
}
WEB = ("chatgpt", "nano-banana", "other")
FILES = (*WEB, "local", "free-pbr")


def arguments(commands):
    p = commands.add_parser("materials", help="재질 목록을 보거나 웹 프롬프트와 이미지 수신 폴더를 준비합니다.")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--blend", type=Path, help="단색 모델 또는 UV 전용 사본")
    src.add_argument("--job", type=Path, help="검수 후 채택한 작업 폴더")
    p.add_argument("--provider", choices=CHOICES, help="생략하면 재질 목록과 재사용 후보 출력")
    p.add_argument("--no-suggest", action="store_true", help="로컬 재질 추천 생략")
    p.add_argument("--all-parts", action="store_true", help="재질마다 사용한 메시 이름 전체 표시 (기본 최대 4개)")
    p.add_argument("--brief", type=Path, help="적용할 재질 이름별 표면 묘사를 담은 JSON")
    texture.purpose_args(p)
    p.add_argument("--size", type=int, choices=(1024, 2048, 4096), help="생성 요청 타일 크기. 기본은 용도 또는 2048")
    p.add_argument("--out", type=Path, help="웹 또는 파일 수신용 새 폴더")


def srgb(linear):
    def channel(value):
        x = max(0., min(1., value))
        y = 12.92*x if x <= .0031308 else 1.055*x**(1/2.4) - .055
        return format(round(y*255), "02X")
    return "#" + "".join(channel(x) for x in linear[:3])


def inventory(snapshot, *, all_parts=False):
    usage = {}
    for part, bindings in snapshot["bindings"].items():
        for name, n in bindings.items():
            if name and n:
                usage.setdefault(name, []).append((n, part))
    rows = []
    for name in sorted(usage):
        mat = snapshot["values"][name]
        default = (mat["mode"] == "OPAQUE" and mat["rgba"][3] == 1 and
                   not mat["transmission"] and not any(mat["emission"]))
        examples = sorted(usage[name], key=lambda pair: (-pair[0], pair[1]))
        shown = examples if all_parts else examples[:4]
        rows.append(dict(name=name, color=srgb(mat["rgba"]), count=len(examples),
                         parts=[part for _, part in shown], parts_truncated=len(shown) < len(examples),
                         default=default,
                         metallic=round(mat["metallic"], 3), roughness=round(mat["roughness"], 3)))
    return rows


def inspect_source(args, blender_exe, invoke):
    all_parts = getattr(args, "all_parts", False)
    if args.job:
        job = args.job.resolve(strict=True)
        spec, _, audit, _ = budget.selected(job)
        material_check.require(audit)
        rows = inventory(audit["materials"]["source"], all_parts=all_parts)
        return spec["title"], digest(job / "final/model.blend"), rows, spec.get("fresh", False)
    blend = args.blend.resolve(strict=True)
    if not blend.is_file() or blend.suffix.lower() != ".blend":
        raise ValueError("단색 .blend를 지정하세요.")
    before = digest(blend)
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        snap = folder / "scan.json"
        invoke(blender_exe(), SCRIPTS / "material_scan.py", [blend, snap], folder, folder / "scan.log")
        if digest(blend) != before:
            raise ValueError("검사 중 모델이 변경되었습니다.")
        return blend.stem, before, inventory(read(snap), all_parts=all_parts), False


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=texture.unique)


def select(rows, brief):
    by_name = {r["name"]: r for r in rows}
    if brief:
        doc = json_file(brief)
        if (not isinstance(doc, dict) or set(doc) != {"materials"}
                or not isinstance(doc["materials"], dict) or not doc["materials"]):
            raise ValueError("brief의 materials에 재질 이름과 표면 묘사를 지정하세요.")
        for name, note in doc["materials"].items():
            if name not in by_name or not isinstance(note, str) or not note.strip():
                raise ValueError(f"실제 재질 이름과 표면 묘사를 확인하세요  {name!r}")
            yield by_name[name], " ".join(note.split())
    else:
        for row in rows:
            if row["default"]:
                label = " ".join(row["name"].split())
                grain = "fine, evenly dispersed grain" if row["roughness"] >= .5 else "subtle micro-grain"
                surface = "metal" if row["metallic"] >= .6 else "surface"
                yield row, f"{label} {surface} with {grain}"


def prompts(description, color, size):
    surface = f"{description.rstrip('.')}. Keep the average sRGB color close to {color}."
    target = f"{size} × {size} px PNG"
    edges = ("Match opposite edges on both axes and keep detail scale uniform. "
             "Exclude lighting gradients, reflections, shadows, ambient occlusion, "
             "objects, panel edges, text, logos, borders and map grids.")
    return {
        "chatgpt": (f"Generate a single square, seamlessly tileable base color texture for Blender. "
                    f"Fill the entire image with {surface} "
                    f"Use a flat, straight-on, unlit view. {edges} Target a {target}."),
        "nano-banana": (f"Create one seamless square base color tile. If a reference is supplied, "
                        f"sample only its surface character and discard its geometry and lighting. "
                        f"Rebuild an edge-to-edge flat, unlit swatch of {surface} "
                        f"{edges} Output one {target}."),
        "other": (f"Seamless 1:1 material tile, single base color map, unlit orthographic view, "
                  f"full bleed, {surface} {target}.\n{edges}"),
    }


def cards(folder, data):
    template = (SKILL / "assets/prompt_cards.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=True, allow_nan=False)
    for ch in "<>&":
        payload = payload.replace(ch, f"\\u{ord(ch):04x}")
    (folder / "prompts.html").write_text(template.replace("__PACK_JSON__", payload), encoding="utf-8")
    provider = data["provider"]
    text = [CHOICES[provider], "재질마다 아래 영문 문구를 따로 복사하세요. 결과는 incoming/에 넣으세요."]
    for row in data["items"]:
        text.extend(["", row["name"] + "  /  " + row["file"], row["prompts"][provider]])
    (folder / "prompts.txt").write_text("\n".join(text) + "\n", encoding="utf-8")


def prepare(args, title, sha, rows):
    out = args.out.absolute()
    require_unused(out)
    web = args.provider in WEB
    purpose, limit = texture.settings(args, texture.output_spec(args))
    size = args.size or limit or 2048
    items = []
    for i, (row, note) in enumerate(select(rows, args.brief), 1):
        item = dict(row, file=f"{i:02d}-base_color.png", description=note)
        if web:
            item["prompts"] = prompts(note, row["color"], size)
        items.append(item)
    if not items:
        raise ValueError("기본 적용 대상이 없습니다. 사용 중인 재질을 --brief로 지정하세요.")
    data = dict(version=1, source_sha256=sha, provider=args.provider, title=title, size=size, items=items,
                purpose=purpose, texture_limit=limit)
    with staged_output(out, ".materials-", "pack") as stage:
        (stage / "incoming").mkdir()
        write(stage / "plan.json", data)
        (stage / "plan.sha256").write_text(digest(stage / "plan.json"), encoding="ascii")
        if web:
            cards(stage, data)
        else:
            guide = ["재질당 필요한 채널만 한 장 이상 incoming/에 넣으세요.",
                     "번호-채널.png 또는 .jpg, .jpeg  /  " + ", ".join(texture.MAPS),
                     "Base Color는 sRGB, 노멀은 OpenGL 방식입니다.", ""]
            guide.extend(f"{item['file']}  /  {item['name']}  /  {item['description']}" for item in items)
            (stage / "files.txt").write_text("\n".join(guide) + "\n", encoding="utf-8")
    print(out / ("prompts.html" if web else "files.txt"))


def announce(audit):
    """Reuse the accepted audit. Keep the model receipt and all provider packs independent."""
    check = audit.get("materials") or {}
    if not check.get("passed") or not check.get("source"):
        return
    try:
        rows = inventory(check["source"])
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return
    suggestions = material_suggest.optional((row, "") for row in rows)
    if suggestions:
        good = [s["candidates"][0]["id"] for s in suggestions.values() if s["status"] == "recommend"]
        review = sum(s["status"] == "review" for s in suggestions.values())
        examples = ", ".join(list(dict.fromkeys(good))[:3])
        print(f"재질 추천 {len(good)}개 · 검토 {review}개 · 미적용", examples)


def run(args, blender_exe, invoke):
    if args.provider in FILES and not args.out:
        raise ValueError("프롬프트 또는 파일 수신용 새 폴더를 --out으로 지정하세요.")
    if args.out and args.provider not in FILES:
        raise ValueError("--out은 웹 생성 또는 파일 수신 방식에만 사용하세요.")
    if args.provider in ("skip", "blender"):
        if args.brief:
            raise ValueError("재질 조회 또는 파일 준비 시에만 --brief를 사용하세요.")
        print(CHOICES[args.provider], " / 기존 모델 유지" if args.provider == "skip"
              else " / Blender에서 색상·금속성·거칠기를 확인하고 요청한 변경만 별도 사본에 적용하세요.")
        return
    title, sha, rows, fresh = inspect_source(args, blender_exe, invoke)
    if args.provider in FILES:
        return prepare(args, title, sha, rows)
    report = dict(title=title, choices=CHOICES, materials=rows)
    slots = list(select(rows, args.brief)) if args.brief else [(r, "") for r in rows]
    if not (fresh or getattr(args, "no_suggest", False)):
        report["suggestions"] = material_suggest.optional(slots)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def receive(pack, sha, folder, *, options=None):
    plan = pack / "plan.json"
    stamp = pack / "plan.sha256"
    incoming = pack / "incoming"
    if any(p.resolve(strict=True) != p for p in (plan, stamp, incoming)) or not incoming.is_dir():
        raise ValueError("계획과 incoming 폴더는 패키지 내부에 있어야 합니다.")
    if digest(plan) != stamp.read_text(encoding="ascii").strip():
        raise ValueError("계획 파일이 변경되었습니다. 자료를 확인하고 다시 준비하세요.")
    data = json_file(plan)
    if (not isinstance(data, dict) or data.get("version") != 1 or data.get("provider") not in FILES
            or not isinstance(data.get("items"), list) or not data["items"]):
        raise ValueError("재질 계획 형식 오류")
    if data.get("source_sha256") != sha:
        raise ValueError("프롬프트를 준비한 모델과 현재 원본이 다릅니다.")
    if options is not None:
        options.purpose = options.purpose or data.get("purpose")
        if options.texture_limit is None and options.purpose == data.get("purpose"):
            options.texture_limit = data.get("texture_limit")
        targets.texture_limit(options.purpose, options.texture_limit)
    groups, names = {}, {}
    for i, item in enumerate(data["items"], 1):
        name = item.get("name") if isinstance(item, dict) else None
        if (not isinstance(name, str) or not name.strip() or name in groups
                or item.get("file") != f"{i:02d}-base_color.png"):
            raise ValueError("재질 이름 또는 번호 중복·불일치")
        groups[name] = {}
        names[f"{i:02d}"] = name
    allowed = ("base_color",) if data["provider"] in WEB else texture.MAPS
    for path in sorted(incoming.iterdir()):
        if path.name in (".DS_Store", "Thumbs.db", "desktop.ini"):
            continue
        index, _, key = path.stem.lower().partition("-")
        ext = path.suffix.lower()
        if (index not in names or key not in allowed or ext not in (".png", ".jpg", ".jpeg")
                or path.resolve(strict=True) != path or not path.is_file()):
            raise ValueError(f"예상하지 않은 파일  {path.name} / 허용 채널  {', '.join(allowed)}")
        group = groups[names[index]]
        if key in group:
            raise ValueError(f"중복 맵  {path.name}")
        group[key] = f"{index}-{key}{ext}"
        copy(path, folder / group[key])
    missing = [f"{i} {name}" for i, name in names.items() if not groups[name]]
    if missing:
        raise ValueError("이미지 누락  " + ", ".join(missing))
    manifest = folder / "materials.json"
    write(manifest, dict(materials=groups))
    return manifest


def apply(args, blender_exe, invoke):
    pack = args.pack.resolve(strict=True)
    if args.out.resolve().is_relative_to(pack):
        raise ValueError("이미지 수신 폴더 밖에 결과를 저장하세요.")
    if args.job:
        budget.selected(args.job.resolve(strict=True))
    blend = (args.blend or args.job / "final/model.blend").resolve(strict=True)
    sha = digest(blend)
    with TemporaryDirectory() as tmp:
        args.manifest = receive(pack, sha, Path(tmp), options=args)
        return texture.run(args, blender_exe, invoke, expected_sha=sha)
