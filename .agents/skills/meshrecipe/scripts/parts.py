"""Local, versioned part intake. Searching or proposing never runs downloaded Python."""
import argparse
import ast
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

import sources
from records import SCRIPTS, copy, data_home, digest, read, verify, write


def folder(home, name):
    if not isinstance(name, str) or not sources.ID.fullmatch(name):
        raise ValueError("부품 ID에는 버전이 필요합니다. 예) industrial-wheel-v001")
    return sources._safe(home.resolve(), "parts/" + name)


def numeric(x):
    # math.isfinite converts huge JSON integers to float and raises OverflowError.
    return type(x) in (float, int) and -sys.float_info.max <= x <= sys.float_info.max


def vector(v):
    return isinstance(v, list) and len(v) == 3 and all(numeric(x) for x in v)


def validate(path, *, manifest=None, stored=False):
    """Validate declarative inputs without loading the part into this interpreter."""
    raw = sources._safe(path, "manifest.json").read_bytes()
    if manifest is not None and sha256(raw).hexdigest() != manifest:
        raise ValueError("부품 명세가 변경됐습니다.")
    doc = sources._json(raw)
    if (not isinstance(doc, dict) or type(doc.get("schema")) is not int or doc["schema"] != 1
            or doc.get("kind") != "part" or not isinstance(doc.get("id"), str)
            or not sources.ID.fullmatch(doc["id"]) or int(doc["id"].rsplit("-v", 1)[1]) < 1):
        raise ValueError("지원되지 않는 부품 명세입니다.")
    sources.validate_design(doc)
    for key in ("title", "category", "description"):
        if not isinstance(doc.get(key), str) or not doc[key].strip():
            raise ValueError(key)
    for key in ("tags", "parts", "components"):
        if not isinstance(doc.get(key), list) or not all(isinstance(x, str) and x.strip() for x in doc[key]):
            raise ValueError(key)
    mount = doc.get("mount")
    if (not isinstance(mount, dict) or mount.get("unit") != "mm"
            or mount.get("axis") not in ("X", "Y", "Z") or not vector(mount.get("origin"))):
        raise ValueError("장착 축과 원점은 mm 기준으로 명시하세요.")
    params = doc.get("parameters")
    if not isinstance(params, dict):
        raise ValueError("parameters")
    for key, rule in params.items():
        if not isinstance(rule, dict):
            raise ValueError(f"잘못된 매개변수  {key}")
        vals = [rule.get(n) for n in ("min", "default", "max")]
        if (not key.isidentifier() or rule.get("type") not in ("number", "integer")
                or not all(numeric(v) for v in vals) or vals != sorted(vals)
                or rule["type"] == "integer" and any(type(v) is not int for v in vals)):
            raise ValueError(f"잘못된 매개변수  {key}")
    checks = doc.get("checks")
    if (not isinstance(checks, dict) or not vector(checks.get("size_mm")) or min(checks["size_mm"]) <= 0
            or not isinstance(checks.get("counts"), dict) or not checks["counts"]):
        raise ValueError("세 축의 치수와 반복 부품 개수 검사가 필요합니다.")
    tolerance = checks.get("tolerance_mm", 1.0)
    if not numeric(tolerance) or tolerance < 0:
        raise ValueError("tolerance_mm")
    sizes = checks.get("size_params", {})
    if not isinstance(sizes, dict):
        raise ValueError("size_params")
    for axis, key in sizes.items():
        if (axis not in ("0", "1", "2") or not isinstance(key, str) or key not in params
                or params[key]["min"] <= 0 or params[key]["default"] != checks["size_mm"][int(axis)]):
            raise ValueError(f"잘못된 size_params  {axis}")
    for prefix, count in checks["counts"].items():
        fixed = type(count) is int and count >= 0
        dynamic = (isinstance(count, str) and count in params
                   and params[count]["type"] == "integer" and params[count]["min"] >= 0)
        if not prefix.strip() or not (fixed or dynamic):
            raise ValueError(f"잘못된 counts  {prefix}")
    contacts = checks.get("contacts", [])
    if not isinstance(contacts, list):
        raise ValueError("contacts")
    for pair in contacts:
        if (not isinstance(pair, dict)
                or not all(isinstance(pair.get(k), str) and pair[k].strip() for k in ("a", "b"))
                or pair["a"] == pair["b"] or not numeric(pair.get("tolerance")) or pair["tolerance"] < 0):
            raise ValueError("잘못된 contacts")
    # Inspect literals only. Evaluating a default expression would run unreviewed Python.
    script = sources._safe(path, "part.py").read_bytes()
    tree = ast.parse(script.decode("utf-8-sig"))
    functions = {}
    required = {"build", *doc["components"]}
    for f in tree.body:
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name in required:
            if f.name in functions or isinstance(f, ast.AsyncFunctionDef):
                raise ValueError(f"부품 함수를 한 번만 동기 함수로 정의하세요  {f.name}")
            functions[f.name] = f
    if required - functions.keys():
        raise ValueError("build 또는 components 함수가 누락됐습니다.")
    args = functions["build"].args
    names = [arg.arg for arg in args.args + args.kwonlyargs]
    defaults = args.defaults + args.kw_defaults
    if (args.posonlyargs or args.vararg or args.kwarg or len(args.args) != len(args.defaults)
            or len(names) != len(set(names))
            or None in defaults or set(names) != params.keys()):
        raise ValueError("build 매개변수와 명세가 다르거나 기본값이 없습니다.")
    for key, node in zip(names, defaults):
        value = ast.literal_eval(node)
        if (not numeric(value) or value != params[key]["default"]
                or params[key]["type"] == "integer" and type(value) is not int):
            raise ValueError(f"build 기본값과 명세가 다릅니다  {key}")
    sha = sha256(script).hexdigest()
    if (stored or "files" in doc) and (not isinstance(doc.get("files"), dict)
            or doc["files"].get("part.py") != sha):
        raise ValueError("명세의 part.py SHA-256이 다릅니다.")
    if stored and (doc["files"].keys() != {"part.py"} or doc.get("preview") != "angle.png"):
        raise ValueError("저장된 부품의 파일 목록이 다릅니다.")
    return dict(doc, files={"part.py": sha}, preview="angle.png")


