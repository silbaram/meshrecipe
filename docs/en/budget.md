# Set geometry and texture budgets

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/budget.md)

MeshRecipe counts **total triangles in the static GLB**. Quad counts, file size, and frame rate are separate measurements. Without a requested use case, limit, or reduction, follow the normal build and registration workflow.

Triangle reduction starts from a verified, accepted MeshRecipe job. For an [existing static GLB](texture.md), `optimize --glb` preserves the geometry.

In the examples, `$s` is the installed skill's `scripts` folder, `$job` is the folder containing `job.json`, `$art` is the reference image, and `$work` is your working directory. See [Build, compare, and select a model](run.md) for setup.

## Choose a preset for one game prop

Use the prop's size on screen and how often the player sees it up close. The modeling agent's reasoning effort is independent of this choice. These presets are starting points tested on individually placed props such as crates. For complex machinery or an entire scene, choose a percentage preset below or supply a numeric cap.

| Use | `--purpose` | Total triangles | Main material limits in pixels, base color / metallic-roughness / normal |
| --- | --- | ---: | --- |
| Hero prop in extreme close-up | `hero` | Keep original geometry | 4096 / 2048 / 2048 |
| Frequently opened or viewed up close | `detail` | Up to 10,000 | 2048 / 1536 / 1024 |
| General game prop | `standard` | Up to 10,000 | 1024 / 1024 / 512 |
| Small, repeated background prop | `light` | Up to 5,000 | 1024 / 1024 / 512 |

Use `--tri-budget N` to override the triangle cap. Use `--texture-limit` with `1024`, `2048`, or `4096` to override the long-edge limit for the texture set's base color. Smaller models and maps stay at their existing size. For `hero`, 20,000 or more triangles is a modeling guideline with no enforced minimum. For a 2K hero prop, use `--purpose hero --texture-limit 2048`.

For a new build, specify the options at `start`. Once `finish` selects the original model, it applies the geometry budget. Subsequent `materials --job` and `texture --job` commands read the same settings.

### Apply local maps to an accepted job

Use one command with either a map manifest or a prepared pack. Without local maps, run only the geometry step. Do not generate replacement maps.

```powershell
python -B "$s/job.py" optimize --job "$job" --purpose standard --manifest "$work/maps.json" --out "$work/game"
python -B "$s/job.py" optimize --job "$job" --purpose detail --pack "$work/pack" --out "$work/close"
```

The material step looks for a reduced model in `optimized/<purpose-or-budget>/` that matches the current selection record and hashes. It computes a new reduction if needed and uses the accepted original if already within budget. If protected parts or failed checks prevent meeting the target, processing stops before applying materials. Failed candidates are never reused. The separate textured result goes to `--out`. See [Local maps and existing GLBs](texture.md).

If geometry processing stops during material application, repeat the same command. For an interrupted run without published files, or a failed percentage reduction from before automatic retries were introduced, the runner checks the original, review records, and budget before recalculating in a sibling folder such as `mobile-retry-1`. It stops on inconsistent records or modified published files. Check `geometry.folder` and `geometry.attempts` in the material output's `audit.json`.

## Choose a percentage for a platform or complex model

The coordinator maps the user's actual requirements to `--purpose`. The runner applies the supplied value. A label in the artwork or a request for review renders is insufficient to infer the use case. If the request says only “for a game,” leave the platform and viewing distance unspecified. Apply a budget only if reduction or a limit was requested.

Generate separate variants from the same accepted model for different uses. The `lod` preset produces a single distant version. It does not configure distance switching in an engine.

| Use | `--purpose` | Target reduction of unprotected triangles | Allowed range | Suggested radial / bevel segments |
| --- | --- | ---: | ---: | ---: |
| Film and rendering | `film` | 5% | 0–10% | 64 / 4 |
| Product visualization | `product` | 15% | 10–20% | 48 / 3 |
| Main PC game asset | `pc-main` | 30% | 20–40% | 32 / 3 |
| PC game background | `pc-background` | 50% | 40–60% | 24 / 2 |
| Mobile game | `mobile` | 60% | 50–70% | 16 / 2 |
| Distant LOD | `lod` | 80% | 70–90% | 12 / 1 |

The segment counts guide modeling. The percentages guide postprocessing. Base color limits default to 4K for film and product visualization, 2K for main PC assets, and 1K for PC backgrounds, mobile, and distant LODs. These settings cannot guarantee a device's frame rate.

**Example.** A mobile model has 100,000 triangles, including 60,000 protected triangles. The target reduction is 60% of the remaining 40,000, or 24,000 triangles. The target total is **76,000 triangles**. Protection covers locks and both sides of each contact pair, counting each part once. Locked objects excluded from export, such as hidden cutters, still undergo lock checks but contribute no exported triangles.

