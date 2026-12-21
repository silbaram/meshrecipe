# Unwrap UVs and apply local PBR maps

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/texture.md)

`job.py texture` creates a separate static copy of a solid Principled model or an accepted job. This workflow was tested in Blender 5.2 and uses Blender’s bundled NumPy. It requires no extra packages, uploads or paid API calls.

| Starting point | Use |
| --- | --- |
| A folder of numbered images and a request plan | [Apply the request with `--pack`](material-plan.md) |
| A solid model and individual map files | `texture --manifest` |
| A solid model that needs UVs only | `texture --uv-only` |
| A GLB with embedded textures | `optimize --glb` |

In the PowerShell examples, `$s` is the skill’s `scripts` directory, `$work` is a separate working directory, `$job` is the accepted job directory and `$blend` is the source Blender file.

## Apply maps to a solid model

Check the visible static meshes and the [supported material properties](materials.md). The copy contains evaluated meshes in world space. Keep working in the source file for edits that depend on hierarchy, pivots or modifiers. This path cannot preserve animation, rigs, morph targets, vertex colors or complex shaders. Leave the source and previous results intact.

### Prepare the map manifest

Use the exact names of materials assigned to faces. Look them up in `materials.source.values` in the accepted model’s `audit.json`. All faces sharing a material change together. To target a subset, assign it a separate material first.

Save a file like `$work/materials.json` with just the channels you need. Keep the images beside the JSON file or in subfolders and use relative paths.

```json
{
  "materials": {
    "Petrol enamel": {
      "base_color": "blue/albedo.png",
      "roughness": "blue/roughness.png",
      "metallic": "blue/metallic.png",
      "normal": "blue/normal_gl.png"
    },
    "Signal orange": {"roughness": "latch.png"}
  }
}
```

The base color uses sRGB. Supply OpenGL tangent-space normals and treat data maps as Non-Color. MeshRecipe reads roughness and metallic from the red channel of each input and packs them into the green and blue channels of the output PNG, respectively. If you supply both, their dimensions must match. Split a packed ORM image before use.

Image alpha is ignored. The model retains its constant opacity and the original values for omitted channels. A base color tile alone does not generate normals, roughness or metallic.

### Choose the source and UV mode

Use `--job` to start from a verified, accepted model and select a reduced copy automatically when the purpose calls for it. Use `--blend` for a standalone solid model or a separate optimized copy. This keeps the geometry and applies only the purpose’s map limits.

The first example creates a UV-only copy. The second applies maps to a job. The third applies maps to the UV-only copy.

```powershell
python -B "$s/job.py" texture --blend $blend --uv-only --out "$work/uv"
python -B "$s/job.py" texture --job $job --manifest "$work/materials.json" --out "$work/pbr"
python -B "$s/job.py" texture --blend "$work/uv/model.blend" --uv keep --manifest "$work/materials.json" --out "$work/pbr-kept"
```

Choose a new `--out` folder outside all job stages, `final`, `optimized` and the library. Here `--size` controls review image resolution and defaults to `800`.

| UV mode | Behavior |
| --- | --- |
| `--uv auto` | Keep valid render UVs. Unwrap only meshes with missing or collapsed UVs. |
| `--uv keep` | Stop if valid UVs are missing. |
| `--uv replace` | Unwrap every mesh again. |

The copy retains one render UV layer per mesh. New UVs cover the 0–1 range independently for each part, assuming tileable materials. Different parts can occupy the same UV area. Existing repeat coordinates outside that range are preserved. Check overlap, distortion and logo placement manually. This workflow does not produce a unified atlas or lightmap.

A [restored binding](material-library.md) with `model_uv` requires a matching model hash and the named UV layer on each relevant mesh. Application stops for a different optimized model, a missing or damaged required layer, conflicting layer names on one mesh, or `--uv replace`. Inspect `uv.required_layers` in `audit.json` to see which meshes and layers are required.

## Set geometry and texture budgets

New jobs created with `start --purpose` pass both budgets to `texture --job`. For an older job that recorded only the automatic reduction ratio, supply the [purpose](budget.md) explicitly to `texture --job` to apply that ratio. Changing only `--texture-limit` does not trigger a new geometry reduction. Without a purpose or texture limit, the input resolution stays unchanged.

An explicit purpose overrides the request plan and job default. Keeping the plan’s purpose also keeps its resolution limit. Switching purposes selects the new default limit. An explicit `--texture-limit` always takes precedence.

MeshRecipe sums the world-space surface area assigned to each target material. The largest area sets the reference. The table lists maximum base color dimensions in pixels along the longer edge.

| Area relative to the largest material | 1K | 2K | 4K |
| --- | ---: | ---: | ---: |
| Main surfaces, at least 50% | 1024 | 2048 | 4096 |
| Secondary surfaces, 20% to under 50% | 768 | 1280 | 2560 |
| Small parts, under 20% | 512 | 1024 | 2048 |

Surface area approximates visibility. Inspect small lettering and handles in close-ups. When several GLB materials share an image, the largest applicable limit wins.

Resizing preserves the aspect ratio and never upscales. Base color is averaged in linear light and converted back to sRGB. Metallic and roughness stay linear. Normal vectors are renormalized after resizing.

Read `report.md` for triangle count, GLB size and the number of resized maps. Inspect `geometry` and either `map_sizes` or `images` in `audit.json` for verified geometry and dimensions.

## Optimize a GLB with embedded textures

```powershell
python -B "$s/job.py" optimize --glb "$work/model.glb" --purpose standard --out "$work/packed"
```

This path supports a single static scene with embedded PNG or JPEG images. It preserves geometry and stops if the prop budget or a numeric cap is exceeded. Platform-specific geometry reduction applies only to accepted jobs. To limit images alone, replace `--purpose standard` with, for example, `--texture-limit 1024`.

- Supported inputs include base color, metallic/roughness, normals, UV0 and UV1. External URIs, animation and other map types are rejected. The optimizer also refuses to resize PNGs with alpha or JPEG data maps.
- For missing or duplicate material names, the optimizer determines surface coverage from embedded image hashes, map types and UV channels. It preserves non-image buffers, material links and UV references. After Blender reimport, it compares each material’s images, color spaces, UVs and shader connections with the source.
- The result includes a GLB and reports. No editable Blender file is rebuilt. The optimizer withholds the result if the file grows. For game assets, [static mesh merging](budget.md) can produce an additional GLB after texture optimization.

## Check the result before delivery

For a newly textured Blender model, verify all three stages.

1. Reopen `model.blend` and check the packed images, shader links, meshes and UVs. Inspect the exported `model.glb` for embedded PNG bytes, material links, UV attributes and constants. After reimport, compare triangle positions and UVs, face assignments, color spaces, normals and data channels.
2. Check `passed`, `uv.passed`, `materials.passed`, `roundtrip.passed` and the embedded image count in `audit.json`. The `uv.repaired_faces` count records folded or collapsed faces remapped to small, independent islands. The `maps/` folder contains separate copies of the packed PNGs.
3. Compare `angle.png` and `roundtrip.png` with the same framing. Inspect pattern scale, seams, reflections and transparency under lighting. The workflow does not assign a visual quality score.

Correct any failures and run again. To try a different material, start from the solid source or a UV-only copy.
