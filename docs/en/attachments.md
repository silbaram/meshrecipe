# Export attachment points and compare materials

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/attachments.md)

## Mark positions for placement and effects

Create an Empty in the editable Blender file for each point you need in the game. Pass its exact name to `--anchor`. In these examples, `$s` points to the skill's `scripts` directory.

```powershell
python -B "$s/job.py" run --job ./boat --stage base --executed-as local --anchor Boat.Waterline --anchor Boat.Stern
```

Repeat `--anchor` as needed on your usual build command. The same option works when you run `review.py` directly in Blender. The `refined` and `retry` stages inherit the previous list. Supplying names again replaces the whole list. Duplicate names, missing objects, and objects other than Empties cause errors.

### Keep each GLB with its coordinates

When you select anchors, each version gets `review/anchors.json` and the accepted model gets `final/anchors.json`. The library also retains the accepted coordinates and file hash.

Check `glb_sha256` in the JSON against the adjacent GLB. The GLB omits the Empties, so moving only an anchor can leave the GLB hash unchanged. Keep each version's coordinate file alongside its GLB. Verify the coordinates before reusing them with another model or a lighter export.

### Convert positions to game space

The `positions` field stores each Empty's world-space origin after Blender evaluates parents and constraints. The exporter converts Blender units to meters and maps coordinates to `[x, z, -y]`. The file declares `coordinate_system` as `glTF`, `up_axis` as `Y`, and `unit` as `m`.

Apply the same placement transform as the model exactly once in the game, including scale, rotation, and translation. For the stern offset relative to the waterline, subtract `positions["Boat.Waterline"]` from `positions["Boat.Stern"]`.

Anchors carry positions only. Use [groups and pivots](groups.md) for orientation and hierarchical rotation. To compare projected landmarks with the reference art, see the [build and review guide](run.md).

## Compare emission across models

```powershell
python -B "$s/job.py" compare-materials --input ./coast/audit.json ./harbor/audit.json --name Wick --out ./lamp-review
python -B "$s/job.py" compare-materials --input ./voyage.glb ./vesper.glb --name GlowAmber
```

Supply at least two distinct files. Use static GLBs with named materials or `audit.json` files that passed both the round-trip and [solid-color material checks](materials.md). Repeat `--name` for specific materials. If you omit it, the report includes only exact names found in at least two inputs. With `--out`, the command creates `index.html` and `materials.json` in a new directory. Otherwise it prints JSON.

For GLBs, the comparison uses only meshes attached to root nodes and their descendants in the default scene. A file with multiple scenes must declare a default scene.

The report lists the parts using each material, the linear base color in RGBA, and emission color multiplied by strength. GLBs and recent audits distinguish an omitted emission field from an explicit zero. Older audits support only numeric comparisons. The report excludes game shader adjustments and texture pixels. Differences between materials with the same name leave the source files unchanged.

## Understand save notices

A separate save notice appears if Blender, artifact checks, and GLB reimport all succeed and the only logged error is a failed PNG write to Blender's thumbnail cache. Other errors suppress this notice. The stage retains both `build.log` and `review.log` unchanged.
