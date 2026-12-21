# Hard-surface modeling and close-up checks

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/hard_surface.md)

## Build the shape

**Silhouette.** Lay out several cross-sections that match the front proportions and side depth. Connect corresponding corners at common heights to form wedges, slopes, and curves. Add just enough structure on a hidden rear surface to explain how the parts connect.

**Panels and recesses.** Model exposed cut faces and sidewall thickness. For a visor or recessed handle, separate the opening, upper and lower lips, inner walls, and recessed floor. Avoid overlapping coplanar faces and vanishingly small bevels. Exclude cutting tools from the review export.

**Shading.** Check flat surfaces at an angle. If triangular shading artifacts spread from a screw or handle, inspect planarity and face orientation first. Then split the normals of broad faces from those of the chamfers. Check the same area after reimporting the GLB.

**Repetition and variants.** Check the original function's dimensions, repeat spacing, and part origins before changing a design. Nonuniform scaling of the entire model can distort small screws and grooves. Check the user counts of shared meshes and materials, then copy the data before editing only some instances.

**Fit.** Distinguish intended contact, assembly clearance, and permitted overlap. For each critical pair, specify two object names and a gap tolerance. Cast a centerline ray to check for a blocked recess and inspect a section to verify insertion depth. Surface intersection tests alone cannot establish containment or clearance.

**Final comparison.** Use solid colors and identical cameras and lights to inspect both sides. Keep modifier settings consistent between viewport and render. Preserve transforms, mesh data, evaluated geometry, and materials on locked parts. Revert edits that improve the outline at the expense of functional details.

## Set up close-up checks

Use these checks where depth, fit, or curvature matters on a `precision` job. Start with the verified draft. Choose a front, oblique, or rear view that best exposes the issue. Use verified mesh names and measurements. Adapt the example values to the model and record any dimensions missing from the reference as assumptions.

Save the checks in `checks.json` in the job folder.

```json
{
  "views": [
    {"name":"Lid at an angle","eye":[0.5,-1,0.2],"center_mm":[0,0,50],"span_mm":120}
  ],
  "checks": [
    {"name":"Recess depth","kind":"depth","rim":"Rim","floor":"Bed","direction":[0,1,0],
     "points_mm":[[-32,-200,50],[-12,-200,50],[12,-200,50]],"range_mm":[6,10]},
    {"name":"Panel clearance","kind":"fit","panel":"Lid","seat":"Seal","direction":[0,1,0],
     "points_mm":[[-24,-200,26],[24,-200,26],[24,-200,74],[-24,-200,74]],"range_mm":[0,0.6]},
    {"name":"Lens","kind":"curve","mesh":"Glass","direction":[0,1,0],
     "points_mm":[[-8,-200,51],[-4,-200,51],[0,-200,51],[4,-200,51],[8,-200,51]],
     "min_turn_deg":20,"max_step_deg":12}
  ]
}
```

Use the [job runner](run.md) once the draft passes validation. After refinement, repeat the command with the same JSON and **a new output folder** such as `"$job/details-02"`. The runner reimports each verified candidate's GLB and uses the same framing for all of them.

```powershell
python -B $runner surface --job $job --checks "$job/checks.json" --out "$job/details-01"
```

All positions and lengths use **millimeters in Blender world space**. The `eye` vector points from the center toward the camera. The `span_mm` value is the side length of the square view. Put the ray origins in `points_mm` outside the model, on a single plane perpendicular to `direction`. Rays travel along `direction`. Avoid points directly on an edge.

## Interpret the measurements

- **`depth`** uses the first ray's hit on the rim as its reference. Subsequent rays hit the floor. Positive distances indicate a deeper surface. If the recess is too shallow, adjust the floor and inner walls together. Check for a handle or heat sink blocking the opening.
- **`fit`** checks only the named panel and seat. A negative distance from the back of the closed panel to the front of the seat indicates overlap along the ray. Compare both ends and the middle, then adjust the seat's position and slope. Align fasteners to the local surface normal. Use `--contacts` during the stage run to check the entire pair for surface intersections.
- **`curve`** samples one cross-section in order. Compare the angle between the two end normals with `min_turn_deg` and the largest angle between neighboring geometric normals with `max_step_deg`. Keep sampling direction and spacing consistent as you refine abrupt changes in curvature. Check deliberately sharp transitions separately.

Read `report.md` alongside the close-up PNGs. A missing, occluded, or ambiguous hit is unresolved. If you move a sample, measure every candidate again. Defects between samples and interference during motion need separate checks. The measurements do not select a winner automatically. Record observations and limits in `assessment.json`.
