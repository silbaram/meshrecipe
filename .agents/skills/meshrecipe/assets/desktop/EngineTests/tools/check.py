"""Local, fresh-run validation of the isolated desktop projects. Standard library only."""
import argparse
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import compare_optimization_images as images

ROOT = Path(__file__).resolve().parents[2]
# A prepared project carries its own copy. The source template lives under assets/desktop.
if ROOT.parts[-2:] == ("assets", "desktop") and (ROOT.parent.parent/"SKILL.md").is_file():
    sys.path.append(str(ROOT.parent.parent/"scripts"))
from game_evidence import lod_order, valid_report

RUNS = ROOT / "Runs"
SOURCE = ROOT / "SourceModel"
ORDER = lod_order(4)
MODES = ("base", "lod", "instanced", "combined")
MATRIX = [(n,m) for n in (1,10,50,100) for m in MODES]


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(data, indent=2), encoding="utf-8")
    pending.replace(path)


def require(value, label):
    if not value:
        raise ValueError(label)


def verify():
    rows = (ROOT/"SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    seen = set()
    for line in rows:
        expected, name = line.split("  ", 1)
        p = (ROOT/name).resolve()
        require(p.is_relative_to(ROOT) and p not in seen and sha(p) == expected, f"Changed input {name}")
        seen.add(p)
    require(seen and SOURCE/"manifest.json" in seen, "Empty or incomplete transfer manifest")
    print(f"SHA256: {len(seen)}/{len(rows)}")


def validate_row(row, godot):
    times = row["frame_ms"]
    require(type(row["frames"]) is int and len(times)==row["frames"] and len(times)>=(24 if godot else 120),
            "Frame sample count")
    require(all(type(v) in (int,float) and math.isfinite(v) and v>0 for v in times), "Invalid frame time")
    require(math.isclose(sorted(times)[math.ceil(len(times)*.95)-1],row["p95_ms"],rel_tol=1e-5),
            "p95 does not match frame samples")
    require(math.isclose(1000*len(times)/sum(times),row["fps"],rel_tol=1e-4)
            and type(row["draws"]) in (int,float) and math.isfinite(row["draws"]) and row["draws"]>0,
            "Frame rate or draw count")
    if godot:
        require(len(row["counts"])==4 and all(type(n) is int and n>=0 for n in row["counts"])
                and sum(row["counts"])==row["copies"] and row["primitives"]>2, "Missing instances")


def lod_state(engine, row):
    # Godot reports a population per level. Unreal predicts the first instance's LOD.
    if engine == "Godot":
        value, fixed = row["counts"], [row["copies"], 0, 0, 0]
    else:
        field = "native_predicted_lod" if engine == "Unreal" else "lod"
        value, fixed = row.get(field), 0
        require(type(value) is int and 0 <= value < 4, f"Invalid {engine} {field}")
    if row["mode"] in ("base", "instanced"):
        require(value == fixed, f"{engine} {row['mode']} must use LOD0")
    return value


def validate_poses(folder, checks, colliders, has_pivots):
    poses = checks["physics_captures"]
    names = ["physics_background.png"] + [f"physics_pose_{i}.png" for i in range(3)]
    require([r["stage"] for r in poses] == [-1,0,1,2], "UE pose order")
    for pose, name in zip(poses, names):
        require(pose["file"] == name and pose["passed"] is True, "Missing pose "+name)
    flags = ("world_query_hit", "direct_query_hit", "physics_state", "valid_body")
    for stage in range(3):
        hits = checks[f"physics_stage_{stage}"]
        require(len(hits) == len(colliders), f"Collision stage {stage}")
        for index, (hit, collider) in enumerate(zip(hits, colliders)):
            require(hit["index"] == index and hit["shape"] == collider["shape"]
                    and all(hit[k] is True for k in flags), f"Collision stage {stage}, index {index}")
    images.check_poses(folder, has_pivots)


def validate(engine, path, manifest, signature, gpu):
    report = read(path)
    godot = engine=="Godot"
    require(report.get("status")!="failed", failure_detail(report) or f"Failed player: {path}")
    require(report["gpu"] and gpu.casefold() in report["gpu"].casefold(), f"Unexpected GPU: {report['gpu']}")
    require(report["resolution"]==[1920,1080] and report["vsync"]==0, "Resolution or VSync")
    require(report["manifest_sha256" if godot else "source_manifest_sha256"]==signature, "Wrong manifest")
    rows = report["results"]
    require(len(rows)==len(MATRIX) and sorted((r["copies"],r["mode"]) for r in rows)==sorted(MATRIX), "Incomplete matrix")
    levels = {}
    for row in rows:
        validate_row(row,godot)
        levels[row["copies"], row["mode"]] = lod_state(engine, row)
    label = "predicted LOD" if engine == "Unreal" else "LOD"
    for copies, mode in MATRIX:
        if mode == "lod":
            require(levels[copies, mode] == levels[copies, "combined"],
                    f"{engine} {label} mismatch between lod and combined at {copies} copies")
    if godot:
        require(report["level_sha256"]==[r["glb_sha256"] for r in manifest["levels"]]
                and report["source_sha256"]==manifest["source_sha256"]
                and (report["driver"],report["renderer"])==("vulkan","forward_plus"),"Godot source or renderer")
        return report
    require(report["engine"]==engine and not report.get("errors") and
            report["status"] in ("passed_after_automatic_setup","passed_without_memory"), "Player failed or outdated")
    ck = report["checks"]
    checks = ["quality","bounds","axis","pivots","colliders","restored","lod_roundtrip"]
    checks += ["capture","physics_capture","resolution"] if engine=="Unreal" else ["prefab"]
    for flag in checks:
        require(ck[flag+"_passed"] is True, "Failed check "+flag)
    parts = manifest.get("parts",{})
    count = len(parts.get("groups",[])) if parts.get("pivots_enabled",True) else 0
    require(ck["pivots"]==count and ck["colliders"]==len(parts.get("colliders",[])),
            "Pivot or collider count")
    require(report.get("native_lod_order",ck.get("native_lod_order"))==ORDER, "LOD order")
    views = report.get("images",ck.get("images",[]))
    require(len(views)==12 and all(i["passed"] is True for i in views)
            and {(i["view"],i["lod"]) for i in views}=={(v,i) for v in range(3) for i in range(4)}, "LOD images")
    if engine=="Unreal":
        require(report.get("test_scope")=="matrix" and ck["captures_written"]==43, "Incomplete UE run")
        validate_poses(path.parent, ck, parts.get("colliders", []), count>0)
    else:
        require(report["lod_bias"]==1, "LOD bias")
    return report


def summary(reports):
    require(len({(a["gpu"], a.get("version",a.get("godot")), a["renderer"],
                  a.get("driver"), a.get("srp_batcher"),
                  a.get("source_manifest_sha256",a.get("manifest_sha256"))) for a in reports})==1,
            "Incompatible versions, GPUs, batching settings or projects")
    groups = {key: [] for key in MATRIX}
    for report in reports:
        for row in report["results"]:
            groups[row["copies"], row["mode"]].append(row)
    values=[]
    for (n,mode), rows in groups.items():
        p=[r["p95_ms"] for r in rows]
        values.append(dict(copies=n,mode=mode,p95_ms=median(p),min_ms=min(p),max_ms=max(p),
                           fps=median(r["fps"] for r in rows),draws=median(r["draws"] for r in rows)))
    return values


def files(engine, auto=False):
    pattern = "*/auto-result.json" if auto else ("*-player/results.json" if engine=="Unity" else "*/results.json")
    return set((RUNS/engine).glob(pattern))


def failure_detail(report):
    checks = report.get("checks") or {}
    return " ".join(str(s) for s in (report.get("error"), report.get("errors"),
                                    checks.get("capture_error"), checks.get("failed_capture")) if s)


def player(engine, out, label, auto=False):
    previous = files(engine, auto)
    log = RUNS/f"{engine}-player.log"
    def stamp():
        if log.is_file():
            stat = log.stat()
            return stat.st_mtime_ns, stat.st_size
    old = stamp()
    try:
        execute(ROOT/f"Run-{engine}.cmd", "run", *(["auto"] if auto else []))
    except subprocess.SubprocessError as exc:
        details = []
        for path in sorted(files(engine, auto)-previous):
            try:
                details.append(f"{path.relative_to(ROOT)} {failure_detail(read(path))}")
            except (ValueError, OSError, AttributeError):
                details.append(f"Unreadable report: {path}")
        if details:
            exc.player_detail = " ".join(details)
        raise
    finally:
        if log.is_file() and stamp()!=old:
            (out/f"{engine}-{label}.log").write_bytes(log.read_bytes())
    fresh = files(engine, auto)-previous
    require(len(fresh)==1, f"{engine}: expected exactly one fresh report, found {len(fresh)}")
    return fresh.pop()


def check_unreal_policy(path, gpu, signature):
    report=read(path)
    policy=read(SOURCE/"unreal.json")["placement"]
    require(report["engine"]=="Unreal" and report["test_scope"]=="auto" and report["status"]=="auto_measured"
            and report["resolution"]==[1920,1080] and report["vsync"]==0
            and report["gpu"]==gpu and report["source_manifest_sha256"]==signature
            and report["checks"]["captures_written"]==1 and report["checks"]["resolution_passed"] is True
            and report["checks"]["capture_passed"] is True and len(report["results"])==1,
            "Incomplete Unreal policy sample")
    row=report["results"][0]
    require((row["mode"],row["copies"])==(policy["mode"],policy["copies"]), "Unreal placement mode")
    validate_row(row,False)
    lod_state("Unreal",row)
    screenshot = path.with_name(f"auto_{policy['mode']}_{policy['copies']}.png")
    images.rgb(screenshot)
    return screenshot


def execute(*args, timeout=1800):
    print("Running",args[0],flush=True)
    subprocess.run(list(map(str,args)),check=True,cwd=ROOT,timeout=timeout)


def find_godot():
    for name in (os.environ.get("MR_GODOT"),ROOT/"Runtime/Godot_v4.7.2-stable_win64.exe",
                 ROOT.parent/"MeshRecipe-3070/Runtime/Godot_v4.7.2-stable_win64.exe"):
        if name and Path(name).is_file():
            return Path(name).resolve()
    raise ValueError("Set MR_GODOT to Godot 4.7.2 executable")


def godot_checks(godot, dest, manifest, signature, gpu, check_images):
    if godot:
        execute(godot,"--path",SOURCE/"Godot","--audio-driver","Dummy","--disable-vsync",
                "--log-file",dest/"quality.log","--","quality",dest/"visual",timeout=180)
    q=read(dest/"visual/quality.json")
    evidence=[dest/"visual/quality.json"]
    require(len(manifest["levels"]) == 4 and valid_report("quality", q, manifest, signature)
            and gpu.casefold() in q["gpu"].casefold(), "Godot quality")
    if check_images:
        for v in range(3):
            for lod in range(4):
                image=dest/f"visual/view_{v}_LOD{lod}.png"
                images.scanlines(image,(512,512))
                evidence.append(image)
    if "parts" in manifest:
        if godot:
            execute(godot,"--headless","--path",SOURCE/"Godot","--log-file",dest/"physics.log",
                    "--script","res://physics_check.gd","--",dest/"physics.json",timeout=180)
        p=read(dest/"physics.json")
        evidence.append(dest/"physics.json")
        require(valid_report("physics", p, manifest, signature), "Godot physics")
    return q["gpu"], evidence


def extra_captures(engine):
    if engine=="Godot":
        return [f"{name}_{i}.png" for name in ("detail","switch") for i in range(4)]
    suffixes = ("","_mask") if engine=="Unreal" else ("",)
    names = [f"quality_view{v}_lod{lod}{suffix}.png"
             for v in range(3) for lod in range(4) for suffix in suffixes]
    start = 0 if engine=="Unreal" else 1
    names.extend(f"lod_roundtrip_{i}.png" for i in range(start,start+len(ORDER)))
    if engine=="Unity":
        names.append("raw_fbx_before_material_setup.png")
    return names


def check_images(engine, folder, output, recorded_hashes=None):
    paths = [folder/name for name in extra_captures(engine)]
    if recorded_hashes is not None:
        pairs = [folder/f"{mode}_{n}.png" for n,mode in MATRIX if n in (1,100)]
        for path in paths + pairs:
            require(path.relative_to(ROOT).as_posix() in recorded_hashes, f"Unrecorded capture: {path}")
    for path in paths:
        images.scanlines(path)
    metrics = images.pairs(folder,engine)
    save(output,metrics)
    require(metrics["passed"], f"Render mismatch: {folder}")
    return paths + [folder/r[key] for r in metrics["results"] for key in ("reference","optimized")]


def latest_session(engines, repeat):
    # Never assemble repeats from independent runs or silently skip a newer failure.
    for folder in sorted((RUNS/"Summaries").glob("*"),reverse=True):
        if not folder.is_dir():
            continue
        file = folder/"session.json"
        require(file.is_file(), f"Missing test record: {file}")
        session = read(file)
        if not set(engines).intersection(session["engines"]):
            continue
        require(session["status"]=="passed", f"Latest test {session['status']}: {file}")
        require(set(engines).issubset(session["completed"]), f"Engines not tested together: {file}")
        require(repeat is None or repeat==session["repeat"], f"Different repeat count: {file}")
        return file.parent, session
    raise ValueError("No recorded test session. Run Check.cmd --run before reviewing results.")


def recorded(engine, folder, session):
    path = folder/f"{engine}.json"
    require(sha(path)==session["completed"][engine], f"Modified summary: {path}")
    data = read(path)
    paths = [ROOT/name for name in data["runs"]]
    require(data["engine"]==engine and len(set(paths))==len(paths)==session["repeat"]
            and set(paths)<=files(engine), f"{engine}: missing or duplicate player evidence")
    for name, digest in data["evidence_sha256"].items():
        file = (ROOT/name).resolve()
        require(file.is_relative_to(RUNS) and sha(file)==digest, f"Changed evidence: {name}")
    return paths, data


def benchmark(engine, out, attempt, godot):
    if engine != "Godot":
        return player(engine, out, attempt)
    dest = RUNS/"Godot"/f"{out.name}-{attempt-1}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    require(not dest.exists(), f"Output already exists: {dest}")
    execute(godot,"--path",SOURCE/"Godot","--audio-driver","Dummy","--disable-vsync",
            "--rendering-method","forward_plus","--rendering-driver","vulkan",
            "--log-file",out/f"godot-{attempt}.log","--","benchmark",dest,timeout=360)
    return dest/"results.json"


def series(engine, args, out, session, original):
    source = SOURCE/"manifest.json"
    manifest, signature = read(source), sha(source)

    def progress(step, attempt=None, report=None):
        session.update(engine=engine, step=step, attempt=attempt)
        if report is not None:
            session["report"] = report.relative_to(ROOT).as_posix()
        else:
            session.pop("report", None)
        save(out/"session.json", session)

    progress("setup")
    paths, reports, evidence = [], [], []
    godot = None
    if not args.run:
        paths, prior = recorded(engine, original, read(original/"session.json"))
    if engine == "Godot":
        godot = find_godot() if args.run else None
        quality_gpu, evidence = godot_checks(godot, original, manifest, signature, args.gpu, args.images)
    elif args.run and engine == "Unity":
        execute(ROOT/"Run-Unity.cmd", "build", timeout=3600)
    elif args.run:
        execute(ROOT/"Reimport-Unreal.cmd", timeout=5400)

    for attempt in range(1, session["repeat"]+1):
        progress("benchmark", attempt)
        if args.run:
            paths.append(benchmark(engine, out, attempt, godot))
        path = paths[attempt-1]
        progress("report", attempt, path)
        report = validate(engine, path, manifest, signature, args.gpu)
        reports.append(report)
        evidence.append(path)
        if engine == "Unreal":
            evidence.extend(path.parent/p["file"] for p in report["checks"]["physics_captures"])

    if args.run and not args.images:
        # Retain the fresh captures' identities without decoding pixels until requested.
        folders = [path.parent for path in paths]
        if engine == "Godot":
            folders.append(original/"visual")
        evidence.extend(p for folder in folders for p in folder.glob("*.png") if p.is_file())
    if args.images:
        for attempt, path in enumerate(paths, 1):
            progress("images", attempt, path)
            output = path.with_name("optimization-quality.json") if args.run else out/f"{engine}-{attempt}-quality.json"
            evidence.extend(check_images(engine, path.parent, output, None if args.run else prior["evidence_sha256"]))
    progress("placement")
    first=reports[0]
    result=dict(engine=engine,gpu=first["gpu"],version=first.get("version",first.get("godot")),
                manifest_sha256=signature,runs=[p.relative_to(ROOT).as_posix() for p in paths],
                images_checked=args.images,results=summary(reports))
    if engine=="Unreal":
        if args.run:
            sample = player(engine,out,"auto",auto=True)
        else:
            sample = ROOT/prior["policy_sample"]
            require(sample in files(engine,True), "Missing Unreal placement report")
        progress("placement",report=sample)
        evidence.extend([sample,check_unreal_policy(sample,first["gpu"],signature)])
        result["policy_sample"] = sample.relative_to(ROOT).as_posix()
    elif engine=="Unity":
        # Receipts from older releases did not record the effective SRP state.
        if args.run:
            require(all(r.get("srp_batcher") is True for r in reports), "Unity SRP Batcher is disabled or unreported")
        result["srp_batcher"] = first.get("srp_batcher")
        placement=read(SOURCE/"unity.json")["placement"]
        require(all((r["recommended_mode"],r["recommended_copies"])==(placement["mode"],placement["copies"])
                    for r in reports), "Unexpected Unity placement mode")
    else:
        require(quality_gpu==first["gpu"], "Godot quality and benchmark GPUs differ")
    result["evidence_sha256"] = {p.relative_to(ROOT).as_posix():sha(p) for p in dict.fromkeys(evidence)}
    if not args.run:
        for name, digest in result["evidence_sha256"].items():
            require(prior["evidence_sha256"].get(name)==digest, f"Unrecorded or changed evidence: {name}")
    save(out/f"{engine}.json",result)
    print(engine,result["gpu"],"runs",len(paths), "100 copies median p95 ms",
          {r["mode"]:round(r["p95_ms"],3) for r in result["results"] if r["copies"]==100})


def run_checks(args):
    if args.files and not args.run:
        verify()
        return
    engines = [args.engine] if args.engine else ["Godot","Unity","Unreal"]
    folder = "Summaries" if args.run else "Reviews"
    out = RUNS/folder/datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    session = dict(status="running", engines=engines, repeat=args.repeat or 1, completed={},
                   step="files", images_checked=args.images)
    original = out
    if not args.run:
        original, previous = latest_session(engines,args.repeat)
        session.update(source=original.name, repeat=previous["repeat"])
    out.mkdir(parents=True)
    print(out,flush=True)
    save(out/"session.json",session)
    try:
        if args.files:
            verify()
        for engine in engines:
            series(engine,args,out,session,original)
            session["completed"][engine] = sha(out/f"{engine}.json")
        session.update(status="passed",step="complete")
        session.pop("report",None)
    except (Exception,KeyboardInterrupt) as exc:
        session.update(status="failed", error=str(exc) or type(exc).__name__)
        if isinstance(exc,subprocess.CalledProcessError):
            session["exit_code"] = exc.returncode
        if hasattr(exc,"player_detail"):
            session["player_detail"] = exc.player_detail
            print(exc.player_detail,file=sys.stderr)
        raise
    finally:
        save(out/"session.json",session)
    return out


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--files",action="store_true")
    parser.add_argument("--images",action="store_true")
    parser.add_argument("--run",action="store_true")
    parser.add_argument("--repeat",type=int,choices=range(1,11))
    parser.add_argument("--engine",choices=["Unity","Unreal","Godot"])
    parser.add_argument("--gpu",default="")
    run_checks(parser.parse_args())


if __name__=="__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
