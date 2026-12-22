# Draft GLB groups and inspect bounds

[Documentation](index.md) · [한국어](../../.agents/skills/meshrecipe/references/groups.md)

Use `inspect` to list nodes, frame a camera, measure the offset from a pivot to the center of a part, or count triangles. Run these commands from the skill directory. They read an existing static GLB without starting Blender or exporting another model.

```powershell
python -B scripts/job.py inspect --glb model.glb --groups groups.json
python -B scripts/job.py inspect --glb model.glb --groups wings.json --group-by-prefix --out draft
python -B scripts/job.py inspect --glb model.glb --groups draft/groups.json --out measured
```

Without `--out`, the command prints JSON. Use `--compact` to reduce whitespace. With `--out`, it writes `inspect.json` to a new directory. Adding `--group-by-prefix` also writes an editable `groups.json` there. The original GLB and input groups file stay unchanged. Both the printed summary and the saved report contain `issues`, an empty array when no prefix issues were reported. Check for `group_draft` in the saved report to see whether prefix grouping ran.

## Assign child groups first

To reserve a moving wing before grouping the rest of the model, save this as `wings.json`. The GLB must contain the wing node and other nodes for its parent group.

```json
{
  "Tern.WingL": {
    "nodes": ["Tern.WingL"],
    "kind": "hinge",
    "parent": "Tern",
    "center": [0, 1.05, -0.28],
    "axis": "x"
  }
}
```

- With `--groups` alone, the command measures the groups you supply and leaves unlisted nodes in `body`. Omit both grouping options to treat the entire model as `body`.
- `--group-by-prefix` keeps explicit assignments, axes, centers, and parents. It groups remaining nodes by the text before the first period. For example, `Tern.Body` goes into `Tern`, and `Parasol.Leaf.001` joins the existing `Parasol` list. New groups start with kind `generic`.
- Nodes with no period, an empty name segment, a case-only naming conflict, a conflicting prefix, or an ambiguous child assignment stay in `body`. Check `issues` for their names and the reasons. Exact duplicate node names stop the inspection because names must identify nodes uniquely. Duplicate JSON keys, repeated assignments, missing nodes, and parent cycles also cause errors.
- The inspector checks the first segment of group aliases too. If the alias `BOAT.Wing` and node `Boat.Wing` differ in case, both drafting and comparison require an explicit `Boat` parent. Match the case or define the parent group and its members.
- If you assigned `Tern.WingL.Hinge` to a separate group, the inspector leaves `Tern.WingL.Panel` unassigned because its first two segments match. `Tern.Winglet.Panel` still goes into `Tern`.
- If you assign a standalone node such as `Door` to a group of the same name, or the game exporter detects it automatically, `Door.Handle` and `Door.Panel` stay separate. To move them with the door, assign them explicitly with `{"Door":["Door","Door.Handle","Door.Panel"]}`.

Review `group_draft` in `inspect.json` or edit the separate `groups.json`. You can use camera groups directly for inspection. Before passing a draft to the [game exporter](game.md), remove fixed groups and check the moving parts and their parents. Drafting groups leaves game settings unchanged.

## Check what changed between drafts

After adding a leaf, pass the previous draft as `--groups` to apply its manual settings while grouping new nodes. To compare two edited group files, supply the older one as `--previous-groups`. That option only sets the comparison baseline. It requires `--groups` or `--group-by-prefix`.

```powershell
python -B scripts/job.py inspect --glb updated.glb --groups draft/groups.json --group-by-prefix --out refreshed
python -B scripts/job.py inspect --glb updated.glb --groups edited.json --previous-groups draft/groups.json --out changes
```

When you use `--groups` with `--group-by-prefix`, the supplied assignments are the default baseline. Passing the same settings again with `--previous-groups` gives the same result. In both cases, the inspector checks parents after adding nodes from the current GLB by prefix. Read `group_changes` in `inspect.json`.

- `membership` lists the old and new counts plus the exact names added or removed in each changed group. A new leaf can take `Parasol` from 10 members to 11 with no change to a hinge.
- `manual_pivots` lists changes to explicitly set `center`, `axis`, or `parent`. Axes are normalized. Removing an override is a change even if the inferred value matches. With `--out`, the terminal summary shows the number of affected groups in each category under `changed_groups`.

An old group file used only for comparison can refer to a removed node. A partial file such as `wings.json` can still refer to the implicit parent `Tern` after the entire prefix disappears. The inspector infers missing parents only from group and node names in the old file. It skips names with empty segments or leading or trailing spaces in any segment. Define the parent explicitly if prefixes conflict in case, as in `Boat.Wing` and `BOAT.Trim`, or if another group already owns a node named `Boat`. The inspector checks for cycles, including automatic tilt-to-pan links. Update or remove stale names in the file you apply with `--groups`.

## Read bounds and triangle counts

Coordinates use the glTF convention of meters with Y up. The inspector calculates `bounds` for the entire model, each entry in `groups`, and `body`. The per-axis `min`, `max`, `center`, and `size` use only vertices referenced by triangles. A flat axis has size zero. An empty body has `body.bounds` set to `null`.

For dimensions of individual parts, run `python -B scripts/job.py inspect --glb model.glb --node-bounds --out dimensions`. Look up the exact node name in `dimensions/inspect.json`, for example `node_bounds["Island.Rock"].size`. Each placement of a shared mesh has its own translated bounds. This option leaves group membership and triangle counts unchanged.

The inspector uses the [game pivot rules](game.md) for `groups.Tern.pivot`. The vector `pivot_to_center` equals `bounds.center - pivot`. Changing only the pivot leaves the bounds and dimensions intact.

Group bounds and `triangles` cover only nodes assigned directly to that group. Parent totals exclude children. Counts include all triangle primitives on a node and count each placed node once, even if several nodes share one mesh.

When you request pivots or colliders with `game`, each `levels[i]` in `manifest.json` includes `group_triangles` and `body_triangles`. Adding the values in `group_triangles` to `body_triangles` gives that level's `triangles`. The flag `parts.group_triangles_include_children` is `false`.

## Input limits

Use the independent root meshes described in the [game guide](game.md). Inspection also accepts shared meshes and node translations in game GLBs. Apply rotations and scales first and remove child transforms. If static merging has removed node names, inspect the separate model for per-part bounds. To retain groups that a loader finds by prefix, use [`optimize --merge-static` with `--merge-by-prefix`](budget.md#keep-groups-that-the-game-finds-by-prefix) and regenerate the group draft from the merged GLB.
