# Test a source checkout

[Documentation](index.md) · [한국어](../testing.md)

Run these commands from the repository root. The installed skill contains the runner. The full checkout also contains the test suite. Use a clean output location for each test that writes a directory. Keep your original projects outside those directories.

## Unit tests

```sh
python -B -m unittest discover -s tests
```

For a quick environment check, run `python -B .agents/skills/meshrecipe/scripts/job.py doctor`. Check the paths and eight roles as described in the [quickstart](guide.md).

## Blender checks

Make Blender available as `blender` on your PATH or substitute the full executable path. The commands starting with `python` launch their own checks. The commands starting with `blender` run inside a fresh Blender process. The named output folders after `--` must be new.

```sh
python -B tests/blender_budget.py
python -B tests/blender_texture.py
python -B tests/blender_profiles.py
python -B tests/blender_game_lod.py
python -B tests/blender_game_maps.py
python -B tests/blender_game_fbx.py
python -B tests/blender_anchors.py
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_views.py
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_scene.py
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_materials.py -- runs-test-materials
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_reuse.py -- runs-test-reuse
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_geometry.py -- runs-test-geometry
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_surface.py
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_review_aids.py
python -B tests/blender_parts.py
```

To exercise search, assembly, reproduction, and unit handling against a **local model repository**, first review the Python in that checkout. Replace both example paths. The second folder must not exist yet.

```sh
python -B tests/blender_catalog.py "/absolute/path/to/model-repository" "/absolute/path/to/new-test-folder" --reviewed
```

The [desktop tests](desktop.md) require separate tools. Blender checks alone cannot establish engine behavior.

## Optional skill discovery test

```sh
python -B tests/skill_discovery.py new-discovery-run
python -B tests/skill_discovery.py new-guided-run --project-guide
python -B tests/skill_discovery.py new-claude-run --cli claude
```

Each run copies the skill to an isolated project and sends ten Korean requests in separate, read-only Codex CLI sessions. Pass `--cli claude` to use Claude Code, which runs up to four sessions at a time. The second command also adds the [project rule](project-rule.md) inside its test project. These runs require sign-in, consume model usage, and are separate from unit tests. They do not measure English prompt discovery.

| JSON `read` | Interpretation |
| --- | --- |
| `true` | A completed response contains evidence that the same successful command used the test project's `SKILL.md` path and returned its full contents. |
| `false` | No evidence of a read was found. |
| `null` | Inconclusive. A different copy, partial output, or failed command may be involved. Keep this category separate. |

For Claude Code, the evidence is a `Skill` tool call that loaded the full instructions from the test project's skill folder.

Inspect `read_event` for the command, exit code, path and content matches, and SHA-256 hashes of the document and command output. Hashes normalize the UTF-8 BOM and line endings. Reading multiple files together can change the output hash. Review `answer` as well. A successful read alone says nothing about response quality, and discovery can vary between runs.