def _hash(value):
    return isinstance(value, str) and sources.HASH.fullmatch(value) is not None


def check_state(st, name):
    """Check receipt structure without opening the package or running its code."""
    if (not isinstance(st, dict) or st.get("id") != name or not _hash(st.get("manifest"))
            or not isinstance(st.get("origin"), dict) or not st["origin"].get("source")):
        raise ValueError(f"부품 ID와 상태 기록을 확인하세요  {name}")
    status = st.get("status")
    if status == "archived":
        status = st.get("previous")
    elif "previous" in st:
        raise ValueError(f"보관되지 않은 부품에 복원 상태가 있습니다  {name}")
    if status == "candidate" and not {"proof", "signature", "blender"}.intersection(st):
        return
    proof = st.get("proof")
    if (status != "verified" or not _hash(st.get("signature")) or not isinstance(st.get("blender"), str)
            or not st["blender"] or not isinstance(proof, dict) or not all(map(_hash, proof.values()))):
        raise ValueError(f"부품 상태 또는 검증 기록이 잘못됐습니다  {name}")
    base = next((k for k in proof if re.fullmatch(r"checks/[a-f0-9]{12}/baseline/result/audit\.json", k)), None)
    if not base or set(proof) != {"angle.png", base, base.replace("/baseline/", "/repeat/")}:
        raise ValueError(f"같은 검사의 기본·반복 보고서와 미리보기가 필요합니다  {name}")


def _test_rows(doc, path):
    defaults = {k: rule["default"] for k, rule in doc["parameters"].items()}
    rows = [dict(name="Default", path=str(path), params=defaults)]
    span = max(doc["checks"]["size_mm"]) * 2
    for i, (key, rule) in enumerate(doc["parameters"].items()):
        for bound in ("min", "max"):
            if rule[bound] != rule["default"]:
                rows.append(dict(name=f"Param{i}{bound.title()}", path=str(path),
                                 params={**defaults, key: rule[bound]}, location=[span * len(rows), 0, 0]))
    return rows


