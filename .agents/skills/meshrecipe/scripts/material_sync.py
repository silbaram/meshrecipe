"""Sync selected immutable material versions via an isolated, commit-pinned Git snapshot."""
import argparse
from hashlib import sha1, sha256
import json
from pathlib import Path
import sys

from material_format import image_spec, validate_binding, validate_image, validate_manifest, version
from material_git import Snapshot
from material_library import Library, check_links, require
from records import data_home, print_json
from sources import CATALOG_LIMIT, HASH, MIB, _json

CATALOG = "materials/catalog.json"
ATTR = "materials/.gitattributes"
BINARY = b"** -text -filter -ident -working-tree-encoding\n"
IMAGE_LIMIT = 100 * MIB


def item_path(name):
    return f"materials/items/{name}/manifest.json"


def image_path(pin):
    return "materials/images/" + pin


def binding_path(pin):
    return f"materials/bindings/{pin}.json"


def encode(doc):
    return (json.dumps(doc, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


def same_blob(remote, path, data):
    # Git object IDs check reuse without downloading the remote file. The library pins SHA-256.
    oid = sha1(f"blob {len(data)}\0".encode(), usedforsecurity=False)
    oid.update(data)
    require(remote.files.get(path) == oid.hexdigest(), f"Git 파일 내용이 다릅니다  {path}")


def inventory(remote):
    if not remote.files:
        return dict(schema=1, kind="material-catalog", items={}, images={}, bindings={})
    require(CATALOG in remote.files, "기존 materials 폴더에 재질 목록이 없습니다.")
    same_blob(remote, ATTR, BINARY)
    index = _json(remote.read(CATALOG, CATALOG_LIMIT))
    fields = {"items", "images", "bindings"}
    require(isinstance(index, dict) and set(index) == fields | {"schema", "kind"}
            and type(index["schema"]) is int and index["schema"] == 1 and index["kind"] == "material-catalog"
            and all(isinstance(index[k], dict) for k in fields), "지원하지 않는 재질 목록입니다.")
    paths = {CATALOG, ATTR}
    for name, pin in index["items"].items():
        version(name)
        require(isinstance(pin, str) and HASH.fullmatch(pin), f"명세 해시 오류  {name}")
        paths.add(item_path(name))
    for pin, size in index["images"].items():
        require(HASH.fullmatch(pin) and type(size) is int and 0 < size <= IMAGE_LIMIT,
                "이미지 해시 또는 크기 오류")
        paths.add(image_path(pin))
    for pin, label in index["bindings"].items():
        require(HASH.fullmatch(pin) and isinstance(label, str) and label.strip(), "연결 기록 오류")
        paths.add(binding_path(pin))
    require(paths == remote.files.keys(), "재질 목록과 Git 파일 구성이 다릅니다.")
    return index


def status(lib, index):
    items = index["items"]
    common = lib.items.keys() & items.keys()
    conflicts = sorted(k for k in common if lib.items[k][1] != items[k])
    return dict(local_only=sorted(lib.items.keys() - items.keys(), key=version),
                remote_only=sorted(items.keys() - lib.items.keys(), key=version),
                conflicts=conflicts, matched=len(common) - len(conflicts),
                remote_bindings={k: v for k, v in index["bindings"].items() if k not in lib.bindings},
                local_bindings={k: v for k, (_, v) in lib.bindings.items() if k not in index["bindings"]},
                remote_images=len(index["images"]), remote_image_bytes=sum(index["images"].values()))


def checked_json(remote, path, pin, validate):
    raw = remote.read(path, CATALOG_LIMIT)
    require(sha256(raw).hexdigest() == pin, f"원격 기록의 SHA-256 불일치  {path}")
    doc = _json(raw)
    validate(doc)
    return raw, doc


def selection(lib, remote, index, names, bindings, *, upload):
    """Resolve bindings first. Pin every dependency and check conflicts before any image transfer."""
    items, labels = index["items"], index["bindings"]
    ids, keys = set(names), sorted(set(bindings))
    links, manifests, pending, rows = {}, {}, {}, {}
    for pin in keys:
        require(pin in (lib.bindings if upload else labels), f"없는 연결 기록  {pin}")
    if not upload:
        remote.prefetch(binding_path(p) for p in keys if p not in lib.bindings)
    for pin in keys:
        path = binding_path(pin)
        if pin in lib.bindings:
            raw, doc = lib._binding(pin)
            if pin in labels:
                same_blob(remote, path, raw)
        else:
            raw, doc = checked_json(remote, path, pin, validate_binding)
        ids.update(ref["id"] for ref in doc["slots"].values())
        links[pin] = (lib.bindings[pin][1] if upload else labels[pin], raw, doc)

    for name in ids:
        require(name in (lib.items if upload else items), f"없는 재질 버전  {name}")
        if name in lib.items and name in items:
            require(lib.items[name][1] == items[name], f"재질 버전 충돌  {name}")
    if not upload:
        remote.prefetch(item_path(k) for k in ids if k not in lib.items)
    for name in sorted(ids, key=version):
        path = item_path(name)
        if name in lib.items:
            raw, doc = lib._material(name)
            pin = lib.items[name][1]
            if name in items:
                same_blob(remote, path, raw)
        else:
            pin = items[name]
            raw, doc = checked_json(remote, path, pin, validate_manifest)
            require(doc["id"] == name, f"재질 ID 불일치  {name}")
        manifests[name] = pin, doc
        if name not in (items if upload else lib.items):
            pending[name] = raw
        for row in doc["images"].values():
            key = row["sha256"]
            other = rows.setdefault(key, row)
            require(row["bytes"] <= IMAGE_LIMIT, f"Git 이미지 전송 한도(100 MiB) 초과  {key}")
            require(image_spec(row) == image_spec(other), f"버전 간 이미지 형식 또는 크기 불일치  {key}")
            if not upload or name in items or key in index["images"]:
                require(index["images"].get(key) == row["bytes"], f"원격 이미지 누락 또는 크기 불일치  {key}")
            if name in lib.items:
                require(key in lib.images, f"로컬 이미지 누락  {key}")
    if not upload and manifests.keys() == items.keys():
        require(rows.keys() == index["images"].keys(), "사용처를 확인할 수 없는 원격 이미지 기록")
    for label, _, doc in links.values():
        require(isinstance(label, str) and label.strip(), "연결 기록 이름이 비어 있습니다.")
        check_links(doc, manifests)
    for pin, row in rows.items():
        if pin in lib.images:
            if pin in index["images"]:
                same_blob(remote, image_path(pin), validate_image(lib._blob(row), row))
            else:
                validate_image(lib._blob(row), row)
    return manifests, pending, links, rows


def pull(lib, remote, index, names, bindings):
    manifests, pending, links, rows = selection(lib, remote, index, names, bindings, upload=False)
    blobs = {k: (image_path(k), row) for k, row in rows.items() if k not in lib.images}
    missing = {k: (label, raw) for k, (label, raw, _) in links.items() if k not in lib.bindings}
    if pending or missing:
        remote.prefetch(path for path, _ in blobs.values())
        lib._commit(pending, blobs, missing, read_blob=remote.read)
    return dict(registered=list(pending), reused=sorted(manifests.keys() - pending.keys()),
                added_images=len(blobs), added_bytes=sum(r["bytes"] for _, r in blobs.values()),
                added_bindings=len(missing))


def push(lib, remote, index, names, bindings, apply=None):
    manifests, pending, links, rows = selection(lib, remote, index, names, bindings, upload=True)
    images = {k: row for k, row in rows.items() if k not in index["images"]}
    added = {k: v for k, v in links.items() if k not in index["bindings"]}
    scope = {name: doc["rights"]["redistribution"] for name, (_, doc) in manifests.items()}
    blocked = {k: v for k, v in scope.items() if v != "permitted"}
    prompts = [k for k in pending
               if any("requested_prompt" in s for s in manifests[k][1]["steps"].values())]
    plan = dict(selected=list(manifests), new_versions=list(pending), new_bindings={k: v[0] for k, v in added.items()},
                new_images=len(images), image_bytes=sum(r["bytes"] for r in images.values()),
                blocked=blocked, contains_prompts=prompts, includes_originals_and_steps=bool(pending),
                approval=None, published=False)
    require(apply is None or not blocked, "재배포 조건이 미확인이거나 금지된 재질이 포함되어 있습니다.")
    if blocked or not (pending or added):
        return plan

    # Only the catalog can change in place. A plan pins the destination, branch, head and exact payload.
    updated = dict(index, items={**index["items"], **{k: manifests[k][0] for k in pending}},
                   images={**index["images"], **{k: r["bytes"] for k, r in images.items()}},
                   bindings={**index["bindings"], **plan["new_bindings"]})
    raw = encode(updated)
    require(len(raw) <= CATALOG_LIMIT, "재질 목록이 너무 큽니다.")
    token = sha256(encode([remote.repo, remote.ref, remote.revision, plan, updated])).hexdigest()
    if apply is None:
        return dict(plan, approval=token)
    require(apply == token, "검토한 전송 계획과 다릅니다. 저장소와 전송 목록을 다시 확인하세요.")
    files = {CATALOG: raw}
    if not remote.files:
        files[ATTR] = BINARY
    files.update({item_path(k): b for k, b in pending.items()})
    files.update({binding_path(k): v[1] for k, v in added.items()})
    files.update({image_path(k): lib._blob(row) for k, row in images.items()})
    return dict(plan, published=True, commit=remote.publish(files))


def main():
    parser = argparse.ArgumentParser(description="등록한 재질과 Git 저장소를 선택적으로 동기화합니다.", allow_abbrev=False)
    parser.add_argument("--home", type=Path, default=data_home())
    commands = parser.add_subparsers(dest="command", required=True)
    for action, help_text in (("status", "재질 버전과 연결 목록 대조"), ("pull", "선택 항목을 검증 후 등록"),
                              ("push", "전송 계획 확인. --apply를 지정할 때만 게시")):
        cmd = commands.add_parser(action, help=help_text, allow_abbrev=False)
        cmd.add_argument("repo", help="GitHub owner/repo 또는 로컬 Git 저장소의 절대 경로")
        cmd.add_argument("--ref", default="main", help="브랜치 이름")
        if action != "status":
            cmd.add_argument("--id", action="append", default=[], help="버전 포함 재질 ID. 여러 번 지정 가능")
            cmd.add_argument("--binding", action="append", default=[], help="조합 SHA-256 및 연결된 버전 함께 선택")
        if action == "pull":
            cmd.add_argument("--all", action="store_true", help="모든 재질 버전과 조합 받기")
        if action == "push":
            cmd.add_argument("--apply", help="검토한 전송 계획의 approval 값. 생략하면 전송하지 않음")
    a = parser.parse_args()
    if a.command != "status":
        selected = bool(a.id or a.binding)
        if selected == getattr(a, "all", False):
            parser.error("재질 ID나 연결 키를 선택하세요. 전체 받기는 --all만 지정하세요.")
        for name in a.id:
            version(name)
        require(all(HASH.fullmatch(k) for k in a.binding), "연결 기록의 SHA-256을 확인하세요.")
    lib = Library(a.home.expanduser().resolve())
    with Snapshot(a.repo, a.ref) as remote:
        index = inventory(remote)
        if a.command == "status":
            result = status(lib, index)
        elif a.command == "pull":
            if a.all:
                a.id, a.binding = index["items"], index["bindings"]
            result = pull(lib, remote, index, a.id, a.binding)
        else:
            result = push(lib, remote, index, a.id, a.binding, a.apply)
        print_json(dict(repo=remote.repo, ref=remote.ref, revision=remote.revision, **result))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        sys.exit(str(exc))
