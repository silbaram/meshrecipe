# Manage the material library

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/material-library.md)

Register materials the user wants to keep. Search, suggestions and registration run locally. Sync with GitHub only on request.

Run the PowerShell examples from the same working directory as the model. Set `$s` to the skill’s `scripts` directory and `$work` to a separate working folder. The library lives in `materials/` under the data home. To use another home, set `MESHRECIPE_HOME` or place `--home <path>` before the subcommand.

## Search and preview

Search by name, tag, color, surface property, map type or linked model name. Use the same data home as the original job.

```powershell
$data = Split-Path -Parent ((python -B "$s/job.py" doctor | ConvertFrom-Json).library)
python -B "$s/catalog.py" search 'worn rubber' --kind material
python -B "$s/catalog.py" search '#EC6817' --kind material --category enamel
python -B "$s/catalog.py" show material/brushed-nickel-v001
python -B "$s/catalog.py" browse --kind material --out "$data/index/materials.html"
python -B "$s/catalog.py" browse --out "$data/index/catalog.html"
```

Search returns eight results by default. Filter by registered categories such as `enamel` or `rubber`. Remove the `material/` prefix when restoring a result. Model numbers such as `VEGA-06` match verified bindings, including comparison records.

Color names approximate the material’s name, tags and recorded mean base color. If the mean is missing, the search uses the target color. You can search for either hex value.

Open the generated HTML in a browser on the same computer. It reads the archived files directly. Switch maps in the material browser or the materials tab of the full catalog. Open a card to check source dimensions, grain direction and tiling review status. Use 2×2 and 4×4 previews to look for seams. Model-specific UVs have no repeat preview. Run `verify` to investigate missing or damaged maps that the browser omits.

SQLite refreshes on the first search after a registration change. Rerun `browse` to refresh an HTML snapshot. The search index omits prompts and processing settings.

## Register and verify a bundle

```powershell
python -B "$s/material_library.py" register "$bundle"
python -B "$s/material_library.py" verify
python -B "$s/material_library.py" versions international-orange
```

Set `$bundle` to a folder containing `materials/<id>/manifest.json`, the associated images and optional `bindings/*.json` files. Include every version referenced by the bindings. To register one material, pass its own folder. Registration preserves IDs and original manifest bytes. It stops if the same ID already has a different manifest.

`verify` checks stored manifests, bindings, file hashes, image formats and dimensions. Read `images` for the unique image count and `saved_bytes` for savings compared with storing a copy for every image reference across all versions. Skipped repeat registrations do not count as further savings. Each `bindings[].key` is the hash of a particular combination.

PNG checks include compressed pixel data. JPEG verification uses Pillow or, on Windows, the native image decoder if Pillow is missing. Install Pillow for JPEG checks where neither is available. The limits are 300 MiB per file and 8192 × 8192 pixels in total per image.

Pass the family name without its version to `versions` for IDs in numeric order. Omit the name for the complete list. Leave internal registration folders and extensionless images untouched. Back up the whole `materials/` directory.

## Create a revision

```powershell
python -B "$s/material_library.py" restore international-orange-v001 --out "$work/orange"
# Edit the images and their manifest in the working copy before revising.
python -B "$s/material_library.py" revise "$work/orange"
```

Keep the original ID in the manifest. Preserve `.meshrecipe-parent.json`, which records that ID and the original manifest hash. For each changed image, update the byte count, dimensions, SHA-256, production steps and settings. The `revise` command assigns the next number only when the parent matches and the contents differ from the latest revision. Repeating the same request adds nothing.

For an older copy without a parent file, restore the original version to a fresh folder and transfer only the edits. Keep the old copy intact. If two libraries have different manifests under the same ID, revision stops. Compare the originals to establish which one the changes came from. Leave the parent file intact.

## Restore the combination used on a model

Find the exact model and binding key with `verify`. Set `$key` to that hash and `$blend` to the source file for this application step.

```powershell
python -B "$s/material_library.py" export "$key" --source "$blend" --out "$work/restored"
```

The `--source` option checks the input model hash. Omit it only to extract files without checking the model. In that case, `source_checked` is `false`.

The output includes `binding.json` with the version record and `materials.json` with the slot assignments for [texture application](texture.md). For model-specific UVs, `model_uv` in `materials.json` records the original model hash and UV name for each slot. If an earlier export lacks this information, export again to a new folder. Check pattern scale, orientation and redistribution terms before use.