If a percentage candidate fails quality, size, or reduction checks, the runner lowers the reduction target by five percentage points and **restarts from the accepted original**. For mobile, it tries 60%, 55%, then 50%, stopping at the first passing result. It never goes below the allowed range. Numeric caps, prop budgets, and automatic mode without a purpose stay fixed. Execution errors or source changes stop processing immediately. See `attempts` in `result.json` for each target and outcome, and folders such as `rejected-60/` for discarded trials.

## Run geometry optimization

```powershell
# New job. Build and review it before finish applies the budget.
python -B "$s/job.py" start --job $job --reference $art --route precision --reason 'Forklift assembly' --purpose mobile --tri-budget 100000

# Accepted job. Choose the command for the desired output.
python -B "$s/job.py" optimize --job $job --purpose mobile
python -B "$s/job.py" optimize --job $job --purpose mobile --tri-budget 100000
python -B "$s/job.py" optimize --job $job --tri-budget 100000
python -B "$s/job.py" optimize --job $job --tri-budget auto
```

- **Precedence.** A numeric cap overrides the purpose preset. Omitting the cap preserves a saved numeric cap. Omitting `--purpose` preserves the saved purpose. On a mobile job, `--tri-budget 100000` alone writes to `optimized/mobile-100000/`. Use `--tri-budget auto` to restore the purpose default. Only when there is no supplied or saved purpose does `auto` target a 30% reduction of unprotected triangles.
- **Stage records.** The `start` command saves design guidance in `job.json`. Each budgeted `run` writes `<stage>/vNN/budget.json` with current triangles, protected cost, target, GLB statistics, and the heaviest editable parts. Use it to adjust radial and bevel segments while modeling. Keep locks and parts intact.
- **Output.** Examples include `optimized/mobile/`, `optimized/mobile-100000/`, `optimized/100000/`, and `optimized/auto/`. To retry, supply the same purpose and cap with `--out <new-folder>`. Choose a path that does not already exist and contains no braces. Inside the job, use only `optimized/` for derived results. Keep outputs outside the source library. Only the original goes into the library.

## Merge static meshes

For game optimization or an explicit merge request, keep the editable model and the version with separate parts. Cross-check the build code, collections, and GLB nodes. Write a UTF-8 JSON array of exact node names to **keep separate**, for example `["Wheel.L", "Wheel.R", "Scanner"]`. Include parts that move together, such as wheel bolts, as well as replaceable parts and anything whose role is uncertain. Use `all` in place of a file only after confirming that nothing moves or needs to remain separate.

```powershell
# Merge an existing GLB.
python -B "$s/job.py" optimize --glb "$work/model.glb" --merge-static "$work/moving.json" --out "$work/batch"
# Reduce for mobile, apply materials, then merge.
python -B "$s/job.py" optimize --job "$job" --purpose mobile --manifest "$work/maps.json" --merge-static "$work/moving.json" --out "$work/mobile"
```

- With `--job`, locked parts and contact pairs also stay separate. Both input modes preserve nodes with alpha blending, transmission, or fully transparent masks. If fewer than two eligible static meshes remain, the command reports `skipped` and keeps the separate version. The list applies only during merging. It creates neither reduction locks nor pivots.
- By default, static parts become one `MeshRecipe Static` mesh. Each output mesh groups primitives by material index, even if material names are missing or duplicated. Faces without assigned materials stay in a separate default group.
- The supported input is a MeshRecipe-style GLB with independent root meshes, no transforms, indexed triangles, positions, normals, and optional UV0 and UV1. The merge stops for inconsistent UV layouts within a batch, hierarchies, rigs, animation, or morph targets.
- A standalone merge writes `<out>/model.glb`. A merge after reduction or material processing writes `<out>/merged/model.glb`. If merging fails, the preceding separate result remains available.
- Read `audit.json` for the separate and merged part lists and the comparison of triangle coordinates, ordering, normals, UVs, and embedded images by material. Check `roundtrip.json` for Blender reimport results. Measure draw calls and FPS in the engine. Primitive counts alone cannot predict them.

### Keep groups that the game finds by prefix

If a loader finds islands by looking for `Island.*`, add `--merge-by-prefix` to `optimize --merge-static`. For example, on a fully static model, `Island.Rock` and `Island.Sand` become `Island.Static`, while `Drift.Board` and `Drift.Rope` become `Drift.Static`. The default merge loses those prefixes.

```powershell
python -B "$s/job.py" optimize --glb "$work/model.glb" --merge-static all --merge-by-prefix --out "$work/grouped"
python -B "$s/job.py" inspect --glb "$work/grouped/model.glb" --group-by-prefix --out "$work/grouped-check"
```

The first dot defines the group, using the same rules as [prefix inspection](groups.md). Nodes with missing or malformed prefixes or ambiguous names stay separate. Each group needs at least two eligible nodes. If none qualify, the command returns `skipped` and writes no merged GLB. If `Island.Static` or `Island.Static.Hinge` already exists, the new name starts at `Island.Static_001` and skips occupied branches. This keeps the merged node separate from a protected child during inspection.

