"""Local model library. No generated model code runs during search or registration."""
import argparse
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import re
import sys

from quality_gate import selection
from records import (data_home, SCRIPTS, STAGES, checked_spec, staged_output, read, write, verify,
                     verify_anchors, digest, copy, atomic_text)

ROOT = data_home() / "library"
ID = re.compile(r"[a-z0-9가-힣][a-z0-9가-힣-]{0,63}-v[0-9]{3,}")


def slug(name):
    clean = re.sub(r"[^a-z0-9가-힣]+", "-", name.casefold()).strip("-")[:64].rstrip("-")
    return clean or "model-" + sha256(name.encode()).hexdigest()[:10]


def item_dir(root, item_id):
    if not ID.fullmatch(item_id):
        raise ValueError(f"버전 ID를 확인하세요  {item_id}")
    folder = (root / "items" / item_id).resolve()
    if folder.parent != (root / "items").resolve():
        raise ValueError("라이브러리 경로를 확인하세요.")
    return folder


def _verify_files(folder, hashes):
    verify(folder, hashes)
    if "anchors.json" in hashes:
        pair = folder / "anchor-pair.json" if "anchor-pair.json" in hashes else None
        verify_anchors(pair, folder / "model.glb", folder / "anchors.json")


def read_entry(root, item_id, *, check=True):
    folder = item_dir(root, item_id)
    m = read(folder / "manifest.json")
    if (m["id"] != item_id or type(m["version"]) is not int or m["version"] < 1
            or f"{m['family']}-v{m['version']:03d}" != item_id):
        raise ValueError(f"등록 ID 불일치  {item_id}")
    required = {"model.blend", "model.glb", "base.py", "angle.png", "audit.json", "report.md"}
    if m["stage"] != "base":
        required.update(("refine.py", "base.blend"))
    if {"reuse/model.blend", "reuse/parts.json"} & m["hashes"].keys():
        required.update(("reuse/model.blend", "reuse/parts.json"))
    if "anchor-pair.json" in m["hashes"]:
        required.add("anchors.json")
    if missing := required.difference(m["hashes"]):
        raise ValueError(f"필수 파일 해시가 빠졌습니다  {item_id}  {', '.join(sorted(missing))}")
    if check:
        for name in ("anchors.json", "anchor-pair.json"):
            if name not in m["hashes"] and (folder / name).exists():
                raise ValueError(f"등록 시 검증하지 않은 {name}이 있습니다  {item_id}")
        if (folder / "parts").exists() or (folder / "recipe.lock.json").exists():
            import assembly
            if not assembly.snapshot(folder).keys() <= m["hashes"].keys():
                raise ValueError("조립한 부품의 해시가 누락됐습니다.")
        _verify_files(folder, m["hashes"])
        check_lineage(root, m)
    return m


def check_lineage(root, item):
    """Every parent must already exist here and match the snapshot used for this child."""
    seen = {item["id"]}
    while True:
        reuse = item.get("reuse") or {}
        parent_id = item.get("parent")
        if parent_id != reuse.get("id") or parent_id in seen:
            raise ValueError(f"부모 버전 연결 오류  {item['id']}")
        if not parent_id:
            return
        seen.add(parent_id)
        parent = read_entry(root, parent_id, check=False)
        if parent["family"] == item["family"] and parent["version"] >= item["version"]:
            raise ValueError(f"이전 버전 순서 오류  {parent_id}")
        for name, key in (("model.blend", "model_sha256"), ("base.py", "code_sha256")):
            expected = parent["hashes"][name]
            if reuse.get(key) != expected or digest(item_dir(root, parent_id) / name) != expected:
                raise ValueError(f"재사용한 원본과 다릅니다  {parent_id} / {name}")
        item = parent


def entries(root, *, check=False):
    items = root / "items"
    if not items.exists():
        return
    for folder in sorted(items.iterdir()):
        if folder.is_dir() and ID.fullmatch(folder.name):
            if not (folder / "manifest.json").is_file():
                raise ValueError(f"버전 명세가 누락되었습니다  {folder / 'manifest.json'}")
            yield read_entry(root, folder.name, check=check)


def words(s):
    return set(re.findall(r"[a-z0-9]+|[가-힣]+", s.casefold()))


