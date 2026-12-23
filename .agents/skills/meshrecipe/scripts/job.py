"""The coordinating agent delegates modeling. This runner manages reusable sources, Blender and QA."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
from tempfile import NamedTemporaryFile, TemporaryDirectory

import budget
import batch
import board
import clash
import game
import game_parts
import group_inspect
import scene_review
import material_compare
import assembly
import catalog
import part_groups
import sqlite3
import targets
import texture
import material_plan
import library
import quality_gate
import material_check
import silhouette
import surface
from records import (REFERENCE_VIEWS, ROUTES, SCRIPTS, SKILL, STAGES, checked_audit, checked_spec,
                     copy, data_home, delivery_sources, digest, file_in, read, require_outputs, result,
                     staged_output, unique_names, verify, verify_anchors, verify_review_hashes, write)

AGENTS = SKILL / "roles"
LABEL = {"low": "Light", "medium": "Medium", "high": "High", "xhigh": "xHigh"}
# A repair round edits a short list of named defects, so one step less effort is accepted.
RETRY_EFFORT = {"xhigh": "high"}
TRIALS = 3


def role(name):
    data = tomllib.loads((AGENTS / (name + ".toml")).read_text(encoding="utf-8-sig"))
    effort = data["model_reasoning_effort"]
    if data["name"] != name or not data["developer_instructions"].strip() or effort not in LABEL:
        raise ValueError(f"에이전트 설정을 확인하세요  {name}")
    return {"name": name, "effort": effort, "label": LABEL[effort]}


def _stage_references(job, args, root, selected):
    fallback = not (args.reference or args.views)
    if fallback and not selected:
        raise ValueError("원화 또는 재사용할 모델을 지정하세요.")
    sources = args.views or [library.item_dir(root, args.reuse) / "angle.png" if fallback else args.reference]
    for src in sources:
        with src.open("rb") as stream:
            head = stream.read(24)
        suffix = src.suffix.lower()
        if not ((suffix == ".png" and head.startswith(b"\x89PNG\r\n\x1a\n")) or
                (suffix in (".jpg", ".jpeg") and head.startswith(b"\xff\xd8\xff"))):
            raise ValueError(f"PNG 또는 JPEG 원화가 필요합니다  {src}")
    masks = []
    if args.masks:
        masks = [args.masks / (v + ".png") for v in REFERENCE_VIEWS if (args.masks / (v + ".png")).is_file()]
        if not masks:
            raise ValueError("마스크 폴더에서 front, left, right, back PNG를 찾지 못했습니다.")
    landmarks = getattr(args, "landmarks", None)
    if landmarks:
        if not masks:
            raise ValueError("--landmarks에는 같은 시점의 --masks가 필요합니다.")
        silhouette.load_landmarks(landmarks, [mask.stem for mask in masks])
    refs = {}
    for name, src in zip(REFERENCE_VIEWS if args.views else ["sheet"], sources):
        path = Path("reference") / (name + src.suffix.lower())
        copy(src, job / path)
        refs[path.as_posix()] = digest(job / path)
    for stage in STAGES:
        (job / stage).mkdir()
    for mask in masks:
        copy(mask, job / "masks" / mask.name)
    if landmarks:
        copy(landmarks, job / "masks" / "landmarks.json")
    return refs, bool(masks), fallback


def _suggestions(root, title, family, reason, tags, category):
    """Search only for new jobs that allow reuse. A catalog outage is non-fatal."""
    home = data_home()
    if not any((home / folder).is_dir() for folder in ("sources", "parts")):
        return None, [], []
    try:
        for warning in catalog.auto_refresh(home):
            print("저장소 자동 갱신 실패, 이전 목록 사용", warning, file=sys.stderr)
        # A job family describes the whole model, not an explicitly scoped subpart.
        query = " ".join([title, *([] if category else [family]), reason, *tags])
        candidates = catalog.suggest(home, root, query, kind=None, exclude_local_models=True, category=category)
        hints = [{k: m[k] for k in ("key", "revision", "matched")} for m in candidates]
        review, hits = catalog.review_batch(hints)
        _, extra = catalog.review_batch(hints, more=True)
        return review, hits, extra
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as err:
        print(f"통합 검색을 건너뜁니다  {err}", file=sys.stderr)
        return None, [], []


def _stage_reuse(job, args, root, selected, mode):
    reuse = library.seed(root, job, selected, mode, args.part) if selected else None
    inputs = {p.relative_to(job).as_posix(): digest(p)
              for directory in ("masks", "base/reuse", "source")
              for p in (job / directory).glob("*") if p.is_file()}
    if selected and mode == "code":
        inputs.update({"base/" + k: v for k, v in assembly.snapshot(job / "base").items()})
    return inputs, reuse


def start(args):
    job = args.job
    root = args.library.resolve()
    analyst, *agents, reviewer = map(role, ROUTES[args.route])
    if (args.part or args.from_code) and not args.reuse:
        raise ValueError("--part와 --from-code에는 --reuse ID가 필요합니다.")
    if args.part and args.from_code:
        raise ValueError("부품 가져오기와 코드 복제 중 하나를 선택하세요.")
    selected = library.read_entry(root, args.reuse) if args.reuse else None
    mode = "code" if args.from_code else "parts" if args.part else "model"
    if selected and set(args.part) - set(selected["parts"]):
        raise ValueError(f"없는 부품  {sorted(set(args.part)-set(selected['parts']))}")
    title = args.title or job.name
    family = library.slug(args.family or (selected["family"] if selected and not args.part else job.name))
    tags = args.tag or (selected["tags"] if selected and not args.part else [])
    part_category = getattr(args, "part_category", None)
    hits = [selected] if selected else []
    with staged_output(job, ".job-", "job") as stage:
        refs, has_masks, fallback = _stage_references(stage, args, root, selected)
        catalog_review, catalog_hits, extra_hits = None, [], []
        if not selected and not args.fresh:
            hits = library.search(root, " ".join([title, family, args.reason, *tags]))
            catalog_review, catalog_hits, extra_hits = _suggestions(root, title, family, args.reason, tags, part_category)
        inputs, reuse = _stage_reuse(stage, args, root, selected, mode)
        spec = dict(route=args.route, reason=args.reason, agents=agents, analyst=analyst, reviewer=reviewer, references=refs,
                    reference="reference" if args.views else next(iter(refs)),
                    reference_kind="library_preview" if fallback else "provided",
                    family=family, title=title, tags=tags, description=args.description or args.reason,
                    inputs=inputs, masks=has_masks, reuse=reuse, library=str(root),
                    fresh=args.fresh, save_library=not args.no_library,
                    matches=[m["id"] for m in hits])
        if part_category and not selected and not args.fresh:
            spec["part_category"] = part_category
        if catalog_review:
            spec["catalog_review"] = catalog_review
        if catalog_hits:
            spec["catalog_matches"] = catalog_hits
        if extra_hits:
            # Pin this run's extra hints without sending them in the default task prompt.
            write(stage / "catalog-more.json", extra_hits)
            spec["catalog_more"] = "catalog-more.json"
        purpose = getattr(args, "purpose", None)
        limit = getattr(args, "texture_limit", None)
        budget_request = getattr(args, "tri_budget", None)
        if purpose or budget_request is not None:
            spec["tri_budget"] = budget_request if budget_request is not None else "auto"
            if purpose:
                spec["purpose"] = purpose
            spec["optimization"] = targets.brief(spec["tri_budget"], purpose)
        if limit:
            spec.setdefault("optimization", {})["texture_limit"] = limit
        write(stage / "job.json", spec)
    print(job)
    print(json.dumps(spec, ensure_ascii=False, indent=2))


def blender_exe():
    override = os.environ.get("BLENDER_EXE")
    if override:
        executable = Path(override).expanduser().resolve(strict=True)
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise ValueError(f"BLENDER_EXE 실행 파일을 확인하세요  {executable}")
        return str(executable)
    if command := shutil.which("blender"):
        return command
    if sys.platform == "darwin":
        app = Path("/Applications/Blender.app/Contents/MacOS/Blender")
        if app.is_file():
            return str(app)
    if os.name == "nt":
        installs = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Blender Foundation"
        if choices := sorted(installs.glob("Blender */blender.exe")):
            return str(choices[-1])
    raise FileNotFoundError("Blender 실행 파일 경로를 환경 변수 BLENDER_EXE로 지정하세요.")


def invoke(exe, script, args, directory, log):
    cmd = [exe, "--background", "--factory-startup", "--disable-autoexec",
           "--python-exit-code", "1", "--python", str(script), "--", *map(str, args)]
    with log.open("xb") as stream:
        env = dict(os.environ, MESHRECIPE_SCRIPTS=str(SCRIPTS))
        for key in ("GH_TOKEN", "GITHUB_TOKEN"):
            env.pop(key, None)
        code = subprocess.run(cmd, cwd=directory, stdout=stream, stderr=subprocess.STDOUT, env=env).returncode
    if code:
        raise ValueError(f"Blender 실행이 중단되었습니다  {log}\n" +
                         log.read_bytes()[-1400:].decode("utf-8", errors="replace"))


_THUMBNAIL = re.compile(
    r"""OpenImageIO write failed:\s*(?:Could not open file\s+)?["']?[^"'\r\n]*"""
    r"""[\\/]\.thumbnails[\\/](?:normal|large|x-large|xx-large)[\\/][^\\/"'\r\n]+\.png["']?\s*$""",
    re.IGNORECASE)
