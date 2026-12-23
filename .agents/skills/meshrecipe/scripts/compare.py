"""두 렌더 세트와 시안을 한 개의 오프라인 HTML로 묶는다. Python 3.10+."""

import argparse
import base64
from hashlib import sha256
import html
import json
import struct
import sys
from decimal import Decimal, InvalidOperation, ROUND_UP, localcontext
from pathlib import Path
from string import Template

import material_check
from material_format import _jpeg_size, _png_upright
from records import unique_fields


FACES = {"front": "정면", "left": "좌측면", "right": "우측면", "back": "후면"}
VIEWS = {**FACES, "angle": "사선", "roundtrip": "GLB 재입력"}
IMAGE_TYPES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}
SHOT_FIELDS = {"camera_matrix": "카메라 행렬", "fov_deg": "화각", "subject_position_m": "피사체 위치"}
SHOT_TOLERANCE = Decimal("0.000001")


def png_size(path, data):
    if len(data) < 33 or not data.startswith(b"\x89PNG\r\n\x1a\n") or data[12:16] != b"IHDR":
        raise ValueError(f"PNG 이미지를 확인해 주세요  {path}")
    size = struct.unpack_from(">II", data, 16)
    if 0 in size:
        raise ValueError(f"이미지 크기를 확인해 주세요  {path}")
    return size


def embed(path: Path, dimensions: tuple[int, int] | None = None, *,
          capture=False, audit=None) -> tuple[str, tuple[int, int] | None]:
    """원본 바이트를 그대로 넣고 렌더 PNG의 가로·세로 크기를 확인한다."""
    kind = IMAGE_TYPES.get(path.suffix.lower())
    if not path.is_file():
        raise ValueError(f"이미지 파일이 없습니다  {path}")
    data = path.read_bytes()
    if audit and "image_sha256" in audit:
        hashes = audit["image_sha256"]
        if not isinstance(hashes, dict) or hashes.get(path.name) != sha256(data).hexdigest():
            raise ValueError(f"검수 기록과 렌더 이미지가 일치하지 않습니다  {path}")
    size = None
    if kind == "png":
        size = png_size(path, data)
        if dimensions and dimensions != size:
            raise ValueError(f"렌더 크기가 다릅니다  {path}  {size}  필요 크기 {dimensions}")
    elif kind != "jpeg" or not data.startswith(b"\xff\xd8\xff"):
        raise ValueError(f"PNG 또는 JPEG 이미지를 확인해 주세요  {path}")
    # Both game captures and static renders can be picked up mid-write.
    if capture or dimensions is not None:
        trailer = b"\x00\x00\x00\x00IEND\xae\x42\x60\x82" if kind == "png" else b"\xff\xd9"
        if not data.endswith(trailer):
            raise ValueError(f"이미지의 끝부분이 누락되었습니다  {path}")
    if capture and kind == "png" and not _png_upright(data):
        size = None
    if capture and kind == "jpeg":
        try:
            size = tuple(_jpeg_size(data, require_upright=True))
        except ValueError:
            # Keep the original even if the displayed dimensions or orientation are uncertain.
            pass
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:image/{kind};base64,{encoded}", size


def references(path: Path) -> dict[str, str]:
    if not path.is_dir():
        return {"sheet": embed(path)[0]}
    files = [f for f in path.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_TYPES]
    result = {}
    for face in FACES:
        matches = [f for f in files if f.stem.lower() == face]
        if len(matches) != 1:
            raise ValueError(f"{path} 폴더에 {face} 시안이 정확히 한 장 필요합니다")
        result[face] = embed(matches[0])[0]
    return result


def read_comparison(path):
    # Preserve the original decimal values in both capture and render records.
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields,
                          parse_float=Decimal)
    except InvalidOperation as exc:
        raise ValueError(f"JSON 숫자 범위를 확인하세요  {path}") from exc


def camera_number(value):
    return type(value) in (int, float, Decimal) and -10**30 < value < 10**30


