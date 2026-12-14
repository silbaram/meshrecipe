"""휴대 가능한 Blender 모델 목록. 생성한 HTML은 라이브러리 루트에 저장한다."""

from html import escape
from pathlib import Path
from urllib.parse import quote


ROUTES = {"simple": "간단", "precision": "정밀"}
STAGES = {"base": "기본형", "refined": "정리본", "retry": "재작업본"}


def _icon(name: str) -> str:
    return f'<svg aria-hidden="true"><use href="#{name}"/></svg>'


def _strings(values) -> list[str]:
    if isinstance(values, str):
        values = [values]
    return [str(v).strip() for v in values or [] if str(v).strip()]


def _card(item: dict, old: bool) -> str:
    key = item["id"]
    if not key or key in (".", "..") or any(c in key for c in "/\\:\x00\r\n"):
        raise ValueError("라이브러리 ID가 올바르지 않습니다.")
    folder = f'items/{quote(key, safe="")}/'
    title = escape(item["title"])
    route = item["route"]
    stage = item["stage"]
    tags = _strings(item.get("tags"))
    parts = _strings(item.get("parts"))
    warnings = _strings(item.get("warnings"))
    description = item.get("description") or ""
    searchable = " ".join([key, item["family"], item["title"], description, *tags, *parts])
    files = ["model.blend", "model.glb", "base.py"]
    if stage != "base":
        files.append("refine.py")
    files.append("manifest.json")
    links = "".join(f'<a href="{folder}{f}" target="_blank" rel="noopener">{f}</a>' for f in files)
    tag_list = "".join(f'<button class="tag">#{escape(tag)}</button>' for tag in tags)
    notes = ""
    if warnings:
        lines = "".join(f"<li>{escape(s)}</li>" for s in warnings)
        notes = f'<details class="warn"><summary>확인할 사항 {len(warnings)}건</summary><ul>{lines}</ul></details>'
    part_list = ""
    if parts:
        names = "".join(f'<li>{escape(p)}</li>' for p in parts)
        preview = escape(" · ".join(parts[:3]))
        part_list = f"""<details class="parts"><summary>부품 {len(parts):,}개
            <span>{preview}</span></summary><ul>{names}</ul></details>"""
    parent = item.get("parent")
    source = f'<div class="parent">원본 <code>{escape(parent)}</code></div>' if parent else ""
    summary = f"<p>{escape(description)}</p>" if description else ""
    identifier = escape(key)
    version = f'v{int(item["version"]):03}'
    date = escape(str(item.get("created", ""))[:10])
    return f"""
    <article data-route="{escape(route)}" data-old="{int(old)}" data-search="{escape(searchable)}">
      <a class="render" target="_blank" rel="noopener" href="{folder}angle.png" aria-label="{title} 사선 렌더 확대">
        <img src="{folder}angle.png" alt="{title} 사선 렌더" loading="lazy" decoding="async">
        <span>{ROUTES[route]}</span>{_icon("expand")}
      </a>
      <div class="info">
        <header><h2>{title}</h2><code>{version}</code></header>
        <div class="meta"><span>{STAGES[stage]}</span><span>오브젝트 {int(item["objects"]):,}개</span>
          <span>삼각형 {int(item["triangles"]):,}개</span><time>{date}</time></div>
        {summary}<div class="tags">{tag_list}</div>{notes}{source}{part_list}
      </div>
      <footer>
        <div class="actions">
          <button class="copy" aria-label="ID 복사 {identifier}" title="ID 복사">{_icon("copy")}<code>{identifier}</code></button>
          <button class="reuse" title="Codex에 붙여 넣을 요청문 복사">{_icon("reuse")}재사용 요청 복사</button>
        </div>
        <nav aria-label="{title} {version} 파일">{links}</nav>
      </footer>
    </article>"""


