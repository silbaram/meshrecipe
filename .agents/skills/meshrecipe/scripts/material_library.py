"""Local, append-only material revisions and image storage. No network or Blender."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

from material_format import MAX_IMAGE_BYTES, image_spec, validate_manifest, validate_binding, validate_image, version
from records import data_home, digest, print_json, staged_output, write
from sources import HASH, ID, _json, _safe, _local, CATALOG_LIMIT

PARENT_FILE = ".meshrecipe-parent.json"


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read_raw(path, expected=None):
    raw = _local(path, CATALOG_LIMIT)
    if expected is not None:
        require(sha256(raw).hexdigest() == expected, f"기록과 다른 파일  {path}")
    return raw, _json(raw)


def put(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(raw)


def input_paths(path):
    """Single editable material or a v1 bundle. Ignore previews and generated application files."""
    if _safe(path, "manifest.json").is_file():
        return [path], []
    items = _safe(path, "materials")
    folders = []
    for entry in sorted(items.iterdir()):
        if entry.name.startswith("."):
            continue
        folder = _safe(items, entry.name)
        if folder.is_dir():
            folders.append(folder)
        else:
            require(not ID.fullmatch(entry.name), f"재질 폴더를 확인하세요  {entry.name}")
    require(folders, "묶음에 재질이 없습니다.")
    bindings = _safe(path, "bindings")
    if not bindings.exists():
        return folders, []
    require(bindings.is_dir(), "bindings 폴더를 확인하세요.")
    # glob silently skips unreadable directories and would register a partial bundle.
    return folders, sorted(p for p in bindings.iterdir() if p.match("*.json"))


def check_links(binding, manifests):
    for slot, ref in binding["slots"].items():
        name = ref["id"]
        require(name in manifests, f"등록되지 않은 재질  {name}")
        pin, doc = manifests[name]
        require(pin == ref["manifest_sha256"], f"연결된 재질 해시 불일치  {slot}")
        require(set(ref["channels"]) <= doc["maps"].keys(), f"재질 맵 누락  {slot}")
        uv = doc["mapping"]
        if uv["kind"] == "model_uv":
            require(uv["source_sha256"] == binding["source_sha256"], f"전용 UV 모델 불일치  {slot}")


class Library:
    """One directory rename commits a complete batch. Receipts, never a cache, locate past files."""

    def __init__(self, home):
        self.root = _safe(home, "materials")
        self.items, self.images, self.bindings = {}, {}, {}
        self.count = 0
        if self.root.exists():
            for folder in sorted(self.root.iterdir()):
                if folder.name.isdecimal():
                    self._load(folder)

    def _load(self, folder):
        require(folder.name == f"{self.count+1:08d}", "재질 등록 이력 순서가 끊겼습니다.")
        raw, doc = read_raw(_safe(folder, "receipt.json"))
        checksum = _local(_safe(folder, "receipt.sha256"), 128)
        require(sha256(raw).hexdigest().encode("ascii") == checksum.strip(),
                f"재질 등록 이력이 변경됐습니다  {folder.name}")
        fields = {"items", "images", "bindings"}
        require(isinstance(doc, dict) and doc.keys() == fields | {"schema"}
                and type(doc["schema"]) is int and doc["schema"] == 1
                and all(isinstance(doc[key], dict) for key in fields)
                and (doc["items"] or doc["bindings"]), f"재질 등록 기록 오류  {folder.name}")
        for name, pin in doc["items"].items():
            version(name)
            require(name not in self.items and isinstance(pin, str) and HASH.fullmatch(pin),
                    f"재질 등록 기록 오류  {name}")
            self.items[name] = (folder, pin)
        for pin, size in doc["images"].items():
            require(HASH.fullmatch(pin) and pin not in self.images and type(size) is int
                    and 0 < size <= MAX_IMAGE_BYTES,
                    f"이미지 등록 기록 오류  {pin}")
            self.images[pin] = (folder, size)
        for pin, label in doc["bindings"].items():
            require(HASH.fullmatch(pin) and pin not in self.bindings and isinstance(label, str),
                    f"연결 등록 기록 오류  {pin}")
            self.bindings[pin] = (folder, label)
        self.count += 1

    def _blob(self, row):
        pin = row["sha256"]
        require(pin in self.images, f"등록 이미지 누락  {pin}")
        folder, size = self.images[pin]
        require(size == row["bytes"], f"등록 이미지 크기 불일치  {pin}")
        return _safe(folder, "images/" + pin)

    def _material(self, name):
        require(name in self.items, f"등록되지 않은 재질  {name}")
        folder, pin = self.items[name]
        raw, doc = read_raw(_safe(folder, f"items/{name}/manifest.json"), pin)
        validate_manifest(doc)
        require(doc["id"] == name, f"재질 ID 불일치  {name}")
        return raw, doc

    def _binding(self, pin):
        require(pin in self.bindings, f"등록되지 않은 연결 기록  {pin}")
        folder, _ = self.bindings[pin]
        raw, doc = read_raw(_safe(folder, f"bindings/{pin}.json"), pin)
        validate_binding(doc)
        return raw, doc

    def history(self, family=None):
        names = sorted(self.items, key=version)
        return [name for name in names if family is None or version(name)[0] == family]

    def _revision(self, directory, doc):
        """Optimistic parent check. An exact retry of the last revision is a no-op."""
        base = doc["id"]
        require(base in self.items, f"등록되지 않은 원본  {base}")
        parent = _safe(directory, PARENT_FILE)
        pinned = parent.exists()
        if pinned:
            _, record = read_raw(parent)
            require(record == dict(id=base, manifest_sha256=self.items[base][1]),
                    f"원본 ID 또는 명세 해시가 다른 재질입니다. 원래 보관소와 버전을 확인하세요  {base}")
        latest = self.history(version(base)[0])[-1]
        raw, current = self._material(latest)
        # JSON distinguishes true from 1, including inside generator-specific settings.
        if json.dumps(dict(doc, id=latest), sort_keys=True) == json.dumps(current, sort_keys=True):
            return raw, current
        require(pinned, f"수정 기준이 없습니다. restore로 원본을 복원한 사본에 변경 사항을 반영하세요  {base}")
        require(latest == base, f"최신 버전을 기준으로 수정하세요  {latest}")
        # Registration checks reused images. Also check the parent files being
        # replaced so that a new revision cannot conceal a damaged original.
        retained = {row["sha256"] for row in doc["images"].values()}
        for row in current["images"].values():
            if row["sha256"] not in retained:
                validate_image(self._blob(row), row)
        family, n = version(base)
        new = dict(doc, id=f"{family}-v{n+1:03d}")
        raw = (json.dumps(new, ensure_ascii=False, indent=2, allow_nan=False)+"\n").encode()
        require(len(raw) <= CATALOG_LIMIT, "새 버전의 재질 명세가 너무 큽니다.")
        return raw, new

    def register(self, path, *, revise=False):
        path = path.absolute()
        require(not path.resolve().is_relative_to(self.root.resolve()) and
                not self.root.resolve().is_relative_to(path.resolve()), "보관소 밖의 작업 사본을 지정하세요.")
        folders, files = input_paths(path)
        if revise:
            require(folders == [path], "버전 추가에는 재질 한 개의 작업 사본을 지정하세요.")
        pending, blobs, links, manifests = {}, {}, {}, {}
        for directory in folders:
            raw, doc = read_raw(_safe(directory, "manifest.json"))
            validate_manifest(doc)
            if directory != path:
                require(directory.name == doc["id"], "재질 폴더 이름과 ID가 다릅니다.")
            if revise:
                raw, doc = self._revision(directory, doc)
            name, pin = doc["id"], sha256(raw).hexdigest()
            if name in self.items:
                require(self.items[name][1] == pin, f"다른 내용으로 등록된 ID입니다. 원본을 대조하세요  {name}")
                self._material(name)
            else:
                pending[name] = raw
            manifests[name] = pin, doc
            for row in doc["images"].values():
                src = _safe(directory, row["path"])
                validate_image(src, row)
                key = row["sha256"]
                if key in self.images:
                    validate_image(self._blob(row), row)
                else:
                    require(name in pending, f"이전 버전 이미지 누락  {name}")
                    blobs.setdefault(key, (src, row))
        for file in files:
            require(file.stem.strip(), "연결 기록 이름이 비어 있습니다.")
            raw, binding = read_raw(_safe(path, "bindings/"+file.name))
            validate_binding(binding)
            check_links(binding, manifests)
            pin = sha256(raw).hexdigest()
            if pin in self.bindings:
                self._binding(pin)
            else:
                links.setdefault(pin, (file.stem, raw))

        if pending or links:
            self._commit(pending, blobs, links)
        return dict(registered=list(pending), reused=sorted(manifests.keys()-pending.keys()),
                    added_images=len(blobs), added_bytes=sum(r["bytes"] for _, r in blobs.values()),
                    added_bindings=len(links))

    def _commit(self, items, blobs, links, *, read_blob=None):
        # Writers that read the same state target the same non-empty directory. Only one can win.
        dest = _safe(self.root, f"{self.count+1:08d}")
        if read_blob is None:
            read_blob = _local
        with staged_output(dest, ".register-") as stage:
            for name, raw in items.items():
                put(stage / "items" / name / "manifest.json", raw)
            for pin, (src, row) in blobs.items():
                target = stage / "images" / pin
                put(target, read_blob(src, row["bytes"]))
                validate_image(target, row)
            for pin, (_, raw) in links.items():
                put(stage / "bindings" / (pin+".json"), raw)
            receipt = dict(schema=1, items={n:sha256(b).hexdigest() for n,b in items.items()},
                           images={p:r["bytes"] for p,(_,r) in blobs.items()},
                           bindings={p:label for p,(label,_) in links.items()})
            write(stage / "receipt.json", receipt)
            require((stage / "receipt.json").stat().st_size <= CATALOG_LIMIT, "한 번에 등록할 묶음이 너무 큽니다.")
            put(stage / "receipt.sha256", digest(stage / "receipt.json").encode("ascii"))
            self._check_history()
        self._load(dest)

    def _check_history(self):
        # A long-lived instance may have cached valid receipts before disk damage.
        current = Library(self.root.parent)
        require(self.items == current.items and self.images == current.images
                and self.bindings == current.bindings, "재질 등록 이력이 변경됐습니다. 다시 확인하세요.")

    def verify(self):
        self._check_history()
        manifests, used, labels = {}, {}, []
        refs = logical = 0
        for name in self.history():
            _, doc = self._material(name)
            manifests[name] = self.items[name][1], doc
            for row in doc["images"].values():
                pin, spec = row["sha256"], image_spec(row)
                if pin not in used:
                    validate_image(self._blob(row), row)
                    used[pin] = spec
                else:
                    require(used[pin] == spec, f"버전 간 이미지 형식 또는 크기 불일치  {pin}")
                refs += 1
                logical += row["bytes"]
        require(used.keys() == self.images.keys(), "사용처를 확인할 수 없는 이미지 기록")
        for pin, (_, label) in self.bindings.items():
            _, binding = self._binding(pin)
            check_links(binding, manifests)
            labels.append(dict(key=pin, name=label, model=binding["model"], status=binding["status"],
                               channels=sum(len(x["channels"]) for x in binding["slots"].values())))
        size = sum(n for _, n in self.images.values())
        return dict(root=str(self.root), families=len({version(n)[0] for n in manifests}),
                    revisions=len(manifests), ids=list(manifests), bindings=labels,
                    image_references=refs, images=len(used), image_bytes=size, saved_bytes=logical-size)

    def _output(self, out):
        require(not out.resolve().is_relative_to(self.root.resolve()), "보관소 밖에 출력하세요.")
        return staged_output(out, ".restore-")

    def _restore_image(self, row, dst):
        # Bound the read before staging any bytes, even if the archive was damaged.
        put(dst, validate_image(self._blob(row), row))
        require(digest(dst) == row["sha256"], f"이미지 복원 검증 실패  {dst}")

    def restore(self, name, out):
        """Rebuild an independent editable v1 package, including unbound original images."""
        raw, doc = self._material(name)
        with self._output(out) as stage:
            put(stage / "manifest.json", raw)
            write(stage / PARENT_FILE, dict(id=name, manifest_sha256=self.items[name][1]))
            for row in doc["images"].values():
                dst = _safe(stage, row["path"])
                self._restore_image(row, dst)
        return dict(id=name, folder=str(out))

    def export(self, pin, out, source=None):
        """Reconstruct a pinned selection. Never resolve to latest or overwrite another job."""
        import texture
        raw, binding = self._binding(pin)
        if source is not None:
            require(digest(source) == binding["source_sha256"], "연결 기록의 입력 모델이 아닙니다.")
        ids = {row["id"] for row in binding["slots"].values()}
        materials = {name:(self.items[name][1], self._material(name)[1]) for name in ids if name in self.items}
        check_links(binding, materials)
        maps, uv_slots = {}, {}
        with self._output(out) as stage:
            for slot, ref in binding["slots"].items():
                _, doc = materials[ref["id"]]
                if doc["mapping"]["kind"] == "model_uv":
                    uv_slots[slot] = doc["mapping"]["uv_name"]
                maps[slot] = {}
                for channel in ref["channels"]:
                    row = doc["images"][doc["maps"][channel]]
                    ext = ".png" if row["path"].endswith(".png") else ".jpg"
                    rel = "maps/" + row["sha256"] + ext
                    if (stage / rel).exists():
                        validate_image(stage / rel, row)
                    else:
                        self._restore_image(row, stage / rel)
                    maps[slot][channel] = rel
            put(stage / "binding.json", raw)
            plan = dict(materials=maps)
            if uv_slots:
                plan["model_uv"] = dict(source_sha256=binding["source_sha256"], slots=uv_slots)
            write(stage / "materials.json", plan)
            texture.recipes(stage / "materials.json")
        return dict(manifest=str(out / "materials.json"), slots=len(maps), source_checked=source is not None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=data_home())
    commands = parser.add_subparsers(dest="cmd", required=True)
    for cmd in ("register", "revise"):
        commands.add_parser(cmd).add_argument("path", type=Path)
    commands.add_parser("verify")
    commands.add_parser("versions").add_argument("family", nargs="?")
    restore = commands.add_parser("restore")
    restore.add_argument("id")
    restore.add_argument("--out", required=True, type=Path)
    export = commands.add_parser("export")
    export.add_argument("key")
    export.add_argument("--source", type=Path)
    export.add_argument("--out", required=True, type=Path)
    a = parser.parse_args()
    library = Library(a.home.expanduser().resolve())
    if a.cmd in ("register", "revise"):
        result = library.register(a.path, revise=a.cmd == "revise")
    elif a.cmd == "verify":
        result = library.verify()
    elif a.cmd == "versions":
        result = library.history(a.family)
    elif a.cmd == "restore":
        result = library.restore(a.id, a.out)
    else:
        result = library.export(a.key, a.out, a.source)
    print_json(result)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        sys.exit(str(exc))
