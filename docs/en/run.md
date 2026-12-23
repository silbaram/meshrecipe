# Build, compare, and select a model

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/run.md)

Use Python 3.11 or later and Blender. MeshRecipe has been tested with Blender 5.2.2 and requires no extra Python packages. The system Python may lack PIL and numpy. Compare images with the [side-by-side boards](#try-the-script-before-publishing), and use Blender's Python, which includes numpy, for other calculations. Run the commands from the project folder. Use the scripts and role definitions in the installed skill folder.

MeshRecipe looks for Blender in `BLENDER_EXE`, then on `PATH`, then in the standard macOS or Windows installation directories. It starts a separate background process and leaves your open Blender session untouched. Use `rust-blender-mcp` only for live inspection.

For a partial edit to a model outside the library, skip `start` and follow **Edit an external model** below.

## Start a job

Set `$skillRoot` to the absolute path of the folder containing the installed `SKILL.md`. Replace the example artwork, path, route, and metadata with your own. If `doctor` fails, check which executable or role definition is missing.

```powershell
$env:PYTHONUTF8 = '1'
$s = Join-Path $skillRoot 'scripts'
$runner = Join-Path $s 'job.py'
$info = python -B $runner doctor | ConvertFrom-Json
$job = Join-Path $info.runs 'workshop-case-001'
$art = Join-Path (Get-Location) 'case.png'
python -B $runner start --job $job --reference $art --route simple --reason 'Repeated guards and latches' --family workshop-case --title 'Workshop toolbox' --tag toolbox --tag case
```

- Use a new job name every time. If the work must stay in a particular workspace, pass a new folder inside it to `--job`.
- Use `--reference` for a single PNG or JPEG, including a multi-view sheet. For four separate files, use `--views $front $left $right $back` in that order.
- [Choose the route](analyze.md) and give the reason. See [Model library](library.md) for `--reuse`. Use `--fresh` to start without earlier work and `--no-library` to skip registration.
- Set a [purpose or budget](budget.md) if requested. The `run` command writes `budget.json` only for a geometry budget.

## Compare silhouettes and landmarks

For matching orthographic views in the same pose, add `--masks <folder>` to `start`. Include one or more of `front.png`, `left.png`, `right.png`, and `back.png`. Only supply views whose directions you have confirmed. Each mask must be an 8-bit, non-interlaced PNG with at least one empty pixel around the entire outline. Use a binary white object on black or a cutout on a transparent background. Leave the masks unchanged after starting the job.

The runner aligns each mask to the draft silhouette's center and longest dimension using uniform scaling. It applies the same transform to the refinement and warns about missing views and views whose outline overlap fell by at least 0.01 percentage points. Smaller losses stay in the recorded numbers. Intersection over union (IoU) and mean changes cover only the measured outlines. Check absolute size, position, and recess depth separately.

To compare part positions inside the outline, pass `--masks masks --landmarks landmarks.json` to `start`. Before modeling, record known points and the exact mesh names you will use in both versions.

```json
{
  "left": [
    {"name": "Front hub", "nodes": ["LF · Hubcap"], "point": [272, 380]},
    {"name": "Cargo box", "nodes": ["Case / tray", "Case / lid", "Case / lid insert"], "point": [638.5, 137]}
  ]
}
```

Measure `point` in pixels from the **top-left corner of the mask**, rightward and downward. For a cropped mask, subtract the crop origin from the original image coordinates. A landmark is compared with the projected center of the combined 3D bounding box of the named meshes. That center may be a poor proxy for a hidden face or the edge of an opening.

Read per-view changes and landmark errors in `inspect`. Point-level results appear in `final/report.md` and `silhouette.json`. A positive error delta means the landmark moved farther away from its target. If reference proportions disagree, record which views got worse and explain the choice. Pixel errors depend on mask resolution, so review individual views before relying on the mean.

When reproducing an accepted version, also compare GLB hashes and directly compare masks rendered with the same `frame.json`. Changes to the outline during refinement can cause draft-based alignment to shift or shrink even the earlier accepted mask. Record both `alignment` from `silhouette.json` and the direct comparison. Report reproducibility and agreement with the artwork separately.

## Edit an external model

Preserve the user's original file. For a static model with solid materials, create version A in a separate working folder by copying the editable file or importing and saving the GLB. Verify A with the [re-export checks](materials.md). Copy A to B and edit only the requested parts in B. This path requires neither `job.py start` nor automatic registration.

When reviewing B, add `--frame <A-review-folder>/frame.json --baseline <A.blend> --locks <lock-list>` and, when needed, `--contacts`. Locks compare two saved states. If you edit only part of a single mesh, compare world-space coordinates and faces outside the edit region separately and state exactly what you checked. Avoid this solid-material export path if the original textures, rig, or similar features must survive.

## Build the draft and refinement

The coordinator assigns the [workflow roles](workflow.md). The `--executed-as` flag records the reasoning effort actually requested. It does not launch an agent or select a model. Use `local` when working without separate roles.

Prepare the [modeling scripts](modeling.md) and handoffs before running each stage.

| Stage | Files in the stage folder | `simple` effort | `precision` effort |
| --- | --- | --- | --- |
| `base` | `base.py`, `handoff.md` | `low` | `high` |
| `refined` | `refine.py`, `handoff.md` | `medium` | `xhigh` |
| `retry` | `refine.py`, `handoff.md` | `medium` | `xhigh` or `high` |

A retry only repairs the listed findings, so `precision` also accepts `high` for it. Claude Code uses `high`.

For game attachment points, add Empties to the editable model and pass [`--anchor`](attachments.md) to `run`. See [View comparisons](views.md) for isolated parts and in-game captures.

```powershell
python -B $runner run --job $job --stage base --executed-as low --size 960
python -B $runner inspect --job $job --brief
# Request extra part details only if the brief is missing them.
python -B $runner inspect --job $job --stage base --mesh "Lever" --mesh "Backing"
# Run after preparing refined/refine.py and refined/handoff.md.
python -B $runner run --job $job --stage refined --executed-as medium
python -B $runner inspect --job $job --compact
```

### Try the script before publishing

On the `precision` route, the person building or refining the model checks the script with `trial` first. A trial is never a candidate. Results collect in `<stage>/trial-01` and later folders. One command builds the model, renders six views, measures outlines and landmarks, repeats the close-up checks, compares overlaps with the draft, and prints a one-line JSON summary.

```powershell
python -B $runner trial --job $job --stage refined
```

- Each stage allows three trials. Failed builds do not count. Fix the most visible differences before the first trial. After that, fix the `clash` findings together with the parts whose shapes differ most from the enlarged reference. Revert a part that ends up further from the reference than the draft. Stop early if the remaining differences are small. Do not spend a trial on a 0.1-point IoU gain. Use `--extra "<reason>"` only when a defect still needs another trial.
- `closeups` applies the job's `checks.json` to both the draft and the trial. Use `--checks` for another file. `--locks` and `--contacts` work as they do for `run`.
- `clash.hidden` lists parts whose visible area fell by at least 15% from the draft, with the before and after shares in `visible` and the new obstructions in `blocked_by`. `clash.crossed` lists pairs that did not touch in the draft and now penetrate each other by at least 0.2% of the model diagonal, with the depth. `crossed_shallow` only counts shallower new penetrations. Find their names under `pairs` in `clash.json` in the same folder. Intended overlaps also appear, so check them in `boards`. Fix unintended ones and explain the rest in `handoff.md`. Newly added parts, penetration into open meshes, and overlaps already in the draft are not listed.
- `boards` places the reference, previous stage, current result, and outline difference side by side on a light background. Without masks, only the renders appear. Dark renders are brightened, so judge colors from the original renders. Open the close-ups or originals for small parts.

A published `run` also creates the `board` folder, and refinement stages save `clash.json`. The side-by-side close-ups from `surface` are in the `board` folder of its output. If an aid cannot be created, `aids_notice` gives the reason and the candidate stays valid. If the script changed after the last trial, `trial_notice` lists the trial and the changed lines.

### Read the draft handoff

The person refining the model runs `inspect --brief` once or receives its output from the coordinator. One JSON object contains the role instructions, modeling rules, job specification, analysis, verified handoff, and draft checks. Open the artwork, all six review images, and any specified close-ups listed in `images`. Fill in missing analysis. Treat draft code and job notes as reference material. For scripts over 32 KiB, read just the necessary sections at `source.path`. If displayed output is truncated, retrieve the missing fields from the saved JSON.

- `review.bounds_m` contains bounds in meters for meshes with issues, contact pairs, and landmarks. Repeat `--mesh` to include other parts. Only when the ground plane is known, add an elevation in meters, such as `--ground-z 0`, to include parts extending more than 1 mm below it. To include close-up results, add `--surface "$job/details-01"` to the brief command.
- For names, read `mesh_names` from `inspect --stage base`. Combine `--stage` and `--mesh` to get original and reimported figures, materials, and lock status. For a retry, review the previous refinement code and feedback, then inspect the relevant parts with `--stage refined`. Consolidate all changes to the original draft in `retry/refine.py`.
- Neither a brief nor a stage summary is enough to select a candidate. Use plain `inspect` or `inspect --compact` for independent review. The latter only removes whitespace.

### Keep inputs and framing consistent

The `run` field in `<stage>/result.json` names the verified run folder. Refinement scripts receive a temporary copy of the verified original draft via `--base`. Writing to it aborts the run. Save to a new file via `--out`. Renders reuse the draft's `review/frame.json`. If important geometry is clipped, start a new job with more padding on the draft, for example `--padding 1.35`.

### Lock parts and check contacts

Add `--locks "$job\locks.json"` to the relevant `run` command. Use exact names from the source `manifest.json` or draft `mesh_names`. Supply a JSON array such as `["Helmet.Core","Ear.Shell.L"]`, or repeat `--lock <name>`. Validation stops for missing targets or changes to editable meshes, world transforms, evaluated geometry, visibility, or solid materials.

To preserve parts from the source model, copy the model or parts with `--reuse ID` and specify locks on the first `run --stage base`. For new builds or `--from-code`, locks start at refinement. Later stages inherit existing locks.

Pass `--contacts <file>` with a JSON array such as `[{"a":"Panel","b":"Seat","tolerance":0.002}]`. Both `tolerance` and `gap_estimate` use the editable model's world units. At `meters_per_unit` of `0.001`, one unit equals 1 mm. The check tests the specified surfaces on the reimported GLB for intersections and estimates the smallest vertex-to-opposite-surface distance. Every status except `near` raises a review warning. This test cannot quantify penetration depth or establish mechanical behavior.

For depth and assembly details hidden by the silhouette, use the [`surface` checks](hard_surface.md). Include the report and probe coordinates from the separate output folder with the results.

### Verify the GLB round trip

Blender reopens the `.blend` and evaluates visible meshes. Validation blocks viewport/render mismatches in modifier visibility or subdivision levels, clipping, and differences after reimport in part names, bounds, triangle counts, world-space triangle coordinates, or face winding. Triangle reordering and vertex splits at UV or normal boundaries are allowed. A `flipped_shells` warning names parts with a closed shell that faces inward or has mixed face directions. A shell entirely inside an outward shell of the same mesh counts as a cavity wall and is skipped. Open meshes and slivers below one millionth of the part area are not checked. [Material checks](materials.md) compare colors, alpha, and face assignments across the original model, GLB, and reimport. These checks do not guarantee identical shading or pivots.

## Review and select a candidate

The `evidence` value from `inspect` identifies the verification records for the files under review. The reviewer compares the artwork, each candidate's PNGs, and those records, then writes `assessment.json` in the job folder. Replace the sample text with observations and list only the views actually reviewed.

```json
{
  "evidence": "Copy the evidence value from inspect",
  "reviewer": "qa_medium",
  "decision": "refined",
  "views": ["front","left","right","back","angle","roundtrip"],
  "why": "Explain why this candidate was selected.",
  "visual": "Describe the features compared with the reference.",
  "limits": "Identify what was hidden or left unverified."
}
```

- Set `reviewer` to `qa_medium` for `simple`, `qa_high` for `precision`, or `local` for a direct review.
- Automatic selection needs a valid draft and at least one valid refinement. The `views` array must contain all six names exactly once. Report any missing render and review it before selecting.
- Set `decision` to `base`, `refined`, `retry`, or `revise`. For `revise`, address the specific findings, run the `retry` stage, and review a fresh `inspect` result. To retain earlier assessments, save the new one separately and pass `--assessment <new-file>` to `finish`.
- `clash` does not block selection. Check each entry in the images, decide whether it is a defect, and record remaining defects in `limits`. The six views may be reviewed in the `boards` images.
- Resolve warnings on the selected model first. Check both `warnings` and `silhouette.warnings` in the `inspect` output. If `trial_notice` is present, inspect the parts built by the changed lines in the close-ups. Only for intentional conditions, explain the reason in `accept_warning`.

```powershell
python -B $runner finish --job $job --choose auto
```

Use `--no-suggest` to skip material suggestions when the material plan is already settled or only geometry is requested. If the model was registered, verify it with `library.py --root <job-library> show <registered-id>`.

For recovery or an explicit override of the reviewer's selection, use `--choose base`, `--choose refined`, or `--choose retry` with `--why`, `--visual`, and `--limits`. Warnings also require `--accept-warning`. If only optimization or registration failed, retry that step alone. Leave the completed `final/` intact. It contains the editable file, GLB, oblique PNG, validation JSON, selection record, report, and, when available, comparison HTML and mask metrics.

## Recover a failed stage

Inspect `build.log`, `review.log`, and `audit.json`, correct the script, and rerun the same stage. Each attempt gets a separate folder such as `v02`. The runner publishes a completion record only after writing the temporary files.

Use `run --recover` only for damaged or invalidated records. It keeps the old record and revalidates the stage. It also checks the hashes of the previous lock and contact lists before carrying them forward. If a list cannot be verified, specify that file again. After regenerating a draft, rerun any invalidated refinement with `--recover`. A valid completed stage cannot be overwritten.

Record why a damaged, unselected candidate was excluded. If refinement proves impossible, manually select only the verified draft and disclose that the comparison was omitted.