_OTHER_ERROR = re.compile(r"\berror\b|write failed|failed to (?:write|save)|cannot (?:save|write)|could not (?:write|save)", re.I)


def thumbnail_cache_status(folder):
    """Probe only the requested directory. Do not create it or infer why access failed."""
    folder = folder.expanduser().absolute()
    result = dict(path=str(folder), exists=None, writable=None)
    try:
        folder.stat()
        result["exists"] = True
        with NamedTemporaryFile(dir=folder, prefix=".meshrecipe-probe-") as test:
            test.write(b"MeshRecipe")
            test.flush()
        result["writable"] = True
    except OSError as exc:
        if result["exists"]:
            result["writable"] = False
        elif isinstance(exc, FileNotFoundError):
            result["exists"] = False
        result["warning"] = f"썸네일 캐시 쓰기 미확인 ({exc.__class__.__name__}). 모델 저장은 별도로 확인합니다."
    return result


def thumbnail_failed(target):
    """Only classify unambiguous thumbnail failures after the normal checks."""
    found = False
    for name in ("build.log", "review.log"):
        path = target / name
        if not path.is_file():
            continue
        with path.open(encoding="utf-8", errors="replace") as log:
            for line in log:
                if _THUMBNAIL.search(line):
                    found = True
                elif _OTHER_ERROR.search(line):
                    return False
    return found


def _version(folder):
    name = folder.name
    return int(name[1:]) if name.startswith("v") and name[1:].isdecimal() else 0