def camera_vector(value, length=3):
    return isinstance(value, list) and len(value) == length and all(map(camera_number, value))


def shot_metadata(row, side):
    key = side + "_meta"
    meta = row.get(key, {})
    if not isinstance(meta, dict) or meta.keys() - SHOT_FIELDS.keys():
        raise ValueError(f"{row['name']} · {key}에 {', '.join(SHOT_FIELDS)}만 지정하세요.")
    for field, value in meta.items():
        if field == "camera_matrix":
            valid = camera_vector(value, 16)
        elif field == "fov_deg":
            valid = camera_number(value) and 0 < value < 180
        else:
            valid = camera_vector(value)
        if not valid:
            raise ValueError(f"{row['name']} · {key}.{field} 값을 확인하세요.")
    return meta


def shot_delta(a, b):
    # Rounding away from zero keeps an excess beyond the last digit above the inclusive limit.
    with localcontext() as ctx:
        ctx.rounding = ROUND_UP
        ctx.prec = max(ctx.prec, len(str(a)), len(str(b)))
        return abs(Decimal(str(a)) - Decimal(str(b)))


def shot_status(row, sizes):
    a, b = (shot_metadata(row, side) for side in ("base", "refined"))
    status, notes = "unverified", []
    if None in sizes:
        notes.append("양쪽 이미지와 해상도, PNG·JPEG의 EXIF 방향을 확인하세요.")
    elif not a and not b:
        notes.append("촬영 정보 없음")
    else:
        status = "match"
        if sizes[0] != sizes[1]:
            status = "mismatch"
            notes.append("해상도 차이 " + " / ".join(f"{w}×{h}" for w, h in sizes))
        for field, title in SHOT_FIELDS.items():
            if field not in a or field not in b:
                notes.append(f"{title} 정보 부족")
                if status == "match":
                    status = "unverified"
                continue
            x, y = a[field], b[field]
            if field == "fov_deg":
                delta = shot_delta(x, y)
            else:
                delta = max(shot_delta(i, j) for i, j in zip(x, y))
            if delta > SHOT_TOLERANCE:
                status = "mismatch"
                unit = " m" if field == "subject_position_m" else ""
                detail = f"{x}° / {y}°" if field == "fov_deg" else f"최대 차이 {delta:f}{unit}"
                notes.append(f"{title} 불일치 ({detail})")
            else:
                notes.append(f"{title} 일치")
    label = {"match": "일치", "mismatch": "불일치", "unverified": "미검증"}[status]
    return (f'<p class="shot" data-status="{status}"><strong>촬영 조건 {label}</strong> · '
            + " · ".join(notes) + "</p>")