## Prepare a material manifest

The images and `plan.json` from a [texture request](material-plan.md) describe the handoff. To register a material, create `manifest.json` using the [material format](material-format.md). Replace the sample dimensions, byte count and hash with values from the actual file.

```json
{
  "schema": 1, "kind": "material", "id": "enamel-v001",
  "title": "Enamel", "category": "paint", "tags": ["painted"],
  "mapping": {"kind": "tile", "seams": "untested"},
  "rights": {"license": null, "redistribution": "unknown"},
  "steps": {"origin": {"method": "local", "inputs": []}},
  "images": {"color": {
    "path": "sources/base.png", "bytes": 1000, "size": [1024, 1024],
    "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
    "encoding": "srgb", "step": "origin"
  }},
  "maps": {"base_color": "color"}
}
```

- Use relative PNG or JPEG paths inside the material directory. Update them when files move or change names. Use `srgb` for `base_color`, `scalar_r` for `roughness` and `metallic`, and `normal_gl` for `normal`. List input image keys in each processing step’s `inputs`.
- For generated images, record known values for `tool`, `tool_version`, `requested_size` and `requested_prompt` on the relevant step. Omit private paths, account details and credentials. A model-specific `mapping` contains only `kind` set to `model_uv`, `source_sha256` and `uv_name`.
- A binding has `schema: 1`, `kind: "material-binding"`, `model`, `source_sha256`, `status` and `slots`. For each exact slot name, provide the version `id`, `manifest_sha256` of the original manifest bytes and an array of used `channels`. Keep trials marked `comparison` until selection is confirmed.

## Sync selected materials with GitHub

Git is required. Use the requested `owner/repo` and an existing branch. The default branch is `main`. Private repositories use existing GitHub CLI or Git authentication, `GH_TOKEN` or `GITHUB_TOKEN`. Keep credentials out of commands and documentation. Materials sync independently of `catalog.py sync` for models and parts.

### Compare inventories and pull

Replace the private example repository below with a material repository you can access.

```powershell
$repo = 'silbaram/meshrecipe-models'
$tool = "$s/material_sync.py"
python -B $tool status $repo --ref main
# Choose one of the following scopes.
python -B $tool pull $repo --id $id
python -B $tool pull $repo --binding $key
python -B $tool pull $repo --all
```

Inspect `local_only`, `remote_only`, `conflicts` and binding keys found on only one side. The `status` command compares registered versions and manifest hashes against the remote catalog. Run `material_library.py verify` after pulling for a full file check.

Use a versioned ID for `$id` or a SHA-256 from `remote_bindings` for `$key`. Both `--id` and `--binding` accept repeated selections. Selecting a material alone adds no bindings. Selecting a binding includes the exact versions, sources and derived maps it references. Identical images are reused.

A pull validates the entire selection at one commit and registers it in a single operation. An existing ID with a different manifest stops the pull. Compare both originals and create a revision from the latest common version. Sync never deletes or silently overwrites entries. New materials appear on the next search or suggestion request. Regenerate existing HTML previews.

### Review and publish a selection

Start with a plan. For a binding, use the same `--binding $key` selection in both commands in place of `--id $id`.

```powershell
python -B $tool push $repo --id $id
```

1. Report the repository and branch, versions and binding names to add, new image count and byte total, and whether prompts are included. The transfer covers full manifests with prompts, sources and settings, plus all images. Bindings include model names, slots and source hashes. Withhold any selection containing private paths or secrets.
2. Every item needs a license and `redistribution` set to `permitted`. If `blocked` contains any entries, hold the entire transfer. The `approval` field is empty for blocked or unchanged plans. Its value identifies the exact plan. It does not establish user consent.
3. After the user approves that scope, set `$approval` to the reviewed value. If the branch or selection changes, compare again. Never generate and apply a replacement plan automatically.

```powershell
python -B $tool push $repo --id $id --apply $approval
```

Confirm `published` and `commit`. Remote storage covers only the catalog, manifests, images and bindings under `materials/`. SQLite, preview HTML, local registration numbers and model files stay local. Sync limits each image to 100 MiB and rejects Git LFS pointers. For local tests, supply an absolute Git repository path in place of `owner/repo` and use a separate bare repository for pushes.
