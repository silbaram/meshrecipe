"""Small, local, durable records for Blender jobs and model snapshots."""
from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import os
import shutil
import sys
import tempfile

import material_check

SCRIPTS = Path(__file__).resolve().parent
SKILL = SCRIPTS.parent
STAGES = ("base", "refined", "retry")
# Analyst, base, refinement and independent reviewer, in execution order.
ROUTES = {
    "simple": ("analyze_medium", "prop_light", "prop_medium", "qa_medium"),
    "precision": ("analyze_high", "precision_high", "precision_xhigh", "qa_high"),
}
REFERENCE_VIEWS = ("front", "left", "right", "back")
VIEWS = (*REFERENCE_VIEWS, "angle", "roundtrip")


def data_home():
    """Keep assets separate from the installed skill, including symlink installs."""
    override = os.environ.get("MESHRECIPE_HOME") or os.environ.get("BLENDER_FOURVIEW_HOME")
    if override:
        return Path(override).expanduser().resolve()
    # Continue established project libraries without moving them.
    here = Path.cwd()
    legacy = here / "library"
    if (legacy / "index.html").is_file() and any((legacy / "items").glob("*-v*/manifest.json")):
        return here
    home = Path.home() / ".meshrecipe"
    previous = Path.home() / ".blender-fourview"
    if not home.exists() and any((previous / d).is_dir() for d in ("library", "runs")):
        return previous
    return home


