# Export game LODs and verify engine behavior

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/game.md)

Use levels of detail (LODs) to switch geometry as a static model gets smaller on screen. For repeated placements, you can also share mesh data and test instancing.

Start with a GLB whose parts are still separate and whose Blender reimport you have checked. If you already accepted a lighter version, match it to its inspection records and use that GLB. Apply any hard triangle limit or texture budget first with the [optimization guide](budget.md). You can [draft groups and inspect bounds](groups.md) before export and [check placement and rotation poses](scene.md) across files.

## Build a package

Run from the skill directory. Replace the input filenames with your own and use a new output directory for each run.

```powershell
python -B scripts/job.py game --glb model.glb --merge-static moving.json --fbx --godot --out game
```

By default, the exporter writes a GLB for each level and a `manifest.json` with relative paths. Add `--godot` for a comparison project, `--fbx` for FBX files at each level, or `--preset` to select the formats for a target engine.

### Check the source

Use one scene with uniquely named, independent root meshes. Apply transforms and supply triangles, normals, up to two UV sets, and embedded PNG or JPEG images. The exporter does not support rigs, node hierarchies, morph targets, animation, meshes already instanced in the source, or external files.

Omit `--merge-static` to keep every named part. To merge fixed parts, list the exact names of moving, replaceable, or uncertain nodes in `moving.json`, for example `["Wheel L", "Wheel R"]`. Use `--merge-static all` only when everything is fixed. The exporter automatically keeps translucent and transmissive parts separate. A name on the exclusion list prevents merging only. Triangle counts can still change, and the list does not lock edits.

### Choose levels and transition thresholds

The four-level defaults are `--ratios 1 .5 .225 .09 --pixels 480 210 80 0`.

| Option | How to set it |
| --- | --- |
| `--ratios` | Supply one to four positive ratios starting at 1 and decreasing. Each ratio is the first reduction attempt against the original model. Per-part checks determine the final triangle count. |
| `--pixels` | Give one minimum projected bounding-sphere diameter in pixels per level. Values must decrease and end at 0. Leave room between thresholds for the default 10% hysteresis in either direction. |
| `--ratios 1` | For a simple model, use one level to share meshes and export without reduction or switching. |

### Preserve names for prefix-based loaders

If the game looks up `Island.*` and `Drift.*` separately, use `--merge-by-prefix` with `--merge-static` at each merge step. This example assumes a fully static model. For moving parts, replace `all` with a list of names to keep separate.

```powershell
python -B scripts/job.py game --glb model.glb --merge-static all --merge-by-prefix --out game-prefixed
```

To retain every name from an [already merged GLB](budget.md), omit both merge options. Using `game --merge-static all` alone can combine different prefixes again.

With `--merge-by-prefix`, each LOD keeps moving parts and ambiguous nodes separate and checks group membership before and after merging. A new panel that shares the branch of a wing specified in `--groups` stays independent until you assign it.

In prefix mode each level in `manifest.json` records `prefix_triangles`. The exporter compares that level's counts after reduction and before merging with the final GLB reimported in Blender (`LOD*/glb.json`). A mismatch stops publication. Only names with a nonempty prefix before a dot contribute to these counts. Moving groups have independent `group_triangles` totals. Each `LOD*/batch.json` contains a node name map or the reason the merge was skipped.

### Diagnose a failed LOD

In prefix mode, `last_passed.prefix_triangles` retains counts by prefix from the last accepted level. The moving-group and unassigned counts (`group_triangles` and `body_triangles`) describe the same geometry. Do not add them to the prefix totals.

If all five attempts at a level fail the reduction or silhouette check, the exporter withholds the package. For `--out game`, it keeps `game.lod-failure.json` beside the requested directory. Later failures add `-2`, `-3` and so on to preserve earlier reports. The exporter skips this file if the input is invalid, Blender cannot start, or the source GLB has changed by the time it saves the report.

