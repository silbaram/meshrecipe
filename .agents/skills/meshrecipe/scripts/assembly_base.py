"""Editable starter for job.py. Keep the reviewed parts and recipe.lock.json beside it."""
import argparse
import json
import os
from pathlib import Path
import sys

import bpy

sys.path.insert(0, os.environ["MESHRECIPE_SCRIPTS"])
from part_worker import instantiate

root = Path(__file__).resolve().parent
cli = argparse.ArgumentParser()
cli.add_argument("--out", required=True)
args = cli.parse_args(sys.argv[sys.argv.index("--") + 1:])
bpy.ops.wm.read_factory_settings(use_empty=True)
units = bpy.context.scene.unit_settings
units.system, units.scale_length, units.length_unit = "METRIC", .001, "MILLIMETERS"
lock = json.loads((root / "recipe.lock.json").read_text(encoding="utf-8"))
for row in lock["instances"]:
    part = row.pop("part")
    row["path"] = str(root / "parts" / part)
    row["expected_signature"] = lock["packages"][part]["signature"]
    instantiate(row)

# Add the rest of the model here. Preserve the named instance groups.
bpy.ops.wm.save_as_mainfile(filepath=args.out)
