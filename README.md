# MeshRecipe

[Quickstart](docs/en/guide.md) · [Documentation](docs/en/index.md) · [Validation results](docs/en/roadmap.md) · [한국어](README.ko.md)

![MeshRecipe v1.1 turns reference images into editable Blender models. IBEX-04 is a four-legged inspection robot built with the skill.](docs/images/ibex-04.jpg)

MeshRecipe is a hard-surface modeling skill for Codex and Claude Code. Give it a product photo, a sketch, or a four-view turnaround. The agent writes Blender Python, builds a first pass, and refines it against the reference. You get the editable `.blend`, the Python scripts that built it, and a static GLB that Codex reimports into Blender for verification.

> **$meshrecipe** Build this field case from the attached views. Keep the lid, latches, and handle separately editable. Make the handle recess 10 mm deep. Show me the draft and revision from the same angles, then reimport the GLB and check the depth.

## What you can inspect

| Question | Evidence |
| --- | --- |
| Did the proportions improve? | Compare the reference, draft, and revision from fixed cameras. Supply masks to measure silhouette overlap and landmarks to measure part placement. |
| Is the handle really recessed? | [Measure depth, clearance, and changes in surface normals](docs/en/hard_surface.md) on the reimported GLB. |
| Did the revision move anything else? | Lock named meshes before editing and check them against the baseline. |
| Did the export change the model? | After reimport, check mesh names, bounds, triangle counts, geometry, [material assignments, and transparency](docs/en/materials.md). |

### IBEX-04 up close

The inspection robot above scored almost the same on silhouette overlap before and after refinement. Close-up checks show what changed at the handle and front lens.

| Check | Draft | Final |
| --- | ---: | ---: |
| Mean silhouette overlap across four views (IoU) | 84.86% | 84.74% |
| Handle recess depth | 4.8 mm | 10.0 mm |
| Largest angle between neighboring lens normals | 11.07° | 2.47° |
| Close-up checks passed | 5/7 | 7/7 |

The final model has a deeper grip and a smoother lens. Mean silhouette overlap fell by 0.12 percentage points. The measurements come from [one IBEX-04 test](docs/en/roadmap.md#ibex-04). The reference supplied no scale, so the test assumed a height of 900 mm.

## Install

You need Codex or Claude Code, Git, Node.js 22.20 or later for the installer, Python 3.11 or later, and Blender. The recorded Windows setup used Blender 5.2.2 LTS and `skills` 1.10.1. Blender runs in the background. A live Blender MCP connection and access to the private example model library are optional.

Choose one installation method. For **this project**, run the following command in its folder.

```sh
# Codex
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex
# Claude Code
npx skills add silbaram/meshrecipe --skill meshrecipe -a claude-code
```

For **all projects under your user account**, add `-g`.

```sh
# Codex
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex -g
# Claude Code
npx skills add silbaram/meshrecipe --skill meshrecipe -a claude-code -g
```

To use both, pass `-a codex -a claude-code` in one command. Both tools then share a single skill folder.

Open the project and ask the agent to run `job.py doctor`. Check the Blender path, output folders, and all 8 roles. See the [quickstart](docs/en/guide.md) for manual checks and help setting `BLENDER_EXE`.

Attach your reference and try the prompt above. In Claude Code, type `/meshrecipe` instead of `$meshrecipe`. You can also request a plan or a review without changing files. For a build, MeshRecipe selects the reasoning effort for each stage based on the design.

| Route | Typical design | Analyze | Draft | Refine | Independent review |
| --- | --- | --- | --- | --- | --- |
| `simple` | Cases, crates, repeated parts | Medium | Light (`low`) | Medium | Medium |
| `precision` | Complex robots, interlocking plates | High | High | xHigh | High |

## Open the result

New jobs default to `~/.meshrecipe/runs`. Open `final/compare.html` in the selected job and press **1–6** to switch views. A draft-only recovery skips this comparison.

| File in `final/` | Use it to |
| --- | --- |
| `model.blend` | Continue editing the selected model in Blender. |
| `model.glb` | Inspect the static export of visible meshes. |
| `report.md` and `audit.json` | Read the selection rationale, warnings, and measured differences. |
| `anchors.json` | [Place game effects](docs/en/attachments.md) using the glTF coordinates of selected Blender Empties, when requested. |

The job retains `base.py` and any `refine.py` scripts. [Reuse a saved model](docs/en/library.md), [assemble verified parts](docs/en/parts.md), or request a fresh build. The local catalog uses SQLite bundled with Python. Sharing a model or material is a separate action.

## Take it into a game

> **$meshrecipe** Optimize this case as a standard game prop. Keep the original, resize the supplied PBR maps, and report the triangle count and file size of the optimized copy.

Choose a [triangle and texture budget](docs/en/budget.md) by how the prop appears on screen. An explicit triangle cap takes priority. MeshRecipe keeps the selected original and saves an optimized copy separately when it passes the checks.

| Preset | Use | Total triangles | Base color limit for the main material |
| --- | --- | ---: | ---: |
| `hero` | Extreme close-ups | Keep original geometry | 4K |
| `detail` | Frequently handled props | Up to 10,000 | 2K |
| `standard` | General game props | Up to 10,000 | 1K |
| `light` | Small, repeated props | Up to 5,000 | 1K |

- **Add materials** · [Unwrap UVs and apply local PBR maps](docs/en/texture.md), reuse a [material version](docs/en/material-library.md), or prepare [prompts for a web image tool](docs/en/material-plan.md).
- **Check placement** · [Measure groups and pivots](docs/en/groups.md), [compare poses and contacts across GLBs](docs/en/scene.md), and [pair gameplay screenshots](docs/en/views.md).
- **Prepare engine files** · Generate [LODs, colliders, and engine packages](docs/en/game.md). Godot verification needs a local Godot executable. Automated Unity and Unreal tests also need the [separate desktop templates](docs/en/desktop.md).

**Scope** · MeshRecipe targets static hard-surface assets. The plain GLB export checks constant material values. Use the texture workflow for image maps. Rigging, skinning, motion generation, morph targets, and preserving vertex colors through that export are outside its scope. Static pose checks cannot establish collision-free motion.

## License

MeshRecipe's core tools, documentation, and independent game engine adapters use [Apache-2.0](LICENSE). Blender integration scripts, starter templates, and the marked tests and code examples use [GPL-3.0-or-later](.agents/skills/meshrecipe/LICENSES/GPL-3.0-or-later.txt). Each component has its own terms.

Using MeshRecipe does not automatically place your 3D models under either code license. Check the terms of copied scripts, reused parts, and third-party assets before sharing. See [licensing and redistribution](.agents/skills/meshrecipe/LICENSING.md).

[All guides](docs/en/index.md) · [How the skill works](docs/en/workflow.md) · [Run the tests](docs/en/testing.md) · [What's new in v1.2](docs/en/roadmap.md#meshrecipe-v12)