def search(root, text, limit=6):
    """Rank metadata first. Terms found only in part names get a smaller weight."""
    keys = words(text)
    found = []
    for m in entries(root):
        name = words(" ".join([m["family"], m["title"], *m["tags"]]))
        body = words(m["description"])
        parts = words(" ".join(m["parts"]))
        def hit(t):
            if t in name:
                return 8
            if len(t) >= 2 and any(t in w or (len(w) >= 2 and w in t) for w in name):
                return 5
            if t in parts:
                return 3
            return 1 if t in body else 0
        score = sum(hit(t) for t in keys)
        if not keys or score or text == m["id"]:
            found.append((10000 if text == m["id"] else score, m))
    found.sort(key=lambda row: (row[0], row[1]["created"], row[1]["version"]), reverse=True)
    return [dict(id=m["id"], title=m["title"], tags=m["tags"], description=m["description"],
                 score=score, warnings=m["warnings"],
                 preview=str(item_dir(root, m["id"]) / "angle.png"))
            for score, m in found[:limit]]


def index(root):
    from catalog_view import render_catalog
    root.mkdir(parents=True, exist_ok=True)
    data = sorted(entries(root), key=lambda m: (m["created"], m["version"]), reverse=True)
    atomic_text(root / "index.html", render_catalog(root, data), replace=True)


def job_library(spec):
    """Resolve paths from signed job records without changing their original hashes."""
    root = Path(spec.get("library") or ROOT)
    if root.name == "library" and root.parent.name == "blender-fourview" and not root.parent.exists():
        renamed = root.parent.with_name("meshrecipe") / "library"
        if (renamed / "items").is_dir() and (renamed / "index.html").is_file():
            return renamed
    return root


def register(root, job, *, family=None, title=None, tags=None, description=None, stage=None):
    spec = checked_spec(job)
    root = (root or job_library(spec)).resolve()
    final = job / "final"
    hashes = {}
    stage, valid, _ = selection(job, legacy_stage=stage, delivery_hashes=hashes)
    base = valid["base"][0]
    picked, label, audit = valid[stage]
    family = slug(family or spec.get("family") or job.name)
    title = title or spec.get("title") or job.name
    tags = list(dict.fromkeys(tags or spec.get("tags", [])))
    description = description or spec.get("description") or spec["reason"]
    reuse = spec.get("reuse") or {}
    files = {name: final / name for name in hashes}
    files["report.md"] = final / "report.md"
    files.update({"base.py": base / "base.py", "base-handoff.md": base / "handoff.md"})
    if stage != "base":
        files.update({"refine.py": picked / "refine.py", "refine-handoff.md": picked / "handoff.md",
                      "base.blend": base / "model.blend"})
    # A copied starter that loads geometry must retain the exact input it opened.
    for name in ("reuse/model.blend", "reuse/parts.json"):
        if (base / name).is_file():
            files[name] = base / name
    import assembly
    files.update({key: base / key for key in assembly.snapshot(base)})
    hashes.update({k: digest(p) for k, p in files.items() if k not in hashes})
    versions = [m for m in entries(root) if m["family"] == family]
    for m in versions:
        if (m["hashes"] == hashes and m["title"] == title and m["tags"] == tags
                and m["description"] == description and m["parent"] == reuse.get("id")):
            read_entry(root, m["id"])
            index(root)
            return m["id"]
    version = max((m["version"] for m in versions), default=0) + 1
    item_id = f"{family}-v{version:03d}"
    check_lineage(root, dict(id=item_id, family=family, version=version,
                             parent=reuse.get("id"), reuse=reuse))
    dst = item_dir(root, item_id)
    mesh = audit["source"]
    manifest = dict(id=item_id, family=family, version=version, title=title, tags=tags,
                    description=description, route=spec["route"], stage=stage, label=label,
                    parent=reuse.get("id"), reuse=reuse, created=datetime.now().astimezone().isoformat(timespec="seconds"),
                    source_job=str(job), reference_hashes=spec["references"], blender=audit.get("blender"),
                    objects=mesh["objects"], triangles=mesh["triangles"], warnings=audit["warnings"],
                    parts=[r["name"] for r in mesh["meshes"]], hashes=hashes)
    with staged_output(dst, ".pending-") as pending:
        for key, source in files.items():
            copy(source, pending / key)
        _verify_files(pending, hashes)
        write(pending / "manifest.json", manifest)
    index(root)
    return item_id


