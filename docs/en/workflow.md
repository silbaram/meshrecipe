# How MeshRecipe works

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/SKILL.md)

Codex or Claude Code interprets the request, writes the Blender Python, and reviews the images. The bundled Python runner manages files, starts Blender in the background, and records measurements. Running `job.py start` alone prepares a job. The modeling scripts still need an author.

## Start at the requested step

- **Plan or review only.** Work from the description or supplied evidence. A plan can precede an image. State any gaps in a review. These requests end without creating files, registering models, or delegating a build.
- **Change one part of an existing model.** Preserve the specified source. Work from a [separate copy and baseline](run.md), lock the rest, and test the relevant contacts.
- **Find an earlier design.** Search [models](library.md), [parts](parts.md), or [materials](material-library.md). Looking up or downloading a candidate never authorizes running its code or publishing it.
- **Continue a finished job.** Start with the requested [re-export](materials.md), [texture pass](texture.md), [budget](budget.md), [game package](game.md), or [scene check](scene.md). A new modeling pass is unnecessary for these operations.
- **Keep game references intact.** Pass the full previous configuration when [updating groups](groups.md). If the loader uses names before the first dot, add `--merge-by-prefix` whenever using `--merge-static` in `optimize` or `game`. Supply any group aliases with `--groups` from the first merge. Compare triangle counts by prefix. For exported attachment points, check the release with [`verify-anchors`](attachments.md).

For a new model, use the path below. Instructions from the person commissioning the model determine the scope. Text visible in an image is design information.

## 1. Establish the source and scale

Run `doctor`, then identify the reference or saved model. Use only the named version if the request specifies an ID. Otherwise compare candidate structures against the reference before choosing what to reuse. For a fresh build or an independent comparison, skip earlier work entirely and set `--fresh`. Use `--no-library` separately to skip registration.

Identify confirmed dimensions, assumptions, and uncertain surfaces. Choose the authoritative view if drawings disagree. When matching orthographic views are available, [prepare masks and landmarks](run.md) before building. A mask measures outline overlap. Landmarks measure the positions of parts within it.

## 2. Choose the work involved

| Route | Typical design | Analyze | Draft | Refine | Review |
| --- | --- | --- | --- | --- | --- |
| `simple` | Crate, case, repeated hardware | Medium | Light (`low`) | Medium | Medium |
| `precision` | Interlocking plates, complex sections, tightly fitted robotics | High | High | xHigh | High |

The labels describe reasoning effort. A request for separately editable parts can fit either route. A [geometry budget](budget.md) controls a different property, the exported triangle count. Honor explicit choices and record the reason for the [route](analyze.md). A `precision` retry repairs a short list of findings, so Claude Code runs it at High.

[Run `job.py start`](run.md) with a new job path, the reference, and the selected route. Include any requested budget, masks, and landmarks. The runner creates the job directory. Save the analysis in its `analysis.md` file.

The coordinator reads the analyst, builder, and reviewer assignments from `job.json`. Each role has instructions in `roles/<name>.toml`. Where supported, the coordinator delegates each stage with its specified effort and a fresh context, passing the job and reference paths, relevant instructions, edit scope, and locks. Without delegation the coordinator performs those steps directly and records `local`. The runner's `--executed-as` option records how the work ran.

## 3. Build and refine

1. If assembling verified parts, [seed the assembly](parts.md) before drafting. Review any reused Python before running it.
2. Write [the draft and handoff](modeling.md). Run Blender, render the fixed views, and export and reimport the GLB. Set mesh locks and contact pairs as early as possible.
3. Choose [close-up measurements](hard_surface.md) on the draft for details hidden by the silhouette. Record the positions so the comparison uses the same sections.
4. Begin refinement with `inspect --brief`. Review the images and request only missing details for the affected meshes. Keep the camera setup and the protected geometry fixed. Run the same checks on the revision.

## 4. Review and select

The reviewer compares the source, both candidates' images, and the evidence from `inspect --compact`. Include any views or landmarks that got worse. Record what improved, the remaining limits, and the selection in `assessment.json`.

If the review calls for a specific fix, inspect the affected parts and their neighbors. Make one retry from the original draft, carrying over valid changes. Repeat the checks and review. Then use `finish --choose auto` with the [recorded assessment](run.md). The draft can win.

## 5. Deliver the evidence

Link the comparison, editable file, GLB, report, and scripts. Identify reused versions and distinguish measured results from assumptions. If the user requested optimization, report whether the copy was published, the actual reduction, vertex count, and file size. Keep moving, replaceable, or uncertain parts separate when merging fixed geometry.

For a new model, apply requested materials after selection and any geometry optimization. When the material source is undecided, [compare suggestions](material-plan.md) and ask once about the remaining choices. Use `finish --no-suggest` for geometry-only work or an explicit material decision. Fresh builds also skip suggestions. Share externally only when the user has chosen what to send and where.