def _check_audit(audit, rows):
    if (not isinstance(audit, dict) or audit.get("passed") is not True
            or any(not isinstance(audit.get(k), dict) or audit[k].get("passed") is not True
                   for k in ("reimport", "locks"))
            or not isinstance(audit.get("instances"), list) or len(audit["instances"]) != len(rows)):
        raise ValueError("부품 형상, GLB 재입력 또는 잠금 검사가 완료되지 않았습니다.")
    for actual, expected in zip(audit["instances"], rows):
        if (not isinstance(actual, dict) or actual.get("name") != expected["name"]
                or actual.get("params") != expected["params"] or not _hash(actual.get("signature"))):
            raise ValueError("검사 대상과 보고서의 인스턴스가 다릅니다.")


def _check_proof(path, st, doc):
    rows = _test_rows(doc, path)
    for key, expected in st["proof"].items():
        source = sources._safe(path, key)
        if digest(source) != expected:
            raise ValueError(f"검증 후 변경된 파일  {source}")
        if key != "angle.png":
            audit = read(source)
            _check_audit(audit, rows[:1] if "/baseline/" in key else rows)
            if audit.get("blender") != st["blender"] or audit["instances"][0]["signature"] != st["signature"]:
                raise ValueError(f"검증된 Blender 버전 또는 형상 서명이 다릅니다  {source}")


def _package(path):
    st = sources._json(sources._safe(path, "state.json").read_bytes())
    check_state(st, path.name)
    m = validate(path, manifest=st["manifest"], stored=True)
    if m["id"] != path.name:
        raise ValueError("부품 경로와 ID가 다릅니다.")
    if st["status"] == "verified":
        _check_proof(path, st, m)
    return st, m


def state_of(path):
    return _package(path)[0]


def verified(home, name):
    path = folder(home, name)
    if state_of(path)["status"] != "verified":
        raise ValueError(f"검증된 부품만 조립할 수 있습니다  {name}")
    return path


def propose(home, directory, origin=None):
    remote = (origin or {}).get("files", {})
    m = validate(directory, manifest=remote.get("manifest.json"))
    if remote and remote.get("part.py") != m["files"]["part.py"]:
        raise ValueError("저장소 목록과 부품 코드가 다릅니다.")
    dst = folder(home, m["id"])
    if dst.exists():
        current, existing = _package(dst)
        if existing != m:
            raise ValueError(f"같은 버전에 다른 내용이 있습니다. 새 버전 ID를 지정하세요  {m['id']}")
        if origin and origin != current["origin"] and origin not in current.get("also_seen", []):
            current.setdefault("also_seen", []).append(origin)
            write(dst / "state.json", current, replace=True)
        return current
    dst.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dst.parent) as td:
        p = Path(td) / "candidate"
        copy(directory / "part.py", p / "part.py")
        verify(p, m["files"])
        write(p / "manifest.json", m)
        state = dict(id=m["id"], status="candidate", manifest=digest(p / "manifest.json"),
                     origin=origin or dict(source="local"), created=datetime.now(timezone.utc).isoformat())
        write(p / "state.json", state)
        p.rename(dst)
    return state


def intake(home, key, revision):
    import catalog
    m, path = catalog.resolve(home, home / "library", key, revision=revision)
    if m["source"] in catalog.LOCAL or m["kind"] != "part":
        raise ValueError("연결한 저장소의 부품을 지정하세요.")
    repo = m["repo"]
    origin = dict(source=key, revision=m["revision"], files=m["files"])
    if not Path(repo).is_absolute():
        origin["repo"] = repo
    return propose(home, path, origin)


def worker(root, instances):
    import job
    root.mkdir(parents=True)
    recipe = root / "worker.json"
    write(recipe, dict(instances=instances))
    out = root / "result"
    job.invoke(job.blender_exe(), SCRIPTS / "part_worker.py",
               ["--recipe", recipe, "--out", out], root, root / "blender.log")
    audit = read(out / "audit.json")
    _check_audit(audit, instances)
    return audit


