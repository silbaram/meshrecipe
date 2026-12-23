# MeshRecipe documentation

[Overview](../../README.md) · [Quickstart](guide.md) · [한국어](../index.md)

MeshRecipe is a Codex and Claude Code skill for building and checking editable hard-surface models in Blender. Start with a reference image or bring an existing model. You can pick up at any stage.

## Start here

| I want to… | Read |
| --- | --- |
| Install the skill and make a first model | [Quickstart](guide.md) |
| Understand what the agent does at each stage | [Workflow and reasoning effort](workflow.md) |
| See actual results and limitations | [Validation results and v1.2 changes](roadmap.md) |
| Make the skill easier to discover in one project | [Optional project rule](project-rule.md) |

## Build and review a model

1. [Analyze the reference](analyze.md) and decide how to handle missing dimensions or conflicting views.
2. [Start a job](run.md), compare candidates, or edit an external model.
3. [Write the Blender scripts](modeling.md) and preserve named parts across revisions.
4. [Check the geometry up close](hard_surface.md) for shallow slots, gaps, and uneven curves.
5. [Set triangle and texture budgets](budget.md) and inspect the optimized copy.

## Reuse earlier work

- [Model library](library.md) covers complete models, versions, and new builds from a saved design.
- [Parts catalog](parts.md) covers search, verification, GitHub sources, assembly, and pinned dependencies.
- [Reuse experiments](parts-plan.md) compare a new build, a code edit, and a parameter change on the same task.

## Work with materials

| Task | Guide |
| --- | --- |
| Check flat colors, metallic values, roughness, and alpha after export | [Solid materials](materials.md) |
| Choose a source and prepare prompts for an external image tool | [Material planning](material-plan.md) |
| Exchange files with AGY in a shared project folder | [Texture inbox](texture-inbox.md) |
| Prepare UVs and apply an existing set of maps | [UVs and PBR textures](texture.md) |
| Register, recommend, reuse, or sync material versions | [Material library](material-library.md) |
| Read or write the portable metadata | [Material format v1](material-format.md) |

## Check an asset in context

- [Groups and dimensions](groups.md) lists meshes, bounds, pivots, and triangle counts.
- [Attachment points and material values](attachments.md) covers coordinates for effects and checks for emissive materials.
- [Static scene checks](scene.md) covers placement, clearance, intersections, and rotation samples.
- [Visual comparisons](views.md) covers close-ups and screenshots captured in a running game.
- [Game packages](game.md) covers LODs, instancing, colliders, and engine-specific outputs.
- [Desktop verification](desktop.md) explains the separate Windows test setup for Godot, Unity, and Unreal Engine.

## Reproduce a check

[Run the tests](testing.md) from a source checkout. The command examples in these guides use PowerShell unless marked otherwise. The [quickstart](guide.md) defines the installed skill path. The [runner guide](run.md) defines the job paths used in later examples.

The English pages are for readers. The installed [skill instructions](../../.agents/skills/meshrecipe/SKILL.md) and some generated labels are in Korean. Use `$meshrecipe` explicitly in your first prompt and specify the language you want for the reply.
