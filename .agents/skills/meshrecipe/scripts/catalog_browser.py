"""Local model, part and material browser. No network or repository code execution."""
from base64 import b64encode
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import re
from urllib.parse import quote

import material_terms
from records import atomic_text

STATUS = {"accepted": "채택 모델", "verified": "검증 부품", "published": "저장소", "registered": "등록 재질"}
KIND = {"model": "모델", "part": "부품", "material": "재질"}
CUBE = """<svg aria-hidden="true" viewBox="0 0 32 32" fill="none" stroke="currentColor"
 stroke-width="1.8" stroke-linejoin="round"><path d="M16 2 29 9v14l-13 7-13-7V9zM3 9l13 7 13-7M16 16v14"/>
 <path d="M10 5.7 23 12.5v7L10 26.6z" fill="currentColor" stroke="none" opacity=".4"/></svg>"""


def _preview(output, value, *, blob=False):
    """Allow only local PNGs or material objects named by digest. Reject UNC before access."""
    if not value or str(value).startswith(("//", "\\\\")):
        return None
    file = Path(value)
    def allowed(p):
        if blob:
            return p.parent.name == "images" and re.fullmatch("[0-9a-f]{64}", p.name)
        return p.suffix.lower() == ".png"
    if not file.is_absolute() or not allowed(file):
        return None
    try:
        path = file.resolve(strict=True)
        if str(path).startswith(("//", "\\\\")) or not allowed(path) or not path.is_file():
            return None
        try:
            name = os.path.relpath(path, output.parent)
        except ValueError:  # A different local Windows drive.
            return path.as_uri()
        return quote(Path(name).as_posix(), safe="/")
    except (OSError, ValueError, RuntimeError):
        return None


def _copy(value, caption):
    return (f'<button type="button" class="copy" data-copy="{escape(value)}">'
            f'<span>{caption}</span></button>')


def _parameters(values):
    if not values:
        return ""
    rows = ""
    for key, spec in values.items():
        if not isinstance(spec, dict):
            continue
        default, low, high = (escape(str(spec.get(k, "–"))) for k in ("default", "min", "max"))
        rows += f'<tr><th scope="row">{escape(key)}</th><td>{default}</td><td>{low} ~ {high}</td></tr>'
    if not rows:
        return ""
    return ('<table><thead><tr><th>매개변수</th><th>기본값</th><th>허용 범위</th></tr></thead>'
            f'<tbody>{rows}</tbody></table>')


MAPS = {"base_color": "기본색", "roughness": "거칠기", "normal": "노멀", "metallic": "금속성"}
CATEGORIES = {"enamel": "에나멜", "ceramic": "세라믹", "metal": "금속", "rubber": "고무"}


def _map_buttons(channels):
    return "".join(f'<button type="button" data-map="{channel}">{label}</button>'
                   for channel, label in MAPS.items() if channel in channels)


