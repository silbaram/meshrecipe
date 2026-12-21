# Compare part close-ups and in-game screenshots

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/views.md)

Use `$s`, `$runner`, `$job`, and `$art` from the [build and review guide](run.md). You can run either comparison independently. Choose new output paths to preserve the existing four-view review and accepted model.

## Frame a part with a fixed camera

Run `python -B $runner inspect --job $job --stage base` to find mesh names. Replace the prefixes in this example with names from your model and save it as `$job/views.json`.

```json
{
  "views": [
    {"name":"Bellflower angle","prefix":"Bloom.","eye":[0,-1,0.15],"hide_others":true},
    {"name":"Whale left","prefix":"Whale.","eye":[1,0,0],"hide_others":true},
    {"name":"Whale right","prefix":"Whale.","eye":[-1,0,0],"hide_others":true}
  ],
  "checks": []
}
```

```powershell
python -B $runner surface --job $job --checks "$job/views.json" --out "$job/closeups-01"
```

- **Selection.** `prefix` matches the start of each name, including case. You can use `"collection":"Garden"` instead. The tool reads visible mesh names from that collection and its descendants in each candidate's verified `model.blend`, then renders the reimported GLB. An empty selection stops the check.
- **Camera.** `eye` points from the target center toward the camera in Blender world space. The tool finds the center of the combined bounds of the selected base meshes and sets the frame width to 1.1 times the width needed to fit their projected bounds. All later candidates use the same center, width, direction, and distance. Override the automatic center or width with `center_mm` or `span_mm`. You can include [manual views and ray checks](hard_surface.md) in the same file.
- **Visibility.** `hide_others` defaults to `false`. Set it to `true` to hide other parts in that view only. Ray checks still use the full scene. Keep `checks` empty if you only need close-ups.

Open `report.md` in the new directory to compare candidate PNGs and warnings about possible clipping. In `surface.json`, each candidate's `views` lists the selected `meshes` and actual `camera`. If a refined part is clipped, adjust the center or width and render all candidates to another new directory.

```powershell
python -B $runner inspect --job $job --brief --surface "$job/closeups-01"
```

The brief includes bounds for the selected base parts and the names of any views at risk of clipping. Repeat the review if a collection-based selection used an editable file that has since changed, or if mesh or camera records are missing.

## Add game screenshots to the HTML comparison

Capture each pair at the same camera and gameplay position. Give each view a unique `name` and an optional `caption`. Save this example as `captures.json`. Relative PNG and JPEG paths resolve from the JSON file's directory.

```json
[
  {"name":"Departure","base":"before/opening.png","refined":"after/opening.jpg","caption":"Sail tip and rock silhouettes"},
  {"name":"Cliffside","refined":"after/turn.jpg"},
  {"name":"Approach to the dock","base":null,"refined":"after/arrival.jpg","caption":"Check whether the sail blocks the nearby lantern"}
]
```

```powershell
$a = (Get-Content -Raw "$job/base/result.json" | ConvertFrom-Json).run
$b = (Get-Content -Raw "$job/refined/result.json" | ConvertFrom-Json).run
python -B "$s/compare.py" --base "$job/base/$a/review" --refined "$job/refined/$b/review" --reference $art --labels Base Refined --game-views captures.json --out "$job/game-01/compare.html"
```

Set `--reference` to a single concept image or a directory of four reference views. The HTML shows game screenshots side by side below the geometry checks. Select a screenshot to enlarge the original. The tool stops if the output HTML path already exists.

The report marks an omitted or `null` side as unverified and adds a missing-file notice when a path does not exist. A capture missing its file end marker stops HTML generation. If the browser cannot decode an image, the page marks it as unverified. Check the framing and actual occlusion yourself.
