# Verify solid materials and re-export a GLB

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/materials.md)

Use `review.py` to export visible meshes as static geometry and check their solid materials after reimport. For emission comparisons across models or coordinates of selected Empties, see [attachment points and material comparisons](attachments.md).

## Set up a solid material

Connect a Principled BSDF directly to the material output. Use constant inputs and linear RGB. Set opacity separately with **Alpha**. For example, `0.37` means 37% opacity. The `review.py --alpha` flag controls the review image background and leaves GLB material opacity unchanged.

```python
# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

mat = bpy.data.materials.new("Cab glass")
if mat.node_tree is None:
    mat.use_nodes = True
p = mat.node_tree.nodes.get("Principled BSDF").inputs
rgb, opacity = (0.18, 0.405, 0.41), 0.37
mat.diffuse_color = (*rgb, opacity)
p["Base Color"].default_value = (*rgb, 1)
p["Alpha"].default_value = opacity
mat.surface_render_method = "BLENDED"
mat.metallic = p["Metallic"].default_value = 0.08
mat.roughness = p["Roughness"].default_value = 0.25
```

Glass color alone cannot establish opacity. **Transmission Weight** controls light transmission independently of alpha.

Keep the viewport and shader values consistent. For older models edited only in the viewport, the exporter uses viewport values where the shader input still has its default. When shader Alpha is `1`, it checks viewport alpha and then the Base Color alpha. A changed shader input takes precedence over a conflicting viewport value.

The check covers color, alpha, metallic, roughness, double-sided rendering, emission color multiplied by strength, transmission, index of refraction for transmissive materials, and material assignments by part and face. It reports links to Volume, Displacement or Principled inputs as errors. It does not bake complex shaders or image textures. Some controls, including coat and fine specular settings, may be lost.

## Re-export an existing model

**Check the required features first.** This export path discards rigs, skinning, animation, morph targets, image textures and vertex colors. Stop if the deliverable needs to preserve any of them.

Keep the original `.blend`, GLB and review records intact. Set `$s` to the skill’s `scripts` directory, `$blend` to the editable file and `$out` to a new absolute path outside the original job’s stages, `final` directory and library entries. Blender builds the review scene in the background.

```powershell
$info = python -B "$s/job.py" doctor | ConvertFrom-Json
& $info.blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python "$s/review.py" -- --blend $blend --out $out
```

If the accepted stage has a `review/frame.json`, append `--frame <path>` to reuse its camera and resolution. Reuse the same `--baseline`, `--locks` and `--contacts` arguments to check locked geometry and contacts again. Withhold the GLB if the run fails or stops partway through.

## Read the results

New builds and reduced copies run the same automatic checks.

1. In `audit.json`, confirm that `materials.passed` and `roundtrip.passed` are both `true`. Check for clipping. Compare values by material name in `materials.source.values`, `materials.glb` and `materials.imported`. The absolute and relative floating-point tolerances are both `0.00001`.
2. Check `materials.alpha_modes` for the modes written to the GLB. Partial transparency uses `BLEND` and opaque materials use `OPAQUE`. A `MASK` counts as fully transparent when alpha is exactly zero and a positive cutoff hides the entire surface.
3. Compare `angle.png` and `roundtrip.png` with the same framing. Look through the glass at seats or internal frames. On parts with several materials, check that the same triangles retain each assignment. Inspect `materials.mismatches` for failures.

Mark older records without these checks as unverified. Workbench previews cannot establish physically accurate emission or refraction. Check transparency sorting, lighting and post-processing in the target engine.
