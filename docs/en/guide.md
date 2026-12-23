# Quickstart

[Documentation](index.md) · [한국어](../../사용법.md)

This walkthrough builds a field case from a reference, checks the exported model, and shows how to ask for a focused revision. Use any object you have permission to model.

## 1. Install in the project

You need Codex or Claude Code, Git, Node.js 22.20 or later, Python 3.11 or later, and Blender. The recorded Windows setup used Blender 5.2.2 LTS and `skills` 1.10.1. The Python runner uses the standard library. You can leave Blender closed.

From the folder where you will use MeshRecipe, choose **one** installation method. You can complete this walkthrough using your own reference without access to the private example model library.

**This project only**

```sh
# Codex
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex
# Claude Code
npx skills add silbaram/meshrecipe --skill meshrecipe -a claude-code
```

**All projects for this user**

```sh
# Codex
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex -g
# Claude Code
npx skills add silbaram/meshrecipe --skill meshrecipe -a claude-code -g
```

To use both, pass `-a codex -a claude-code` in one command. Both tools then share a single skill folder.

If you already have a local checkout, replace `silbaram/meshrecipe` with its quoted absolute path. Run the installer from a different working folder. Eight role definitions ship with the skill. You do not need to replace your Codex or Claude Code configuration.

## 2. Check the environment

Open the working folder in Codex or Claude Code and ask it to run `job.py doctor`. To check manually on Windows, run this from the project root.

```powershell
$env:PYTHONUTF8 = '1'
$skillRoot = "$PWD", "$HOME" | ForEach-Object { "$_/.agents", "$_/.claude" } |
    ForEach-Object { "$_/skills/meshrecipe" } |
    Where-Object { Test-Path "$_/SKILL.md" } | Select-Object -First 1
if (-not $skillRoot) {
    throw 'Set $skillRoot to the installed folder containing SKILL.md.'
}
$s = Join-Path $skillRoot 'scripts'
$runner = Join-Path $s 'job.py'
$info = python -B $runner doctor | ConvertFrom-Json
$info | Select-Object blender, python, skill, runs, library
$info.roles.Count
```

Expect a Blender executable, Python version, skill location, output directories, and **8** roles. If you use a custom install path, set `$skillRoot` to that location. If Blender is missing, set `$env:BLENDER_EXE` to the full path to your Blender executable and repeat the check. The [runner guide](run.md) covers discovery and command-line options.

If the log reports a thumbnail error, run `python -B $runner doctor --check-thumbnail-cache "cache folder"` with the actual folder from the log. In `thumbnail_cache`, `exists` reports whether the path exists and `writable` reports a temporary write test. A `null` means the test could not be performed. Missing folders stay untouched. Model and render save failures still stop the job.

## 3. Attach a reference

Use one image, a sheet with multiple views, or separate front, left, right, and rear images. State a known dimension if scale matters. Mention any conflicting views and say which one to trust. For a first run, paste this into Codex with your image attached. In Claude Code, type `/meshrecipe` wherever this guide shows `$meshrecipe`.

> $meshrecipe Build the field case in the attached photo in Blender. Treat the outside width as 600 mm. Make the lid, handle, and both latches separately editable. The handle recess should be 10 mm deep. Keep the colors flat. Show the first pass and the revision from the same cameras. Reimport the GLB and report the measured depth and any assumptions in English.

The agent analyzes the reference, writes and runs Blender Python, and reviews the result. A single photo leaves the back and hidden surfaces uncertain. Ask for a plan first if those choices matter.

> $meshrecipe Plan the part breakdown for this case. Flag dimensions you cannot infer. Stop before creating files.

Use `$meshrecipe` explicitly if the agent misses the request. The packaged instructions are in Korean. You can ask for an English explanation. An [optional rule](project-rule.md) can help with repeated requests in one project.

## 4. Inspect the selected output

Use the exact job path in the reply. By default, new jobs live in `~/.meshrecipe/runs`. Start with these files under the job's `final/` folder.

| Open | Look for |
| --- | --- |
| `compare.html` | Press **1–6** to switch views. Check the handle and latch positions against the reference. Draft-only recovery skips this page. |
| `model.blend` | Select the lid, grip, and latches by name and check that the parts you need are editable. |
| `model.glb` | Inspect the static mesh export in the target viewer. |
| `report.md` and `audit.json` | Check the selected revision, warnings, and the Blender reimport results. |

The job retains the build scripts and earlier versions. For a new setup, open `~/.meshrecipe/library/index.html` after registration to browse saved models. The `library` path from `doctor` accounts for an existing project library. Set `MESHRECIPE_HOME` to change the default runs and library paths for future jobs. Existing files stay in place. See [storage and versions](library.md).

## 5. Ask for one change

Use the job path or the exact ID returned by the library. Replace example names with names from your model.

> $meshrecipe On the selected case, deepen the handle recess by 2 mm. Keep the lid outline, both latches, and every other mesh locked. Check the grip clearance at the same section, show a close-up, and verify the exported GLB.

For an independent comparison, say **start from scratch** (`--fresh`). To keep a trial out of the model library, also say **skip registration** (`--no-library`). These are separate decisions.

## Where to go next

| Goal | What to ask for |
| --- | --- |
| Fit a game budget | “Make a separate [standard prop](budget.md) copy. Report actual triangles, file size, and whether it passed.” |
| Add texture maps | “Use the [local PBR maps](texture.md) I supplied. Keep the accepted geometry.” |
| Reuse hardware | “Find a [verified latch](parts.md) close to this shape and size. Show the candidates before assembly.” |
| Inspect an existing asset | “List the [groups and dimensions](groups.md) of this GLB without rebuilding it.” |
| Target a game engine | “Prepare a [Godot package](game.md) and tell me which checks actually ran in the engine.” |

A mesh that passes a static reimport check can still have the wrong shape or scale. Compare the images, inspect any critical contacts, and test in the target engine before shipping.