def game_views(path: Path, labels: list[str]) -> str:
    """Embed independent screenshots. Never pair them with a model render."""
    rows = read_comparison(path)
    if not isinstance(rows, list) or not rows:
        raise ValueError("게임 시점 목록이 필요합니다.")
    names = set()
    parts = ['<section id="game" aria-labelledby="game-title"><h2 id="game-title">게임 화면 비교</h2>',
             '<p>촬영 조건은 입력한 카메라 행렬, 화각, 피사체 위치와 이미지 해상도로 대조합니다. '
             '실제 가림은 화면에서 확인하세요. 형상 검사 결과에는 반영되지 않습니다.</p>']
    for row in rows:
        if not isinstance(row, dict) or row.keys() - {"name", "caption", "base", "refined", "base_meta", "refined_meta"}:
            raise ValueError("게임 시점에는 name, caption, base, refined, base_meta, refined_meta만 지정하세요.")
        name, caption = row.get("name"), row.get("caption", "")
        if (not isinstance(name, str) or not name.strip() or name.strip() in names
                or not isinstance(caption, str)):
            raise ValueError("게임 시점의 이름은 중복 없이, 설명은 문자열로 지정하세요.")
        names.add(name.strip())
        parts.append(f'<article><h3>{html.escape(name)}</h3>')
        if caption:
            parts.append(f'<p>{html.escape(caption)}</p>')
        sizes = []
        start = len(parts)
        parts.append('<div class="captures">')
        for side, key, label in zip("AB", ("base", "refined"), labels):
            value = row.get(key)
            title = html.escape(f"{side} · {label}")
            parts.append(f'<figure><figcaption>{title}</figcaption>')
            image = None
            if value is not None:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{name}의 {key}에는 이미지 경로 또는 null을 지정하세요.")
                image = path.parent / value
                if image.suffix.lower() not in IMAGE_TYPES:
                    raise ValueError(f"PNG 또는 JPEG 이미지를 확인해 주세요  {image}")
            if image is None or not image.exists():
                sizes.append(None)
                note = " · 파일 없음" if image else ""
                parts.append(f'<div class="missing">미확인{note}</div>')
            else:
                url, size = embed(image, capture=True)
                sizes.append(size)
                parts.append(f'<button type="button" title="크게 보기"><img loading="lazy" '
                             f'alt="{html.escape(name)} · {title}" src="{url}"></button>')
            parts.append('</figure>')
        parts.insert(start, shot_status(row, sizes))
        parts.append('</div></article>')
    return "".join(parts) + "</section>"


def read_audit(directory: Path) -> dict:
    path = directory / "audit.json"
    if not path.exists():
        return {}
    try:
        data = read_comparison(path)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError as exc:
        raise ValueError(f"검사 파일을 읽을 수 없습니다  {path}  {exc}") from exc
    raise ValueError(f"검사 파일 형식을 확인해 주세요  {path}")


def checked_frame(frame, path):
    # Legacy reviews may omit fields. Validate each supplied record before equality
    # checks, since Python considers false == 0 and true == 1.
    if not isinstance(frame, dict) or not frame.keys() & {"size", "center", "ortho_scale", "distance", "views"}:
        raise ValueError(f"렌더 카메라 기록 frame을 확인하세요  {path}")
    if "size" in frame and (type(frame["size"]) is not int or frame["size"] <= 0):
        raise ValueError(f"렌더 frame.size를 확인하세요  {path}")
    if "center" in frame and not camera_vector(frame["center"]):
        raise ValueError(f"렌더 frame.center를 확인하세요  {path}")
    for key in ("ortho_scale", "distance"):
        if key in frame and (not camera_number(frame[key]) or frame[key] <= 0):
            raise ValueError(f"렌더 frame.{key}를 확인하세요  {path}")
    if "views" in frame:
        views = frame["views"]
        if (not isinstance(views, dict) or not views
                or any(not name.strip() or not camera_vector(v) or not any(v) for name, v in views.items())):
            raise ValueError(f"렌더 frame.views를 확인하세요  {path}")
    return frame


def frame_conflicts(a, b):
    """Only shared fields and view names can establish a camera mismatch."""
    keys = {k for k in a.keys() & b.keys() if k != "views" and a[k] != b[k]}
    left, right = a.get("views", {}), b.get("views", {})
    if any(left[k] != right[k] for k in left.keys() & right.keys()):
        keys.add("views")
    return sorted(keys)


def combined_frame(directory, audit, hint):
    """Reconcile legacy records field by field, including individual view directions."""
    path = directory / "frame.json"
    recorded = checked_frame(audit["frame"], directory / "audit.json") if "frame" in audit else {}
    frame = checked_frame(read_comparison(path), path) if path.exists() else {}
    if frame_conflicts(frame, recorded):
        raise ValueError(f"{path}와 audit.json의 frame이 다릅니다. {hint}")
    merged = recorded | frame
    if "views" in merged:
        merged["views"] = recorded.get("views", {}) | frame.get("views", {})
    return merged