def certify(home, name, reviewed, manifest=None):
    path = folder(home, name)
    state, doc = _package(path)
    if state["status"] == "archived" or reviewed is not True or state["manifest"] != manifest:
        raise ValueError("후보의 코드를 검토하고 --reviewed --manifest <후보의 manifest 해시>를 지정하세요.")
    if state["status"] == "verified":
        return state
    trial = sources._safe(path, "checks/" + uuid4().hex[:12])
    trial.mkdir(parents=True)
    # Blender reads only the two reviewed files. Check both the snapshot and the
    # live candidate between processes, before running any code a second time.
    hashes = {**doc["files"], "manifest.json": manifest}
    with TemporaryDirectory(dir=trial) as temp:
        inputs = Path(temp)
        for key in hashes:
            copy(path / key, inputs / key)
        verify(inputs, hashes)
        rows = _test_rows(doc, inputs)
        first = worker(trial / "baseline", rows[:1])
        verify(inputs, hashes)
        if state_of(path) != state:
            raise ValueError("검사 중 후보가 변경됐습니다.")
        second = worker(trial / "repeat", rows)
        verify(inputs, hashes)
    if first["instances"][0]["signature"] != second["instances"][0]["signature"]:
        raise ValueError("독립된 두 기본 빌드의 형상이 다릅니다.")
    if state_of(path) != state:
        raise ValueError("검사 중 후보가 변경됐습니다.")
    base = trial / "baseline" / "result"
    # The state is the publication point. Failed trials remain inspectable.
    preview = sources._safe(path, "angle.png")
    copy(base / "angle.png", trial / "angle.png")
    (trial / "angle.png").replace(preview)
    evidence = [preview, base / "audit.json", trial / "repeat" / "result" / "audit.json"]
    state.update(status="verified", blender=first["blender"], signature=first["instances"][0]["signature"],
                 proof={p.relative_to(path).as_posix(): digest(p) for p in evidence})
    check_state(state, name)
    _check_proof(path, state, doc)
    write(path / "state.json", state, replace=True)
    return state


def transition(home, name, action):
    p = folder(home, name)
    st, doc = _package(p)
    if action == "archive" and st["status"] != "archived":
        st["previous"], st["status"] = st["status"], "archived"
    elif action == "restore" and st["status"] == "archived":
        st["status"] = st.pop("previous")
        if st["status"] == "verified":
            _check_proof(p, st, doc)
    else:
        raise ValueError("부품의 현재 상태를 확인하세요.")
    write(p / "state.json", st, replace=True)
    return st


def pack(home, name, out):
    """Only the allowlisted public files. Never upload, stage Git changes or copy local receipts."""
    p = folder(home, name)
    state, doc = _package(p)
    if state["status"] != "verified":
        raise ValueError(f"검증된 부품만 배포할 수 있습니다  {name}")
    dest = sources._safe(out, "parts/" + name)
    if dest.exists():
        raise FileExistsError(dest)
    keys = ("schema", "kind", "id", "title", "description", "category", "tags", "components",
            "parts", "mount", "parameters", "checks", "preview")
    if "design_id" in doc:
        keys += ("design_id",)
    files = {**doc["files"], "angle.png": state["proof"]["angle.png"]}
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "package"
        for key in files:
            copy(p / key, stage / key)
        verify(stage, files)
        write(stage / "manifest.json", dict({k: doc[k] for k in keys}, files=files))
        if state_of(p) != state:
            raise ValueError("배포 준비 중 부품 상태가 변경됐습니다.")
        stage.rename(dest)
    return dict(folder=str(dest), published=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=data_home())
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("propose").add_argument("path", type=Path)
    q = sub.add_parser("intake")
    q.add_argument("key")
    q.add_argument("--revision")
    sub.add_parser("list")
    for cmd in ("verify", "archive", "restore", "pack"):
        q = sub.add_parser(cmd)
        q.add_argument("id")
        if cmd == "verify":
            q.add_argument("--reviewed", action="store_true")
            q.add_argument("--manifest", required=True)
        elif cmd == "pack":
            q.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    home = a.home.expanduser().resolve()
    if a.cmd == "propose":
        result = propose(home, a.path.resolve())
    elif a.cmd == "intake":
        result = intake(home, a.key, a.revision)
    elif a.cmd == "list":
        result = [state_of(p.parent) for p in sorted((home / "parts").glob("*-v*/state.json"))]
    elif a.cmd == "verify":
        result = certify(home, a.id, a.reviewed, a.manifest)
    elif a.cmd == "pack":
        result = pack(home, a.id, a.out.resolve())
    else:
        result = transition(home, a.id, a.cmd)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, SyntaxError, AttributeError) as exc:
        sys.exit(str(exc))
