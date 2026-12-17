"""A disposable SQLite search index over local snapshots and opt-in, pinned sources."""
import argparse
import ast
from contextlib import closing
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
import unicodedata

import glb_stats
import library
import material_catalog
import material_terms
import part_groups
import parts
import sources
import suggestions
from records import SCRIPTS, copy, data_home, digest, file_in, print_json, read, verify, write

GROUPS = ("바퀴 타이어 wheel wheels tire tyre", "걸쇠 래치 latch latches clasp 잠금쇠",
          "트레드 패턴 tread treads", "림 rim 휠", "로봇 robot", "산업용 industrial",
          "정비함 공구함 case toolbox", "상자 컨테이너 crate container box",
          "볼트 bolt bolts", "허브 hub", "스포크 spoke spokes", "손잡이 handle")
WORDS = {w: g.split() for g in GROUPS for w in g.split()}
LOCAL = ("local", "verified")


def split(key):
    alias, sep, name = key.partition(":")
    if not sep or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,31}", alias) or not sources.ID.fullmatch(name):
        raise ValueError("출처와 버전 ID를 지정하세요. 예) studio:industrial-wheel-v001")
    return alias, name


def tokens(text):
    return re.findall(r"[^\W_]+", text.casefold())[:48]


def metadata(home, root):
    yield from material_catalog.rows(home)
    for m in library.entries(root):
        yield dict(id=m["id"], kind="model", title=m["title"], category=m.get("route", "model"),
                   tags=m["tags"], parts=m["parts"], description=m["description"],
                   source="local", revision=m["hashes"]["model.blend"], status="accepted", parent=m.get("parent"),
                   preview_sha256=m["hashes"]["angle.png"])
    for p in sorted((home / "parts").glob("*-v*/state.json")):
        try:
            state = read(p)
            parts.check_state(state, p.parent.name)
            if state["status"] != "verified":
                continue
            manifest = p.with_name("manifest.json")
            m = read(manifest)
            if m["id"] != p.parent.name or digest(manifest) != state["manifest"]:
                raise ValueError("부품 메타데이터가 바뀌었습니다.")
            sources.validate_design(m)
            yield dict(m, source="verified", revision=state["manifest"], status="verified",
                       preview_sha256=state["proof"]["angle.png"])
        except (OSError, KeyError, TypeError, ValueError) as err:
            print(f"색인 제외  {p.parent.name}  {err}", file=sys.stderr)
    for registry in sorted((home / "sources").glob("*.json")):
        try:
            source = sources.get_source(home, registry.stem)
        except (OSError, KeyError, TypeError, ValueError) as err:
            print(f"색인 제외  {registry.stem}  {err}", file=sys.stderr)
            continue
        for m in source["items"]:
            yield dict(m, source=source["alias"], revision=source["revision"], status="published", repo=source["repo"])


def fingerprint(home, root):
    sig = sha256(b"catalog-v8\0" + str(root.resolve()).encode())
    for directory, pattern in ((root / "items", "*-v*/manifest.json"),
                               (home / "parts", "*-v*/state.json"), (home / "parts", "*-v*/manifest.json"),
                               (home / "sources", "*.json"),
                               (home / "materials", "[0-9]*/receipt.*"),
                               (home / "materials", "[0-9]*/items/*/manifest.json"),
                               (home / "materials", "[0-9]*/bindings/*.json")):
        for p in sorted(directory.glob(pattern)):
            stat = p.stat()
            sig.update(str((p, stat.st_size, stat.st_mtime_ns)).encode())
    return sig.hexdigest()


