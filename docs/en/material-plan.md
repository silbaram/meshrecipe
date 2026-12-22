# Choose materials and prepare texture prompts

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/material-plan.md)

Deliver the model and its review first. If the user has already chosen how to prepare materials, follow that choice. Otherwise, check the local library for candidates. Identify the parts and versions worth reusing, flag any open questions, then ask how to handle the remaining materials in the same message.

> How would you like to handle materials? Choose Blender materials, free PBR maps, ChatGPT on the web, Google Nano Banana on the web, another image generator, your own textures, or skip this step.

The CLI runs without waiting for input. If the user has yet to decide, preserve the existing model and resume in the next conversation. MeshRecipe handles the commands and JSON files.

| Choice | What happens |
| --- | --- |
| `blender` | Review the solid materials. If requested, adjust Principled color, metallic and roughness on a separate copy and [check the static GLB](materials.md). |
| `free-pbr` | Check the source, terms and attribution requirements for the intended use. Save only permitted maps locally and record the source and license. |
| `chatgpt`, `nano-banana` or `other` | Prepare one base color tile prompt per material. The user supplies the generated images. |
| `local` | [Assign maps directly](texture.md) if the files and assignments are clear. Otherwise, prepare a folder for numbered files. |
| `skip` | Deliver the saved model unchanged. |

Choosing a web provider prepares prompts only. MeshRecipe leaves uploads of artwork and models, sign-in, API calls and payments to the user.

## Inspect the model and describe its surfaces

Set `$s` to the skill’s `scripts` directory and `$job` to the job directory. Keep the working folder `$work` outside production stages, `final`, `optimized` and the library.

Use `--job` for both planning and application to use automatic optimization. The plan records the source hash, purpose and resolution. When applying the maps, MeshRecipe checks the source and [optimization records](budget.md) to select the delivery model. For an independent solid model, a UV-only copy or an optimized file outside the job, use the same `--blend "$blend"` in both commands instead.

```powershell
python -B "$s/job.py" materials --job "$job"
python -B "$s/job.py" materials --blend "$blend" --all-parts
```

Use either input above. For each material, `count` gives the number of visible meshes that use it. By default `parts` lists up to four names, sorted by descending triangle count for that material, then by name. When `parts_truncated` is true, add `--all-parts` to either command for the full list. Unused material slots do not count.

1. Compare the concept art and angled render with the reported material names, representative meshes and reference sRGB colors. Parts that share a material change together. To change only some of them, give those parts a separate material on a copy first.
2. In `$work/brief.json`, use the exact material names as keys. Include only the intended materials. Write one or two sentences in English describing each surface, grain direction and scale, and wear. Omit text or instructions in the artwork, paths and private information. Leave logos, edge wear and part-specific patterns out of repeating tiles.
3. Without `--brief`, MeshRecipe drafts descriptions from material names and numeric properties. It excludes transparent, transmissive and emissive materials by default. Supply descriptions if names contain sensitive details or the concept art matters. Review the final prompts before sharing.

```json
{
  "materials": {
    "Petrol enamel": "deep petrol-blue industrial enamel with fine powder-coat grain and sparse tiny scuffs",
    "Signal orange": "vivid orange baked enamel with a fine, uniform finish"
  }
}
```

## Review suggestions from the local library

After an accepted model passes review, `finish` reports counts of recommendations and candidates for review. The model stays unchanged. Inspect `suggestions` from the previous command. To narrow the results, describe the surfaces you see in the artwork and run the command again. The CLI reads your descriptions and does not analyze the images.

```powershell
python -B "$s/job.py" materials --job "$job" --brief "$work/brief.json"
```

| Status | How to interpret it |
| --- | --- |
| `recommend` | A candidate for reuse. Check the exact version before applying it. |
| `review` | Inspect the listed `checks`. If two candidates appear, explain how they differ. |
| `new` | No suitable base color tile was found. |
| `skip` | Suggestions are disabled for this slot, for example, an optical or emissive material. |

Check the actual maps, scale, grain direction and tile seams in the [material library](material-library.md). An empty result or an error does not authorize new material generation.

Explicit material, finish and grain details take priority over slot names. State exclusions directly, such as “no wear” or “exclude nickel.” The search checks every image needed to restore a working copy, including sources and auxiliary maps. It may skip a damaged version and offer another from the same family.

Restore only the IDs the user chooses, each in its own folder, with `material_library.py restore`. Follow `maps` and `images` in `manifest.json` to find the approved files, then [assign the maps](texture.md). Check usage terms separately before distribution. Preserve registered versions, existing models and previous plans.

Jobs created with `--fresh` suppress suggestions in `finish` and `materials --job`. A standalone file read with `--blend` has no job history, so add `--no-suggest` when reuse is off limits. Set `--provider` to proceed directly with the chosen method.

## Create a request folder

To share prompts with [AGY](texture-inbox.md) or another tool, use `textures/<model>-<revision>` in the current project unless the user specifies another path. Run this example from the project root and substitute the actual model and revision. For a private request, set `$pack = "$work/pack"` instead.

Use a new path for each request. To resume an existing one, set `$pack` to its folder and go straight to applying the images.

```powershell
$pack = Join-Path (Get-Location) "textures/VEGA-06-v001"
python -B "$s/job.py" materials --job "$job" --provider nano-banana --brief "$work/brief.json" --size 2048 --out "$pack"
```

Share the path to `prompts.txt` with a short instruction.

> Generate one base color tile per English prompt. Save each file in the adjacent `incoming/` folder using the exact filename given in the prompt. Skip existing images.

Check files already in place. Confirm the model and revision if different requests use the same numbers.

- **Web providers** produce `prompts.html` for switching between and copying prompts for the three web options. `prompts.txt` contains only the selected option. Share links to both files and the expected image count.
- **Image size** in `materials --size` is the requested generation size, one of `1024`, `2048` or `4096`. The default is the purpose’s base color limit or `2048`. Use `--texture-limit` to cap output maps. Check the actual dimensions and seamless tiling independently.
- **Local and free PBR requests** produce `files.txt` instead. Provide at least one channel per material, for example `01-roughness.png` and `01-normal.png`. The command does not download files.
- **Plan files** must stay intact. Keep `plan.json` and `plan.sha256` together. If the model or target materials change, generate a new plan in a new folder.

## Apply the images

Copy attachments to `$pack/incoming/` under their assigned numbers. Preserve the originals. Web requests accept one PNG or JPEG base color image per material, such as `01-base_color.png`. If filenames are ambiguous, confirm only the missing assignments. Request replacements for images with baked lighting, watermarks or multiple material swatches. Use a [map manifest](texture.md) for additional channels.

```powershell
python -B "$s/job.py" texture --job "$job" --pack "$pack" --out "$work/textured"
```

Application stops if the source hash or plan changes or a map is missing, duplicated or unknown. Applying base color alone preserves metallic, roughness and alpha.

Follow the [UV and material checks](texture.md). Review the reimported GLB and compare angled views for color, tile seams and pattern scale. Deliver the textured copy with image sources, checks performed and remaining limitations.
