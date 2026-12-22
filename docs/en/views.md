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

## Align the static renders

New `review.py` reports store each PNG's hash under `image_sha256` in `audit.json`. The comparison checks the exact image bytes it embeds, so a different view or version with the same resolution stops HTML generation. Older reports without image hashes remain readable, but the original image bytes cannot be verified.

`compare.py` checks the frame records and paired PNG dimensions. It uses settings and view directions found in either `frame.json` or the same folder's `audit.json`. A size mismatch, a missing PNG end marker or conflicting values for the same field or view stop the comparison. A `null` or empty frame, or a coordinate set to `true` or `false`, also stops the comparison.

For renders of the same size, the terminal and HTML list differences in settings and view directions recorded by both A and B. If the only difference is that one record omits fields, the warning explains that the framing could not be verified. Review the framing before using the wipe control.

`job.py run` sets `--size` on the base stage and automatically reuses its frame for refinement. For separate solid-material Blender models, use new folders and replace both example filenames. Run these commands with Blender on your PATH.

```powershell
blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P "$s/review.py" -- --blend base.blend --out A --size 960
blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P "$s/review.py" -- --blend refined.blend --out B --frame "A/frame.json"
```

The B render inherits A's camera and pixel size. If you override `--size` on B, use the same integer as A (64–8192). Pass the resulting folders as `--base A --refined B` to `compare.py`. Keep these options on their respective commands. If the original frame clips the subject, rerender both models with more padding on A.

## Add game screenshots to the HTML comparison

Capture each pair at the same camera and gameplay position. Give each view a unique `name` and an optional `caption`. Save this example as `captures.json`. Relative PNG and JPEG paths resolve from the JSON file's directory.

```json
[
  {
    "name":"Departure","base":"before/opening.png","refined":"after/opening.jpg","caption":"Sail tip and rock silhouettes",
    "base_meta":{"camera_matrix":[1,0,0,0, 0,1,0,0, 0,0,1,0, 0,2,5,1],"fov_deg":55,"subject_position_m":[10,0,12]},
    "refined_meta":{"camera_matrix":[1,0,0,0, 0,1,0,0, 0,0,1,0, 0,2,5,1],"fov_deg":65,"subject_position_m":[10,0,12]}
  },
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

### Compare capture conditions

Optionally record `base_meta` and `refined_meta` at capture time. Use the same world axes and units for both shots. In this example the field of view changes from 55° to 65°. The page flags it even if both screenshots are 1280 × 720.

| Field | Value for each shot |
| --- | --- |
| `camera_matrix` | Camera world matrix as 16 numbers in column-major order |
| `fov_deg` | Vertical field of view in degrees, strictly between 0 and 180 |
| `subject_position_m` | World position of the boat or other subject, in meters as `[x,y,z]` |

The HTML records `data-status` on each pair's summary. A `match` requires equal image dimensions and all three fields within an absolute tolerance of 0.000001 per component. A known difference produces `mismatch` with the affected fields. Missing images, unreadable dimensions or absent metadata leave the pair `unverified`. Partial data can expose a mismatch but cannot establish a match. Captions and available images remain visible. MeshRecipe compares the supplied values and leaves geometry checks unchanged.

The comparison uses the decimal values as written in JSON. A change in camera position from 5 to 5.000001 is within tolerance. A change from 5 to 5.000001000000001 exceeds it.

If PNG or JPEG EXIF metadata specifies rotation or mirroring, or the orientation cannot be read, the page retains the original image and marks the pair `unverified`. Images with no orientation tag or the default orientation (1) compare normally.

The report marks an omitted or `null` side as unverified and adds a missing-file notice when a path does not exist. A capture missing its file end marker stops HTML generation. If the browser cannot decode an image, the page marks it as unverified. Check the framing and actual occlusion yourself.