def index(home, root, force=False):
    path = home / "index" / "catalog.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = fingerprint(home, root)
    if path.is_file() and not force:
        try:
            with closing(sqlite3.connect(path)) as db:
                row = db.execute("SELECT stamp,fts FROM v1").fetchone()
                if row and row[0] == stamp:
                    db.execute("SELECT data,hints,category,design FROM items LIMIT 1").fetchone()
                    if row[1]:
                        db.execute("SELECT rowid FROM terms WHERE terms MATCH 'check' LIMIT 1").fetchone()
                    return path
        except sqlite3.DatabaseError:
            pass
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        fresh = Path(temp) / path.name
        with closing(sqlite3.connect(fresh)) as db, db:
            db.execute("CREATE TABLE items (key TEXT PRIMARY KEY, source TEXT, kind TEXT, body TEXT, "
                       "hints TEXT, data TEXT, category TEXT, design TEXT)")
            db.execute("CREATE INDEX part_category ON items(category,kind)")
            db.execute("CREATE INDEX scoped ON items(source, kind)")
            db.execute("CREATE TABLE v1(stamp TEXT, fts INTEGER)")
            try:
                db.execute("CREATE VIRTUAL TABLE terms USING fts5(body,hints,tokenize='unicode61')")
                fts = True
            except sqlite3.OperationalError as exc:
                if "no such module" not in str(exc):
                    raise
                fts = False
            for m in metadata(home, root):
                if m["kind"] == "material":
                    text = material_terms.search_text(m).casefold()
                    category, hints = part_groups.normalized(m["category"]), ""
                else:
                    text = " ".join([m["id"], m["title"], m["category"], *m["tags"], m["description"],
                                     *m["parts"], *m.get("components", []), *m.get("parameters", {})]).casefold()
                    m["key"] = m["source"] + ":" + m["id"]
                    split(m["key"])
                    hints = suggestions.index_terms(text, m)
                    category = part_groups.category(m["category"]) if m["kind"] == "part" else None
                db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                           (m["key"], m["source"], m["kind"], text, hints, json.dumps(m, ensure_ascii=False),
                            category, part_groups.design(m)))
            if fts:
                db.execute("INSERT INTO terms(rowid,body,hints) SELECT rowid,body,hints FROM items")
            db.execute("INSERT INTO v1 VALUES(?,?)", (stamp, fts))
        if stamp != fingerprint(home, root):
            raise ValueError("색인 중 목록이 변경됐습니다. 다시 검색하세요.")
        fresh.replace(path)
    return path


def preview(home, root, m):
    if (split(m["key"]) != (m["source"], m["id"]) or m["kind"] not in ("part", "model")):
        raise ValueError("색인 ID 또는 유형이 다릅니다. 색인을 재생성하세요.")
    if m["source"] == "local":
        base = library.item_dir(root, m["id"])
    elif m["source"] == "verified":
        base = file_in(home, "parts/" + m["id"])
    else:
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", m["revision"]):
            raise ValueError("리비전 형식 오류")
        base = file_in(home, f"sources/cache/{m['source']}/{m['revision']}/{m['kind']}s/{m['id']}")
    image = file_in(base, "angle.png")
    if image.is_file():
        expected = m["preview_sha256"] if m["source"] in LOCAL else m["files"]["angle.png"]
        if digest(image) != expected:
            raise ValueError(f"미리보기가 변경되었습니다  {m['key']}")
        return str(image.resolve())


def compatible(m, params):
    for name, value in (params or {}).items():
        rule = m.get("parameters", {}).get(name)
        if not isinstance(rule, dict) or not rule.get("min", -math.inf) <= value <= rule.get("max", math.inf):
            return False
        if rule.get("type") == "integer" and int(value) != value:
            return False
    return True


