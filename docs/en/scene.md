# Check static GLB placement and rotation poses

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/scene.md)

Use `scene` to check how separate models meet at their in-game positions or compare several poses from the same camera. Run from the skill directory and point `--out` to a new directory. A separate background Blender process reads temporary copies, leaving the source GLBs and group files intact.

```powershell
python -B scripts/job.py scene --spec scene.json --out scene-check
```

Use the same static MeshRecipe source GLBs as for the [game exporter](game.md). Each mesh must be an independent root node with a unique name. Embed all data and apply node transforms before export. Scene hierarchies, skins, and animation are unsupported. Relative paths resolve from the directory containing the `--spec` file.

## Check a joint between two files

Save the following example as `scene.json` and substitute your file paths, node names, and transforms.

```json
{
  "models": {
    "coast": {"glb": "coast-dawn.glb"},
    "port": {
      "glb": "harbor-dawn.glb",
      "translation_m": [-28, -25.6, 0],
      "rotation_deg": [0, 0, -180],
      "scale": 1
    }
  },
  "contacts": [
    {
      "a": "port:Root.Crown",
      "b": "coast:Island.RootBridge",
      "tolerance_m": 0.02,
      "allow_overlap": true,
      "region_m": {"min": [-40, -15, -16], "max": [-14, -4, -6]}
    }
  ]
}
```

Add at least one entry to `models`. You can place the same GLB more than once. Keep `:` out of model names and specify contacts as `model:mesh`, using the exact node name from the source GLB. The model name distinguishes identical node names across files.

Coordinates use glTF meters with Y up. The tool applies a positive uniform scale about the origin, then right-handed rotations about X, Y, and Z in that order, then translation. The defaults are a scale of 1 and zero rotation and translation. In the example, the port's `[x, y, z]` becomes `[-28 - x, -25.6 - y, z]`.

### Interpret contact results

`contacts` is optional. For each pair, `tolerance_m` sets the maximum permitted surface gap. To limit the test to part of a joint, specify `region_m` as a world-space box after placement. The tool clips both sets of triangles to that box and measures only the surfaces inside it.

| `status` | `decision` | Meaning |
| --- | --- | --- |
| `indeterminate` | `unresolved` | At least one side has no valid surface in the test region. |
| `overlap` | `review` | Triangle surfaces may intersect. |
| `overlap` | `allowed_overlap` | You set `"allow_overlap": true` for this pair because the intersection is intentional. |
| `near` | `within_tolerance` | The estimated gap is within the tolerance. |
| `gap` | `review` | The estimated gap exceeds the tolerance. |

`overlap_pairs` counts distinct pairs of original triangles, so clipping a triangle into several pieces does not inflate the count. The tool discards zero-area triangles. If it finds no candidate intersection, it measures from the vertices of valid faces to the opposite surface in both directions. It records the smallest distance as `gap_estimate_m`. At the threshold, it treats values within a relative error of 2⁻²³ as equal to account for Blender's single-precision rounding.

Edges may be closer than the sampled vertices. Complete containment and coplanar contact can also go undetected. Inspect the joint separately for full surface contact, penetration depth, and watertightness.

## Compare rotation axes and poses

Use a separate spec to compare a flower at rest, closed, at half the closing angles, and at 50% opening progress. The example angles are illustrative. Substitute the values from your game.