def _material(output, row, eager):
    item, title = escape(row["id"]), escape(row["title"])
    category = row["category"]
    group = CATEGORIES.get(category, category)
    info = row["mapping"]
    uv = info["kind"] == "model_uv"
    seam = {"review": "반복 확인 필요", "verified": "반복 검증 완료"}.get(info.get("seams"), "반복 미검증")
    detail = {
        "분류": group, "사용 범위": "모델 전용 UV" if uv else "반복 타일 · " + seam,
        "결 방향": {"u": "가로", "v": "세로", "none": "방향 없음"}.get(info.get("grain"), "미지정"),
        "실측 평균색": row.get("mean_srgb"), "목표색": row["reference"].get("target_srgb"),
        "기준 거칠기": row["reference"].get("roughness"), "기준 금속성": row["reference"].get("metallic"),
        "연결 모델": ", ".join(row["models"]),
        "재배포": {"unknown": "조건 미확인", "permitted": "허용", "prohibited": "금지"}[row["distribution"]]
    }
    maps = {}
    for channel, image in row["maps"].items():
        url = _preview(output, row.get("previews", {}).get(channel), blob=True)
        maps[channel] = dict(url=url, size=image["size"], mb=f'{image["bytes"]/1e6:.2f} MB')
    first = next(c for c in MAPS if c in maps)
    url = maps[first]["url"]
    data = dict(maps=maps, first=first, detail=detail, note=info.get("note", ""), uv=uv, tags=row["tags"])
    query = material_terms.search_text(row)
    ids = json.dumps(material_terms.search_ids(row), ensure_ascii=False)
    color = row.get("mean_srgb") or row["reference"].get("target_srgb") or ""
    swatch = f'<i style="background:{color}"></i>{color}' if re.fullmatch("#[a-fA-F0-9]{6}", color) else ""
    badge = "전용 UV" if uv else "반복 확인 필요" if info.get("seams") == "review" else ""
    src = f'src="{url}"' if url else "hidden"
    return f"""
<article class="material" data-query="{escape(query)}" data-ids="{escape(ids)}" data-kind="material" data-source="local"
 data-status="registered" data-category="{escape(category)}" data-info="{escape(json.dumps(data, ensure_ascii=False))}">
 <button class="visual" type="button" aria-label="{title} 맵 확대">
  <img {src} alt="{title} {MAPS[first]}" loading="{'eager' if eager else 'lazy'}" decoding="async">
  <span class="unavailable" {'hidden' if url else ''}>이미지 확인 필요</span>
  {f'<span class="flag">{badge}</span>' if badge else ''}
  <span class="zoom" aria-hidden="true">↗</span>
 </button>
 <div class="caption">
  <div class="meta"><b>{escape(group)}</b><span class="swatch">{swatch}</span></div>
  <h2>{title}</h2>
  <div class="key"><code>{item}</code>{_copy(row["id"], "ID 복사")}</div>
 </div>
</article>"""


def _viewer(channels):
    buttons = _map_buttons(channels)
    return f"""
<div class="channels" hidden><div role="group" aria-label="표시할 맵">{buttons}</div>
 <span>이미지를 눌러 확대</span></div>
<dialog aria-labelledby="mapTitle">
 <div class="inspector">
  <div class="large"><img alt=""><div class="tiles" hidden></div><span hidden>이미지 확인 필요</span></div>
  <div class="details">
   <button type="button" class="close" aria-label="닫기">×</button>
   <h2 id="mapTitle"></h2><div class="key"><code></code>{_copy("", "ID 복사")}</div>
   <div class="switch" role="group" aria-label="재질 맵">{buttons}</div>
   <div class="measure"></div>
   <div class="repeat" role="group" aria-label="타일 반복">
    <button data-tile="1">1 × 1</button><button data-tile="2">2 × 2</button><button data-tile="4">4 × 4</button>
   </div>
   <dl></dl><div class="note"></div><p class="tags"></p>
  </div>
 </div>
</dialog>"""


