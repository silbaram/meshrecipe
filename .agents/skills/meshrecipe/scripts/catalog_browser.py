"""A static, local-only model and part browser. No network or repository code execution."""
from base64 import b64encode
from hashlib import sha256
from html import escape
import os
from pathlib import Path
import re
from urllib.parse import quote

from records import atomic_text

STATUS = {"accepted": "채택 모델", "verified": "검증 부품", "published": "저장소"}
KIND = {"model": "모델", "part": "부품"}
CUBE = """<svg aria-hidden="true" viewBox="0 0 32 32" fill="none" stroke="currentColor"
 stroke-width="1.8" stroke-linejoin="round"><path d="M16 2 29 9v14l-13 7-13-7V9zM3 9l13 7 13-7M16 16v14"/>
 <path d="M10 5.7 23 12.5v7L10 26.6z" fill="currentColor" stroke="none" opacity=".4"/></svg>"""


def _preview(output, value):
    """Only point to a local PNG. Reject UNC paths before any filesystem access."""
    if not value or str(value).startswith(("//", "\\\\")):
        return None
    file = Path(value)
    if not file.is_absolute() or file.suffix.lower() != ".png":
        return None
    try:
        path = file.resolve(strict=True)
        if str(path).startswith(("//", "\\\\")) or path.suffix.lower() != ".png" or not path.is_file():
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


def _card(output, row, command_prefix, eager):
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


def write_page(output: Path, rows: list[dict], *, home=None, script=None):
    """Publish one HTML file. Rows come from the local catalog, including verified preview paths."""
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    filters = (_select(rows, "source", "출처") + _select(rows, "status", "상태", STATUS)
               + _select(rows, "category", "분류"))
    tabs = ""
    for kind, name in {"": "전체", **KIND}.items():
        count = sum(1 for row in rows if not kind or row["kind"] == kind)
        tabs += (f'<button data-kind="{kind}" aria-pressed="{str(not kind).lower()}">'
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
<title>모델과 부품 · MeshRecipe</title><style>{STYLE}</style></head>
<body><main>
<header>{CUBE}<b>MeshRecipe</b><span>카탈로그</span><small>오프라인 목록</small></header>
<h1>모델과 부품</h1>
<div class="tools">
 <input type="search" id="q" placeholder="이름, 부품, 태그 또는 ID 검색" aria-label="목록 검색">
 {filters}<button id="clear">초기화</button>
</div>
<nav aria-label="종류">{tabs}<output aria-live="polite">{len(rows):,}개 표시</output></nav>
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
"""

SCRIPT = r"""
const $ = s => document.querySelector(s), all = s => Array.from(document.querySelectorAll(s));
const search = $('#q'), tabs = all('nav button'), filters = all('select');
const norm = s => s.normalize('NFC').toLocaleLowerCase('ko');
const cards = all('article').map(node => [node, norm(node.dataset.query)]);
function update(){
  const words = norm(search.value).split(/\s+/).filter(Boolean);
  const kind = $('nav [aria-pressed=true]').dataset.kind;
  let count = 0;
  for(const [node,text] of cards){
    node.hidden = (kind && node.dataset.kind !== kind)
      || filters.some(f => f.value && f.value !== node.dataset[f.dataset.field])
      || !words.every(w => text.includes(w));
    if(!node.hidden) count++;
  }
  $('output').textContent = count.toLocaleString('ko') + '개 표시';
  $('.empty').hidden = count > 0;
}
function pick(button){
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
    $('#message').textContent = '클립보드에 복사했습니다.';
  }catch{
    const selection = window.getSelection(), range = document.createRange();
    range.selectNodeContents(button.parentElement.querySelector('code'));
    selection.removeAllRanges();selection.addRange(range);
    $('#message').textContent = '선택한 내용을 직접 복사해 주세요.';
  }
  clearTimeout(timer);timer=setTimeout(() => $('#message').textContent='',2300);
});
update();
"""