def prior_checks(work, name, supplied, previous=None):
    """Restore a verified list without dropping changes from a later interrupted run."""
    expected = source = None
    try:
        prior = read(work / "result.json")
        if isinstance(prior["hashes"], dict):
            expected = prior["hashes"].get(name)
        candidate = file_in(work, prior["run"]) / name
        if expected and candidate.is_file() and digest(candidate) == expected:
            source = candidate
    except (OSError, TypeError, KeyError, ValueError):
        pass
    if supplied:
        return source
    if source:
        # Ignore superseded versions. A newer unverified change requires an explicit list.
        newer = (p for p in work.glob("v*/" + name) if _version(p.parent) > _version(source.parent))
        if all(digest(p) == expected for p in newer):
            return source
    elif not expected:
        # Identical inherited checks will be copied from the previous stage again.
        inherited = digest(previous / name) if previous and (previous / name).is_file() else None
        if all(inherited and digest(p) == inherited for p in work.glob("v*/" + name)):
            return None
    raise ValueError(f"복구 중 {name} 원본을 확인할 수 없습니다. 검사 목록을 다시 지정하세요.")


def _check_attempt(job, stage, recover):
    record = job / stage / "result.json"
    if (job / "final").exists():
        raise ValueError("이미 최종본이 있습니다. 라이브러리로 새 버전을 만드세요.")
    if record.exists():
        try:
            result(job, stage)
        except (ValueError, KeyError, OSError, TypeError) as err:
            if not recover:
                raise ValueError(f"손상된 검증 기록입니다. --recover로 새 버전을 만드세요. {err}")
        else:
            raise ValueError("성공한 단계는 그대로 두고 새 단계나 작업으로 진행하세요.")
    if stage == "retry" and not (job / "refined" / "result.json").exists():
        raise ValueError("첫 번째 보강을 먼저 실행하세요.")
    return record


def _review_inputs(args, previous_root):
    work = args.job / args.stage

    def inherited(name):
        prior = prior_checks(work, name, None, previous_root)
        if prior is None and previous_root and (previous_root / name).is_file():
            return previous_root / name
        return prior

    former_locks = prior_checks(work, "locks.json", args.locks or args.lock, previous_root)
    # Inherit earlier locks without allowing a later candidate to silently drop any.
    locked = read(former_locks) if former_locks else []
    if previous_root and (previous_root / "locks.json").is_file():
        locked.extend(read(previous_root / "locks.json"))
    if args.locks:
        names = read(args.locks)
        if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
            raise ValueError("잠금 파일은 비어 있지 않은 오브젝트 이름 배열이어야 합니다.")
        locked.extend(names)
    locked.extend(args.lock)
    contact_file = args.contacts or inherited("contacts.json")
    anchors = getattr(args, "anchor", None) or None
    if not anchors and (prior := inherited("anchor-names.json")):
        anchors = read(prior)
    if anchors is not None and not unique_names(anchors):
        raise ValueError("--anchor에는 중복 없이 정확한 Empty 이름을 지정하세요.")
    return sorted(set(locked)), contact_file, anchors


def _prepare_review(args, spec, target, base, checks):
    locked, contact_file, anchors = checks
    is_base = base is None
    review_args = (["--size", args.size, "--padding", args.padding] if is_base
                   else ["--frame", base / "review" / "frame.json"])
    if spec.get("masks"):
        review_args.append("--alpha")
    if locked:
        write(target / "locks.json", locked)
        baseline = target.parent / "reuse" / "model.blend" if is_base else base / "model.blend"
        review_args += ["--baseline", baseline, "--locks", target / "locks.json"]
    if contact_file:
        copy(contact_file, target / "contacts.json")
        review_args += ["--contacts", target / "contacts.json"]
    if anchors:
        write(target / "anchor-names.json", anchors)
        review_args.extend("--anchor=" + name for name in anchors)
    pinned = {name: digest(target / name) for name in ("locks.json", "contacts.json", "anchor-names.json")
              if (target / name).is_file()}
    return review_args, pinned


def _base_inputs(target, inputs):
    work = target.parent
    packages = assembly.snapshot(work)
    frozen = {k.removeprefix("base/"): v for k, v in inputs.items()
              if k == "base/recipe.lock.json" or k.startswith("base/parts/")}
    if (frozen or "recipe.lock.json" in packages) and packages != frozen:
        raise ValueError("처음 선택한 부품 목록이 바뀌었습니다.")
    for key in packages:
        copy(work / key, target / key)
    if packages != assembly.snapshot(target):
        raise ValueError("부품 복사 중 파일이 변경됐습니다.")
    reuse = {k.removeprefix("base/"): v for k, v in inputs.items() if k.startswith("base/reuse/")}
    for name in reuse:
        copy(work / name, target / name)
    return packages, reuse


def _build_model(exe, target, script, base, inputs):
    blend = target / "model.blend"
    if base is None:
        packages, reuse = _base_inputs(target, inputs)
        invoke(exe, target / script, ["--out", blend], target, target / "build.log")
        if packages != assembly.snapshot(target):
            raise ValueError("제작 중 부품 입력이 변경됐습니다.")
        if reuse:
            verify(target, reuse)
    else:
        # A script saving to its input must never destroy the verified base.
        with TemporaryDirectory(prefix=".working-", dir=target) as scratch:
            source = Path(scratch) / "model.blend"
            copy(base / "model.blend", source)
            invoke(exe, target / script, ["--base", source, "--out", blend], target, target / "build.log")
            if digest(source) != digest(base / "model.blend"):
                raise ValueError("보강 코드가 --base 입력을 수정했습니다. --out 경로에만 저장하세요.")
    return blend