def _card(output, row, command_prefix, eager):
    if row["kind"] == "material":
        return _material(output, row, eager)
    item = escape(row["id"])
    key = row["key"]
    title = escape(row["title"])
    revision = row.get("revision") or ""
    source = escape(row["source"])
    status = STATUS.get(row["status"], "기타")
    kind = KIND[row["kind"]]
    category = escape(row.get("category") or "")
    description = escape(row.get("description") or "")
    preview = _preview(output, row.get("preview_path"))
    tags = row.get("tags") or []
    parts = row.get("parts") or []
    parameters = row.get("parameters") or {}
    command = ""
    if preview:
        strategy = 'loading="eager" decoding="sync"' if eager else 'loading="lazy" decoding="async"'
        visual = f"""<a class="visual" href="{preview}" target="_blank" rel="noopener">
            <img {strategy} alt="{title} 미리보기" src="{preview}">
            <span class="zoom" aria-hidden="true">↗</span></a>"""
    else:
        visual = f'<div class="visual missing">{CUBE}<span>미리보기 없음</span></div>'
    if (row["status"] == "published" and re.fullmatch(r"[a-z0-9_-]+:[a-z0-9가-힣-]+", key)
            and re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", revision)):
        option = "" if preview else " --preview-only"
        label = "제작 코드 받기" if preview else "미리보기 받기"
        cmd = f"{command_prefix} fetch {key}{option} --revision {revision}"
        command = (f'<details class="command"><summary>{label}</summary>'
                   f'<code>{escape(cmd)}</code>{_copy(cmd, "명령 복사")}</details>')
    tag_list = "".join(f'<button class="tag" data-tag="{escape(tag)}">#{escape(tag)}</button>'
                       for tag in tags[:6])
    extra = ""
    if parts or len(tags) > 6:
        more = escape(" · ".join(tags[6:]))
        names = escape(" · ".join(parts))
        extra = f'<details><summary>구성 요소 {len(parts):,}개 · 태그 {len(tags):,}개</summary>'
        extra += (f"<p>{names}</p>" if names else "") + (f"<p>{more}</p>" if more else "") + "</details>"
    provenance = f"<p>출처 <code>{source}</code></p>"
    if row.get("repo"):
        provenance += f"<p>저장소 <code>{escape(str(row['repo']))}</code></p>"
    if row.get("parent"):
        provenance += f"<p>원본 <code>{escape(str(row['parent']))}</code></p>"
    if revision:
        provenance += f"<p>리비전 <code>{escape(revision)}</code></p>"
    query = " ".join([key, row["id"], row["title"], row.get("description") or "", kind, status,
                      row.get("category") or "", row["source"], *tags, *parts, *parameters])
    return f"""
<article data-query="{escape(query)}" data-kind="{escape(row['kind'])}" data-source="{source}"
 data-status="{escape(row['status'])}" data-category="{category}">
 {visual}
 <div class="body">
  <div class="meta"><b>{kind}</b> {category}<span>{status} · {source}</span></div>
  <h2>{title}</h2>
  <div class="key"><code>{escape(key)}</code>{_copy(key, "ID 복사")}</div>
  <p>{description}</p>
  <div class="tags">{tag_list}</div>
  {_parameters(parameters)}
 </div>
 <footer>
  {command}{extra}
  <details><summary>출처와 버전</summary><p>항목 <code>{item}</code></p>{provenance}</details>
 </footer>
</article>"""


def _select(rows, key, label, labels=None):
    names = sorted({row.get(key) for row in rows if row.get(key)})
    if not names:
        return ""
    options = "".join(f'<option value="{escape(name)}">{escape((labels or {}).get(name, name))}</option>'
                      for name in names)
    return (f'<select aria-label="{label}" data-field="{key}">'
            f'<option value="">모든 {label}</option>{options}</select>')


def write_page(output: Path, rows: list[dict], *, home=None, script=None, kind=None):
    """Publish one HTML file. Rows come from the local catalog, including verified preview paths."""
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    only = kind == "material"
    channels = {channel for row in rows if row["kind"] == "material" for channel in row["maps"]}
    filters = "" if only else _select(rows, "source", "출처") + _select(rows, "status", "상태", STATUS)
    filters += _select(rows, "category", "분류", CATEGORIES if channels else None)
    title = "재질 라이브러리" if only else "모델 · 부품 · 재질" if channels else "모델과 부품"
    placeholder = "재질, 색상, 표면 특성 또는 모델 검색" if only else "이름, 태그 또는 ID 검색"
    tabs = ""
    for tab, name in ({"": "전체", **KIND} if not kind else {kind:KIND[kind]}).items():
        count = sum(1 for row in rows if not tab or row["kind"] == tab)
        if not kind and tab == "material" and not count:
            continue
        tabs += (f'<button data-kind="{tab}" aria-pressed="{str(not tab or tab == kind).lower()}">'
                 f'{name} <span>{count:,}</span></button>')
    script_hash = b64encode(sha256(SCRIPT.encode("utf-8")).digest()).decode("ascii")
    prefix = "python scripts/catalog.py"
    if home and script:
        def quote_arg(p):
            return "'" + str(p).replace("'", "''") + "'"
        prefix = f"python -B {quote_arg(script)} --home {quote_arg(home)}"
    cards = "".join(_card(output, row, prefix, i < 12) for i, row in enumerate(rows))
    empty = "검색 조건과 일치하는 항목이 없습니다." if rows else "등록된 항목이 없습니다."
    page = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none';
 img-src file:; style-src 'unsafe-inline'; script-src 'sha256-{script_hash}'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · MeshRecipe</title><style>{STYLE}</style></head>
<body class="{'solo' if only else ''}"><main>
<header>{CUBE}<b>MeshRecipe</b><span>카탈로그</span><small>오프라인 목록</small></header>
<h1>{title}</h1>
<div class="tools">
 <input type="search" id="q" placeholder="{placeholder}" aria-label="목록 검색">
 {filters}<button id="clear">초기화</button>
</div>
<nav aria-label="종류">{tabs}<output aria-live="polite">{len(rows):,}개 표시</output></nav>
{_viewer(channels) if channels else ""}
<div id="grid">{cards}</div>
<p class="empty" {"" if not rows else "hidden"}>{empty}</p>
<div id="message" role="status"></div>
</main><script>{SCRIPT}</script></body></html>"""
    atomic_text(output, page, replace=True)
    return output


STYLE = """
:root{color:#1a302f;background:#f4f6f4;font:15px/1.55 "Segoe UI","Malgun Gothic",sans-serif;
 --line:#d6deda;--ink:#006759;--soft:#516662}
*{box-sizing:border-box}body,h1,h2,p{margin:0}[hidden]{display:none!important}
main{max-width:1540px;margin:auto;padding:0 clamp(16px,4vw,68px) 7rem}
header,.tools,nav,.meta,.key,.tags{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
header{height:74px;border-bottom:1px solid var(--line);font-size:14px}
header svg{color:var(--ink);width:30px}header b{font-size:21px;letter-spacing:-.6px}
header span{padding-left:12px;border-left:1px solid #bccbc4;color:var(--soft)}
header small{margin-left:auto;color:var(--soft)}
h1{font-size:clamp(27px,3.4vw,38px);line-height:1.3;letter-spacing:-.052em;margin:34px 0 20px}
input,select,button{font:inherit;color:inherit;border:1px solid #c8d3cd;background:white;border-radius:8px}
input,select,#clear{padding:0 13px;height:44px;min-width:0}
input{flex:1 1 330px}select{max-width:100%;font-size:14px}button,select,summary{cursor:pointer}
button{padding:5px 10px}button:hover,select:hover{background:#e7efeb}
button:focus-visible,summary:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{
 outline:3px solid #2c8d7f;outline-offset:2px}
nav{margin:22px 0 18px;gap:3px}nav button{border:0;background:none;padding:7px 13px;font-weight:600}
nav button span{font:13px Consolas,monospace;margin-left:2px}
nav button[aria-pressed=true]{background:var(--ink);color:white}output{margin-left:auto;color:var(--soft);font-size:13px}
#grid{display:grid;gap:22px;grid-template-columns:repeat(3,minmax(0,1fr));align-items:start}
article{background:white;border:1px solid var(--line);border-radius:14px;overflow:hidden;
 box-shadow:0 2px 4px #20342805;overflow-wrap:anywhere}
.visual{display:grid;place-items:center;position:relative;background:#444b54;aspect-ratio:1.46;overflow:hidden}
img{width:100%;height:100%;object-fit:contain;position:absolute;inset:0}
.zoom{position:absolute;right:12px;bottom:12px;line-height:30px;width:30px;text-align:center;border-radius:50%;
 background:#15212b80;color:white;font-size:18px}.visual:hover .zoom{background:var(--ink)}
.missing{background:radial-gradient(circle,#c8d7d1 .8px,transparent 1px) 0 0/17px 17px,#e6ede9;
 color:#45635d;align-content:center;gap:8px;font-size:13px}.missing svg{width:46px}
.body{padding:20px}.meta{font-size:12px;gap:6px;color:var(--soft)}.meta b{color:var(--ink)}
.meta span{margin-left:auto}h2{margin:9px 0 6px;font-size:20px;letter-spacing:-.03em;line-height:1.38}
code,th,td{font:13px/1.5 Consolas,monospace}.key{color:var(--soft);justify-content:space-between}
.copy{font-size:12px;background:#fff;white-space:nowrap;padding:4px 9px}
p{font-size:14px;line-height:1.65;color:#3c504d;margin:12px 0;word-break:keep-all}
.tags{gap:5px}.tag{padding:4px 8px;border:none;background:#eff4f1;color:#315950;border-radius:5px;font-size:12px}
table{width:100%;text-align:left;border-collapse:collapse;margin-top:15px}
td,th{padding:6px 3px;border-bottom:1px solid #e7ece9}
thead th{font:600 12px/1.5 "Segoe UI","Malgun Gothic",sans-serif;color:var(--soft);background:#f4f7f5}
details{font-size:13px;border-top:1px solid #e7ece9;padding:0 20px}
details p{font-size:13px;margin:0 0 12px;max-height:160px;overflow:auto}summary{padding:12px 0;color:#415954}
.command summary{color:var(--ink);font-weight:bold}.command code{display:block;padding:10px;border-radius:6px;
 background:#eff4f1}.command .copy{margin:10px 0}.empty{text-align:center;padding:64px}
#message:not(:empty){position:fixed;bottom:24px;left:50%;transform:translateX(-50%);padding:10px 16px;
 color:white;background:#183c36;box-shadow:0 10px 25px #112a2133;border-radius:8px}
@media(min-width:1460px){#grid{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media(max-width:1050px){#grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:690px){#grid{grid-template-columns:minmax(0,1fr)}input{flex-basis:100%}
 header{height:60px}h1{margin:23px 0 14px}.tools{gap:6px}.tools select,#clear{flex:auto;padding:0 6px;font-size:13px}
 nav button{padding:7px 9px}output{font-size:12px}}
.solo header{height:62px}.solo h1{margin:22px 0 16px;font-size:31px}
.solo nav{margin:0;justify-content:flex-end}.solo nav button{display:none}
.solo output{margin-top:17px}.solo .channels{margin-top:-29px;padding-right:94px}
.solo .channels span{display:none}.channels{display:flex;justify-content:space-between;align-items:center;margin-bottom:18px}
.channels span,.measure{font-size:13px;color:var(--soft)}
[role=group]{display:flex;gap:3px;flex-wrap:wrap}
[data-map],[data-tile]{font-size:13px;padding:7px 13px;border:1px solid transparent;background:none}
[data-map][aria-pressed=true],[data-tile][aria-pressed=true]{background:#d8eae5;border-color:#b9dcd1;color:#005e4d;font-weight:700}
.material .visual{width:100%;border:0;border-radius:0;padding:0;aspect-ratio:1.88;background:#dfe6e3}
.material .visual img{object-fit:cover}.material .visual:focus-visible{outline-offset:-4px}
.material .zoom{top:10px;bottom:auto;right:10px;color:white;line-height:26px;width:26px}
.caption{padding:15px 17px}.caption h2{font-size:19px;margin:4px 0 8px}
.caption .meta{font-size:12px}.caption .swatch{display:flex;gap:5px;align-items:center;font:12px Consolas,monospace}
.swatch i{width:12px;height:12px;border-radius:50%;border:1px solid #0002}
.caption code{font-size:12px}.caption .copy{padding:3px 7px;font-size:11px}
.flag{position:absolute;bottom:12px;left:12px;border:1px solid #fff3c6;background:#fff3d8;
 color:#684714;font-size:12px;padding:3px 8px;font-weight:600;border-radius:5px}
dialog{border:0;padding:0;max-width:min(1080px,94vw);border-radius:16px;color:inherit;max-height:94vh}
dialog::backdrop{background:#0a211ee0}.inspector{display:grid;grid-template-columns:minmax(0,1fr) 365px;width:min(1080px,94vw)}
.large{background:#e5eae8;display:grid;position:relative;place-items:center;aspect-ratio:1;align-self:center}
.large .tiles{position:absolute;inset:0;margin:auto;background-repeat:repeat}
.details{padding:28px 24px 20px;background:white;position:relative}
.details h2{font-size:24px;margin:0 35px 6px 0}.close{position:absolute;right:18px;top:18px;font-size:22px;padding:0 9px}
.switch{margin:22px 0 8px}.measure{font-family:Consolas,monospace}.repeat{margin-top:10px}
.details dl{display:grid;grid-template-columns:auto 1fr;gap:7px 12px;border-top:1px solid var(--line);padding-top:16px;font-size:14px}
dt{color:var(--soft)}dd{margin:0;text-align:right;overflow-wrap:anywhere}
.note:not(:empty){background:#fff3d8;padding:12px;color:#684714;font-size:13px;border-radius:6px}
.details .tags{font-size:13px;color:var(--ink);overflow-wrap:anywhere}
@media(min-width:1180px){.materials #grid{grid-template-columns:repeat(4,minmax(0,1fr));gap:18px}}
@media(max-width:780px){.inspector{width:min(94vw,480px);display:block}.details{padding:16px}
 .close{position:fixed;top:4vh;right:6vw}.channels span{display:none}}
@media(max-width:520px){.solo .channels{margin:14px 0 12px;padding:0}.solo nav{float:right}
 [data-map],[data-tile]{padding:6px 8px}.channels{margin-top:12px}
 .solo output{margin-top:21px}nav{gap:0;row-gap:6px}nav button{font-size:13px;padding:7px 5px}}
"""

MATERIAL_SEARCH = f"""
const metalWords = {json.dumps(material_terms.METAL_WORDS)};
const metallicWords = {json.dumps(material_terms.METALLIC_WORDS)};
""" + r"""
const norm = s => s.normalize('NFC').toLocaleLowerCase('ko');
const tokens = s => s.match(/[\p{L}\p{N}]+/gu) || [];
function matchTerm(t,words){
  if(/^[0-9]+$/.test(t)) return words.includes(t);
  const prefix=/^[a-z0-9]+$/.test(t), metal=metalWords.includes(t);
  return words.some(w => !(metal && metallicWords.includes(w)) && (prefix ? w.startsWith(t) : w.includes(t)));
}
function materialFilter(query){
  if(/^material\/[a-z0-9가-힣-]+-v[0-9]{3,}$/.test(query)) return (_,ids) => ids.includes(query);
  const chunks = query.match(/[\p{L}\p{N}]+(?:-[\p{L}\p{N}]+)*/gu) || [];
  const codes = chunks.filter(s => s.includes('-') && /[0-9]$/.test(s));
  const terms = tokens(query).slice(0,48);
  return (words,ids) => codes.every(code => ids.includes(code)) && terms.every(t => matchTerm(t,words));
}
"""

SCRIPT = MATERIAL_SEARCH + r"""
const $ = s => document.querySelector(s), all = s => Array.from(document.querySelectorAll(s));
const search = $('#q'), tabs = all('nav button'), filters = all('select');
const cards = all('article').map(node => {
  const text = norm(node.dataset.query);
  return node.dataset.kind==='material' ? [node,tokens(text),JSON.parse(node.dataset.ids)] : [node,text];
});
const panel=$('dialog'), strip=$('.channels'), channelButtons=all('.channels button');
const materials=all('article.material').map(card=>[card,JSON.parse(card.dataset.info)]);
let channel, shown, selected, repeat=1;
function selectMap(name){
  channel=name;
  for(const button of channelButtons) button.setAttribute('aria-pressed',String(button.dataset.map===name));
  for(const [card,info] of materials){
    const active=name || info.first, row=info.maps[active];
    const img=card.querySelector('img'), msg=card.querySelector('.unavailable');
    img.hidden=!row?.url;
    msg.hidden=!!row?.url;
    msg.textContent=row?'이미지 확인 필요':'이 맵은 등록되지 않았어요';
    if(row?.url){
      img.alt=card.querySelector('h2').textContent+' '+channelButtons.find(b=>b.dataset.map===active).textContent;
      img.setAttribute('src',row.url);
    }else img.removeAttribute('src');
  }
}
function draw(){
  const row=shown.maps[selected], image=$('.large img'), tiles=$('.tiles');
  image.hidden=!row.url || repeat!==1;
  tiles.hidden=!row.url || repeat===1;
  $('.large span').hidden=!!row.url;
  if(row.url){
    image.setAttribute('src',row.url);
    tiles.style.backgroundImage='url("'+row.url+'")';
  }else{
    image.removeAttribute('src');
    tiles.style.backgroundImage='none';
  }
  const [width,height]=row.size, longest=Math.max(width,height);
  tiles.style.width=(100*width/longest)+'%';
  tiles.style.height=(100*height/longest)+'%';
  tiles.style.backgroundSize=(100/repeat)+'% '+(100/repeat)+'%';
  $('.measure').textContent=row.size.join(' × ')+' px  ·  '+row.mb;
  for(const b of all('.switch button')){
    b.hidden=!shown.maps[b.dataset.map];
    b.setAttribute('aria-pressed',String(b.dataset.map===selected));
    if(b.dataset.map===selected) image.alt=$('#mapTitle').textContent+' '+b.textContent;
  }
  $('.repeat').hidden=shown.uv || !row.url;
  for(const b of all('[data-tile]')) b.setAttribute('aria-pressed',String(Number(b.dataset.tile)===repeat));
}
if(panel){
  for(const b of channelButtons) b.onclick=()=>selectMap(b.dataset.map);
  for(const b of all('.switch button')) b.onclick=()=>{selected=b.dataset.map;draw()};
  for(const b of all('[data-tile]')) b.onclick=()=>{repeat=Number(b.dataset.tile);draw()};
  $('.close').onclick=()=>panel.close();
  panel.onclick=e=>{if(e.target===panel) panel.close()};
  for(const [card,info] of materials){
    card.querySelector('.visual').onclick=()=>{
      shown=info;selected=info.maps[channel]?channel:info.first;repeat=1;
      $('#mapTitle').textContent=card.querySelector('h2').textContent;
      const id=card.querySelector('code').textContent;
      $('.details code').textContent=id;
      $('.details .copy').dataset.copy=id;
      $('.details .copy span').textContent='ID 복사';
      const list=$('.details dl');list.replaceChildren();
      for(const [field,value] of Object.entries(info.detail)){
        if(value==null || value==='') continue;
        const dt=document.createElement('dt'),dd=document.createElement('dd');
        dt.textContent=field;dd.textContent=value;list.append(dt,dd);
      }
      $('.note').textContent=info.note;
      $('.details .tags').textContent=info.tags.map(t=>'#'+t).join('  ');
      draw();panel.showModal();panel.scrollTop=0;
    };
  }
}
function update(){
  const query = norm(search.value.trim()), words = query.split(/\s+/).filter(Boolean);
  const matches = materialFilter(query);
  const kind = $('nav [aria-pressed=true]').dataset.kind;
  document.body.classList.toggle('materials',kind==='material');
  if(strip) strip.hidden=kind!=='material';
  let count = 0;
  for(const [node,text,ids] of cards){
    node.hidden = (kind && node.dataset.kind !== kind)
      || filters.some(f => f.value && f.value !== node.dataset[f.dataset.field])
      || !(ids ? matches(text,ids) : words.every(w => text.includes(w)));
    if(!node.hidden) count++;
  }
  $('output').textContent = count.toLocaleString('ko') + '개 표시';
  $('.empty').hidden = count > 0;
}
function pick(button){
  if(panel){
    // Only the material tab has channel controls. In the mixed list show each card's own first map.
    const initial=button.dataset.kind==='material' ? channelButtons[0].dataset.map : null;
    if(channel!==initial) selectMap(initial);
  }
  for(const tab of tabs) tab.setAttribute('aria-pressed',String(tab === button));
  update();
}
tabs.forEach(button => button.onclick = () => pick(button));
filters.forEach(f => f.onchange = update);
search.oninput = update;
$('#clear').onclick = () => {search.value='';filters.forEach(f => f.value='');pick(tabs[0]);search.focus()};
let timer;
document.addEventListener('click',async e => {
  const button = e.target.closest('button');
  if(!button) return;
  if(button.dataset.tag){search.value=button.dataset.tag;update();search.focus()}
  const text = button.dataset.copy;
  if(!text) return;
  try{
    await navigator.clipboard.writeText(text);
    if(panel?.open) button.querySelector('span').textContent='복사됨';
    else $('#message').textContent = '클립보드에 복사했습니다.';
  }catch{
    const selection = window.getSelection(), range = document.createRange();
    range.selectNodeContents(button.parentElement.querySelector('code'));
    selection.removeAllRanges();selection.addRange(range);
    $('#message').textContent = '선택한 내용을 직접 복사해 주세요.';
  }
  clearTimeout(timer);timer=setTimeout(() => $('#message').textContent='',2300);
});
pick(tabs.find(button=>button.dataset.kind===location.hash.slice(1)) || tabs[0]);
"""
