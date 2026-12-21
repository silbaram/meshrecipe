# MeshRecipe

[Quickstart](docs/en/guide.md) · [Documentation](docs/en/index.md) · [Validation results](docs/en/roadmap.md) · [한국어](README.ko.md)

![MeshRecipe v1.1 turns reference images into editable Blender models. IBEX-04 is a four-legged inspection robot built with the skill.](docs/images/ibex-04.jpg)

MeshRecipe is a Codex skill for hard-surface modeling. Give it a product photo, a sketch, or a four-view turnaround. Codex writes Blender Python, builds a first pass, and refines it against the reference. You get the editable `.blend`, the Python that built it, and a static GLB checked by importing it back into Blender.

A typical request looks like this.

> **$meshrecipe** Build this field case from the attached views. Keep the lid, latches, and handle separately editable. Make the handle recess 10 mm deep. Show me the draft and revision from the same angles, then check the exported GLB.

## What you can inspect

| Question | Evidence |
| --- | --- |
| Did the proportions improve? | Compare the reference, draft, and revision from locked cameras. Supply masks to measure silhouette overlap and landmarks to measure part placement. |
| Is the handle really recessed? | Measure depth, clearance, and changes in surface normals on the reimported GLB. |
| Did the revision move anything else? | Lock named meshes before editing and check them against the baseline. |
| Did the export change the model? | Check mesh names, bounds, triangles, geometry, material assignments, and supported transparency after reimport. |

### IBEX-04 up close

The inspection robot above scored almost the same on silhouette overlap before and after refinement. The handle recess and front lens tell a different story.

| Check | Draft | Final |
| --- | ---: | ---: |
| Mean silhouette overlap across four views | 84.86% | 84.74% |
| Handle recess depth | 4.8 mm | 10.0 mm |
| Largest change in lens normals between adjacent samples | 11.07° | 2.47° |
| Close-up checks passed | 5 of 7 | 7 of 7 |

The final model traded a small decrease in outline agreement for a deeper grip and a smoother lens. The measurements come from [one documented test](docs/en/roadmap.md#ibex-04). The reference supplied no scale, so the test used an assumed height of 900 mm.

## Install

You need Codex, Git, Node.js 22.20 or later for the installer, Python 3.11 or later, and Blender. The recorded Windows setup used Blender 5.2.2 LTS and `skills` 1.10.1. Blender runs in the background. A live Blender MCP connection is optional.

Run this in the project where you want to use the skill. The private example model library is optional. You can build a model from your own reference with the skill alone.

```sh
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex
```

Open that project in Codex, attach your reference, and try the prompt above. You can also ask for a plan or a review before changing any files. See [installation checks and first project](docs/en/guide.md) for a user-wide install, Blender path setup, and troubleshooting.

## Open the result

In the selected job's `final/` directory, start with `compare.html`. Press **1–6** to switch views. A draft-only recovery skips this comparison.

| File | Use it to |
| --- | --- |
| `model.blend` | Continue editing the selected model in Blender. |
| `model.glb` | Inspect the static export of visible meshes. |
| `report.md` and `audit.json` | Read the selection rationale, warnings, and measured differences. |
| `anchors.json` | Place game effects at selected Blender Empties in glTF coordinates, when requested. |

The job directories retain `base.py` and any `refine.py` scripts. [Reuse a saved model](docs/en/library.md), [assemble verified parts](docs/en/parts.md), or request a fresh build. The local catalog uses SQLite bundled with Python. Sharing a model or material is a separate action.

## Take it into a game

- **Control export size.** Set a [triangle and texture budget](docs/en/budget.md). Keep the selected original and inspect a separate optimized copy.
- **Add materials.** [Unwrap UVs and apply local PBR maps](docs/en/texture.md), reuse a [material version](docs/en/material-library.md), or prepare [prompts for a web image tool](docs/en/material-plan.md).
- **Check placement.** [Measure groups and pivots](docs/en/groups.md), [compare poses and contacts across GLBs](docs/en/scene.md), and [pair actual gameplay screenshots](docs/en/views.md).
- **Prepare engine files.** Generate [LODs, colliders, and engine packages](docs/en/game.md). Godot verification needs a local Godot executable. Automated Unity and Unreal tests also need the [separate desktop templates](docs/en/desktop.md).

**Scope.** MeshRecipe targets static, hard-surface assets. The plain GLB export checks constant material values. Use the texture workflow for image maps. Rigging, skinning, motion generation, morph targets, and preserving vertex colors through that export are outside its scope. Static pose checks cannot establish collision-free motion.

[All guides](docs/en/index.md) · [How the skill works](docs/en/workflow.md) · [Run the tests](docs/en/testing.md) · [English overview of v1.1](docs/en/roadmap.md#meshrecipe-v11)
