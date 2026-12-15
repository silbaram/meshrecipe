"""Freeze validated parts into a modeling job or a standalone offline assembly."""
import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import parts
import sources
from records import SCRIPTS, checked_spec, copy, data_home, digest, file_in, read, verify, write


def recipe_rows(doc):
    rows = doc["instances"]
    if set(doc) != {"instances"} or not isinstance(rows, list) or not rows:
        raise ValueError("instances 배열을 지정하세요.")
    names = set()
    for row in rows:
        name = row["name"]
        if (not isinstance(name, str) or not name.isidentifier() or name in names
                or not sources.ID.fullmatch(row["part"])
                or set(row) - {"name", "part", "params", "location", "rotation"}):
            raise ValueError("인스턴스 이름, 중복, 버전 ID, 지원 필드를 확인하세요.")
        names.add(name)
        if not isinstance(row.get("params", {}), dict) or not all(
                parts.vector(row.get(k, [0, 0, 0])) for k in ("location", "rotation")):
            raise ValueError("params와 위치·회전의 세 축을 확인하세요.")
    return rows


def parameters(rules, overrides, name):
    if overrides.keys() - rules.keys():
        raise ValueError(f"알 수 없는 부품 옵션  {name}")
    params = {k: overrides.get(k, spec["default"]) for k, spec in rules.items()}
    for k, v in params.items():
        rule = rules[k]
        if (not parts.numeric(v) or not rule["min"] <= v <= rule["max"]
                or rule["type"] == "integer" and type(v) is not int):
            raise ValueError(f"부품 옵션 범위를 확인하세요  {name} {k}")
    return params


def freeze(home, doc, out):
    frozen, packages, rules = [], {}, {}
    for row in recipe_rows(doc):
        name = row["part"]
        if name not in packages:
            src = parts.folder(home, name)
            st = parts.state_of(src)
            if st["status"] != "verified":
                raise ValueError(f"검증된 부품만 조립할 수 있습니다  {name}")
            dst = out / "parts" / name
            for key in ("part.py", "manifest.json"):
                copy(src / key, dst / key)
            # Every instance must be validated against the very same frozen bytes.
            manifest = parts.validate(dst, manifest=st["manifest"], stored=True)
            rules[name] = manifest["parameters"]
            hashes = {**manifest["files"], "manifest.json": st["manifest"]}
            packages[name] = dict(files=hashes, origin=st["origin"], signature=st["signature"])
        frozen.append(dict(name=row["name"], part=name,
                           params=parameters(rules[name], row.get("params", {}), name),
                           location=row.get("location", [0, 0, 0]), rotation=row.get("rotation", [0, 0, 0])))
    write(out / "recipe.lock.json", dict(schema=1, instances=frozen, packages=packages))


def snapshot(root):
    """Return the small allowlisted file set for a job. No module is imported here."""
    lock = sources._safe(root, "recipe.lock.json")
    files, manifests = {}, {}
    for package in sorted(sources._safe(root, "parts").glob("*")):
        if package.name.startswith(".") or package.name == "__pycache__":
            continue
        if not sources.ID.fullmatch(package.name) or not package.is_dir():
            raise ValueError(f"부품 폴더 이름과 버전을 확인하세요  {package}")
        for key in ("manifest.json", "part.py"):
            rel = f"parts/{package.name}/{key}"
            files[rel] = digest(sources._safe(root, rel))
        manifests[package.name] = parts.validate(package)
        if manifests[package.name]["id"] != package.name:
            raise ValueError("폴더와 부품 ID가 다릅니다.")
    if lock.is_file():
        files[lock.name] = digest(file_in(root, lock.name))
        doc = sources._json(lock.read_bytes())
        rows = recipe_rows({"instances": doc["instances"]})
        if (type(doc["schema"]) is not int or doc["schema"] != 1
                or not isinstance(doc["packages"], dict)
                or set(doc["packages"]) != {r["part"] for r in rows} or manifests.keys() != doc["packages"].keys()):
            raise ValueError("조립 명세와 패키지가 다릅니다.")
        for instance in rows:
            name = instance["part"]
            rules = manifests[name]["parameters"]
            if parameters(rules, instance["params"], name) != instance["params"]:
                raise ValueError(f"잠긴 부품 옵션이 누락됐습니다  {name}")
        for name, ref in doc["packages"].items():
            if (not isinstance(ref.get("signature"), str) or not sources.HASH.fullmatch(ref["signature"])
                    or set(ref["files"]) != {"part.py", "manifest.json"}):
                raise ValueError("필수 파일 해시가 누락됐습니다.")
            for key, sha in ref["files"].items():
                if files.get(f"parts/{name}/{key}") != sha:
                    raise ValueError(f"잠긴 부품이 변경됐습니다  {name}/{key}")
    return files