def render_setup(directories, names, audits):
    """Check both frame records and all static PNG headers before encoding any images."""
    hint = ("review.py로 새 폴더에 다시 렌더하세요. A에서 --size N (64~8192)을 정하고 "
            'B에서 --frame "A/frame.json"으로 A의 카메라와 크기를 재사용하세요. '
            "B의 --size는 생략하거나 같은 N을 지정하세요.")
    frames = [combined_frame(directory, audit, hint) for directory, audit in zip(directories, audits)]

    a, b = frames
    if "size" in a and "size" in b and a["size"] != b["size"]:
        raise ValueError(f"렌더 크기가 다릅니다. A frame.size {a['size']} · B frame.size {b['size']}. {hint}")
    size = None
    for view in names:
        for side, directory, frame in zip("AB", directories, frames):
            path = directory / f"{view}.png"
            with path.open("rb") as stream:
                actual = png_size(path, stream.read(33))
            if size is None:
                size = actual
            if actual != size:
                raise ValueError(f"렌더 크기가 다릅니다. A/front.png {size[0]}×{size[1]} · "
                                 f"{side}/{path.name} {actual[0]}×{actual[1]} · {path}  {hint}")
            if "size" in frame and actual != (frame["size"], frame["size"]):
                raise ValueError(f"{side}/{path.name} {actual[0]}×{actual[1]}와 "
                                 f"frame.size {frame['size']}가 다릅니다. {hint}")
    warning = ""
    if a != b:
        keys = frame_conflicts(a, b)
        if keys:
            message = f"두 렌더의 카메라 설정이 다릅니다 ({', '.join(keys)}). 윤곽이 어긋날 수 있습니다. {hint}"
        else:
            message = f"카메라 기록이 불완전해 두 렌더의 구도 일치를 확인할 수 없습니다. {hint}"
        print(message, file=sys.stderr)
        warning = f'<p class="warn">{html.escape(message)}</p>'
    return size, warning


def audit_table(audits: list[dict]) -> str:
    if not any(audits):
        return ""

    def cell(audit, key):
        if key == "materials":
            return f"<td>{html.escape(material_check.summary(audit))}</td>"
        if key == "roundtrip":
            passed = (audit.get("roundtrip") or {}).get("passed")
            if passed is True:
                return '<td class="ok">통과</td>'
            if passed is False:
                return '<td class="warn">실패</td>'
        elif key == "clipping_risk":
            risks = audit.get(key)
            if risks:
                names = " · ".join(VIEWS.get(view, str(view)) for view in risks)
                return f'<td class="warn">{html.escape(names)}</td>'
            if risks == []:
                return "<td>없음</td>"
        else:
            count = (audit.get("source") or {}).get(key)
            if isinstance(count, int):
                warn = count and key in {"non_manifold_edges", "degenerate_triangles", "flipped_shells"}
                style = ' class="warn"' if warn else ""
                return f"<td{style}>{count:,}</td>"
        return "<td>—</td>"

    rows = {
        "objects": "오브젝트", "vertices": "정점", "triangles": "삼각형",
        "non_manifold_edges": "비다양체 모서리", "boundary_edges": "경계 모서리",
        "degenerate_triangles": "퇴화 삼각형", "flipped_shells": "뒤집힌 면", "clipping_risk": "잘림 가능성",
        "roundtrip": "GLB 재입력", "materials": "단색 재질·투명도",
    }
    body = "".join(
        f'<tr><th scope="row">{name}</th>' + "".join(cell(a, key) for a in audits) + "</tr>"
        for key, name in rows.items()
    )
    return ('<table><caption>검사 요약</caption><thead><tr><th>항목</th>'
            f'<th>A</th><th>B</th></tr></thead><tbody>{body}</tbody></table>'
            '<footer>미검증은 이전 검수 기록에 단색 재질 대조 결과가 없음을 뜻합니다.</footer>')


