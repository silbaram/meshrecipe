# Share a texture request with AGY

[Documentation](index.md) · [한국어](../../textures/README.md)

Open the same local project in MeshRecipe and AGY. Give each model revision its own folder under `textures/`. Git ignores these folders, so both tools need access to the same local path.

```text
textures/
  VEGA-06-v001/
    prompts.txt
    incoming/
      01-base_color.png
      02-base_color.png
```

## 1. Prepare the prompts in MeshRecipe

> Prepare Nano Banana material prompts for VEGA-06 in this project.

MeshRecipe creates a new folder for the model and revision. Use its actual name in the next two requests.

## 2. Send the request to AGY

> Read the English prompts in `textures/VEGA-06-v001/prompts.txt`. Generate one square base color tile per material. Save each image under the exact filename listed in the prompt, in the adjacent `incoming/` folder. Skip existing images. Report anything missing or unsuccessful. Leave all other files unchanged.

Use one PNG or JPEG per number. Keep `plan.json` and `plan.sha256` intact so MeshRecipe can check the model and material assignments.

## 3. Check and apply the images in MeshRecipe

> Check the textures for VEGA-06-v001 and apply them to a separate copy.

MeshRecipe preserves the source model. See [material planning](material-plan.md) for other providers and [UVs and PBR maps](texture.md) for the checks to run before delivery.