Under `attempts`, compare `requested_ratio`, the trial `setting`, the achieved triangle fraction `actual_ratio`, all four `iou` scores and `minimum_iou`. If `below_minimum` is empty, check whether the triangle count fell from the preceding level. `last_passed` includes per-group and unassigned triangle counts at the last accepted level. Without groups, all triangles count toward `body_triangles`. For silhouette failures, try a gentler reduction such as `--ratios 1 .90 .80 .70 --pixels 480 210 80 0`.

## Add moving parts, colliders, and engine checks

```powershell
python -B scripts/job.py game --glb model.glb --merge-static moving.json --groups groups.json --pivots --colliders --preset all --verify-godot "C:/Tools/Godot.exe" --out game-checked
```

Replace the Godot path with your executable. If Godot is unavailable, omit `--verify-godot` and record that you have yet to verify the package in the engine.

### Groups and pivots

`--pivots` calculates the rotation centers and axes of moving parts. When you omit `--groups`, the exporter can infer some wheels, doors, and lids from names and geometry. If it finds no moving parts, `--pivots` stops the export. For a fixed object that needs only collision geometry, use `--colliders` alone.

Use `--groups` with `--pivots`, `--colliders`, or both. List every moving part in the file. The exporter excludes all grouped nodes from static merging. A group can be a list of names or an object with an explicit axis and center.

```json
{
  "Left Wheel": ["Tire", "Hub"],
  "Lid": {
    "nodes": ["Cover"],
    "kind": "hinge",
    "center": [0, 1, 0],
    "axis": "x"
  }
}
```

Use glTF coordinates in meters with Y up. Set `parent` to the parent group's name. The supported `kind` values are `wheel`, `pan`, `tilt`, `hinge`, and `generic`. Specify the axis and center when an inferred pivot is wrong. Duplicate keys and `null` values are invalid.

With pivots or colliders enabled, each level's `group_triangles` counts only nodes directly assigned to each group. `body_triangles` counts unassigned nodes.

### Colliders

`--colliders` fits boxes to the body and groups at LOD0 and cylinders to wheels. These approximations can leave gaps or overlap. Make one copy independent, then call `attach(model, manifest.parts)` from `parts.gd`. Each group uses a static body. Implement vehicle dynamics and continuous collision detection separately.

### Texture sizes

By default, the levels share the original textures. Choose one of the following policies to cap the longer side of each image in pixels.

| Option | LOD0 | LOD1 | LOD2 | LOD3 |
| --- | ---: | ---: | ---: | ---: |
| `--texture-profile mobile` | 512 | 512 | 256 | 256 |
| `--texture-profile desktop` | 2048 | 1024 | 512 | 256 |
| `--texture-limits 1024 512 256 256` | 1024 | 512 | 256 | 256 |

Custom limits need one value per level. Use powers of two from 256 to 4096 and keep each limit at or below the previous one. Smaller images retain their size. The exporter stops if resizing would require an unsupported conversion, such as scaling an alpha PNG or a JPEG data map.

Verified, unique material names let levels share identical image sets. Since all levels load together, additional resolutions can increase memory use. Check each `maps.json` and the manifest's `texture_memory` for RGBA8 estimates including mipmaps. The flag `exceeds_source_set` indicates whether the estimate exceeds the source set. Compare measured use on the same device.

### Engine presets

| Preset | Additional output |
| --- | --- |
| `--preset godot` | A runnable Godot project using the GLBs |
| `--preset unity` or `--preset unreal` | FBX files and a JSON import guide for the selected engine |
| `--preset all` | All three engine packages |