def build(args: argparse.Namespace) -> None:
    if args.out.exists():
        raise FileExistsError(f"이미 있는 출력 파일입니다  {args.out}")
    if args.out.suffix.lower() not in (".html", ".htm"):
        raise ValueError("출력 파일에 .html 확장자를 붙여 주세요")
    directories = [args.base, args.refined]
    names = [name for name in VIEWS if name != "roundtrip"]
    if all((d / "roundtrip.png").is_file() for d in directories):
        names.append("roundtrip")
    audits = [read_audit(d) for d in directories]
    size, warning = render_setup(directories, names, audits)
    images = {}
    for view in names:
        images[view] = []
        for directory, audit in zip(directories, audits):
            url, _ = embed(directory / f"{view}.png", size, audit=audit)
            images[view].append(url)

    data = {"images": images, "reference": references(args.reference), "views": VIEWS}
    captures = game_views(args.game_views, args.labels) if getattr(args, "game_views", None) else ""
    page = PAGE.substitute(
        data=json.dumps(data, ensure_ascii=False).replace("<", "\\u003c"),
        left=html.escape(args.labels[0]), right=html.escape(args.labels[1]),
        audit=audit_table(audits), warning=warning,
        jump='<a href="#game">게임 화면 보기 ↓</a>' if captures else "", captures=captures,
        width=size[0], height=size[1],
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as output:
        output.write(page)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True, help="A 렌더 폴더")
    parser.add_argument("--refined", type=Path, required=True, help="B 렌더 폴더")
    parser.add_argument("--reference", type=Path, required=True, help="시안 한 장 또는 4면 이미지 폴더")
    parser.add_argument("--game-views", type=Path, help="게임 캡처 JSON 목록 (name, base, refined, caption, base_meta, refined_meta)")
    parser.add_argument("--out", type=Path, required=True, help="새 HTML 파일 경로")
    parser.add_argument("--labels", nargs=2, metavar=("A", "B"), default=("High", "xHigh"))
    args = parser.parse_args()
    try:
        build(args)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(args.out.resolve())


