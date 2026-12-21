# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional end-to-end Blender test. Run python -B tests/blender_budget.py [scratch_dir]."""
import argparse
from base64 import b64decode
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"
sys.path.insert(0, str(SCRIPTS))
from records import digest, read, result


BASE = """import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32)
bpy.context.object.name = "Dense"
bpy.ops.object.shade_smooth()
bpy.ops.mesh.primitive_cube_add(size=0.5, location=(1.5, 0, 0))
bpy.context.object.name = "Fixed"
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index("--out") + 1])
"""
REFINE = """import bpy, sys
bpy.ops.wm.open_mainfile(filepath=sys.argv[sys.argv.index("--base") + 1], use_scripts=False)
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index("--out") + 1])
"""


def test_budget(root, purpose=None):
    job = root / "job"

    def cli(action, *args, codes=(0,)):
        cmd = [sys.executable, "-B", SCRIPTS / "job.py", action, "--job", job, *args]
        proc = subprocess.run(cmd, cwd=root, env=dict(os.environ, MESHRECIPE_HOME=str(root)),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode in codes, (cmd, proc.returncode, proc.stdout.decode("utf-8", "replace"))

    ref = root / "reference.png"
    ref.write_bytes(b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
                              "+A8AAQUBAScY42YAAAAASUVORK5CYII="))
    cli("start", "--route", "simple", "--reference", ref, "--reason", "budget test",
        "--fresh", "--no-library", *(["--purpose", purpose] if purpose else ["--tri-budget", "1600"]))
    if purpose:
        intent = read(job / "job.json")
        assert intent["optimization"]["target_percent"] == 60
        assert intent["optimization"]["radial_segments"] == 16
    for stage, script, body, flags in [("base", "base.py", BASE, []),
                                       ("refined", "refine.py", REFINE, ["--lock", "Fixed"])]:
        (job / stage / script).write_text(body, encoding="utf-8")
        (job / stage / "handoff.md").write_text("Keep Fixed intact.", encoding="utf-8")
        cli("run", "--stage", stage, "--executed-as", "local", "--size", "256", *flags)

    original, _, before = result(job, "refined")
    source_hash = digest(original / "model.blend")
    cli("finish", "--choose", "refined", "--why", "Exercise the locked candidate",
        "--visual", "Synthetic sphere and cube", "--limits", "Automated geometry test only")
    final = job / "final"
    out = job / "optimized" / (purpose or "1600")
    receipt = read(out / "result.json")
    audit = read(out / "review/audit.json")
    goal = 3980 - (3980 - 12) * 60 // 100 if purpose else 1600
    costs = read(original / "budget.json")
    assert costs["protected"] == 12 and costs["target"] == goal
    assert costs["glb"] == receipt["before_glb"]
    assert receipt["published"] and receipt["status"] == "met" and receipt["budget"] == goal, receipt
    assert receipt["purpose"] == purpose
    if purpose:
        assert receipt["after_glb"]["vertices"] <= receipt["before_glb"]["vertices"]
        assert receipt["after_glb"]["bytes"] <= receipt["before_glb"]["bytes"]
    assert receipt["before_triangles"] == before["source"]["triangles"] > 3500
    assert 12 < receipt["after_triangles"] == audit["source"]["triangles"] <= goal
    assert receipt["before_glb_bytes"] == (final / "model.glb").stat().st_size
    assert receipt["after_glb_bytes"] == (out / "model.glb").stat().st_size
    assert audit["roundtrip"]["passed"] and audit["frame"] == before["frame"]
    assert audit["locks"]["passed"] and audit["locks"]["names"] == ["Fixed"]
    assert digest(original / "model.blend") == digest(final / "model.blend") == source_hash
    assert digest(out / "model.blend") != source_hash
    assert digest(out / "model.glb") == digest(out / "review/model.glb")

    saved = {p: digest(p) for folder in (original, final, out) for p in folder.rglob("*") if p.is_file()}
    cli("optimize", "--tri-budget", "1", codes=(3,))
    # Overriding the numeric cap preserves the job's purpose and its output namespace.
    failed = read(job / "optimized" / (f"{purpose}-1" if purpose else "1") / "result.json")
    assert failed["purpose"] == purpose and failed["priority"] == "absolute"
    assert not failed["published"]
    assert failed["budget"] == 1 and failed["status"] in {"over_budget", "unchanged", "rejected"}, failed
    assert failed["before_triangles"] == receipt["before_triangles"] and failed["after_triangles"] > 1
    for path, expected in saved.items():
        assert digest(path) == expected, path
    print("Triangle budget tests passed", receipt["before_triangles"], "->", receipt["after_triangles"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch_dir", type=Path, nargs="?", default=Path.cwd())
    scratch = parser.parse_args().scratch_dir.resolve()
    if any(c in str(scratch) for c in "{}"):
        parser.error("Choose a Blender render path without braces.")
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="budget-", dir=scratch) as tmp:
        test_budget(Path(tmp))
    with TemporaryDirectory(prefix="purpose-", dir=scratch) as tmp:
        test_budget(Path(tmp), "mobile")