```json
{
  "models": {
    "flower": {"glb": "vesper.glb", "groups": "groups.json"}
  },
  "poses": {
    "bud": {
      "flower:Vesper.Outer0": -66, "flower:Vesper.Outer1": -66,
      "flower:Vesper.Outer2": -66, "flower:Vesper.Outer3": -66,
      "flower:Vesper.Outer4": -66, "flower:Vesper.Outer5": -66,
      "flower:Vesper.Inner0": -53, "flower:Vesper.Inner1": -53,
      "flower:Vesper.Inner2": -53, "flower:Vesper.Inner3": -53,
      "flower:Vesper.Inner4": -53, "flower:Vesper.Inner5": -53
    },
    "half": {
      "flower:Vesper.Outer0": -33, "flower:Vesper.Outer1": -33,
      "flower:Vesper.Outer2": -33, "flower:Vesper.Outer3": -33,
      "flower:Vesper.Outer4": -33, "flower:Vesper.Outer5": -33,
      "flower:Vesper.Inner0": -26.5, "flower:Vesper.Inner1": -26.5,
      "flower:Vesper.Inner2": -26.5, "flower:Vesper.Inner3": -26.5,
      "flower:Vesper.Inner4": -26.5, "flower:Vesper.Inner5": -26.5
    },
    "game50": {
      "flower:Vesper.Outer0": -41.25, "flower:Vesper.Outer1": -41.25,
      "flower:Vesper.Outer2": -41.25, "flower:Vesper.Outer3": -41.25,
      "flower:Vesper.Outer4": -41.25, "flower:Vesper.Outer5": -41.25,
      "flower:Vesper.Inner0": -30, "flower:Vesper.Inner1": -30,
      "flower:Vesper.Inner2": -30, "flower:Vesper.Inner3": -30,
      "flower:Vesper.Inner4": -30, "flower:Vesper.Inner5": -30
    }
  },
  "pose_metadata": {
    "half": {"angle_source":"half of bud angles"},
    "game50": {"progress":0.5, "angle_source":"game", "vertex_deformation_applied":true}
  },
  "views": ["side", "top"]
}
```

For each model, choose either `groups` with an [existing group file](groups.md) or `"pivots": "pivots/manifest.json"` with a manifest generated by `game --pivots` from the same GLB. Providing both is an error. A mismatched source hash or invalid group names, membership, or parent relationships stop the check.

Each pose maps `model:group` to a rotation in degrees. All poses start from `original`. Omitted groups have zero rotation of their own and inherit their parent's rotation. The tool rotates the child and then its parent about their original glTF centers and axes before placing the model.

The `half` pose uses half of each angle in `bud`. To check the direction of rotation, copy `bud` under a new pose name and change only `Outer0` to +66°. Review `group_overlaps` for possible intersections between groups in the same file at each pose. Decide which overlaps are intentional. Use `contacts` to check ungrouped parts or relationships between files.

If you omit `views`, placement checks use the oblique `angle` view. Pose comparisons use `side` from +Z and `top` from +Y. You can combine all three. Within a run, the camera center, width, and distance stay fixed to fit every pose.

### Label a pose with game data

Enter the actual angles calculated by the game in `poses`. The optional `pose_metadata` object uses the same pose names, including `original` if needed. Supply one or more fields per entry.

| Field | Meaning |
| --- | --- |
| `progress` | Game progress from 0 to 1 inclusive, such as the fraction a flower has opened |
| `angle_source` | A nonempty string identifying how the angles were obtained |
| `vertex_deformation_applied` | Whether the game applied vertex deformation, as `true` or `false`. Omit it if unknown. |

Here `half` uses −33° on the outer petals and has no recorded opening progress. At `game50` the supplied angle is −41.25° at 50% progress. The tool rotates by the supplied angles in both cases. It leaves interpolation and vertex deformation to the game.

The `report.md` table displays the supplied labels and marks omitted values as unspecified. The `scene.json` file keeps `pose_metadata` by name and on each annotated row in `results`. The flags describe the input. Verify their effects in the game.

## Read the report

Open `report.md` to compare the 800 × 800 PNGs and verdicts. Image filenames start with the original pose and include the view, such as `00-angle.png` or `00-side.png`. The output `scene.json` records SHA-256 hashes of inputs and images, placements, rotation axes, cameras, and per-pose group bounds and measurements.

The report covers only the specified static poses. Check runtime vertex deformation, motion between poses, lighting, and occlusion separately in the game.