def _compare_candidate(job, spec, target, audit, parent, label):
    base, base_label, base_audit = parent
    review = target / "review"
    result(job, "base")
    if audit["frame"] != base_audit["frame"]:
        raise ValueError(f"두 검증 장면의 카메라가 다릅니다. {base / 'review/frame.json'}과 "
                         f"{review / 'frame.json'}의 size, center, ortho_scale, views를 대조하세요. "
                         "초안에서 --size를 정하면 보강 시 초안의 frame.json을 재사용합니다.")
    if spec.get("masks"):
        annotations = "masks/landmarks.json"
        options = ["--landmarks", str(job / annotations)] if annotations in spec.get("inputs", {}) else []
        subprocess.run([sys.executable, "-B", str(SCRIPTS / "silhouette.py"), "--base", str(base / "review"),
                        "--refined", str(review), "--masks", str(job / "masks"),
                        "--out", str(target / "silhouette.json"), *options], check=True)
    subprocess.run([sys.executable, "-B", str(SCRIPTS / "compare.py"), "--base", str(base / "review"),
                    "--refined", str(review), "--reference", str(job / spec["reference"]),
                    "--labels", base_label, label, "--out", str(target / "compare.html")], check=True)


def _aids(job, spec, stage, target, exe):
    """Reviewing aids. A failure is recorded, since the verified candidate itself is unaffected."""
    folders = {stage: target}
    if stage != "base":
        # The previous stage is enough here. Its own board already shows it next to the draft.
        previous = STAGES[STAGES.index(stage) - 1]
        folders = {previous: result(job, previous)[0], stage: target}
    tasks = {"나란히 보기": lambda: board.views(job, spec, folders, target / "board", exe, invoke)}
    if stage != "base":
        tasks["겹침 비교"] = lambda: clash.measure(result(job, "base")[0], target, target / "clash.json", exe, invoke)
    done, failed = {}, []
    with ThreadPoolExecutor() as pool:
        for name, future in {name: pool.submit(task) for name, task in tasks.items()}.items():
            try:
                done[name] = future.result()
            except (ValueError, KeyError, OSError) as err:
                failed.append(f"{name} 생략  {str(err).splitlines()[0]}")
    return done, failed


def _closeups(job, checks, base, target, exe):
    """Measure the draft and the trial with the same cameras and rays."""
    plan = read(checks, unique=True)
    surface.validate(plan)
    if any(map(surface.grouped, plan["views"])):
        return dict(note="부품별 자동 구도는 surface 명령으로 확인합니다.")
    folders = {name: target / f"closeup-{name}" for name in ("base", "trial")}

    def shoot(name, source):
        folders[name].mkdir()
        invoke(exe, SCRIPTS / "surface_blender.py", [source / "review/model.glb", checks, folders[name]],
               target, target / f"closeup-{name}.log")
        return read(folders[name] / "measurements.json")["rows"]
    with ThreadPoolExecutor() as pool:
        before, after = pool.map(shoot, folders, (base, target))
    surface.validate_rows(plan, after, "trial")
    rows = [dict(name=b["name"], status=[a["status"], b["status"]],
                 values=[[round(v, 2) for v in r["values"]] for r in (a, b)]) for a, b in zip(before, after)]
    return dict(rows=rows, **board.closeups(folders, len(plan["views"]), target / "closeups", exe, invoke))


def _trial_scores(job, spec, base, target):
    if not spec.get("masks"):
        return None
    marks = job / "masks/landmarks.json"
    folder = target if base is None else base
    full = silhouette.compare(job / "masks", folder / "review", target / "review",
                              landmarks=marks if "masks/landmarks.json" in spec.get("inputs", {}) else None)
    scores = dict(mean=round(full["refined_iou"], 4), warnings=full["warnings"],
                  views={v: round(r["refined_iou"], 4) for v, r in full["views"].items()})
    if base is not None:
        scores["change"] = {v: round(r["delta"], 4) for v, r in full["views"].items()}
        scores["change"]["mean"] = round(full["delta"], 4)
    if "landmarks" in full:
        points = sorted(full["landmarks"]["points"], key=lambda p: -p["refined_error_px"])
        scores["landmarks_px"] = [dict(view=p["view"], name=p["name"], error=round(p["refined_error_px"], 1),
                                       change=round(p["delta_px"], 1)) for p in points[:5]]
    return scores


def trial(args):
    """Build and check a draft of the stage script without publishing a candidate."""
    job, stage = args.job, args.stage
    spec = checked_spec(job)
    _check_attempt(job, stage, False)
    work = job / stage
    is_base = stage == "base"
    script = "base.py" if is_base else "refine.py"
    if not (work / script).is_file():
        raise ValueError(f"{work} 폴더에 {script}가 필요합니다.")
    count = len(list(work.glob("trial-*/trial.json"))) + 1
    if count > TRIALS and not (args.extra or "").strip():
        raise ValueError(f"시험 {TRIALS}회를 마쳤습니다. 남은 차이를 handoff.md에 적고 인계하세요. "
                         "꼭 필요한 시험이면 --extra에 이유를 적으세요.")
    base = None if is_base else result(job, "base")[0]
    previous = result(job, "refined")[0] if stage == "retry" else base
    checks = args.checks or (job / "checks.json" if (job / "checks.json").is_file() else None)
    reviewed = _review_inputs(args, previous)
    exe = blender_exe()
    # Failed builds keep their folder and log, but do not use up a trial.
    number = max((int(p.name[6:]) for p in work.glob("trial-*") if p.name[6:].isdecimal()), default=0) + 1
    target = work / f"trial-{number:02d}"
    target.mkdir()
    copy(work / script, target / script)
    review_args, _ = _prepare_review(args, spec, target, base, reviewed)
    blend = _build_model(exe, target, script, base, spec.get("inputs", {}))
    invoke(exe, SCRIPTS / "review.py", ["--blend", blend, "--out", target / "review", *review_args],
           target, target / "review.log")
    audit = read(target / "review/audit.json")
    source = audit["source"]
    info = dict(trial=f"{count}/{TRIALS}", folder=str(target),
                totals={k: v for k, v in source.items() if k not in ("meshes", "bounds")}, warnings=audit["warnings"])
    if args.extra:
        info["extra"] = args.extra
    with ThreadPoolExecutor() as pool:
        scores = pool.submit(_trial_scores, job, spec, base, target)
        details = pool.submit(_closeups, job, checks, base, target, exe) if checks and base else None
        done, failed = _aids(job, spec, stage, target, exe)
        info["silhouette"] = scores.result()
        if details:
            info["closeups"] = details.result()
    info.update(clash=done.get("겹침 비교"), boards=done.get("나란히 보기"))
    if failed:
        info["notice"] = failed
    info = {k: v for k, v in info.items() if v is not None}
    write(target / "trial.json", info)
    print(json.dumps(info, ensure_ascii=False, separators=(",", ":")))


