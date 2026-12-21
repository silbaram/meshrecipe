# When should you reuse a part?

[Documentation](index.md) · [Parts commands](parts.md) · [한국어](../parts-plan.md)

The initial catalog review used Windows, Python 3.12.10, and Blender 5.2.2 LTS on December 14, 2026. These notes explain the design choices and the evidence available at that point.

## Choosing a wheel

Begin with the mounting interface. Record the outside diameter, width, axle direction, and center bore. Then compare the tread rows, spokes, rim, and openings. Label inferred dimensions. Two 800 mm wheels with six spokes can still require very different geometry.

Search for the part type, filter by dimensions and bolt count, and check the source and version. Compare an oblique render and any critical sections with the reference. Choose the smallest change that preserves the design.

| Observation | Approach |
| --- | --- |
| The design matches and the required size falls inside the verified range. | Change parameters. |
| The silhouette and mounting interface fit, but the tread or rim differs. | Edit the relevant function and verify the new variant. |
| The proportions or mounting mechanism differ substantially. | Build a new part. |

## What the wheel trials measured

Each row reports the median of three runs. Time includes CLI processing and Blender work. Total tokens include cached input and reasoning. Billing depends on how those tokens are counted. The two tasks used different quality measures.

| Task | Approach | Total tokens | Time | Quality measure |
| --- | --- | ---: | ---: | --- |
| Matching design | New build | 21,809 | 147.83 s | Mean surface distance 4.59 mm |
| Matching design | Edit code | 16,759 | 8.99 s | Mean surface distance 0.00 mm |
| Matching design | Change parameters | 14,794 | 8.47 s | Mean surface distance 0.00 mm |
| Different tread and rim | New build | 21,440 | 138.73 s | Tread / opening overlap 90.5% / 82.7% |
| Different tread and rim | Edit code | 18,577 | 42.68 s | Tread / opening overlap 96.6% / 88.8% |

The source and target came from the same design family. One trial produced a 292 mm wheel against a 300 mm target. Another produced overlapping hub faces. Both dimension checks and face checks became part of acceptance. Other design families need their own measurements.

## Where the data lives

| Location | Responsibility |
| --- | --- |
| Skill repository | Authoring and verification tools, search, and a [sample assembly](../../.agents/skills/meshrecipe/assets/parts-example.json). |
| Model repository | `catalog.json`, versioned source files, previews, manifests, and rebuild tools. A new variant gets a new ID. |
| Local data home | `library/items` holds accepted models, `parts` holds part versions and candidates, and `sources` holds connection records and downloaded revisions. |
| Local index | `index/catalog.sqlite3` is a rebuildable search index. Keep it out of Git. Python provides SQLite. |
| Completed assembly | `recipe.lock.json` plus source copies pin versions, hashes, parameters, and placement, so later library edits leave the build reproducible. |

The catalog downloads metadata for a configured GitHub source. It fetches selected content by revision, checks hashes, and rejects invalid paths. Search works offline with cached data. An author still compares the preview with the design.

A completed job can yield candidate functions or modules. Review source and unresolved dependencies, then use Blender to check the default shape, parameter limits, repeated features, face overlap, existing meshes, and GLB materials. Only verified parts enter assemblies. A shared pack contains `part.py`, `manifest.json`, and `angle.png`. Check third-party material and private paths before publishing any approved version.

## Verification record

- **Parameter boundaries.** The 800 × 300 mm wheel retained six spokes and 40 tread blocks when width changed to 250 or 350 mm or bolt count to six or ten, one input at a time. The latch retained two levers and four bolts at widths of 160, 236.9, and 320 mm.
- **Face overlap.** Reducing the hub bevel radius from 2.0 to 1.8 mm resolved the detected coplanar overlap.
- **Assembly.** Two wheels and a latch assembly reproduced in a clean data home with 206 meshes, 241,056 triangles, 15 materials, and a span of 1.84 m. Tests also covered changed inputs and preservation of real-world scale.
- **Source and installation.** Two local models and two parts passed. The initial installation check matched 45 files. Reading a private GitHub revision predating the catalog required explicit hashes. The newer catalog format was tested locally and with simulated remote responses at this stage.
- **Search.** The test replicated four real metadata records into 2,400 synthetic entries. Building the 5.99 MiB index took 258 ms. Returning eight results from 600 wheel entries took a median 21.27 ms over ten searches, excluding Python startup and synchronization. Search read no image bodies and ran no modeling code.

The planned follow-up was to verify the live catalog and remote install in a clean home after sharing approval, then add more design families. The search benchmark measures retrieval time. It provides no estimate of visual match accuracy.

Static extraction can leave unresolved global dependencies. It cannot reliably separate arbitrary finished meshes into functional parts. Coplanar face checks and selected contacts cover only the cases tested. For a new assembly, review [the parts workflow](parts.md) and [the verification commands](testing.md).
