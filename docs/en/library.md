# Find, reuse, and version models

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/library.md)

Use `library.py` to search accepted models in your local library. To include verified parts or connected GitHub repositories, use [`catalog.py search` or `suggest`](parts.md). Searching does not run remote modeling code.

## Find a starting point

Run the commands from your project. Set `$skillRoot` to the absolute path of the installed folder containing `SKILL.md`.

```powershell
$env:PYTHONUTF8 = '1'
$s = Join-Path $skillRoot 'scripts'
python -B "$s\library.py" search 'industrial cargo crate latch'
# Run this only if the search returned this ID.
python -B "$s\library.py" show industrial-crate-v001
```

- **Storage.** New installations use `~/.meshrecipe/library`. An existing project library in the current directory takes precedence when it contains `library/index.html` and version manifests. Setting `MESHRECIPE_HOME` takes priority for both `library` and `runs`. To specify a different library, use the same path with `library.py --root <library> search` and `job.py start --library <library>`. Keep jobs outside the installation folder.
- **Browsing.** Open the selected library's `index.html` to search by name, tag, or part and preview each version. The copy button puts a reuse request on the clipboard for you to paste into chat. It does not run the model.
- **Ranking.** Search ranks matches in IDs, names, tags, part names, and descriptions. It does not measure visual or geometric similarity. Compare each candidate's oblique render, proportions, and part boundaries with the reference. A toolbox and a cargo crate may share a handle even if their shells differ. Reuse just the handle in that case. If nothing matches, build from the reference.
- **Explicit requests.** For a specific ID, skip the general search and inspect that version with `show`. Report a missing ID or failed integrity check instead of silently substituting another version. For `--fresh`, leave previous models and code unopened. Register only work approved for reuse. Use `--no-library` to skip registration, on its own or with `--fresh`.

## Choose what to reuse

Choose the source before [starting the job](run.md). Add the appropriate options to `job.py start`, replace the sample ID and names with exact matches, and use a new job path each time.

| Goal | Options | Starting point |
| --- | --- | --- |
| Change colors, proportions, or individual features | `--reuse industrial-crate-v001` | A copy of the accepted model at `base/reuse/model.blend` and a `base.py` that opens it |
| Change the assembly logic, sections, or repeat count | `--reuse industrial-crate-v001 --from-code` | The draft generator `base.py` and its required inputs |
| Build a new shell around existing parts | `--reuse industrial-crate-v001 --part Lever --part Lever.001 --family tool-case` | A local copy of the model and a script that retains the selected objects and dependencies |
| Start from scratch | `--fresh` | No search or copying of earlier work |

**Use `--reuse ID` if you need the accepted geometry including refinements.** The `--from-code` option starts with the draft generator. An earlier refinement script, if present, is archived in `source/refine.py` and never runs automatically. Choose either `--part` or `--from-code` with `--reuse`.

### Adapt a model or selected parts

Write changes in `adapt(scene)` in `base/base.py`. Treat `base/reuse/` and `source/` as read-only inputs. Repeat `--part` with the full name of each object. Include visible mesh parents and other visible dependencies, such as members of a Boolean cutter collection. Keep dependencies absent from the library's visible part list, such as Empty parents and hidden cutters. Check that the selected parts retain their origins and recesses.

### Adapt the generator

Before modeling, review the copied code and any paths it depends on. Keep only the functions and dimensions you need. Work in the job's own `base.py` and leave the library entry intact. Record the source version and the changes in the handoff.

Check whether existing parameters can express the variant. If the units and ranges fit, adjust only those values. When code changes are necessary, specify which dimensions change, which parts move with them, and which stay fixed. Check that refinements already present in the accepted geometry are not applied twice.

If you introduce parameters for recurring dimensions, verify that the defaults reproduce the original shape before testing a variant. Review the variant with the same camera. You can omit new artwork when copying a model or adapting code. In that case, label the previous oblique render as the reference. Give newly supplied artwork priority.

## Register and verify versions

`job.py finish` registers only the accepted model. Versions live under `library/items/<family>-vNNN/`. Keep the same `--family` for revisions of one design and use separate families for distinct assets. Only jobs started with `--reuse` record a parent ID. Registering the same result with unchanged metadata and parent returns the existing version.

Each entry includes `manifest.json`, the editable model and GLB, source code and handoff notes, an oblique render, and validation records. Refined versions also include the draft `.blend` and refinement script. The HTML index can be rebuilt. Keep the stored source intact.

After registration, run `library.py --root <library> show <registered-id>` to check the entry's hashes and ancestry. If registration fails, the job's `final/` folder remains available. Retry with `register --job` to use the job's original library. To register a derived version elsewhere, the destination must already contain its parent under the same ID with matching model and code.

```powershell
# Check the entire library.
python -B "$s\library.py" verify
# Retry a failed registration.
python -B "$s\library.py" register --job $job
# Rebuild the HTML index.
python -B "$s\library.py" index
```

`verify` fails if a version folder lacks a manifest or has a broken parent link. Restore missing manifests before rebuilding the index.

For entries with anchors, registration, `show`, and `verify` check the coordinate format in `anchors.json` and compare its `glb_sha256` with the hash of `model.glb`. If [`anchor-pair.json`](attachments.md) is present, they also check the release version of both files. Older entries without a release version remain readable. When two sets of coordinates use the same GLB, the GLB hash alone cannot identify which set shipped.

For jobs with a selection record, the job specification, analysis, and stage verification records must match the reviewed versions. Only when migrating a legacy job without a selection record, with its reference and `result.json` still intact, use `register --job $job --stage refined --family <family> --title <title> --tag <keyword>`. Supply the actual accepted stage and verify that its hashes match. External scripts without validation records are excluded from automatic search results.