def unique_fields(pairs):
    """Reject silent replacement in user-supplied specifications, including nested objects."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"중복된 JSON 키  {key}")
        result[key] = value
    return result


def read(path, *, unique=False):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields if unique else None)


def print_json(result):
    """Use JSON escapes on legacy pipes, where a label can fail to print after a successful write."""
    utf8 = (sys.stdout.encoding or "").lower().replace("-", "") == "utf8"
    print(json.dumps(result, ensure_ascii=not utf8, indent=2))


def atomic_text(path, body, *, replace=False):
    """Publish only complete files. Existing receipts are kept unless recovering."""
    if not replace and path.exists():
        raise FileExistsError(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".writing-", delete=False) as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())
    src = Path(stream.name)
    if replace:
        src.replace(path)
    elif os.name == "nt":
        src.rename(path)
    else:
        os.link(src, path)
        src.unlink()


def write(path, data, *, replace=False):
    atomic_text(path, json.dumps(data, ensure_ascii=False, indent=2,
                               allow_nan=False) + "\n", replace=replace)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require_unused(out):
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)


@contextmanager
def staged_output(out, prefix, name="verified"):
    """Publish only on normal exit. Keep temporary inputs and logs outside the result."""
    require_unused(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=prefix, dir=out.parent) as scratch:
        stage = Path(scratch) / name
        stage.mkdir()
        yield stage
        require_unused(out)
        stage.rename(out)


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as f, dst.open("xb") as out:
        shutil.copyfileobj(f, out)
    checksum = digest(dst)
    if digest(src) != checksum:
        raise ValueError(f"파일 복사 검증 실패  {dst}")
    return checksum


def file_in(folder, key):
    path = (folder / key).resolve()
    if not path.is_relative_to(folder.resolve()) or path == folder.resolve():
        raise ValueError(f"작업 폴더 밖의 경로  {key}")
    return path


def verify(root, hashes):
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError("검증 해시가 비어 있습니다.")
    for name, expected in hashes.items():
        if digest(file_in(root, name)) != expected:
            raise ValueError(f"검증 후 변경된 파일  {root / name}")


def checked_spec(job):
    spec = read(job / "job.json")
    verify(job, spec["references"])
    if spec.get("inputs"):
        verify(job, spec["inputs"])
    if spec.get("masks") and "inputs" in spec:
        # silhouette.compare reads every recognized view present on disk.
        for view in REFERENCE_VIEWS:
            key = f"masks/{view}.png"
            if (job / key).is_file() != (key in spec["inputs"]):
                raise ValueError(f"작업 시작 후 비교할 마스크 목록이 바뀌었습니다  {key}")
    return spec


def delivery_sources(root):
    """The same selected artifacts must be copied, verified, then registered."""
    files = {"model.blend": root / "model.blend"}
    files.update({name: root / "review" / name for name in ("model.glb", "audit.json", "angle.png")})
    if (root / "anchor-names.json").is_file():
        files["anchors.json"] = root / "review/anchors.json"
        if (root / "review/anchor-pair.json").is_file():
            files["anchor-pair.json"] = root / "review/anchor-pair.json"
    return files


def anchor_pair(glb_sha256, anchors_sha256):
    """A content version changes even when only an Empty moves."""
    hashes = {"model.glb": glb_sha256, "anchors.json": anchors_sha256}
    version = hashlib.sha256(f"{glb_sha256}:{anchors_sha256}".encode("ascii")).hexdigest()
    return dict(schema=1, version=version, hashes=hashes)


def verify_anchors(manifest, glb=None, anchors=None, version=None, *, names=None):
    """Validate a trusted release pair. File locations never come from the manifest."""
    glb = glb or manifest.with_name("model.glb")
    anchors = anchors or manifest.with_name("anchors.json")
    signature = digest(glb)
    raw = anchors.read_bytes()
    pair = None
    if manifest is not None:
        pair = read(manifest, unique=True)
        actual = anchor_pair(signature, hashlib.sha256(raw).hexdigest())
        if (not isinstance(pair, dict) or type(pair.get("schema")) is not int
                or not isinstance(pair.get("hashes"), dict)):
            raise ValueError(f"기준점 버전 파일 형식 오류  {manifest}")
        for name, hashed in actual["hashes"].items():
            if pair["hashes"].get(name) != hashed:
                path = glb if name == "model.glb" else anchors
                raise ValueError(f"기준점 묶음의 파일 해시 불일치  {name} ({path})")
        if pair != actual or (version is not None and version != actual["version"]):
            raise ValueError(f"기준점 묶음 버전 불일치  {manifest}")
    info = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_fields)
    points = info.get("positions") if isinstance(info, dict) else None
    if (not isinstance(points, dict) or not unique_names(list(points))
            or (names is not None and (not unique_names(names) or set(names) != points.keys()))
            or type(info.get("schema")) is not int or info["schema"] != 1 or info.get("coordinate_system") != "glTF"
            or info.get("up_axis") != "Y" or info.get("unit") != "m" or info.get("glb_sha256") != signature
            or not all(isinstance(v, list) and len(v) == 3
                       and all(type(x) in (int, float) and math.isfinite(x) for x in v)
                       for v in points.values())):
        raise ValueError(f"GLB와 기준점 목록 또는 좌표가 일치하지 않습니다  {anchors}")
    return pair


def unique_names(names):
    return (isinstance(names, list) and bool(names)
            and all(isinstance(n, str) and n.strip() for n in names)
            and len(set(names)) == len(names))


def checked_audit(root, *, legacy=False, require_pair=False):
    """Require the same checks before publishing a run and when reopening it."""
    audit = read(root / "review" / "audit.json")
    if not isinstance(audit, dict) or not isinstance(audit.get("roundtrip"), dict):
        raise ValueError(f"완료되지 않은 GLB 검증  {root}")
    rt = audit["roundtrip"]
    if (rt.get("passed") is not True or audit.get("clipping_risk") != []
            or rt.get("triangle_delta", 0) != 0 or rt.get("mismatched_parts", []) != []
            or rt.get("geometry_mismatched_parts", []) != []):
        raise ValueError(f"형상, GLB 또는 카메라 범위를 확인하세요  {root}")
    locks = audit.get("locks")
    if locks is not None or (root / "locks.json").is_file():
        names = read(root / "locks.json")
        if (not unique_names(names) or not isinstance(locks, dict) or locks.get("passed") is not True
                or locks.get("names") != names or type(locks.get("checked")) is not int
                or locks["checked"] != len(names) or any(locks.get(k, []) != []
                    for k in ("changed", "missing_baseline", "missing_refined"))):
            raise ValueError(f"잠금 검사 실패 또는 대상 불일치  {root}")
    contacts = audit.get("contacts", [])
    if not isinstance(contacts, list) or not all(isinstance(row, dict) for row in contacts):
        raise ValueError(f"접합 검사 기록 형식 오류  {root}")
    if contacts or (root / "contacts.json").is_file():
        pairs = read(root / "contacts.json")
        if [{k: row.get(k) for k in ("a", "b", "tolerance")} for row in contacts] != pairs:
            raise ValueError(f"접합 검사 대상 불일치  {root}")
    material_check.require(audit, legacy=legacy)
    names_file, sidecar = root / "anchor-names.json", root / "review/anchors.json"
    pair = root / "review/anchor-pair.json"
    if names_file.is_file() or sidecar.is_file() or pair.exists():
        names = read(names_file)
        if not unique_names(names):
            raise ValueError(f"기준점 이름 목록 오류  {names_file}")
        verify_anchors(pair if require_pair or pair.exists() else None, root / "review/model.glb", sidecar, names=names)
    return audit


def verify_review_hashes(audit, hashes):
    """Bind the receipt to Blender's review bytes when the audit provides them."""
    pinned = {name: audit[field] for name, field in (("model.blend", "blend_sha256"),
                                                    ("review/model.glb", "glb_sha256")) if field in audit}
    if "image_sha256" in audit:
        images = audit["image_sha256"]
        if not isinstance(images, dict) or images.keys() != {f"{view}.png" for view in VIEWS}:
            raise ValueError("검수 이미지 해시 목록이 올바르지 않습니다.")
        pinned.update({f"review/{name}": value for name, value in images.items()})
    for name, expected in pinned.items():
        if not isinstance(expected, str) or hashes.get(name) != expected:
            raise ValueError(f"Blender 검수 결과와 파일 해시가 다릅니다  {name}")