def search(home, root, query="", *, source=None, kind=None, limit=8, params=None, key=None, partial=False,
           exclude_local_models=False, category=None, previews=True, materials=None, cache=None):
    """Rank metadata. Never infer that an image matches or that downloaded code is safe.

    Pass a fresh material library and cache only to share this query's checks.
    """
    if limit is not None and not 1 <= limit <= 500:
        raise ValueError("결과 수는 1~500 사이여야 합니다.")
    if key is None and ":" in query and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}:[a-z0-9가-힣-]+", query):
        key = query
        query = ""
    query = unicodedata.normalize("NFC", query)
    candidate = query.strip().casefold()
    if key is None and candidate.startswith(material_catalog.PREFIX) and sources.ID.fullmatch(candidate.split("/", 1)[1]):
        key, query = candidate, ""
    terms = list(dict.fromkeys(tokens(query)))
    identifiers = material_terms.identifiers(query)
    groups = [WORDS.get(t, [t]) for t in terms]
    words = sorted({t for g in groups for t in g})
    path = index(home, root)
    clauses, bindings = [], []
    if category is not None:
        if kind == "material":
            clauses.append("category=?")
            category = part_groups.normalized(category)
            bindings.append(category)
        else:
            clauses.append("kind='part' AND category=?")
            bindings.append(part_groups.category(category))
    if exclude_local_models:
        clauses.append("source != 'local'")
    for col, val in (("key", key), ("source", source), ("kind", kind)):
        if val:
            clauses.append(col + "=?")
            bindings.append(val)
    with closing(sqlite3.connect(path)) as db:
        if words:
            fts = db.execute("SELECT fts FROM v1").fetchone()[0]
            # Korean compounds may contain a token in the middle. FTS handles other prefixes.
            substrings = [w for w in words if not fts or not w.isascii()]
            tests = ["instr(body,?) > 0" for _ in substrings]
            bindings += substrings
            if fts:
                tests.append("rowid IN (SELECT rowid FROM terms WHERE body MATCH ?)")
                bindings.append(" OR ".join(f'"{w}"*' for w in words))
            clauses.append("(" + " OR ".join(tests) + ")")
        sql = "SELECT key,kind,body,data FROM items" + (" WHERE " + " AND ".join(clauses) if clauses else "")
        result = []
        if cache is None:
            cache = {}
        for item_key, item_kind, body, raw in db.execute(sql, bindings):
            if item_kind == "material":
                # SQLite only shortlists candidates. A model number must belong to one
                # registered binding, never a combination of unrelated metadata fields.
                try:
                    materials = materials or material_catalog.Library(home)
                    m = material_catalog.checked_row(materials, item_key, json.loads(raw), cache)
                except material_catalog.ERRORS as err:
                    print(f"재질 색인 제외  {item_key}  {err}", file=sys.stderr)
                    continue
                if category is not None and part_groups.normalized(m["category"]) != category:
                    continue
                if exclude_local_models or (source and m["source"] != source):
                    continue
                if identifiers and not identifiers.issubset(material_terms.search_ids(m)):
                    continue
            else:
                m = json.loads(raw)
                if m["kind"] != item_kind or m["key"] != item_key:
                    continue
            if not compatible(m, params):
                continue
            if not terms:
                m.update(score=0, matched=[])
                result.append(m)
                continue
            title = " ".join([m["id"], m["title"], m["category"], *m["tags"]]).casefold()
            if m["kind"] == "material":
                fields = re.findall(r"[^\W_]+", material_terms.search_text(m).casefold())
                labels = re.findall(r"[^\W_]+", title)
                matches = [t for t in terms if material_terms.match(t, fields)]
                if not matches:
                    continue
                score = sum(4 + 4 * material_terms.match(t, labels) for t in matches)
            else:
                matches = [t for t, g in zip(terms, groups) if any(w in body for w in g)]
                score = sum(4 + 3 * any(w in title for w in WORDS.get(t, [t])) + (t in title)
                            for t in matches)
            if not key and len(terms) > 1 and len(terms) != len(matches) and not partial:
                continue
            if candidate in (m["id"], m["title"].casefold(), m["key"]):
                score += 1000
            m.update(score=score, matched=matches)
            result.append(m)
    result.sort(key=lambda m: (-m["score"], m["source"] not in LOCAL, *material_catalog.sort_key(m)))
    page = result[:limit]
    return with_previews(home, root, page, materials=materials, cache=cache) if previews else page


def with_previews(home, root, result, *, materials=None, cache=None):
    if cache is None:
        cache = {}
    for m in result:
        try:
            if m["kind"] == "material":
                m["previews"] = {}
                materials = materials or material_catalog.Library(home)
                paths = material_catalog.previews(materials, m, cache=cache)
                m["previews"] = paths
                m["preview_path"] = paths.get("base_color") if "base_color" in m["maps"] else next(iter(paths.values()), None)
            else:
                m["preview_path"] = preview(home, root, m)
        except material_catalog.ERRORS as err:
            # An unusable thumbnail must neither be displayed nor hide unrelated hits.
            print(f"미리보기 제외  {m['key']}  {err}", file=sys.stderr)
            m["preview_path"] = None
    return result


