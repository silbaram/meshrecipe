# Project rule for MeshRecipe

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/assets/modeling-project.md)

To enable automatic skill selection for a project, add the rule below once to its `AGENTS.md` for Codex or `CLAUDE.md` for Claude Code. Keep the project's existing instructions and global settings intact. See the [workflow](workflow.md) for the full scope.

```markdown
Use the `meshrecipe` skill to build, edit, or review a specific 3D object in Blender and to find, reuse, or version models, parts, and code.

Use it to optimize geometry and textures for the intended application, resize embedded images in static GLBs, and verify solid colors and transparency in GLBs. It also covers material management, GitHub sync for materials, texture prompts for web tools, UV unwrapping, and local PBR map application.

For planning requests, explain the proposed steps and stop. For review-only requests, inspect the supplied files in read-only mode and report the evidence and limitations.

Exclude general how-to questions, image generation, tasks limited to rigging or motion, and conversions that must preserve rigs, skinning, animation, morph targets, or vertex colors.
```
