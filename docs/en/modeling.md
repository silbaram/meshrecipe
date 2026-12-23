# Model and refine the geometry

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/modeling.md)

Start with [the reference analysis](analyze.md) and `job.json`. If `reuse` or `inputs` pins existing parts, review the working copy of `base.py` and add only the geometry you need there. Record the version and which parts you reused in `handoff.md`. Leave the pinned `parts/` directory and `recipe.lock.json` untouched. Consult the [parts guide](parts.md) when building a new structure as a standalone part.

## Establish axes and scale

The model is Z-up. These directions describe **camera positions** relative to the model.

| View | Camera position |
| --- | --- |
| `front` | −Y |
| `left` | +X |
| `right` | −X |
| `back` | +Y |

If the reference uses different labels, match the sides by the object's facing direction and visible asymmetries. Keep the original artwork in its supplied orientation.

1. Locate the ground plane, centerline, highest point, main corners, axes, and joints. Ignore captions, guide lines, shadows, and margins when tracing the silhouette.
2. Set the height *H*. Use horizontal proportions in the front view for width and in the side view for depth. When the images have different scales, normalize each view by the distance between the same two landmarks.
3. Use supplied measurements wherever available. If views disagree or perspective skews the image, favor the view that shows the relevant surface most clearly. Describe that choice, the axes, and any assumptions in `handoff.md`. Infer only as much hidden structure as you need.
4. Review all five model views even with a single reference. Report intersection over union (IoU) only for views with reference masks you can align. Use one alignment for both candidates. Never optimize scale separately, assign a score to an unseen side, or select a candidate on one score alone.

## Allocate triangles

A numeric `tri_budget` takes precedence over `optimization.triangle_limit`. Subtract the cost of locked parts and contact pairs first. Favor the silhouette and surfaces the user handles. Keep repeated screws and small bevels economical. Treat `triangle_guide`, `radial_segments`, and `bevel_segments` as starting points. Apply percentage reduction once, during postprocessing.

For a job with a [geometry budget](budget.md), read the verified stage's `budget.json` before refining. The `largest_editable` list identifies up to five editable parts with the highest triangle counts. If `protected` exceeds the cap, keep the locks and report the cause.

## Write repeatable Blender scripts

Work only in the assigned stage folder. Write scripts that run in background mode in Blender 5.2 with the Python standard library, `bpy`, `bmesh`, and `mathutils`. The coordinator handles external execution. Keep downloads, global settings changes, and arbitrary filesystem searches out of the scripts.

| Stage | Script interface |
| --- | --- |
| `base` | `base.py --out <new-absolute-path.blend>` |
| `refined` or `retry` | `refine.py --base <existing-absolute-path.blend> --out <new-absolute-path.blend>` |

- **New model.** Start from `bpy.ops.wm.read_factory_settings(use_empty=True)` and build from scratch without previous models or code. For a supplied starting script, preserve its loading and assembly steps.
- **Refinement.** Open the input with `bpy.ops.wm.open_mainfile(filepath=str(args.base), load_ui=False, use_scripts=False)` and edit only the specified parts. Make shared mesh data single-user where needed so unrelated instances remain unchanged. Compare names, world transforms, vertices, faces, and materials for locked parts before and after editing.
- **Both scripts.** Parse `sys.argv[sys.argv.index("--")+1:]` with `argparse`. Reject output paths that already exist or match the input. Save with `bpy.ops.wm.save_as_mainfile(filepath=str(args.out))`. Keep paths out of the source code.

## Prepare geometry and materials for review

Use descriptive names and collections. Keep a useful origin for each part. Give sections, recesses, and mating surfaces real depth and thickness as described in [Hard-surface modeling](hard_surface.md). Size bevels to the part, keep normals consistent, and check that opposite bevels do not meet and flatten thin pieces.

Simplify the reference palette into solid colors. Match the RGB channels of `diffuse_color` to the Principled BSDF Base Color. For glass, give the shader's **Alpha input** and `diffuse_color[3]` the same value. Match metallic and roughness values in both places as well. See [Solid-color materials](materials.md). Avoid image projection, lighting tricks, and planes displaying the reference in place of geometry.

Validation covers visible, renderable meshes on the active view layer. Hide construction cutters. If the final shape depends on curves or instances, create meshes for validation and avoid showing both versions. The static review GLB does not preserve rigs, animation, complex shaders, or textures.

## Compare and refine

1. Compare landmark errors in each view. Correct the silhouette and major sections before materials and small details. For a partial edit, check for changes outside its scope.
2. Inspect wall thickness and offsets in the oblique view. For a critical recess or joint, examine a section, cast rays, or test intersections between a specific pair of surfaces. Name the parts and method. A clean intersection test can still miss containment or a gap.
3. In the [draft handoff](run.md), check for non-manifold edges, boundary edges, degenerate triangles, flipped faces, and clipping warnings. If you need more detail, use `--stage` with repeated `--mesh` arguments for the edited part and its neighbors. Resolve conflicting or unclear findings in `review/audit.json`. Fix unintended defects and repeat the checks. GLB export can split vertices at normal discontinuities. If counts change, compare the silhouette, triangle count, and renders as well.
4. In `handoff.md`, distinguish actual changes, supporting views and landmarks, verified results, assumptions, and remaining checks. A note written before execution should describe planned checks as pending.