def _after_trial(work, script):
    """List the lines of the submitted script that differ from the last trial."""
    trials = [p.parent for p in work.glob("trial-*/trial.json") if p.parent.name[6:].isdecimal()]
    if not trials:
        return None
    last = max(trials, key=lambda p: int(p.name[6:]))
    before, after = (p.read_text(encoding="utf-8", errors="replace").splitlines() for p in (last / script.name, script))
    lines = []
    for tag, _, _, start, end in SequenceMatcher(None, before, after).get_opcodes():
        if tag == "delete":
            lines.append(f"{start + 1} 앞 삭제")
        elif tag != "equal":
            lines.append(f"{start + 1}-{end}" if end - start > 1 else str(end))
    if not lines:
        return None
    more = f" 외 {len(lines) - 12}곳" if len(lines) > 12 else ""
    return f"마지막 시험({last.name}) 뒤에 {script.name} 수정  {', '.join(lines[:12])}{more}"


def run(args):
    job, stage = args.job, args.stage
    spec = checked_spec(job)
    work = job / stage
    is_base = stage == "base"
    agent = spec["agents"][0 if is_base else 1]
    allowed = {"local", agent["effort"]}
    if stage == "retry":
        allowed.add(RETRY_EFFORT.get(agent["effort"], agent["effort"]))
    if args.executed_as not in allowed:
        raise ValueError("요청한 에이전트의 추론 설정이 계획과 다릅니다.")
    label = (f"직접 실행 ({stage})" if args.executed_as == "local"
             else agent["label"] if args.executed_as == agent["effort"] else LABEL[args.executed_as])
    if stage == "retry":
        label += " · 재보강"
    record = _check_attempt(job, stage, args.recover)
    base = previous_root = None
    base_record = job / "base" / "result.json"
    base_receipt_sha = None if is_base else digest(base_record)
    if not is_base:
        parent = result(job, "base")
        base = parent[0]
        previous_root = result(job, "refined")[0] if stage == "retry" else base
    script = "base.py" if is_base else "refine.py"
    required = [work / script, work / "handoff.md"]
    if any(not p.is_file() or not p.stat().st_size for p in required):
        raise ValueError(f"{work} 폴더에 {script}와 handoff.md가 필요합니다.")
    if is_base and (args.locks or args.lock) and (spec.get("reuse") or {}).get("mode") not in ("model", "parts"):
        raise ValueError("초안 단계 잠금은 원본 모델이나 부품을 복사할 때 사용하세요.")
    checks = _review_inputs(args, previous_root)
    exe = blender_exe()
    number = max(map(_version, work.glob("v*")), default=0) + 1
    target = work / f"v{number:02d}"
    target.mkdir()
    if record.exists():
        copy(record, target / "previous-result.json")
    sources = {path.name: copy(path, target / path.name) for path in required}
    review = target / "review"
    review_args, pinned = _prepare_review(args, spec, target, base, checks)
    pinned.update(sources)
    blend = _build_model(exe, target, script, base, spec.get("inputs", {}))
    verify(target, pinned)
    invoke(exe, SCRIPTS / "review.py", ["--blend", blend, "--out", review, *review_args],
           target, target / "review.log")
    verify(target, pinned)
    pinned["review/audit.json"] = digest(review / "audit.json")
    audit = checked_audit(target, require_pair=True)
    if not is_base:
        _compare_candidate(job, spec, target, audit, parent, label)
    aids, failed = _aids(job, spec, stage, target, exe)
    if checked_spec(job) != spec:
        raise ValueError("제작 중 작업 설정이 변경됐습니다.")
    if "tri_budget" in spec:
        costs = budget.stage_info(audit, spec, review / "model.glb")
        write(target / "budget.json", costs)
        print(json.dumps(costs, ensure_ascii=False))
    files = [p for p in target.rglob("*") if p.is_file() and p.suffix in
             {".blend", ".glb", ".png", ".md", ".html", ".py", ".json"}]
    hashes = {p.relative_to(target).as_posix(): digest(p) for p in files}
    require_outputs(target, stage, spec, hashes)
    verify_review_hashes(audit, hashes)
    for name, expected in pinned.items():
        if hashes.get(name) != expected:
            raise ValueError(f"제작 또는 검수 파일이 저장 전에 변경됐습니다  {name}")
    if not is_base and digest(base_record) != base_receipt_sha:
        raise ValueError("보강 작업 중 초안 검증 기록이 바뀌었습니다.")
    notice = {}
    if thumbnail_failed(target):
        notice["save_notice"] = "모델 저장 성공 · Blender 썸네일 저장 실패"
    if failed:
        notice["aids_notice"] = failed
    if untested := _after_trial(work, target / script):
        notice["trial_notice"] = untested
    write(record, dict(run=target.name, label=label, requested=args.executed_as, hashes=hashes, **notice,
                       material_review=material_check.VERSION,
                       base_sha256=None if is_base else digest(base / "model.blend"),
                       base_receipt_sha256=base_receipt_sha),
          replace=args.recover)
    print(target)
    for text in (notice.get("save_notice"), notice.get("trial_notice"), *failed):
        if text:
            print(text)
    for info in aids.values():
        print(json.dumps(info, ensure_ascii=False))
    print(json.dumps({k: v for k, v in audit["source"].items() if k != "meshes"}, ensure_ascii=False))
    print(audit["warnings"])