def suggest(home, root, query, *, source=None, kind="part", params=None, exclude_local_models=False,
            category=None, variants=False):
    """Return up to eight distinct review hints without fetching or opening previews."""
    query = query[:4096]
    plan = suggestions.features(query)
    terms = sorted(plan[0] | plan[1])
    if not terms:
        return []
    # Only models and parts participate in automatic geometry suggestions.
    conditions, args = ["kind IN ('model','part')"], []
    if category is not None:
        conditions.append("category=?")
        args.append(part_groups.category(category))
    elif kind != "model":
        inferred = part_groups.infer(query)
        if inferred:
            conditions.append("category=?" if kind == "part" else "(kind='model' OR category=?)")
            args.append(inferred)
    for col, val in (("source", source), ("kind", kind)):
        if val:
            conditions.append(col + "=?")
            args.append(val)
    if exclude_local_models:
        conditions.append("source != 'local'")
    ranked = []
    with closing(sqlite3.connect(index(home, root))) as db:
        if db.execute("SELECT fts FROM v1").fetchone()[0]:
            conditions.append("rowid IN (SELECT rowid FROM terms WHERE hints MATCH ?)")
            args.append(" OR ".join(f'"{t}"' for t in terms))
        # Without FTS5 the same set comparison runs over the scoped rows.
        sql = "SELECT hints,data,design FROM items WHERE " + (" AND ".join(conditions) or "1")
        for hints, raw, design in db.execute(sql, args):
            scored = suggestions.score(plan, set(hints.split()))
            if scored is None:
                continue
            item = json.loads(raw)
            if compatible(item, params):
                item["score"], item["matched"] = scored
                ranked.append((design, item))
    ranked.sort(key=lambda entry: (-entry[1]["score"], entry[1]["source"] not in LOCAL, entry[1]["key"]))
    return part_groups.select(ranked, query, variants=variants)


def review_batch(rows, *, more=False):
    """An empty second page is distinct from no evidence on the first."""
    if not rows:
        return "abstain", []
    page = rows[suggestions.FIRST:] if more else rows[:suggestions.FIRST]
    return ("review" if page else "exhausted"), page


def resolve(home, root, key, *, preview_only=False, revision=None):
    alias, name = split(key)
    found = search(home, root, key=key)
    if not found:
        raise ValueError(f"등록된 항목이 없습니다  {key}")
    m = found[0]
    if revision is not None and m["revision"] != revision:
        raise ValueError("리비전이 바뀌었습니다. 다시 검토하세요.")
    if (m["source"], m["id"]) != (alias, name):
        raise ValueError("색인 항목 ID가 일치하지 않습니다.")
    if alias == "local":
        local = library.read_entry(root, name)
        if local["hashes"]["model.blend"] != m["revision"]:
            raise ValueError("모델 리비전이 바뀌었습니다.")
        path = library.item_dir(root, name)
    elif alias == "verified":
        path = parts.verified(home, name)
        if digest(path / "manifest.json") != m["revision"]:
            raise ValueError("부품 버전이 바뀌었습니다.")
        m["files"] = read(path / "manifest.json")["files"]
    else:
        # Treat SQLite as a discovery hint. Only the validated registry defines paths and hashes.
        source = sources.get_source(home, alias)
        item = next((i for i in source["items"] if i["id"] == name), None)
        if not item or source["revision"] != m["revision"]:
            raise ValueError("원본과 색인 정보가 다릅니다. 색인을 재생성하세요.")
        m = dict(item, source=alias, revision=source["revision"], repo=source["repo"], key=key)
        path = sources.fetch(home, alias, name, preview_only=preview_only, revision=m["revision"])
    return m, path


def rebuild(home, root, key, out, revision, reviewed):
    if not reviewed or not revision:
        raise ValueError("받아 둔 코드와 rebuild.py 검토 후 --reviewed --revision SHA를 지정하세요.")
    alias, name = split(key)
    if alias in LOCAL or out.exists():
        raise ValueError("저장소의 모델과 새 출력 폴더를 지정하세요.")
    m, path = resolve(home, root, key, revision=revision)
    src = sources.get_source(home, alias)
    if m["kind"] != "model" or "rebuild.py" not in src["files"] or src["revision"] != revision:
        raise ValueError("해당 리비전의 모델과 rebuild.py가 필요합니다.")
    import job
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        staged = Path(temp) / "build"
        package = staged / "snapshot"
        copy(path.parents[1] / "rebuild.py", package / "rebuild.py")
        for f in m["files"]:
            copy(file_in(path, f), file_in(package, m["path"] + "/" + f))
        verify(package, src["files"])
        verify(package / m["path"], m["files"])
        job.invoke(job.blender_exe(), package / "rebuild.py", [name, "--out", staged], staged, staged / "build.log")
        verify(package, src["files"])
        verify(package / m["path"], m["files"])
        outputs = {f: file_in(staged, name + "/" + f) for f in ("model.blend", "model.glb")}
        if any(not p.is_file() or p.stat().st_size == 0 for p in outputs.values()):
            raise ValueError("재생성한 model.blend 또는 model.glb가 없거나 비어 있습니다.")
        glb_stats.measure(outputs["model.glb"])
        write(staged / "source.json", dict(key=key, revision=revision, files=m["files"], root=src["files"],
                                           outputs={f: digest(p) for f, p in outputs.items()}))
        staged.rename(out)
    return str(out / name)


