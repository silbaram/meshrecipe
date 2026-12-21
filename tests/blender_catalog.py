# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional end-to-end test. Review both local part scripts before passing --reviewed."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"
RECIPE = SCRIPTS.parent / "assets/parts-example.json"
sys.path.insert(0, str(SCRIPTS))
from glb_stats import document
from job import blender_exe
from records import digest, read, result, verify, write


def glb_width(path):
    """The static exporter bakes world transforms, with +X the same in Blender and glTF."""
    doc, _, _ = document(path)
    if any(set(node) & {"matrix", "scale", "rotation", "translation"} for node in doc["nodes"]):
        raise AssertionError(f"Expected world-space vertices: {path}")
    accessors = [doc["accessors"][prim["attributes"]["POSITION"]]
                 for node in doc["nodes"] if "mesh" in node
                 for prim in doc["meshes"][node["mesh"]]["primitives"]]
    width = max(a["max"][0] for a in accessors) - min(a["min"][0] for a in accessors)
    assert abs(width - 1.84) < 1e-5, (path, width)
    return width


def test_catalog(repo, root):
    home, empty = root / "home", root / "empty-home"
    build, replay, job = root / "assembly", root / "replay", root / "job"
    executable = blender_exe()
    logs = root / "logs"
    logs.mkdir()
    empty.mkdir()

    def cli(script, *args, offline=False, reject=None):
        cmd = [sys.executable, "-B", str(SCRIPTS / (script + ".py")), *map(str, args)]
        env = dict(os.environ, MESHRECIPE_HOME=str(empty if offline else home),
                   BLENDER_EXE=executable, PYTHONUTF8="1")
        label = f"{len(list(logs.glob('*.log'))) + 1:02d}-{script}-{args[0]}"
        print(label, flush=True)
        proc = subprocess.run(cmd, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        log = logs / (label + ".log")
        log.write_bytes(proc.stdout)
        output = proc.stdout.decode("utf-8", "replace")
        if reject is not None:
            if not proc.returncode or reject not in output:
                raise AssertionError(f"Expected rejection containing {reject!r}. See {log}\n{output}")
        elif proc.returncode:
            raise RuntimeError(f"Failed with code {proc.returncode}. See {log}\n{output}")
        return output

    wheel, latch = "industrial-wheel-v001", "industrial-latch-v001"
    assert {r["part"] for r in read(RECIPE)["instances"]} == {wheel, latch}
    reviewed = {key: digest(repo / "parts" / key / "part.py") for key in (wheel, latch)}
    rev = json.loads(cli("catalog", "sync", "fixture", repo))["revision"]
    assert rev == digest(repo / "catalog.json")
    for key, code_hash in reviewed.items():
        candidate = json.loads(cli("parts", "intake", "fixture:" + key, "--revision", rev))
        package = home / "parts" / key
        assert candidate["status"] == "candidate" and candidate["origin"]["revision"] == rev
        if digest(package / "part.py") != code_hash:
            raise ValueError(f"Reviewed script changed: {key}")
        state = json.loads(cli("parts", "verify", key, "--reviewed", "--manifest", candidate["manifest"]))
        assert state["status"] == "verified"
        verify(package, state["proof"])

    cli("assembly", "build", RECIPE, "--out", build)
    cli("assembly", "replay", build, "--out", replay, "--reviewed", offline=True)
    assert not any(empty.iterdir()), "Replay should not populate the empty data home"
    original, rerun = (read(p / "receipt.json") for p in (build, replay))
    assert not original["replayed"] and rerun["replayed"]
    assert original["instances"] == rerun["instances"] and original["inputs"] == rerun["inputs"]
    standard, wide, pair = original["instances"]
    assert standard["counts"]["Bolt_"] == 8 and wide["counts"]["Bolt_"] == 10
    assert standard["signature"] != wide["signature"] and wide["params"]["width"] == 330
    assert pair["params"]["width"] == 280 and pair["counts"]["Lever_"] == 2
    for path, receipt in ((build, original), (replay, rerun)):
        verify(path, receipt["inputs"])
        verify(path, receipt["outputs"])
        audit = read(path / "audit.json")
        assert audit["passed"] and audit["reimport"]["passed"] and audit["locks"]["passed"]
    cli("job", "start", "--job", job, "--reference", build / "angle.png", "--route", "simple",
        "--reason", "Industrial wheel and latch assembly", "--no-library")
    cli("assembly", "seed", RECIPE, "--job", job)
    base = job / "base"
    verify(base, original["inputs"])
    (base / "handoff.md").write_text("Keep the three seeded part instances unchanged.", encoding="utf-8")
    command = ("job", "run", "--job", job, "--stage", "base", "--executed-as", "local", "--size", "256")

    # Mutate only our fresh copies. Require the hash errors, not unrelated Blender failures.
    for path, args, message in [
        (base / "parts" / wheel / "part.py", command, "검증 후 변경된 파일"),
        (build / "recipe.lock.json", ("assembly", "replay", build, "--out", root / "rejected", "--reviewed"),
         "잠금 파일 또는 부품이 변경"),
    ]:
        saved = path.read_bytes()
        try:
            path.write_bytes(saved + b"\n")
            cli(*args, reject=message, offline=True)
        finally:
            path.write_bytes(saved)
    assert not (root / "rejected").exists() and not (base / "result.json").exists()
    verify(build, original["inputs"])
    cli(*command)
    stage, _, review = result(job, "base")
    verify(stage, original["inputs"])
    checks = review["roundtrip"]
    assert checks["passed"] and review["materials"]["passed"]
    assert checks["geometry_checked_parts"] == sum(row["meshes"] for row in original["instances"])
    assert review["source"]["triangles"] == sum(row["triangles"] for row in original["instances"])
    widths = {k: glb_width(p / "model.glb") for k, p in
              (("assembly", build), ("replay", replay), ("job", stage / "review"))}
    assert max(widths.values()) - min(widths.values()) < 1e-6
    summary = dict(passed=True, revision=rev, blender=original["blender"], width_m=widths,
                   meshes=checks["geometry_checked_parts"], triangles=review["source"]["triangles"],
                   replayed=True, rejected_changes=["seeded part.py", "assembly recipe.lock.json"])
    write(root / "summary.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path, help="Absolute path to a local meshrecipe-models checkout")
    parser.add_argument("output", type=Path, help="New directory for isolated homes, logs and results")
    parser.add_argument("--reviewed", action="store_true", required=True,
                        help="I reviewed the local industrial wheel and latch Python scripts")
    args = parser.parse_args()
    if not args.models.is_absolute() or not (args.models / "catalog.json").is_file():
        parser.error("An absolute local checkout with catalog.json is required")
    if not __debug__:
        parser.error("Run without -O so all test assertions are active")
    args.output.mkdir(parents=True, exist_ok=False)
    test_catalog(args.models.resolve(), args.output.resolve())
