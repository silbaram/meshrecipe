# Export attachment points and compare materials

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/attachments.md)

## Mark positions for placement and effects

Create an Empty in the editable Blender file for each point you need in the game. Pass its exact name to `--anchor`. In these examples, `$s` points to the skill's `scripts` directory.

```powershell
python -B "$s/job.py" run --job ./boat --stage base --executed-as local --anchor Boat.Waterline --anchor Boat.Stern
```

Repeat `--anchor` as needed on your usual build command. The same option works when you run `review.py` directly in Blender. The `refined` and `retry` stages inherit the previous list. Supplying names again replaces the whole list. Duplicate names, missing objects, and objects other than Empties cause errors.

### Keep each GLB with its coordinates

When you select anchors, keep `model.glb`, `anchors.json` and `anchor-pair.json` together. MeshRecipe saves all three in each version’s `review/` folder, copies the accepted set to `final/` and preserves it on library registration. The GLB omits the Empties. Moving the stern point by 0.50 m can leave the GLB unchanged while changing the coordinates and the release version.

Check the selected export before sending it to a game. `verify-anchors` reads the two files beside the manifest, checks both SHA-256 hashes, the version, coordinate format and units, and prints JSON with `passed` and `version`. A mismatch stops the command with an error.

```powershell
python -B "$s/job.py" verify-anchors --manifest ./boat/final/anchor-pair.json
```

Record the approved `version` separately in the game’s release configuration. An older copy of all three files can still agree internally. Pass the independently recorded value as `$expectedVersion` to detect that swap. If the game renames the files, supply the paths explicitly.

```powershell
python -B "$s/job.py" verify-anchors --manifest ./game/boat/anchor-pair.json --glb ./game/boat/hull.glb --anchors ./game/boat/wake.json --version "$expectedVersion"
```

Earlier job records remain readable without a pair manifest. To produce a versioned set for an older model or a lighter export, run a [fresh review](materials.md) on the corresponding editable file with the intended `--anchor` names and a new output directory. Check placement in the game separately.

### Convert positions to game space

The `positions` field stores each Empty's world-space origin after Blender evaluates parents and constraints. The exporter converts Blender units to meters and maps coordinates to `[x, z, -y]`. The file declares `coordinate_system` as `glTF`, `up_axis` as `Y`, and `unit` as `m`.

Apply the same placement transform as the model exactly once in the game, including scale, rotation, and translation. For the stern offset relative to the waterline, subtract `positions["Boat.Waterline"]` from `positions["Boat.Stern"]`.

Anchors carry positions only. Use [groups and pivots](groups.md) for orientation and hierarchical rotation. To compare projected landmarks with the reference art, see the [build and review guide](run.md).

## Compare materials across models

```powershell
python -B "$s/job.py" compare-materials --input ./coast/audit.json ./harbor/audit.json --name Wick --out ./lamp-review
python -B "$s/job.py" compare-materials --input ./voyage.glb ./vesper.glb --name GlowAmber
python -B "$s/job.py" compare-materials --input ./voyage.glb ./vesper.glb --all-used --out ./palette
```

Supply at least two distinct files. Use static GLBs with named materials or `audit.json` files that passed both the round-trip and [solid-color material checks](materials.md). With `--out`, the command creates `index.html` and `materials.json` in a new directory. Otherwise it prints JSON.

By default the report includes exact names used in at least two inputs. Repeat `--name` to select specific names, or use `--all-used` to see every material used on a mesh. The latter also reports the number of distinct names in `summary.used_materials` and the number used in just one file in `summary.single_input_materials`.

For GLBs, the comparison uses only meshes attached to root nodes and their descendants in the default scene. A file with multiple scenes must declare a default scene.

The report lists the parts using each material, linear base color in RGBA, emission color multiplied by strength, roughness and metallic factors. If the GLB omits a roughness or metallic factor, its glTF default is 1. Changing only roughness gives `"differences": ["roughness"]` in JSON and highlights roughness in the HTML.

Identical RGBA values can produce different visibility, so the report also compares alpha mode, the `MASK` cutoff and transmission. For a GLB with `MASK` and no cutoff, the default is 0.5. Older audits may lack the cutoff or the distinction between omitted and explicitly zero emission. Only recorded fields take part in the comparison. Check texture pixels and the game shader separately.

## Understand save notices

A separate save notice appears if Blender, artifact checks, and GLB reimport all succeed and the only logged error is a failed PNG write to Blender's thumbnail cache. Other errors suppress this notice. The stage retains both `build.log` and `review.log` unchanged.
