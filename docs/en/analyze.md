# Analyze the reference and choose a modeling route

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/analyze.md)

Before drafting, write a short `analysis.md` in the job folder so both the modeler and the person refining the model use the same measurements, assumptions, and edit boundaries.

## Define the scope and budget

Specify whether you are building a complete model, adapting an existing version, or making individual parts. List what to change, what to leave alone, and any required dimensions or polygon limits.

If `job.json` contains `optimization`, record the intended use, viewing distance, number of repeated instances, and how many segments to use for the main silhouette and smaller details. For a numeric triangle cap, count protected geometry first. When copying a library model, use its `audit.json` to total the triangles in locked parts and both members of each contact pair. Count each mesh once. If those parts alone exceed the cap, keep the locks and explain the minimum triangle count and why the target is infeasible. See [Geometry and texture budgets](budget.md).

## Match the views

1. Verify the actual viewing direction of each image. Identify common landmarks such as the centerline, ground plane, highest point, visor opening, pivots, handles, and panel corners.
2. Use heights shared by the front and side views to place width and depth in one coordinate system.
3. Flag assumptions about hidden surfaces, unseen rear details, and perspective distortion.

## Choose a route

Honor an explicit route request. Otherwise, use `simple` for a basic shell and repeated parts. Prefer `precision` if any of these factors determine the shape.

- Curved surfaces joining different cross-sections, overlapping shells, or an asymmetric assembly
- Joints that depend on depth, clearance, or axis placement, or surrounding geometry that must stay intact
- Real-world dimensions, conflicting drawings, or a requirement to reproduce the reference precisely

When adapting an [existing version](library.md), identify what already matches and what needs work. Verify the exact names of the objects to preserve and their dependencies. Include the route, reasons for reusing or rebuilding parts, edit and lock lists, and critical checks in `analysis.md`.

## Plan the comparison

If you have a verified orthographic mask for at least one view, pass only those views through [`--masks`](run.md). If dimensions or background elements make the outline hard to isolate, compare the images visually and record the errors at corresponding landmarks. Never substitute a render of the model for the reference to improve the score.
