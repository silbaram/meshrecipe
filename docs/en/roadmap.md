# Validation results and release notes

[Documentation](index.md) · [Run the tests](testing.md) · [한국어 전체 기록](../roadmap.md)

These are selected results from the project's development log. Each experiment answers a different question. A good outline match can hide a shallow recess. An export that survives reimport may still be expensive to draw. Use these numbers to choose what to measure on your own model.

[IBEX-04](#ibex-04) · [ORBIT-04](#orbit-04) · [Local integration](#local-integration) · [Desktop tests](#desktop-tests) · [MeshRecipe v1.1](#meshrecipe-v11) · [MeshRecipe v1.2](#meshrecipe-v12)

## IBEX-04

**Can a refinement help when the silhouette score falls?** A four-view drawing of an inspection robot supplied the shape. The test assumed a 900 mm height and set tolerances because the drawing lacked dimensions. The original draft and first refinement used revision `bea0147`. A further pass kept the valid changes and addressed close-up findings.

| Measurement | High draft | xHigh refinement | After close-up review |
| --- | ---: | ---: | ---: |
| Mean four-view silhouette IoU | 84.86% | 84.70% | 84.74% |
| Mean error across 14 landmarks | 3.23 px | 3.23 px | 3.23 px |
| Sampled gap between front-left hip cap and ring | 1.803 mm | 0.599 mm | 0.599 mm |
| Handle recess depth | 4.8 mm | 4.8 mm | 10.0 mm |
| Largest angle between neighboring lens normals | 11.07° | 11.07° | 2.47° |
| Close-up checks passed | 5/7 | 5/7 | 7/7 |
| Triangles | 193,796 | 193,796 | 207,856 |

Intersection over union (IoU) divides the area shared by two outlines by the area covered by either. The final front, left, right, and rear scores were 78.52%, 91.91%, 91.10%, and 77.42%. All four fell slightly from the draft. The reference shows the far feet farther inward, while the orthographic model hides them behind the near feet.

The selected model prioritized the grip, lens, and separately editable top plate. The lens check sampled 51 points spaced 3.01 mm apart. The model retained the 0.32 mm cover clearance, side and rear vent depths of 31.6 and 22.0 mm, and the 5.0 mm step inside the lens. Reimport checked 470 meshes and 20 materials. The 16 locked scanner parts passed, and no surface intersections were detected across the 13 tested pairs. Motion and unsampled areas remain unverified. The additional modeling and shading work also took extra time.

[Run a close-up check](hard_surface.md) · [Compare renders](views.md)

## ORBIT-04

**Does the model match the reference?** In the initial test, the rover's four-view mean improved from 94.05% to 94.50%. Front and rear improved while both side views lost some overlap.

| View | Draft | Selected | Later geometry pass |
| --- | ---: | ---: | ---: |
| Front | 93.09% | 94.35% | 95.76% |
| Left | 96.45% | 96.09% | 96.90% |
| Right | 94.66% | 93.97% | 94.77% |
| Rear | 92.00% | 93.60% | 95.03% |

The later pass achieved a 95.62% mean. Across 17 landmarks, mean error fell from 4.47 to 4.26 px and maximum error from 19.48 to 15.26 px. Some individual points got worse. That model contained 587 meshes and 128,536 triangles, with 100 wheel parts locked. The engine measurements below used the earlier asset.

**How closely do lower levels of detail match the original model?** In Godot, the lowest silhouette IoU against LOD 0 was 99.50%. The comparison target here is the original 3D model. This number says nothing about how closely it matches the drawing.

On Windows with a Radeon 8060S at 1080p, the four GLBs together occupied 86.6 MiB for the base set and 27.8 MiB for the mobile preset. Median total Godot texture memory over three runs was 172.2 and 114.7 MiB respectively. Both tests ran on the same PC. Four wheel pivots, two sensor pivots, seven approximate colliders, and 21 physics queries were checked. Driving and performance on a physical mobile device remain untested.

## Local integration

**RC3, December 16, 2026.** A fresh local installation using `skills` 1.10.1 matched all 78 source files by hash and discovered eight roles. It passed 240 unit tests and 11 Blender integration checks. Replaying existing scripts reproduced two selected GLBs and eight outline masks. The drone retained a warning because draft alignment reduced the side reference width from 663 to 564 px. This tested repeatability with existing scripts. The run did not evaluate new artwork or remote installation.

| Asset | Triangles from LOD 0 to LOD 3 | Lowest IoU vs. LOD 0 | Physics queries |
| --- | --- | ---: | ---: |
| PORT-12 case | 27,148 → 15,652 → 10,695 → 8,488 | 99.16% | 6 |
| Camera drone | 84,324 → 52,467 → 34,924 → 26,822 | 96.06% | 6 |
| ORBIT-04 base | 89,542 → 58,281 → 44,492 → 37,495 | 99.50% | 21 |
| ORBIT-04 mobile | 89,542 → 58,281 → 44,492 → 37,495 | 99.50% | 21 |

For each configuration, Godot 4.7.2 ran a 241-frame transition test with six round trips. Three viewpoints yielded nine comparisons against LOD 0 and nine between adjacent levels. Blender 5.2.2 reimported 16 GLBs and 12 FBXs from a fresh directory. The test also verified 84 texture hashes.

### Timing and refinement effort

Median times over three local runs compared RC3 with the revised tools. The view check read existing PNGs. Packaging included four LODs, fixed mesh merging, pivots, colliders, GLB and FBX reimport, and engine configuration. These timings exclude AI inference, original modeling, and Godot execution.

| Asset | Four-view checks | Game packaging |
| --- | ---: | ---: |
| PORT-12 | 0.987 → 0.238 s | 15.85 → 9.00 s |
| Camera drone | 0.746 → 0.317 s | 19.03 → 12.03 s |
| ORBIT-04 | 1.716 → 1.068 s | 31.24 → 23.49 s |

The revised tools prioritized alpha in transparent masks and batched FBX conversion, reducing Blender launches from six to three in this setup. The outline reports, landmark reports, existing drone warning, and all 12 LOD GLB hashes matched.

On **VEGA-06**, two fixed High drafts each went through four experimental xHigh refinement strategies. Each strategy ran once per draft. Counts below add uncached input and total output for the refinement role. Times include input preparation, refinement, Blender, and verification for both drafts.

| Strategy | Tokens | Combined time | Four-view mean A / B |
| --- | ---: | ---: | ---: |
| Original | 143,084 | 15m 42s | 91.82% / 89.69% |
| Summary and selective queries | 169,800 | 22m 01s | 91.78% / 90.22% |
| Single combined handoff | 105,737 | 16m 10s | 91.02% / 89.58% |
| Combined handoff and a second pass on both drafts | 171,470 | 25m 52s | 91.42% / 89.62% |

Those outlines were aligned separately for each candidate. With draft alignment fixed, draft B's last two scores were 79.38% and 79.41%. Reviewers favored the single pass on A and the retry on B. MeshRecipe now starts with `inspect --brief`, looks up missing details as needed, and retries only for specific review findings. The experimental 26.1% reduction applies to the measured refinement tokens. It excludes drafting, coordination, and independent review. The production handoff also contains extra information.

## Desktop tests

**Which option is fastest for 100 copies?** The values below are the median of three runs' 95th-percentile frame times, in milliseconds. Lower is better. Compare configurations within one row. The engines, machines, and rendering paths differ.

| Engine and GPU | Baseline | LOD | Instancing | Both |
| --- | ---: | ---: | ---: | ---: |
| Godot 4.7.2, Radeon 8060S | 13.589 | 9.597 | 12.483 | **8.084** |
| Unity 6000.7.0f1, RTX 3070 | 20.274 | 20.954 | 9.868 | **6.322** |
| Unreal Engine 5.5.4, RTX 3070 | 9.352 | **5.666** | 10.167 | 6.181 |

The Godot retest used the integrated RC4 project. At ten copies, LOD alone took 2.529 ms and the combined mode took 2.666 ms. At 50 copies, those figures were 6.623 and 4.839 ms. Profile your own crossover point.

The corrected RC4.1 tests ran Unity and Unreal in separate sessions on December 17, 2026. Each used 1920 × 1080, D3D11, and VSync off. Both tested 1, 10, 50, and 100 copies in four modes. They passed LOD transitions, six pivots, seven colliders, and 12 visual comparisons per engine.

- **Unity.** In a separate on/off check, enabling SRP Batcher reduced the 100-copy baseline from 44.436 to 20.089 ms at the same 100,048 draw calls.
- **Unreal.** After correcting material lookup, 332 slots across 233 meshes and 18 instancing materials matched after restart. Repairing 17 zero tangents reduced tangent and binormal warnings from ten to zero with no measured UV change in the four LODs.

See [game packages](game.md) and [desktop verification](desktop.md) for the required executables, templates, and checks.

## MeshRecipe v1.1

Eleven requests from the UNDERTIDE project led to optional checks. The numbers below retain the original feedback IDs.

| Area | IDs | How to reproduce |
| --- | --- | --- |
| Export and diagnostics | 1, 3, 10 | [Selected Empties and thumbnail diagnostics](attachments.md), [pivots and engine-specific instancing](game.md) |
| Groups and cost | 6, 9, 11 | [Prefix grouping, pivots, bounding centers, and triangle totals per LOD](groups.md) |
| Shape and appearance | 2, 5, 8 | [Game captures and close-ups](views.md), [emission by model](attachments.md) |
| Placement and poses | 4, 7 | [Contact regions and sampled rotations](scene.md) |

**What the sample checks established**

- The lighthouse island GLB lacked Empties, so a test copy reconstructed the waterline and stern markers. The waterline stayed at (−22, 0, 5) m. Relative stern X changed from −1.62 to −1.87 m. Selected and library coordinates matched. A boundary-edge warning remained.
- Seven sailing groups accounted for all 21,102 LOD 0 and 17,055 LOD 1 triangles. Eight whale meshes including fins measured about 26.776 × 8.092 × 17.040 m. A single flower pivot and a Godot package for twelve copies were checked separately.
- Four gameplay screenshots showed only the refinement, so the change in occlusion remains unknown. Both inspection records and the GLB showed different emission values across models with identically named `Wick` and `GlowAmber` materials.
- A rotated harbor produced 252 candidate triangle pairs inside the specified root and rock contact region. Flower poses included outer petals at −66°, inner petals at −53°, half rotations, one reversed petal, and a return to the starting pose. Candidate intersections can include touching surfaces.

These static tests leave continuous motion and live performance in the shipping game unverified.

## MeshRecipe v1.2

Use these checks to spot changes to names, coordinates and comparison conditions that matter to the game.

| Task | What to check |
| --- | --- |
| Refresh and merge groups | [Pass the full previous configuration](groups.md) to separate membership changes from manual pivot changes. `--node-bounds` adds individual dimensions. `issues` is always an array. Choose [prefix-aware merging](budget.md) for name-based loaders. |
| Check delivery and diagnose failures | Verify [attachment points and the GLB](attachments.md) with both hashes under one version. A failed [LOD quality check](game.md) keeps trial measurements and the last accepted group counts separately. The [cache write test](guide.md) is optional. |
| Compare views and poses | Check the conditions for [static renders and gameplay captures](views.md). Label [poses](scene.md) with progress, angle source and whether the game applied vertex deformation. |
| Check materials | The [comparison](attachments.md) includes roughness and metallic factors. `--all-used` counts materials unique to one input as well. [`materials --all-parts`](material-plan.md) lists every part sharing a material. |

In Blender 5.2.2 LTS we moved one attachment point by 0.50 m and verified that the checker caught the stale coordinates. Four LODs passed with 516, 259, 119 and 50 triangles. Nearly identical reduction ratios then triggered a separate failure test. The diagnostic retained the LOD1 group counts and the exporter withheld the package. Check the actual game loader and runtime deformations separately.