def seed(home, job, doc):
    spec = checked_spec(job)
    base = job / "base"
    if (spec.get("fresh") or spec.get("reuse") or (job / "final").exists()
            or any((base / n).exists() for n in ("base.py", "parts", "recipe.lock.json", "result.json"))):
        raise ValueError("재사용을 허용한 비어 있는 초안에만 넣을 수 있습니다.")
    with TemporaryDirectory(dir=base) as temp:
        stage = Path(temp)
        freeze(home, doc, stage)
        pinned = snapshot(stage)
        copy(SCRIPTS / "assembly_base.py", stage / "base.py")
        spec.setdefault("inputs", {}).update({"base/" + k: v for k, v in pinned.items()})
        installed = []
        try:
            for name in ("parts", "recipe.lock.json", "base.py"):
                (stage / name).rename(base / name)
                installed.append(name)
            write(job / "job.json", spec, replace=True)
        except BaseException:
            # Restore only the files introduced by this attempt. Preserve any handoff notes.
            for name in reversed(installed):
                (base / name).rename(stage / name)
            raise
    return base


def assemble(home, out, *, recipe=None, replay=None, reviewed=False):
    if out.exists():
        raise FileExistsError(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "assembly"
        if replay:
            if not reviewed:
                raise ValueError("복사된 Python 코드와 잠금 파일을 검토한 뒤 --reviewed를 지정하세요.")
            expected = read(replay / "receipt.json")
            files = snapshot(replay)
            if files != expected["inputs"]:
                raise ValueError("이전 조립의 잠금 파일 또는 부품이 변경됐습니다.")
            for f in files:
                copy(replay / f, stage / f)
            verify(stage, files)
        else:
            freeze(home, read(recipe), stage)
        inputs = snapshot(stage) if not replay else files
        lock = read(stage / "recipe.lock.json")
        rows = []
        for instance in lock["instances"]:
            row = instance.copy()
            part = row.pop("part")
            row["path"] = str(stage / "parts" / part)
            row["expected_signature"] = lock["packages"][part]["signature"]
            rows.append(row)
        audit = parts.worker(Path(temp) / "run", rows)
        verify(stage, inputs)
        keys = ("name", "signature", "params", "location", "rotation", "counts", "meshes", "triangles",
                "size_mm", "world_bbox_mm")
        actual = [{k: row[k] for k in keys} for row in audit["instances"]]
        if replay and actual != expected["instances"]:
            raise ValueError("이전 조립과 형상, 배치 또는 메시 수가 다릅니다.")
        outputs = {}
        for name in ("model.blend", "model.glb", "angle.png", "audit.json"):
            src = Path(temp) / "run" / "result" / name
            src.rename(stage / name)
            outputs[name] = digest(stage / name)
        write(stage / "receipt.json", dict(inputs=inputs, outputs=outputs, instances=actual,
                                          blender=audit["blender"], replayed=bool(replay)))
        stage.rename(out)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=data_home())
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in ("build", "replay", "seed"):
        q = sub.add_parser(command)
        q.add_argument("source", type=Path)
        if command == "seed":
            q.add_argument("--job", type=Path, required=True)
        else:
            q.add_argument("--out", type=Path, required=True)
            if command == "replay":
                q.add_argument("--reviewed", action="store_true")
    args = parser.parse_args()
    home = args.home.expanduser().resolve()
    if args.cmd == "seed":
        print(seed(home, args.job.resolve(), read(args.source)))
    elif args.cmd == "build":
        print(assemble(home, args.out.resolve(), recipe=args.source))
    else:
        print(assemble(home, args.out.resolve(), replay=args.source.resolve(), reviewed=args.reviewed))


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, AttributeError, SyntaxError) as exc:
        sys.exit(str(exc))