The JSON files list the models and settings for MeshRecipe. Register the LODs in the target project using [Unity's screen-relative transition height](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/LOD-screenRelativeTransitionHeight.html) or [Unreal's FBX LOD import workflow](https://dev.epicgames.com/documentation/unreal-engine/importing-static-mesh-lods-using-fbx-in-unreal-engine?lang=en-US). The units and 1080p screen sizes are starting values. Check bounds and transitions in each engine. Export alone leaves Unity and Unreal registration, material creation, and physics unverified.

## Configure repeated placements

Use `--copies` and `--instancing` only with `--preset`, `--godot`, or `--verify-godot`. Omit both if all you need is a GLB with pivot or collider data in the manifest.

Adding `--copies 100` to `game --preset all` records 100 expected placements in each profile. The default is one copy. With `--instancing auto`, Godot and Unity combine LOD and instancing at 50 or more copies. Unreal keeps LOD without automatically enabling instancing. Override the policy with `--instancing on` or `--instancing off`. Single-level exports skip LOD switching. The automatic thresholds are conservative starting points from ORBIT-04 tests. Measure your own asset on the target hardware.

## Prepare optional desktop automation

For the standard package, you can skip this section. Automated Unity and Unreal setup requires the separate MR-Dev template. The installed skill contains only the adapter sources. Preserve the source projects and use a new destination.

```powershell
python -B scripts/game_desktop.py --game game-checked --template D:/MR-Dev --out D:/MR4 --copies 100
```

The preparation tool verifies hashes for 49 files covering settings, an empty map, and memory tools from the original MR-Dev template or an unedited verification package. It leaves existing prefabs and models behind. Prepare four LODs with integer transition thresholds at 1080p, one shared texture set, the first UV channel, and material and part names that remain unique after normalization.

Until you run the editors, record the package as prepared only.

- **Unity 6000.7.0f1** sets up URP metallic, smoothness, base color, and normal inputs, an `LODGroup`, and the moving-part hierarchy. Validation and recommended placement use separate prefabs.
- **Unreal 5.5.4** creates materials, normal orientation settings, LODs, and instancing settings under a new path, then reopens them to check slots and thresholds. The test scene assembles moving parts and colliders. Check each `fbx.json` for smoothing and tangent data. Recompute tangents in Unreal if the export lacks valid ones.

Follow the [desktop verification guide](desktop.md). Use only fresh results from each engine. Compare runs on the same GPU and engine version. Distinguish manual setup, tests you skipped, and failed tests in your notes.

## Review the package records

1. **Geometry.** Each reduction starts from the original. The exporter joins coincident boundary vertices and checks the Euler characteristic, sampled distances in both directions, face and UV orientation, and per-part bounds. A failed part gets a milder reduction or retains its last passing geometry. Each 192-pixel front, side, top, and oblique silhouette must meet a minimum intersection over union (IoU) against the original of 98% at LOD1, 96% at LOD2, and 93% at LOD3. A failed check or a level that fails to reduce the triangle count stops publication. Inspect internal gaps, UV stretching, joints, and visible changes at transitions yourself.
2. **Merging and sharing.** `batch.json` exists only when you request merging. `sharing.json` lists repeated candidates after merging, exclusions and their reasons, and actual sharing counts. Meshes can share data when materials, triangle order, normals, and every UV set match and only translation differs. Names and individual nodes remain intact. The exporter makes no assumptions about rotation, reflection, or scale.
3. **GLB reimport.** Each `glb.json` records checks of parts, materials, UV layer counts, and triangles after Blender reimport. By default, each level embeds the original images and materials, so file size may fall more slowly than triangle count. Godot can reuse material resources across levels with verified unique material names and matching image sets.
4. **FBX reimport.** `--fbx` produces `model.fbx` and `fbx.json` for each level. Checks cover world coordinates, corner normals within 1°, UVs, face material assignments, instances, base color maps, and normal maps. Keep `model.fbm` when textures are present. The image in `bindings` stores metallic in B and roughness in G. Recheck material connections, emission, transparency, scale, and LOD registration in the engine. If FBX conversion cannot handle a map, you can export a separate GLB-only package.

## Run the Godot project

Extract the whole package and open `Godot/project.godot`. The project reads the manifest and GLBs from its parent directory, independently of editor-only import options. Supply the external resource paths when distributing an executable as well.

| Control | Action |
| --- | --- |
| 1 / 2 / 3 / 4 | Fixed LOD0 / automatic LOD / LOD0 MultiMesh / automatic LOD with MultiMesh |
| 0 | Restore automatic instancing selection based on the actual copy count. |
| Mouse wheel | Zoom when viewing a single copy. |
| Space | Switch between one and 100 copies. |
| F1–F4 in modes 2 or 4 | Inspect individual levels from a fixed camera. Press A to resume automatic switching. |
| P with one copy | Enable part rotation and colliders. Press again to return to automatic placement. |

For custom integration, add a node using `meshrecipe.gd` to your tree. Call `configure(manifest_path, transforms, mode)` once with the absolute manifest path and an array of local `Transform3D` values. Call `update_camera(camera)` each frame. The explicit modes are `base`, `lod`, `instanced`, and `combined`. Omit the mode or pass `auto` to choose based on the actual number of placements.

The adapter groups meshes at the same LOD into spatial cells using object centers. To control one copy, use the LOD0 node returned by `make_independent(index)`. Call `return_to_crowd(index)` to return it to its placement. Mesh and material data remain shared.

## Verify visual quality and physics

`--verify-godot` runs the generated project before publishing the package. A failure stops the command with exit code 2. To recheck an existing package, run the following from its root with Godot on `PATH` and new output paths. The project was tested with Godot 4.7.2. Run the physics check for packages with pivots or colliders.

```powershell
godot --path Godot --disable-vsync --audio-driver Dummy -- quality "$PWD/visual-01"
godot --headless --path Godot --script res://physics_check.gd -- "$PWD/physics-01.json"
```

- **Visual checks** require a working renderer. During export, `Checks/visual/quality.json` records silhouette IoU, RGB mean absolute error, background showing through the model, and the fraction of pixels with large color changes against LOD0 from three fixed cameras. A large change means a pixel's mean absolute RGB difference exceeds 50/255. The allowed fractions at LOD1, LOD2, and LOD3 are 5%, 8%, and 10%. The thresholds came from damaged ORBIT-04 examples. Inspect the PNGs as well, especially for small objects or intentional material changes.
- **Transitions** compare neighboring levels with identical framing at each configured diameter, up to 4,088 pixels. A perspective camera moves out and back over 241 frames. The check verifies switch order and compares diameters before and after each switch with the directional thresholds. At the default 480-pixel boundary, 10% hysteresis means 432 pixels when moving away and 528 when approaching. Frame times depend on hardware.
- **Physics** results in `Checks/physics.json` cover moving-part transforms, restoration, physics queries, and collider removal when a copy rejoins the group.
- **Evidence** from the visual checks and benchmark includes the manifest and per-level hashes. Both verify each GLB hash. Missing views, levels, or transitions, unexpected physics query counts, or a failed return to the group block publication with `--verify-godot`.

## Benchmark the package

```powershell
godot --path Godot --disable-vsync --audio-driver Dummy --rendering-method forward_plus --rendering-driver vulkan -- benchmark "$PWD/run-01"
```

After moving between near and far views and back, the benchmark captures each level from one position. It then tests all four explicit modes at 1920 × 1080 with 1, 10, 50, and 100 copies. Read FPS, 95th-percentile frame time, scene and shadow draw calls, and actual LODs in `results.json` alongside the screenshots. `frame_ms` preserves the original sample order. Steady-state FPS excludes loading and transition costs.

At the end of each sample, Godot reports device-wide video, texture, and buffer usage in bytes as `video_bytes_device`, `texture_bytes_device`, and `buffer_bytes_device`. These readings include the engine and resident LODs. Do not add them together or divide them into a per-model cost. Treat missing or zero readings as unavailable.