def finish(args):
    job = args.job
    spec = checked_spec(job)
    versions, skipped = quality_gate.collect(job)
    evidence = quality_gate.evidence(job, versions, skipped)
    reviewer, warnings = quality_gate.decide(args, versions, evidence)
    pick, label, audit = versions[args.choose]
    comparison = quality_gate.comparison_root(args.choose, versions)
    reuse = spec.get("reuse")
    source = (" · ".join([reuse["id"], reuse["mode"], ", ".join(reuse["parts"])]).strip(" ·")
              if reuse else "라이브러리 원본 미사용")
    if (versions["base"][0] / "recipe.lock.json").is_file():
        packages = read(versions["base"][0] / "recipe.lock.json")["packages"]
        source = "검증 부품  " + ", ".join(packages)
    entries = [f"# {spec.get('title', job.name)}", "", f"**{label} 채택**  ·  {args.why}", "",
               f"작업 경로  {spec['route']}  ·  {spec['reason']}", f"제작 출발점  {source}",
               f"검수  {reviewer}", "",
               "| 단계 | 실행 | 메시 | 삼각형 | 비다양체 모서리 | 퇴화 삼각형 | 전체 경계 오차 | 부품 최대 오차 |",
               "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, (path, tag, record) in versions.items():
        mesh, rt = record["source"], record["roundtrip"]
        entries.append(f"| {name} | {tag} | {mesh['objects']:,} | {mesh['triangles']:,} | "
                       f"{mesh['non_manifold_edges']:,} | {mesh['degenerate_triangles']:,} | "
                       f"{rt['bounds_max_error']:.5g} | {rt.get('part_bounds_max_error', '미측정')} |")
    entries += ["", "## 시안과 대조한 결과", "", args.visual, "", "## 확인 범위", "",
                "각 GLB를 Blender로 다시 불러와 부품 이름, 삼각형 수와 경계 좌표를 비교했다.",
                f"채택본에서 삼각형 형상을 대조한 부품 수  {audit['roundtrip'].get('geometry_checked_parts','미측정')}",
                f"단색 재질·투명도  {material_check.summary(audit)}",
                f"잠금 검사  {(audit.get('locks') or {}).get('checked', 0)}개",
                f"접합부 검사  {len(audit.get('contacts', []))}쌍", "", args.limits]
    if spec.get("reference_kind") == "library_preview":
        entries += ["", "기준 이미지는 재사용한 버전의 사선 렌더다. 별도 원화와의 유사도는 측정하지 않았다."]
    if comparison:
        entries += ["", "[전후 비교](compare.html)"]
        if (comparison / "silhouette.json").exists():
            scores = read(comparison / "silhouette.json")
            entries += quality_gate.comparison_lines(scores, comparison.parent.name)
    else:
        entries += ["", "검증에 성공한 보강본이 없어 초안만 채택했다. 전후 비교는 생략했다."]
    for s, reason in skipped.items():
        entries += ["", f"제외한 단계  {s} · {reason}"]
    for stage, (_, _, checked) in versions.items():
        if checked.get("save_notice"):
            entries += ["", f"{stage} · {checked['save_notice']}"]
    if warnings:
        entries += ["", " · ".join(warnings), "", args.accept_warning]
    entries += ["", "[검증 수치](audit.json)", "", f"채택 폴더  {pick.relative_to(job).as_posix()}", ""]
    request = spec.get("tri_budget")
    purpose = spec.get("purpose")
    if request is not None:
        key = targets.folder_name(request, purpose)
        entries += [f"삼각형 예산 요청 {key} · 원본 작업의 경량화 보고서 경로  `optimized/{key}/report.md`", ""]
    final = job / "final"
    if final.exists() or final.is_symlink():
        raise FileExistsError(f"최종 폴더가 이미 있습니다  {final}")
    delivery = delivery_sources(pick)
    paths = list(delivery.values())
    if "anchors.json" in delivery:
        entries += ["[선택한 기준점 위치 · glTF Y-up, m](anchors.json)"]
    if "anchor-pair.json" in delivery:
        entries += ["[GLB와 기준점의 배포 버전 및 해시](anchor-pair.json)"]
    if comparison:
        paths += [comparison / f for f in ("compare.html","silhouette.json") if (comparison / f).is_file()]
    with staged_output(final, ".prepare-") as dst:
        for path in paths:
            copy(path, dst / path.name)
        write(dst / "selection.json", dict(stage=args.choose, reviewer=reviewer, evidence=evidence,
                                           accepted_warnings=warnings, reason=args.why))
        (dst / "report.md").write_text("\n".join(entries), encoding="utf-8")
        quality_gate.selection(job, prepared=dst)
    print(final)
    registration_error = None
    if spec.get("save_library", False) and not args.no_library:
        try:
            item_id = library.register(None, job)
            print("라이브러리 등록", item_id)
            library.discover(library.job_library(spec), item_id, job)
        except (OSError, KeyError, ValueError) as err:
            registration_error = err
            print("채택본 저장 완료. 등록만 library.py register --job 으로 재시도하세요.", file=sys.stderr)

    if request is not None:
        option = f" --purpose {purpose}" if purpose else ""
        print(f'경량화 재시도  optimize --job "{job}"{option} --tri-budget {request} --out <새 폴더>')
        if not budget.optimize(job, request, None, blender_exe, invoke, purpose):
            raise SystemExit(3)
    derived = job / "optimized" / targets.folder_name(request, purpose) / "model.blend" if request is not None else None
    disabled = spec.get("fresh") or getattr(args, "no_suggest", False)
    if not disabled:
        material_plan.announce(audit)
    flag = " --no-suggest" if disabled else ""
    if (spec.get("optimization") or {}).get("texture_limit"):
        print(f'용도별 재질 선택 안내  materials --job "{job}"{flag}')
    elif derived and derived.is_file():
        print(f'경량본 재질 선택 안내  materials --blend "{derived}"{flag}')
    else:
        print(f'채택본 재질 선택 안내  materials --job "{job}"{flag}')
    if registration_error:
        raise ValueError(f"라이브러리 등록 실패  {registration_error}") from registration_error


def optimize(args):
    if args.groups and not args.merge_by_prefix:
        raise ValueError("optimize --groups에는 --merge-static과 --merge-by-prefix가 필요합니다.")
    if args.merge_static is None:
        return _optimize(args)
    if not args.out:
        raise ValueError("고정 부품 병합에는 --out으로 새 폴더를 지정하세요.")
    keep = batch.protected(args.merge_static, args.job)
    merge = dict(by_prefix=args.merge_by_prefix)
    if args.groups:
        merge["groups"] = game_parts.load_groups(args.groups)
        if not merge["groups"]:
            raise ValueError("병합에서 보호할 그룹을 지정하세요.")
    if (not (args.purpose or args.texture_limit or args.tri_budget or args.manifest or args.pack)
            and args.uv == "auto" and args.size == 800):
        if args.glb:
            return batch.publish(args.glb, args.out, keep, blender_exe, invoke, **merge)
        spec = checked_spec(args.job)
        if not (spec.get("purpose") or spec.get("tri_budget")):
            budget.output_folder(args.job, spec, args.out)
            return _batch_final(args, args.out, keep, merge)
    expected = _optimize(args)
    if args.job and not (args.manifest or args.pack):
        receipt = read(args.out / "result.json")
        if receipt["status"] == "already_within":
            return _batch_final(args, args.out / "merged", keep, merge)
        expected = receipt["hashes"]["model.glb"]
    if not expected:
        raise ValueError("앞 단계에서 검증한 GLB 해시가 없습니다.")
    batch.publish(args.out / "model.glb", args.out / "merged", keep, blender_exe, invoke,
                  expected_sha=expected, **merge)


def _batch_final(args, out, keep, merge):
    _, picked, _, _ = budget.selected(args.job)
    batch.publish(args.job / "final/model.glb", out, keep, blender_exe, invoke,
                  expected_sha=digest(picked / "review/model.glb"), **merge)


def _optimize(args):
    if args.glb:
        return texture.repack(args, blender_exe, invoke)
    if args.manifest or args.pack:
        if not args.out:
            raise ValueError("재질이 포함된 결과는 --out에 새 폴더를 지정하세요.")
        args.blend = None
        if args.pack:
            return material_plan.apply(args, blender_exe, invoke)
        return texture.run(args, blender_exe, invoke)
    if args.texture_limit or args.uv != "auto" or args.size != 800:
        raise ValueError("텍스처 처리에는 --manifest, --pack 또는 내장 이미지가 있는 --glb가 필요합니다.")
    spec = checked_spec(args.job)
    purpose, _ = texture.settings(args, spec)
    request = texture.geometry_request(args, spec, purpose)
    if request is None:
        raise ValueError("경량화에는 --purpose 또는 --tri-budget이 필요합니다.")
    if not budget.optimize(args.job, request, args.out, blender_exe, invoke, purpose):
        raise SystemExit(3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="Check Blender and bundled roles. Read-only by default.")
    doctor.add_argument("--check-thumbnail-cache", type=Path, metavar="DIR",
                        help="지정한 기존 썸네일 캐시 폴더에만 임시 파일 쓰기와 삭제를 시험")
    check = commands.add_parser("verify-anchors", help="GLB와 기준점의 배포 버전과 파일 해시 대조")
    check.add_argument("--manifest", type=Path, required=True, help="배포 기준 anchor-pair.json")
    check.add_argument("--glb", type=Path, help="기본값은 매니페스트 옆의 model.glb")
    check.add_argument("--anchors", type=Path, help="기본값은 매니페스트 옆의 anchors.json")
    check.add_argument("--version", help="게임에서 기대하는 묶음 버전")
    material_plan.arguments(commands)
    texture.arguments(commands)
    game.arguments(commands)
    scene_review.arguments(commands)
    material_compare.arguments(commands)
    surface.arguments(commands)
    for name, func in (("start", start), ("trial", trial), ("run", run), ("inspect", None), ("finish", finish),
                       ("optimize", optimize)):
        p = commands.add_parser(name)
        p.set_defaults(action=func)
        if name == "optimize":
            src = p.add_mutually_exclusive_group(required=True)
            src.add_argument("--job", type=Path, help="검증된 채택 작업")
            src.add_argument("--glb", type=Path, help="형상 유지 · 삼각형 상한 검사와 내장 텍스처 최적화")
            texture.map_args(p, False)
        elif name == "inspect":
            src = p.add_mutually_exclusive_group(required=True)
            src.add_argument("--job", type=Path, help="검수 작업 폴더")
            src.add_argument("--glb", type=Path, help="기존 정적 GLB의 그룹과 치수 조회")
            group_inspect.arguments(p)
        else:
            p.add_argument("--job", type=Path, required=True)
        if name in ("start", "optimize"):
            texture.purpose_args(p)
            p.add_argument("--tri-budget", type=budget.parse, metavar="N|auto",
                           help="숫자는 용도보다 우선. auto는 용도에 맞추고 미지정 시 보호 외 30%% 감축")
        if name == "optimize":
            p.add_argument("--out", type=Path, help="새 출력 폴더 (기본 optimized/용도 또는 예산)")
            p.add_argument("--groups", type=Path, help="접두사별 병합에서 보호할 그룹 별칭과 부품 목록 JSON")
            batch.merge_options(p)
        elif name == "start":
            src = p.add_mutually_exclusive_group()
            src.add_argument("--reference", type=Path)
            src.add_argument("--views", type=Path, nargs=len(REFERENCE_VIEWS), metavar=REFERENCE_VIEWS)
            p.add_argument("--route", choices=ROUTES, required=True)
            p.add_argument("--reason", required=True)
            for key in ("family","title","description"):
                p.add_argument("--" + key)
            p.add_argument("--tag", action="append")
            p.add_argument("--part-category", type=part_groups.category, help="추천할 부품의 분류를 지정")
            p.add_argument("--library", type=Path, default=library.ROOT)
            p.add_argument("--no-library", action="store_true")
            reuse = p.add_mutually_exclusive_group()
            reuse.add_argument("--reuse", metavar="ID")
            reuse.add_argument("--fresh", action="store_true")
            p.add_argument("--part", action="append", default=[])
            p.add_argument("--from-code", action="store_true")
            p.add_argument("--masks", type=Path)
            p.add_argument("--landmarks", type=Path, help="마스크별 부품 이름과 기준점 좌표가 담긴 JSON")
        elif name in ("trial", "run"):
            p.add_argument("--stage", choices=STAGES, required=True)
            p.add_argument("--size", type=int, default=960)
            p.add_argument("--padding", type=float, default=1.1)
            if name == "trial":
                p.add_argument("--checks", type=Path, help="근접 검사 JSON (기본값은 작업 폴더의 checks.json)")
                p.add_argument("--extra", metavar="이유", help=f"시험 {TRIALS}회를 넘겨야 하는 이유")
            else:
                p.add_argument("--executed-as", choices=[*LABEL, "local"], required=True)
                p.add_argument("--recover", action="store_true")
            p.add_argument("--lock", action="append", default=[])
            p.add_argument("--anchor", action="append", help="anchors.json에 저장할 Empty 이름, 반복 가능")
            for key in ("locks", "contacts"):
                p.add_argument("--" + key, type=Path)
        elif name == "inspect":
            p.add_argument("--compact", action="store_true", help="검수 JSON 공백 축소")
            mode = p.add_mutually_exclusive_group()
            mode.add_argument("--stage", choices=STAGES, help="보강용 단계 요약 (채택 시에는 생략)")
            mode.add_argument("--brief", action="store_true", help="보강용 초안 자료를 한 번에 조회")
            p.add_argument("--ground-z", type=float, help="--brief에서 명시적으로 지정한 지면 높이(m)")
            p.add_argument("--surface", type=Path, help="--brief에 포함할 surface 출력 폴더")
            p.add_argument("--mesh", action="append", default=[], help="해당 단계의 정확한 메시 이름, 반복 가능")
        elif name == "finish":
            p.add_argument("--choose", choices=[*STAGES,"auto"], default="auto")
            for key in ("why", "visual", "limits", "accept-warning"):
                p.add_argument("--" + key)
            p.add_argument("--assessment", type=Path)
            p.add_argument("--no-library", action="store_true")
            p.add_argument("--no-suggest", action="store_true", help="재질 추천 생략")
    args = parser.parse_args()
    if args.command in ("game", "optimize") and args.merge_by_prefix and args.merge_static is None:
        parser.error("--merge-by-prefix는 --merge-static과 함께 사용하세요.")
    try:
        if args.command == "verify-anchors":
            pair = verify_anchors(args.manifest, args.glb, args.anchors, args.version)
            print(json.dumps(dict(passed=True, **pair)))
            return
        if args.command == "doctor":
            roles = [role(name) for route in ROUTES.values() for name in route]
            info = dict(blender=blender_exe(), python=sys.version.split()[0], skill=str(SKILL),
                        runs=str(data_home() / "runs"), library=str(library.ROOT), roles=roles)
            if args.check_thumbnail_cache:
                info["thumbnail_cache"] = thumbnail_cache_status(args.check_thumbnail_cache)
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return
        if args.command == "game":
            return game.run(args, blender_exe, invoke)
        if args.command == "scene":
            return scene_review.run(args, blender_exe, invoke)
        if args.command == "compare-materials":
            return material_compare.run(args)
        if args.command == "inspect":
            if args.glb is not None:
                return group_inspect.run(args)
            if args.groups or args.group_by_prefix or args.previous_groups or args.node_bounds or args.out:
                parser.error("--groups, --group-by-prefix, --previous-groups, --node-bounds, --out은 inspect --glb에서만 사용하세요.")
        if args.command == "surface":
            return surface.run(args, blender_exe, invoke)
        if args.command == "materials":
            return material_plan.run(args, blender_exe, invoke)
        if args.command == "texture":
            if args.pack:
                return material_plan.apply(args, blender_exe, invoke)
            return texture.run(args, blender_exe, invoke)
        if args.job:
            args.job = args.job.resolve()
        if args.action:
            args.action(args)
        else:
            if args.brief:
                from handoff import brief
                print(brief(args.job, args.mesh, args.ground_z, args.surface))
                return
            if args.surface is not None or args.ground_z is not None:
                parser.error("--surface와 --ground-z에는 --brief가 필요합니다.")
            checked_spec(args.job)
            if args.mesh and not args.stage:
                parser.error("--mesh에는 --stage 또는 --brief가 필요합니다.")
            if args.stage:
                report = quality_gate.stage_review(args.job, args.stage, args.mesh)
            else:
                report = quality_gate.evidence(args.job, *quality_gate.collect(args.job))
            compact = args.compact or args.stage is not None
            print(json.dumps(report, ensure_ascii=False, separators=(",", ":") if compact else None,
                             indent=None if compact else 2))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    if sys.platform == "win32" and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    main()