def require_outputs(root, stage, spec, hashes):
    """Use the same file list for a new receipt and every later read."""
    required = {"model.blend", "review/model.glb", "review/audit.json",
                "review/frame.json", "handoff.md", "base.py" if stage == "base" else "refine.py"}
    required.update(f"review/{view}.png" for view in VIEWS)
    if (root / "anchor-names.json").exists() or (root / "review/anchors.json").exists():
        required.update(("anchor-names.json", "review/anchors.json"))
    if (root / "review/anchor-pair.json").exists():
        required.add("review/anchor-pair.json")
    if stage != "base":
        required.add("compare.html")
        if spec.get("masks"):
            required.add("silhouette.json")
    for name in ("silhouette.json", "contacts.json", "locks.json", "reuse/model.blend", "reuse/parts.json",
                 "clash.json"):
        if (root / name).exists():
            required.add(name)
    if stage == "base" and ((root / "parts").exists() or (root / "recipe.lock.json").exists()):
        import assembly
        required.update(assembly.snapshot(root))
    if missing := required.difference(hashes):
        raise ValueError(f"필수 결과 해시 누락  {stage}  {', '.join(sorted(missing))}")


def result(job, stage):
    if stage not in STAGES:
        raise ValueError(f"잘못된 단계  {stage}")
    receipt = read(job / stage / "result.json")
    if not isinstance(receipt, dict) or not isinstance(receipt.get("hashes"), dict):
        raise ValueError(f"검증 기록 형식 오류  {stage}")
    root = file_in(job / stage, receipt["run"])
    spec = read(job / "job.json")
    require_outputs(root, stage, spec, receipt["hashes"])
    if stage != "base":
        # Pre-library jobs have no parent fingerprint. Keep their original import path.
        base_record = job / "base" / "result.json"
        parent = read(base_record)
        parent_file = file_in(job / "base", parent["run"]) / "model.blend"
        if ("reviewer" in spec or "base_sha256" in receipt) and (
                not receipt.get("base_sha256") or receipt["base_sha256"] != digest(parent_file)):
            raise ValueError("초안이 바뀌었거나 보강본의 초안 검증값이 누락됐습니다.")
        if "base_receipt_sha256" in receipt and receipt["base_receipt_sha256"] != digest(base_record):
            raise ValueError("현재 초안의 카메라 또는 검증 이력이 바뀌었습니다.")
    verify(root, receipt["hashes"])
    audit = checked_audit(root, legacy="material_review" not in receipt)
    verify_review_hashes(audit, receipt["hashes"])
    for key in ("save_notice", "aids_notice", "trial_notice"):
        if receipt.get(key):
            audit[key] = receipt[key]
    return root, receipt["label"], audit