def render_catalog(root: Path, entries: list[dict]) -> str:
    """Return an offline index for root/items. All URLs stay relative when moved."""
    latest: dict[str, int] = {}
    for item in entries:
        family = item["family"]
        latest[family] = max(latest.get(family, 0), int(item["version"]))
    order = sorted(entries, key=lambda e: (e.get("created", ""), int(e["version"])), reverse=True)
    cards = "".join(_card(e, int(e["version"]) < latest[e["family"]]) for e in order)
    if not cards:
        return _HEAD + '<div class="empty"><h2>아직 저장한 모델이 없습니다</h2><p>모델을 등록하면 렌더와 제작 코드가 여기에 표시됩니다.</p></div></main></body></html>'
    older = len(entries) - len(latest)
    history = f'<label><input type="checkbox" id="older">이전 버전 포함 ({older})</label>' if older else ""
    filters = "".join(
        f'<button data-filter="{key}" aria-pressed="{str(not key).lower()}">{label}<span></span></button>'
        for key, label in {"": "전체", **ROUTES}.items()
    )
    grid = "grid small" if len(latest) <= 2 else "grid"
    return _HEAD + f"""
      <section id="tools" aria-label="검색 및 필터" hidden>
        <label class="search">{_icon("search")}<input type="search" aria-label="모델 검색"
            placeholder="모델명, ID, 태그, 부품 검색" id="query"></label>
        <div class="filters" role="group" aria-label="제작 방식">{filters}</div>{history}
      </section>
      <div class="{grid}">{cards}</div>""" + _END


