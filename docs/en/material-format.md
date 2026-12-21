# MeshRecipe material format v1

[Documentation](index.md) · [한국어](../materials/README.md)

Each material version has one `manifest.json`. A model binding selects the exact versions and channels to use on that model. For example, VEGA-06 stores three combinations using the same 24 images. A comparison with base color and roughness can leave the normal maps in the library for later use.

| File | What it records | When to create it |
| --- | --- | --- |
| [Material manifest](../materials/material.schema.json) | Images, sources, processing steps and usage terms for one material | Create a version when a source, derived image, setting or review changes. |
| [Model binding](../materials/binding.schema.json) | Input model, exact slot names, material versions and selected channels | Create a record when the model or combination changes. |
| [Texture input](texture.md) | Relative map paths by Blender material slot | Export from a binding when ready to apply maps. |

The two schemas use JSON Schema Draft 2020-12. The [material library](material-library.md) stores manifests and bindings. Pass only the third file, typically `materials.json`, to `texture --manifest`.

## 1. Bundle layout

```text
VEGA-06-v001/
  materials/
    international-orange-v001/
      manifest.json
      sources/05-base_color.png
      derived/05-roughness.png
      derived/05-normal.png
  bindings/
    base.json
    base-roughness.json
    base-roughness-normal.json
  base-roughness.materials.json
```

This is a standalone bundle for registration. Keep it separate from the [AGY texture inbox](texture-inbox.md) and the registered library.

- Use `schema` for the format version. The material `id` follows the part naming convention. Rebuilding the normal map for `international-orange-v001` creates `international-orange-v002`. Existing models retain the earlier ID and manifest SHA-256.
- Describe the material with `title`, `category`, `tags` and the optional `description` field. Leave model slot numbers in the binding.
- Set `mapping.kind` to `tile` for a material intended to repeat. Record `seams` as `untested`, `review` or `verified`. Use `grain` for direction and `width_mm` for the measured physical width of one tile. Leave unknown measurements unset. A `model_uv` mapping requires both the source model hash and UV name. It cannot be applied automatically to a different model or UV layer.
- Use `rights` to record the terms for every image in the bundle. Apply the most restrictive source conditions and preserve required credit and provenance. If terms are unknown, use `license: null` and `redistribution: "unknown"`. Permission to redistribute and the user’s approval to upload are separate checks.

## 2. Record how the maps were made

List generation, acquisition and processing in `steps`, actual files in `images` and shader channels in `maps`. Each image’s `step` points to the step that produced it. Each step’s `inputs` is an array of image keys. Choose descriptive step keys and tool names.

| Source | What to record |
| --- | --- |
| Generated image | Keep `requested_prompt` and `requested_size` on the step. Record actual dimensions and hash on the returned image. |
| Local processing | Record input keys, tool version or code hash and parameters such as strength. Use `method: "estimated"` for maps inferred from base color. |
| External PBR or existing image | Reference supplied maps directly. Prompts are optional. Preserve known sources and usage terms. |
| Blender procedural material | Register baked images. Restoring a complete editable node graph is outside v1. |

Use `parameters` for ordinary tool-specific JSON. Omit paths, tokens and account details. Prompts and settings serve as records only. MeshRecipe does not execute code or contact services based on them. Preserve the actual bytes of the sources and selected maps because regenerating the same result may be impossible.

### An excerpt from the VEGA-06 orange enamel manifest

```json
{
  "reference": {"target_srgb":"#F56C12","metallic":0.25,"roughness":0.305},
  "images": {
    "albedo": {
      "path":"sources/05-base_color.png",
      "sha256":"dc2fb7768c0edbfaf8aaab16a5f82b02c0ed889a9bc858ade4e91c2222be58bf",
      "bytes":1279350, "size":[1024,1024], "encoding":"srgb",
      "step":"origin", "mean_srgb":"#EC6817"
    }
  },
  "maps": {"base_color":"albedo","roughness":"roughness","normal":"normal"}
}
```

The `reference` object holds the target color from the concept and the original material settings. The received image’s average color is `mean_srgb`. This excerpt omits the two derived image records and the production steps.