def filters(raw):
    params = {}
    for value in raw:
        k, _, v = value.partition("=")
        if not k.isidentifier() or k in params or not math.isfinite(float(v)):
            raise ValueError("중복 없이 이름=숫자를 지정하세요.")
        params[k] = float(v)
    return params


def summary(src):
    return {**{k: src[k] for k in ("alias", "repo", "ref", "revision")}, "count": len(src["items"])}


def auto_refresh(home, *, now=None):
    """Only configured aliases are contacted. Failures keep the previous snapshot available."""
    now = time.time() if now is None else now
    failures = []
    for option in sorted((home / "sources" / "auto").glob("*.json")):
        try:
            path = sources._safe(home, "sources/auto/" + option.name)
            policy = read(path)
            hours = policy["hours"]
            if type(hours) is not int or not 1 <= hours <= 8760:
                raise ValueError("자동 갱신 간격이 범위를 벗어났습니다.")
            if policy["last"] + hours * 3600 > now:
                continue
            old = sources.get_source(home, option.stem)
            if (old["repo"], old["ref"]) != (policy["repo"], policy["ref"]):
                raise ValueError("자동 갱신 대상이 변경됐습니다.")
            # Count attempts so that an offline source cannot delay every job.
            write(path, dict(policy, last=now), replace=True)
            sources.sync(home, option.stem, old["repo"], old["ref"])
        except (OSError, TypeError, KeyError, ValueError) as err:
            failures.append(f"{option.stem}  {err}")
    return failures