_HEAD = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>모델 라이브러리 · Blender Fourview</title>
<style>
:root { color-scheme:dark; --bg:#111417; --box:#1b1f23; --edge:#32383e; --sub:#acb5bd; --ink:#f3f5f6; --accent:#ffb769 }
* { box-sizing:border-box }
[hidden] { display:none!important }
body { margin:0; background:var(--bg); color:var(--ink); font:14px/1.55 "Segoe UI","Malgun Gothic",sans-serif; word-break:keep-all; overflow-wrap:anywhere }
main { position:relative; max-width:1360px; margin:auto; padding:clamp(24px,4vw,60px) clamp(14px,4vw,52px) 64px }
button,input,a { color:inherit; font:inherit; border:0; background:none; padding:0 }
button,a,label,input[type=checkbox],summary { cursor:pointer }
button,a { display:inline-flex; align-items:center; gap:7px; text-decoration:none }
button:hover,a:hover,summary:hover { color:var(--accent) }
:focus-visible { outline:2px solid var(--accent); outline-offset:3px }
svg { width:17px; height:17px; flex:none; stroke:currentColor; stroke-width:1.7; fill:none; stroke-linecap:round; stroke-linejoin:round }
h1,h2,p { margin:0 }
h1 { font-size:clamp(25px,3vw,34px); letter-spacing:-.055em; line-height:1.25 }
h2 { font-size:20px; letter-spacing:-.035em; line-height:1.4 }
code,nav a { font:13px/1.45 Consolas,"Courier New",monospace }
.brand { display:flex; align-items:center; gap:12px; margin-bottom:24px }
.brand svg { width:43px; height:43px; color:var(--accent); stroke-width:1.4 }
.brand code { font-size:13px; color:var(--sub) }
#tools,.filters,.search,label,header,.meta,.actions,.tags,nav { display:flex; align-items:center; gap:10px }
#tools { margin-bottom:22px; gap:18px; flex-wrap:wrap; border-bottom:1px solid var(--edge) }
#tools>label:last-child { margin-left:auto; color:var(--sub); font-size:13px; padding-bottom:12px }
input[type=checkbox] { accent-color:var(--accent); margin:0; width:16px; height:16px }
.search { position:absolute; top:calc(clamp(24px,4vw,60px) + 10px); right:clamp(14px,4vw,52px); width:min(42%,390px);
  padding:0 14px; background:var(--box); border:1px solid #3c444b; border-radius:9px; cursor:text; color:var(--sub) }
.search:focus-within { border-color:var(--accent) }
.search input { min-width:0; flex:1; height:42px; outline:none; color:var(--ink) }
.search input::placeholder { color:var(--sub) }
.filters { gap:22px }
.filters button { color:var(--sub); padding:6px 2px 12px; border-bottom:2px solid transparent; font-weight:600 }
.filters button:is([aria-pressed=true],:hover) { color:var(--accent); border-color:currentColor }
.filters span { font:13px Consolas,monospace }
.grid { display:grid; gap:22px; grid-template-columns:repeat(auto-fill,minmax(min(100%,364px),1fr)); align-items:start }
@media(min-width:816px) { .grid.small { grid-template-columns:repeat(2,minmax(0,1fr)) } }
article { min-width:0; background:var(--box); border-radius:14px; border:1px solid var(--edge); overflow:hidden }
.render { display:block; position:relative; background:#434c55; cursor:zoom-in }
.render img { display:block; width:100%; height:clamp(234px,23vw,326px); object-fit:contain }
.render :is(span,svg) { position:absolute; top:14px; background:#111417b3; border-radius:6px; color:var(--ink) }
.render span { left:14px; padding:4px 10px; font-size:12px }
.render svg { right:14px; width:27px; height:27px; padding:6px }
.render:hover svg { background:var(--ink); color:var(--bg) }
.info,footer { padding:18px 20px }
header { justify-content:space-between }
header code { color:var(--accent); font-size:14px }
.meta,.parent { font-size:12px; color:var(--sub); margin-top:6px; flex-wrap:wrap; gap:3px 12px }
time { margin-left:auto }
.info p { margin-top:12px; color:#d7dce0 }
.tags:not(:empty) { margin-top:10px; flex-wrap:wrap; gap:4px 12px; font-size:13px; color:#b4c7d6 }
.tag:hover { text-decoration:underline }
details { margin-top:14px; font-size:13px }
summary { display:flex; align-items:center; gap:12px; list-style:none }
summary::-webkit-details-marker { display:none }
summary::after { content:""; width:6px; height:6px; margin:0 3px 4px auto; border:solid currentColor; border-width:0 1.5px 1.5px 0; transform:rotate(45deg); flex:none }
details[open] summary::after { transform:rotate(225deg); margin-bottom:-4px }
summary span { color:var(--sub); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; flex:1; min-width:0 }
details[open] summary span { visibility:hidden }
ul { margin:10px 0 0; padding-left:16px }
.parts ul { display:grid; grid-template-columns:repeat(auto-fill,minmax(min(100%,156px),1fr)); gap:3px 12px; font:12px/1.65 Consolas,monospace; color:#cbd3db; max-height:220px; overflow:auto; padding:10px 12px; background:var(--bg); border-radius:6px; list-style:none }
.warn { color:#ffc481 }
footer { border-top:1px solid var(--edge); padding-block:14px }
.actions { justify-content:space-between; flex-wrap:wrap; gap:8px }
.copy { max-width:100%; color:#d2d9df; text-align:left; padding:6px 0 }
.copy code { min-width:0; overflow-wrap:anywhere }
.reuse,.empty button,dialog button { border-radius:7px; padding:8px 12px; background:var(--accent); color:#20180f; font-weight:650; font-size:13px }
.reuse:hover,.empty button:hover,dialog button:hover { background:#ffd19f; color:#19130a }
nav { flex-wrap:wrap; gap:2px 13px; margin-top:10px }
nav a { font-size:12px; padding-block:4px; color:var(--sub); text-decoration:underline; text-underline-offset:4px; text-decoration-color:#52606b }
nav a:nth-child(-n+2) { color:#e4e9ed }
nav a:hover { color:var(--accent) }
.empty { text-align:center; padding:80px 12px; color:var(--sub); border:1px dashed var(--edge); border-radius:14px }
.empty h2 { color:var(--ink); margin-bottom:12px }
#status { position:fixed; bottom:26px; left:50%; transform:translateX(-50%); background:#ebf0f3; color:#12171b; padding:10px 20px; border-radius:8px; box-shadow:0 4px 26px #0006 }
#status:empty { display:none }
dialog { background:var(--box); color:inherit; border:1px solid var(--edge); border-radius:12px; width:min(470px,92vw) }
dialog::backdrop { background:#0009 }
textarea { display:block; width:100%; height:9em; padding:10px; margin:10px 0; font:inherit }
@media(max-width:740px) {
 .brand { margin-bottom:18px }
 .search { position:static; width:100% }
 #tools { gap:12px; margin-bottom:16px }
 .filters { gap:12px }
 .filters button { gap:4px }
 #tools>label:last-child { gap:6px; font-size:12px; padding-top:5px }
 .render img { height:min(71vw,300px) }
 .info,footer { padding:14px }
}
@media(max-width:390px) { .reuse { width:100%; justify-content:center } time { margin-left:0 } }
</style></head>
<body>
<svg xmlns="http://www.w3.org/2000/svg" aria-hidden="true" style="display:none">
 <symbol id="box" viewBox="0 0 32 32"><path d="M16 2 29 9.5V23L16 30 3 23V9.5ZM3 9.5l13 7L29 9.5M16 16.5V30M9.5 6l13 7v6.5l-6.5 3.6"/></symbol>
 <symbol id="search" viewBox="0 0 24 24"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></symbol>
 <symbol id="copy" viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 5c0-1.2-.8-2-2-2H5C4 3 3 4 3 5v9c0 1.2.8 2 2 2"/></symbol>
 <symbol id="reuse" viewBox="0 0 24 24"><path d="M4 11a8 8 0 1 1 2 7M4 5v6h6"/></symbol>
 <symbol id="expand" viewBox="0 0 24 24"><path d="M8 3H3v5m0 8v5h5m8 0h5v-5m0-8V3h-5"/></symbol>
</svg>
<main>
<div class="brand"><svg aria-hidden="true"><use href="#box"/></svg>
 <div><code>$blender-fourview</code><h1>모델 라이브러리</h1></div></div>"""

_END = r"""
<div class="empty" id="none" hidden><h2>조건에 맞는 모델이 없습니다</h2>
  <button id="reset">검색과 필터 초기화</button></div>
<div id="status" role="status"></div>
<dialog><form method="dialog">
  <label for="manual">자동으로 복사할 수 없습니다. 선택된 내용을 직접 복사해 주세요.</label>
  <textarea id="manual" readonly></textarea><button>닫기</button>
</form></dialog>
</main>
<script>
const $ = (selector) => document.querySelector(selector);
const normalize = value => value.normalize("NFKC").toLowerCase();
const query = $("#query"), older = $("#older"), buttons = [...document.querySelectorAll("[data-filter]")];
const cards = [...document.querySelectorAll("article")].map(el => ({
  el, text: normalize(el.dataset.search), route: el.dataset.route, old: el.dataset.old === "1"
}));
let route = "", timer;
function filter() {
  const terms = normalize(query.value).trim().split(/\s+/);
  const counts = {"": 0, simple: 0, precision: 0};
  for (const item of cards) {
    const match = (!item.old || older?.checked) && terms.every(t => item.text.includes(t));
    if (match) {
      counts[""]++;
      counts[item.route]++;
    }
    item.el.hidden = !match || !!route && route !== item.route;
  }
  for (const button of buttons) {
    const key = button.dataset.filter;
    button.setAttribute("aria-pressed", String(route === key));
    button.querySelector("span").textContent = counts[key];
  }
  $("#none").hidden = !!counts[route];
}
for (const button of buttons) {
  button.onclick = () => { route = button.dataset.filter; filter(); };
}
query.oninput = filter;
if (older) older.onchange = filter;
$("#reset").onclick = () => {
  route = query.value = "";
  if (older) older.checked = false;
  filter();
  query.focus();
};
async function copy(value, message) {
  try {
    await navigator.clipboard.writeText(value);
    clearTimeout(timer);
    $("#status").textContent = message;
    timer = setTimeout(() => $("#status").textContent = "", 2200);
  } catch {
    $("#manual").value = value;
    $("dialog").showModal();
    $("#manual").select();
  }
}
for (const {el} of cards) {
  const id = el.querySelector(".copy code").textContent;
  const prompt = `$blender-fourview 라이브러리에서 ${id} 모델과 제작 코드를 불러와 주세요. 원본은 보존하고 변경한 모델과 코드는 새 버전으로 저장해 주세요. [변경할 내용을 적어 주세요]`;
  el.querySelector(".copy").onclick = () => copy(id, "모델 ID를 복사했습니다.");
  el.querySelector(".reuse").onclick = () => copy(prompt, "재사용 요청문을 복사했습니다.");
  for (const tag of el.querySelectorAll(".tag")) {
    tag.onclick = () => { query.value = tag.textContent.slice(1); filter(); query.focus(); };
  }
}
$("#tools").hidden = false;
filter();
</script>
</body></html>"""