| Channel | Encoding | Interpretation |
| --- | --- | --- |
| `base_color` | `srgb` | sRGB color with the model’s original opacity |
| `roughness` | `scalar_r` | Non-Color red channel, packed into green in the GLB |
| `metallic` | `scalar_r` | Non-Color red channel, packed into blue in the GLB |
| `normal` | `normal_gl` | Non-Color, tangent-space OpenGL +Y |

Reserve `raw` for unconverted originals. Convert DirectX normals and split packed ORM files before assignment. Version 1 accepts PNG and JPEG files. Roughness and metallic maps must have matching dimensions when supplied together. Omitted channels keep their original constants.

New tools can use the existing step fields. Changes to supported channels or interpretation rules require a new format version.

## 3. Bind materials to a model

This entry comes from `slots` in `bindings/base-roughness.json`.

```json
{
  "06 • International orange": {
    "id":"international-orange-v001",
    "manifest_sha256":"00748729f2a950bea1a9deb3ed74f28bd96985d44305bab964621cb62f403499",
    "channels":["base_color","roughness"]
  }
}
```

1. Set `source_sha256` to the hash of the model actually used as input for that step. Include `plan_sha256` when the original request plan exists. For VEGA-06, the base color comparison started from the original model. Both derived-map comparisons started from the model with base color applied.
2. Match the exact slot name. File order and numbers are unreliable. Require both the version ID and the SHA-256 of the original manifest bytes. If a version is missing or the hash differs, stop without substituting another version.
3. For each channel, follow `maps → images → path` and emit the `{"materials":{...}}` texture input. Resolve paths relative to the directory containing that input file. Several combinations can share the same source.
4. Record trials with `status: "comparison"`. Create a separate `adopted` record only after selection is confirmed. A model’s history grants no approval for other uses or external sharing.

## 4. Validate the bundle

Check the structure first, then the relationships between files. In PowerShell 7.7, set `$spec` to the absolute path of the repository’s [docs/materials](../materials/) directory and run these checks from the bundle root.

```powershell
Get-ChildItem ./materials/*/manifest.json | ForEach-Object {
    Test-Json -LiteralPath $_.FullName -SchemaFile "$spec/material.schema.json" -ErrorAction Stop
}
Get-ChildItem ./bindings/*.json | ForEach-Object {
    Test-Json -LiteralPath $_.FullName -SchemaFile "$spec/binding.schema.json" -ErrorAction Stop
}
```

Registration and application also check the following constraints.

- JSON must be UTF-8. Duplicate keys, invalid numbers, unknown format versions and mismatches between manifest IDs and directory names are rejected.
- Image paths must be relative to the manifest directory. Parent traversal, links, reserved device names and case collisions are rejected. Format, dimensions, byte count and SHA-256 must match the actual image.
- Inputs cannot form cycles or refer to missing steps or images. Channel encodings, model-specific UVs and target slots must match. Reusable tiles and model-specific UVs follow different eligibility rules.
- GLB export can re-encode images and pack channels. Source file hashes and embedded image hashes can therefore differ. The [application checks](texture.md) verify pixels, channel placement and UVs separately.

## 5. VEGA-06 validation results

The eight materials below illustrate why bindings use exact names. File `05` targets slot `06`, and file `08` targets slot `13`.

| Base color file | Blender slot | Target sRGB | Measured mean | Category |
| --- | --- | --- | --- | --- |
| 01 | 01 • Cypress enamel | `#567773` | `#58726F` | Paint |
| 02 | 02 • Deck green | `#668781` | `#66817B` | Paint |
| 03 | 03 • Lower cypress | `#47625F` | `#475D5A` | Paint |
| 04 | 04 • Sand ceramic | `#EADCBF` | `#E6D7BD` | Ceramic coating |
| 05 | 06 • International orange | `#F56C12` | `#EC6817` | Paint |
| 06 | 08 • Cured rubber | `#28292B` | `#313232` | Rubber |
| 07 | 09 • Traction | `#343536` | `#393939` | Rubber |
| 08 | 13 • Brushed nickel | `#C0BAAE` | `#C1B9AF` | Metal |

The request specified 2048 × 2048 pixels per image. The base color files arrived at 1024 × 1024. The derived maps used adjusted settings from earlier strength tests.