If the game uses group aliases that differ from node names, supply the [group configuration](groups.md) before merging. In `optimize`, `--groups` requires both `--merge-static` and `--merge-by-prefix`.

```powershell
python -B "$s/job.py" optimize --glb "$work/model.glb" --merge-static "$work/moving.json" --merge-by-prefix --groups "$work/groups.json" --out "$work/grouped-safe"
```

Explicit group members stay separate along with the protected nodes. If `Boat.Rudder` belongs to a group named `Boat.Static`, the merged node becomes `Boat.Static_001`. Assigning every part explicitly may leave no eligible pair. Supply the same aliases from the first merge because the GLB node names alone cannot reveal them.

Parts flagged as ambiguous by `inspect --group-by-prefix` also stay separate. For example, assigning `Tern.WingL.Hinge` to its own group keeps a new `Tern.WingL.Panel` separate from the tail. After a merge, check `checks.group_membership_equal` in `audit.json` for the result of comparing each source node's group with its output group.

`optimize` checks joint types and parents using the explicitly assigned parts. It can fill in a missing parent group from an unambiguous GLB prefix. For `game`, include the required parent groups and their nodes in the file.

For [game packages](game.md), use `game --merge-static` with `--merge-by-prefix` to preserve prefixes at each LOD.

Use an exact-name list in place of `all` for nodes that must keep their names. The command checks triangle counts by prefix in the GLB and again after Blender reimport. In `audit.json`, `node_map` maps each input name to its output name. Compare `before.prefix_triangles` and `after.prefix_triangles` with the counts from your game loader. Regenerate or update any group file that lists merged nodes by their old names.

Counts use the exact nonempty prefix before the first dot. For example, `Island.Rock` and `Island.rock` stay separate and both count toward `Island`. Names without a dot have no prefix total. Use `ConvertFrom-Json -AsHashtable` in PowerShell 7 to read keys that differ only in case.

## Interpret the results

Read `report.md` and `result.json`. Compare GLB size in bytes before and after reduction. A lower triangle count can still produce a larger file if the exporter stores more vertices. Report both the overall reduction and the reduction of unprotected triangles.

Before delivery, open `compare.html`. Inspect outlines, edges, small recesses, and shading from each direction, including the reimported oblique view. See `trial/changes.json` for per-part changes and `review/audit.json` for reimport and lock checks.

| Status | Meaning and next step |
| --- | --- |
| `met` | Budget and validation passed. Deliver the reduced folder's `model.blend` and `model.glb` separately from the original. |
| `within_range` | Reduction fell short of the central target but stayed within the allowed range. Deliver the separate result with its actual reduction. |
| `already_within` | The original meets the budget. Use the files in `final/`. |
| `unchanged` | Protected geometry uses up the cap or no reduction candidate is available. |
| `over_budget` | The candidate passed geometry checks but exceeds the budget. |
| `rejected` | Geometry or silhouette checks failed, the allowed reduction was exceeded, or an automatic candidate increased GLB vertex count or size. |

Only `published: true` indicates a separate reduced model. The last three statuses return exit code `3` and publish no top-level reduced files. Execution errors return `2`. Inspect the logs before retrying in a new folder. Files inside `trial/` and `review/` are intermediate results. If only registration failed, retry [`library.py register --job`](library.md) with the original job.

## What validation covers

1. **Reduction trials.** The runner checks the accepted files against the original verification records. On a separate copy, it tries fewer bevel segments and Decimate in Collapse mode. It skips meshes with fewer than 32 triangles, multiple material slots, shape keys, linked data, or certain dynamic features. Keeping a part unchanged remains an option. If bevel reduction is sufficient, simplification stops. Within a preset's allowed range, candidates that avoid increasing stored vertices take priority. Collapse runs with forced triangulation off, before final weighted normals.
2. **Export cost.** The GLB vertex count comes from `POSITION` entries, counting repeated references once. Automatic and purpose-based modes reject increases in stored vertices or actual bytes. With an explicit numeric cap, `cost_warnings` lists increases. Primitive counts are recorded as well.
3. **Geometry.** The tolerance for each part's bounds and sampled bidirectional surface distances is the smaller of 1.25 orthographic pixels and 1.2% of the original part's bounding-box diagonal. Samples include vertices and triangle centers. The checks also compare the Euler characteristic, computed as vertices minus edges plus faces.
4. **Silhouette and integrity.** Each front, left, right, rear, and oblique silhouette must reach at least 99.5% IoU against the accepted model before reduction, with identical framing. Checks cover locks, contact pairs, part names, non-manifold and boundary edges, degenerate triangles, and geometry after GLB reimport.
5. **Materials.** The runner compares solid materials and per-part assignments with the editable input immediately before reduction and repeats the [GLB material and transparency checks](materials.md). For older jobs without material records, the actual input file is the baseline.

Check moving-part interference, textures, engine-specific transparency sorting, and game performance separately. Report the target, actual figures, whether the target was met, visual findings, and remaining limitations.