def seed(root, job, m, mode, parts):
    """Stage local inputs. The caller must inspect and adapt the script before execution."""
    src = item_dir(root, m["id"])
    work = job / "base"
    for name in ("base.py", "refine.py", "base-handoff.md", "refine-handoff.md", "angle.png", "manifest.json"):
        if (src / name).is_file():
            copy(src / name, job / "source" / name)
    if mode == "code":
        copy(src / "base.py", work / "base.py")
        import assembly
        for key in assembly.snapshot(src):
            copy(src / key, work / key)
        for name in ("reuse/model.blend", "reuse/parts.json"):
            if name in m["hashes"]:
                copy(src / name, work / name)
    else:
        copy(src / "model.blend", work / "reuse" / "model.blend")
        write(work / "reuse" / "parts.json", parts)
        copy(SCRIPTS / "reuse_base.py", work / "base.py")
    return dict(id=m["id"], mode=mode, parts=parts,
                model_sha256=m["hashes"]["model.blend"], code_sha256=m["hashes"]["base.py"])


def discover(root, item_id, job):
    """Capture proposals separately. Never fail a valid model or execute a suggested function."""
    import extract
    import parts
    src = item_dir(root, item_id)
    report = dict(model=item_id, functions=[], packages=[], warnings=[])
    try:
        report["functions"] = extract.suggest(src / "base.py")
    except (OSError, ValueError, SyntaxError, RecursionError) as err:
        report["warnings"].append(str(err))
    for package in sorted((src / "parts").glob("*-v*")):
        try:
            state = parts.propose(data_home(), package, dict(source="local:" + item_id))
            report["packages"].append(dict(id=state["id"], status=state["status"]))
        except (OSError, KeyError, TypeError, ValueError, SyntaxError, AttributeError) as err:
            report["warnings"].append(str(err))
    dest = job / "part-candidates.json"
    try:
        if not dest.exists():
            write(dest, report)
        print("재사용 후보", dest)
    except OSError as err:
        print(f"후보 목록 저장 실패  {err}", file=sys.stderr)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, help="Library folder. Registration defaults to the job's library.")
    commands = p.add_subparsers(dest="action", required=True)
    query = commands.add_parser("search")
    query.add_argument("text", nargs="?", default="")
    query.add_argument("--limit", type=int, default=6)
    show = commands.add_parser("show")
    show.add_argument("id")
    enroll = commands.add_parser("register")
    enroll.add_argument("--job", type=Path, required=True)
    enroll.add_argument("--stage", choices=STAGES)
    for key in ("family", "title", "description"):
        enroll.add_argument("--" + key)
    enroll.add_argument("--tag", action="append")
    commands.add_parser("index")
    commands.add_parser("verify")
    args = p.parse_args()
    root = (args.root or ROOT).resolve()
    try:
        if args.action == "search":
            hits = search(root, args.text, args.limit)
            if not hits:
                print("검색 결과 없음")
            for hit in hits:
                print(hit["id"], hit["title"], "·", ", ".join(hit["tags"]))
                print(" ", hit["description"], hit["warnings"] or "")
                print(" ", hit["preview"])
        elif args.action == "show":
            m = read_entry(root, args.id)
            print(item_dir(root, args.id))
            for key in ("title", "description", "tags", "parent", "route", "stage", "warnings", "parts"):
                print(key, m[key])
        elif args.action == "register":
            job = args.job.resolve()
            item_id = register(args.root, job, family=args.family, title=args.title,
                               tags=args.tag, description=args.description, stage=args.stage)
            print(item_id)
            discover(args.root or job_library(read(job / "job.json")), item_id, job)
        elif args.action == "verify":
            print("검증 완료", [m["id"] for m in entries(root, check=True)])
        else:
            index(root)
            print(root / "index.html")
    except (ValueError, KeyError, OSError) as err:
        p.error(str(err))


if __name__ == "__main__":
    if sys.platform == "win32" and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    main()