| Image set | Files | Bytes |
| --- | ---: | ---: |
| Original base colors | 8 | 9,110,995 |
| Estimated roughness | 8 | 7,454,885 |
| Estimated normals | 8 | 9,268,776 |
| **Total** | **24** | **25,834,656** |

All eight manifests and three bindings passed schema checks. The existing loader reproduced the recorded assignments across all three comparisons, with 8 channels for base color, 16 with roughness and 24 with normals. All three remained comparison records.

For brushed nickel, the difference between the left and right edges was 2.65 times the difference between neighboring interior pixels. Repeating it on large surfaces requires further review. The other tiles also lack final seam verification.

The request named Nano Banana as the provider. The exact generation model version and redistribution terms remain unknown. These checks used saved images and existing records. They involved no image generation, rendering or external upload.

## 6. Local storage and restoration

Each registration that adds content creates a numbered directory under the data home, such as `materials/00000001/`. MeshRecipe validates all inputs and bindings, copies them to a temporary folder and completes registration with a single rename. If two registrations try to use the same number, the first one succeeds. Retry the other one.

| Stored file | Contents |
| --- | --- |
| `receipt.json` and `receipt.sha256` | Added material IDs, image sizes and hashes, and binding names and hashes |
| `items/<id>/manifest.json` | Original manifest bytes for the version |
| `images/<sha256>` | One copy of each distinct byte sequence across all registrations |
| `bindings/<sha256>.json` | A distinct record for each combination, even when the model and source file match |

Keep all numbered directories together. New versions can refer to older images. Restoration creates an independent copy. Deduplication leaves source folders and other projects untouched. Images with identical pixels but different encoded bytes remain separate.

To create a version, restore a copy, keep its original ID and run `revise`. Version numbers are positive integers padded to at least three digits. Changes limited to JSON key order or indentation keep the latest version. Changes to images, processing settings or metadata get the next number. The `register` command preserves IDs and bytes pinned by external bindings and rejects conflicting manifests for an existing ID.

The restored `.meshrecipe-parent.json` records the original ID and manifest SHA-256. Both must match the library before revision, even across computers with identical IDs. If an older copy lacks this file, restore the original again and transfer only the edits.

PNG validation checks chunks, compressed data, row lengths and filters. JPEG files are decoded. For model-specific UVs, `materials.json` includes the model hash and each slot’s UV name. The application step checks the model and assigned faces before preserving the requested coordinates. Conflicting UV layers on a single mesh stop the operation because the exported copy keeps one layer per mesh.

In the VEGA-06 restoration test, registering the same bundle twice added no versions or files. In a separate test library, replacing only the orange enamel normal map with one from an earlier strength test added one image of 1,488,929 bytes. The base color and roughness reused 2,199,184 bytes. The original binding still restored its first normal map. The main library retained the eight original versions.

## 7. Search and previews

Material versions share `index/catalog.sqlite3` with models and parts. The `material/` prefix distinguishes matching IDs of different kinds. Prompts and processing settings stay outside the index. A model appears only when its binding matches the version and manifest hash. See [library search and previews](material-library.md).

The VEGA-06 test compared 24 predefined searches, including expected empty results, in SQLite and Chrome. Both returned the expected sets for the eight example materials. The original queries `진한 청록` (dark teal), `마모 고무` (worn rubber) and `가로결` (horizontal grain) found Lower cypress, Traction and Brushed nickel respectively.

All 24 base color, roughness and normal images opened directly from the library. The HTML creates no extra image copies. Repeated previews help reviewers inspect seams. Model numbers come from bindings. On each query, SQLite rebuilds model associations from the actual records. Versions that share files also share verification results within that query. A later query verifies the files again.

## 8. Material suggestions during modeling

For a model that passes review, `finish` summarizes candidates from the solid material inventory. Run `job.py materials` for suggested versions and reasons per slot. A [surface brief](material-plan.md) can narrow the results. Suggestions leave the model, library records and existing request plans unchanged. Restoration and application are separate operations.