PAGE = Template("""<!doctype html>
<html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>4면 형상 비교 · $left / $right</title>
<style>
*{box-sizing:border-box}
:root{color-scheme:dark;--line:#363d44;--dim:#a7b1bd;--a:#c4ceff;--b:#8ae7c8}
body{margin:auto;padding:clamp(12px,2.3vw,38px);max-width:1920px;background:#14171b;color:#edf2f6;font:14px/1.5 "Segoe UI","Malgun Gothic",sans-serif}
header,nav,.bar,.pair,.controls{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
header,.bar,.pair{justify-content:space-between}
header{gap:14px;margin-bottom:18px}
h1{font-size:22px;margin:0;letter-spacing:-.7px}
h2,caption{font-size:15px;font-weight:650;text-align:left;margin:0}
button{font:inherit;font-weight:600;border:1px solid var(--line);background:#20252b;color:#dae1e9;border-radius:7px;cursor:pointer;padding:7px 12px}
button:hover{background:#303840}
button[aria-pressed=true]{background:#e3edef;color:#192227;border-color:transparent}
:focus-visible{outline:3px solid #75cfff;outline-offset:2px}
kbd{font:12px monospace;margin-right:7px;opacity:.7}
main{display:grid;grid-template-columns:minmax(0,1fr) clamp(310px,27vw,460px);align-items:start;gap:16px}
section,aside,dialog{background:#1c2025;border:1px solid var(--line);border-radius:13px;min-width:0}
section,aside{padding:14px}
.pair{padding:12px 2px 10px;gap:12px;font-weight:600;overflow-wrap:anywhere}
.pair span{max-width:47%}
.pair b{margin-right:7px;color:var(--a)}
.pair span+span b{color:var(--b)}
.dim,footer,thead{color:var(--dim);font-size:13px}
#stage{--cut:50%;position:relative;display:grid;grid-template-columns:minmax(0,1fr);grid-template-rows:minmax(0,1fr);height:clamp(300px,calc(100vh - 245px),1100px);background:#111418;border-radius:6px;isolation:isolate}
img{object-fit:contain;display:block;min-width:0;min-height:0;width:100%;height:100%}
#stage img{grid-area:1/1}
#stage:not(.side) img:first-child{clip-path:inset(0 calc(100% - var(--cut)) 0 0)}
#stage:not(.side) img+img{clip-path:inset(0 0 0 var(--cut))}
#stage.side{grid-template-columns:repeat(2,minmax(0,1fr));gap:5px}
#stage.side img+img{grid-column:2}
.side #divider,.side input{display:none}
#divider{position:absolute;top:0;bottom:0;left:var(--cut);width:2px;background:white;box-shadow:0 0 4px #111;pointer-events:none;transform:translateX(-50%)}
#divider:before{content:"‹  ›";display:grid;place-items:center;position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);border-radius:50%;background:white;color:#15191d;box-shadow:0 1px 8px #0006;font:bold 21px/1 sans-serif;width:36px;height:36px}
input{appearance:none;position:absolute;inset:0;background:transparent;cursor:ew-resize;width:100%;height:100%;margin:0;touch-action:pan-y}
input::-webkit-slider-thumb{appearance:none;width:1px;height:100%;background:transparent}
input::-moz-range-thumb{width:1px;height:100%;border:0;background:transparent}
footer{margin-top:10px}
#reference{height:clamp(150px,28vh,340px);background:#111418;border-radius:6px;margin:12px 0}
#faces button{flex:1;padding:5px}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums;table-layout:fixed;overflow-wrap:anywhere}
caption{padding:20px 0 5px}
th,td{padding:5px 0;border-bottom:1px solid var(--line);font-weight:400;text-align:right}
th:first-child{width:39%;text-align:left}
.ok{color:var(--b)}
.warn{color:#ffc480}
a{color:var(--b)}
#game{margin-top:16px;overflow-wrap:anywhere}
#game article{border-top:1px solid var(--line);margin-top:14px;padding-top:14px}
#game h3{margin:0;font-size:16px}
#game p{color:var(--dim);margin:6px 0}
.shot[data-status=match] strong{color:var(--b)}
.shot[data-status=mismatch] strong{color:#ffc480}
.captures{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.captures figure{margin:0;display:grid;grid-template-rows:auto 1fr}
.captures figcaption{padding:8px 0;color:var(--a);font-weight:600}
.captures figure+figure figcaption{color:var(--b)}
.captures button,.missing{display:grid;place-items:center;background:#111418;padding:0;min-height:70px;border-radius:7px}
.captures button{cursor:zoom-in;overflow:hidden}
.captures img{height:auto}
.missing{color:var(--dim);border:1px dashed var(--line)}
dialog{width:95vw;height:94vh;max-width:none;max-height:none;padding:16px}
dialog::backdrop{background:#080a0de8}
dialog img{margin-top:10px;height:calc(100% - 54px)}
@media(max-width:950px){
 main{grid-template-columns:1fr}
 #stage{height:clamp(280px,64vh,700px)}
 #stage.side{height:clamp(200px,56vw,570px)}
 #reference{height:38vh}
}
@media(max-width:580px){
 button{padding:7px 9px;font-size:13px}
 kbd,.dim{display:none}
 section,aside{padding:10px}
 #stage{height:clamp(260px,100vw,60vh)}
}
</style>
<header>
 <h1>4면 형상 비교</h1>
 $jump
 <nav id="views" aria-label="비교 시점"></nav>
</header>
<main>
 <section aria-label="렌더 비교">
  <div class="bar">
   <div class="controls">
    <button id="wipe" aria-pressed="true">겹쳐 보기</button>
    <button id="side" aria-pressed="false">나란히</button>
   </div>
   <span class="dim">$width × $height px</span>
  </div>
  $warning
  <div class="pair"><span><b>A</b>$left</span><span><b>B</b>$right</span></div>
  <div id="stage">
   <img id="a" alt=""><img id="b" alt="">
   <div id="divider"></div>
   <input id="slider" type="range" min="0" max="100" value="50" aria-label="A와 B의 경계 위치">
  </div>
  <footer id="hint"></footer>
 </section>
 <aside>
  <div class="bar"><h2 id="caption">시안</h2><button id="open">크게 보기</button></div>
  <img id="reference" alt="">
  <nav id="faces" aria-label="시안 시점"></nav>
  $audit
 </aside>
</main>
$captures
<dialog id="zoom" aria-labelledby="zoomCaption">
 <div class="bar"><h2 id="zoomCaption">시안</h2><button id="close">닫기</button></div>
 <img id="large" alt="">
</dialog>
<script type="application/json" id="data">$data</script>
<script>
"use strict";
const get = id => document.getElementById(id);
const {images, reference, views} = JSON.parse(get("data").textContent);
const names = Object.keys(images);
const slider = get("slider");

function buttons(group, keys, choose, shortcuts) {
  keys.forEach((key, i) => {
    const button = document.createElement("button");
    button.dataset.key = key;
    if (shortcuts) {
      const kbd = document.createElement("kbd");
      kbd.textContent = i + 1;
      button.append(kbd);
      button.setAttribute("aria-keyshortcuts", i + 1);
    }
    button.append(views[key]);
    button.onclick = () => choose(key);
    get(group).append(button);
  });
}
function select(group, key) {
  for (const button of get(group).children) {
    button.setAttribute("aria-pressed", button.dataset.key === key);
  }
}
function showReference(key) {
  select("faces", key);
  const caption = key === "sheet" ? "참고 이미지" : "시안 · " + views[key];
  get("caption").textContent = caption;
  get("reference").src = reference[key];
  get("reference").alt = caption;
}
function zoom(image) {
  get("zoomCaption").textContent = get("large").alt = image.alt;
  get("large").src = image.src;
  get("zoom").showModal();
}
function showView(key) {
  select("views", key);
  ["a", "b"].forEach((id, i) => {
    get(id).src = images[key][i];
    get(id).alt = id.toUpperCase() + " · " + views[key];
  });
  if (reference[key]) showReference(key);
}
function mode(side) {
  get("stage").classList.toggle("side", side);
  get("wipe").setAttribute("aria-pressed", !side);
  get("side").setAttribute("aria-pressed", side);
  get("hint").textContent = "숫자 1–" + names.length + "로 시점 전환" +
    (side ? "" : "  ·  경계를 끌거나 선택 후 방향키로 조절");
}
function move() {
  get("stage").style.setProperty("--cut", slider.value + "%");
  slider.setAttribute("aria-valuetext", "A " + slider.value + "% · B " + (100 - slider.value) + "%");
}
slider.oninput = move;
get("wipe").onclick = () => mode(false);
get("side").onclick = () => mode(true);
get("open").onclick = () => zoom(get("reference"));
for (const button of document.querySelectorAll(".captures button")) {
  const image = button.querySelector("img");
  button.onclick = () => zoom(image);
  image.onerror = () => {
    const status = button.closest("article").querySelector(".shot");
    status.dataset.status = "unverified";
    status.textContent = "촬영 조건 미검증 · 이미지 읽기 실패";
    button.disabled = true;
    button.className = "missing";
    button.textContent = "미확인 · 이미지 읽기 실패";
  };
  if (image.complete && !image.naturalWidth) image.onerror();
}
get("close").onclick = () => get("zoom").close();
document.addEventListener("keydown", event => {
  if (event.altKey || event.ctrlKey || event.metaKey || get("zoom").open) return;
  const key = names[Number(event.key) - 1];
  if (key) showView(key);
});
buttons("views", names, showView, true);
if (reference.sheet) showReference("sheet");
else buttons("faces", Object.keys(reference), showReference, false);
showView("front");
mode(false);
move();
</script></html>""")


if __name__ == "__main__":
    main()