def configure(home, src, hours):
    """Rebind an existing schedule on explicit sync, without opting in new sources."""
    path = sources._safe(home, f"sources/auto/{src['alias']}.json")
    if hours is None:
        if not path.exists():
            return
        policy = read(path)
        if policy["repo"] != src["repo"]:
            raise ValueError("자동 갱신 저장소가 다릅니다. --auto-hours로 다시 설정하세요.")
        hours = policy["hours"]
    if type(hours) is not int or not 0 <= hours <= 8760:
        raise ValueError("0~8760 사이 시간 단위로 지정하세요.")
    if hours:
        path.parent.mkdir(parents=True, exist_ok=True)
        write(path, dict(repo=src["repo"], ref=src["ref"], hours=hours, last=time.time()), replace=True)
    else:
        path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=data_home())
    parser.add_argument("--library", type=Path)
    sub = parser.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("sync")
    q.add_argument("alias")
    q.add_argument("repo")
    q.add_argument("--ref", default="main")
    q.add_argument("--force", action="store_true")
    q.add_argument("--auto-hours", type=int, help="작업 시작 때 목록 갱신 주기. 0은 끄기")
    sub.add_parser("refresh").add_argument("alias", nargs="?")
    sub.add_parser("unlink").add_argument("alias")
    sub.add_parser("sources")
    sub.add_parser("index")
    for mode in ("search", "suggest"):
        q = sub.add_parser(mode)
        q.add_argument("query", nargs="?", default="")
        choices = ["model", "part"] if mode == "suggest" else ["model", "part", "material"]
        q.add_argument("--kind", choices=choices, default="part" if mode == "suggest" else None)
        q.add_argument("--source")
        q.add_argument("--param", action="append", default=[])
        q.add_argument("--category", help="부품 분류 또는 --kind material의 재질 분류")
        if mode == "suggest":
            q.add_argument("--variants", action="store_true", help="같은 설계의 규격도 각각 표시")
            q.add_argument("--next", action="store_true", help="같은 조건에서 추가 후보 4~8위만 확인")
        else:
            q.add_argument("--limit", type=int, default=8)
            q.add_argument("--partial", action="store_true")
    q = sub.add_parser("browse")
    q.add_argument("--kind", choices=["model", "part", "material"])
    q.add_argument("--out", type=Path, required=True)
    for cmd in ("show", "fetch", "function", "rebuild"):
        q = sub.add_parser(cmd)
        q.add_argument("key")
        q.add_argument("--revision")
        if cmd == "fetch":
            q.add_argument("--preview-only", action="store_true")
        elif cmd == "function":
            q.add_argument("name")
            q.add_argument("--file")
        elif cmd == "rebuild":
            q.add_argument("--out", type=Path, required=True)
            q.add_argument("--reviewed", action="store_true")
    a = parser.parse_args()
    if getattr(a, "category", None) and a.kind == "model":
        parser.error("--category는 부품과 재질 검색에 사용할 수 있습니다.")
    home = a.home.expanduser().resolve()
    root = (a.library or home / "library").resolve()
    if a.cmd == "sync":
        if a.auto_hours is not None and not 0 <= a.auto_hours <= 8760:
            raise ValueError("자동 갱신 주기는 0~8760시간입니다.")
        src = sources.sync(home, a.alias, a.repo, a.ref, force=a.force)
        configure(home, src, a.auto_hours)
        result = summary(src)
    elif a.cmd == "sources":
        result = list(map(summary, sources.list_sources(home)))
    elif a.cmd == "refresh":
        aliases = [a.alias] if a.alias else [p.stem for p in sorted((home / "sources").glob("*.json"))]
        result, failures = [], []
        for alias in aliases:
            try:
                source = sources.get_source(home, alias)
                src = sources.sync(home, alias, source["repo"], source["ref"])
                configure(home, src, None)
                result.append(summary(src))
            except (OSError, KeyError, TypeError, ValueError) as err:
                failures.append(f"{alias}  {err}")
        if failures:
            updated = ", ".join(r["alias"] for r in result) or "없음"
            raise ValueError(f"갱신 완료  {updated}\n갱신 실패  " + "\n".join(failures))
    elif a.cmd == "unlink":
        sources.unlink(home, a.alias)
        configure(home, {"alias": a.alias}, 0)
        result = dict(unlinked=a.alias)
    elif a.cmd == "index":
        result = str(index(home, root, force=True))
    elif a.cmd == "browse":
        import catalog_browser
        if a.out.suffix.lower() != ".html":
            raise ValueError("목록을 저장할 .html 경로를 지정하세요.")
        catalog_browser.write_page(a.out.resolve(), search(home, root, limit=None, kind=a.kind),
                                   home=home, script=SCRIPTS / "catalog.py", kind=a.kind)
        result = str(a.out.resolve())
    elif a.cmd == "search":
        rows = search(home, root, a.query, source=a.source, kind=a.kind, limit=a.limit, params=filters(a.param),
                      partial=a.partial, category=a.category)
        fields = ("key", "kind", "title", "matched", "status", "revision", "preview_path")
        extra = ("id", "category", "mean_srgb", "mapping", "models", "previews")
        result = [{k:m[k] for k in (fields + extra if m["kind"] == "material" else fields)} for m in rows]
    elif a.cmd == "suggest":
        rows = suggest(home, root, a.query, source=a.source, kind=a.kind, params=filters(a.param),
                       category=a.category, variants=a.variants)
        status, page = review_batch(rows, more=a.next)
        result = dict(status=status, more=not a.next and len(rows) > len(page),
                      candidates=[{k: m[k] for k in ("key", "title", "matched", "revision", "preview_path")}
                                  for m in with_previews(home, root, page)])
    elif a.cmd == "show":
        result = search(home, root, key=a.key)
        if not result or a.revision is not None and a.revision != result[0]["revision"]:
            raise ValueError("지정한 항목 또는 리비전이 없습니다.")
        result = result[0]
    elif a.cmd == "rebuild":
        result = rebuild(home, root, a.key, a.out.resolve(), a.revision, a.reviewed)
    else:
        m, path = resolve(home, root, a.key, preview_only=getattr(a, "preview_only", False), revision=a.revision)
        if a.cmd == "function":
            filename = a.file or ("part.py" if m["kind"] == "part" else "base.py")
            files = (library.read_entry(root, m["id"])["hashes"] if m["source"] == "local"
                     else m["files"])
            if filename not in files or not filename.endswith(".py"):
                raise ValueError("패키지 내 검증된 Python 파일을 지정하세요.")
            code = file_in(path, filename).read_text(encoding="utf-8-sig")
            functions = [f for f in ast.parse(code).body if isinstance(f, ast.FunctionDef)]
            for f in functions:
                if f.name == a.name:
                    print(ast.get_source_segment(code, f))
                    return
            raise ValueError("함수 목록  " + ", ".join(f.name for f in functions))
        result = dict(key=a.key, revision=m["revision"], path=str(path / "angle.png" if a.preview_only else path))
    print_json(result)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, SyntaxError) as exc:
        sys.exit(str(exc))