1. Exclude transparent, transmissive and emissive slots, along with optical slots identified by name. Compare only local versions with base color tiles. The inventory lacks enough information to verify model-specific UV identity, so those versions are excluded.
2. Read material, finish and grain direction from slot names and Korean or English descriptions. Explicit material descriptions take precedence. Color distance uses 100 times the OKLab distance, weighted 70% toward the measured mean and 30% toward the target. Use the available color if only one is known. Roughness and metallic come from registered reference values.
3. Exclude candidates with a color distance above 12, roughness difference above 0.25, metallic difference above 0.32 or hue difference above 60° for chromatic colors. Weak material or name evidence tightens the limits. Close matches, grain or seam issues and missing evidence require review. These thresholds come from small tests. Scores do not express probabilities.
4. Keep the best version per family, preferring the newer version on ties. Check all images required for restoration. If even an unused source or auxiliary map is damaged, skip that version and verify the next candidate. Catalog previews can still show intact channels individually. Return at most two candidates per material.

| Test | Recorded result |
| --- | --- |
| 20 original VEGA-06 slots | 7 recommendations, 1 seam review for brushed nickel, 8 without candidates and 4 optical exclusions |
| 8 previously compared materials | All first choices matched earlier bindings. The test used bindings only to check the results. |
| 8 materials with hidden names and slightly altered color, roughness and metallic | Korean surface descriptions recovered all eight first choices. Removing the descriptions put all eight into review. |
| 38 slots across a box, helmet, BATHYS-07 and PORT-12 | Without added descriptions, 0 recommendations, 12 for review, 23 without candidates and 3 excluded |
| The same orange latch on the box | Name alone required review. Specifying paint suggested International orange. Specifying plastic yielded no candidate. |

The VEGA-06 tests measured how well the library could recover familiar materials. For new models, apply the maps and compare the result to assess suitability and render quality.

## 9. GitHub synchronization

See [compare, pull and plan a push](material-library.md) for commands. Materials can share a repository with models and parts. The root catalog stays unchanged. A temporary Git repository, separate from the user’s working folder, reads a single commit on the chosen branch.

| Remote path | Contents |
| --- | --- |
| `materials/catalog.json` | `schema: 1`, `kind: "material-catalog"`, manifest hashes by version ID, byte counts by image hash and binding names by hash |
| `materials/items/<id>/manifest.json` | Original manifest, including prompts and processing settings when present |
| `materials/images/<sha256>` | Source and derived images shared by materials and versions |
| `materials/bindings/<sha256>.json` | Original bytes for each selected model binding |
| `materials/.gitattributes` | Settings that prevent line-ending conversions and filters from changing file bytes |

The `status` command compares catalog paths and hashes. A pull resolves exact binding dependencies, checks manifests, channels, required UVs, image signatures and pixels, then registers the selection in one operation. Corruption or version conflicts block the whole selection. Earlier versions and unselected files stay intact.

A `push` can only add content. Manifests and bindings retain their original bytes. If a manifest includes private information, prepare a clean revision before sharing. The transfer plan is tied to the repository, branch, base commit and selected content. A changed plan or remote branch stops the push.

Each computer keeps its own SQLite index, HTML and numbered registration records. Where Git supports partial transfers, it requests only selected files. Other servers may send additional files from the same commit to the temporary repository. Size checks happen after Git receives the files. Git LFS pointers cannot stand in for image data.

### What the sync tests covered

| Test | Recorded result |
| --- | --- |
| Private GitHub repository | Reading the `main` inventory and producing a push plan succeeded. The first read found zero remote materials. Unknown redistribution terms blocked all eight VEGA-06 materials. |
| Two temporary Git repositories | Synthetic images and permitted test manifests covered planning, publishing, selective pulling, search and binding restoration. VEGA-06 originals placed directly in the test repository were used for pull tests only. |
| VEGA-06 restored into two local libraries | Both had eight materials, 24 unique images totaling 25,834,656 bytes and three comparison bindings. The library with three orange enamel images already present added only 21. Neither library added images on a repeat pull. |
| Failure handling | Conflicting manifests for one version, damaged images or bindings, stale plans and concurrent branch changes or deletion blocked incorrect registration or publication. |

These tests made no writes to GitHub. Remote write permissions, publishing under branch protection rules and real network transfer times between computers remain unverified.
