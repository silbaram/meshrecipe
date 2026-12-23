# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender background smoke tests. Supply -- <new scratch directory>."""
from array import array
import json
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Matrix

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "meshrecipe" / "scripts"
sys.path.insert(0, str(ROOT))
import review
import geometry_check as qa
import lighten


def test_geometry():
    def data(pts, idx):
        return array("f", [c for p in pts for c in p]), array("i", idx)

    p = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0.5, 0.5, 0.1)]
    t = [0, 1, 4, 1, 2, 4, 2, 3, 4, 3, 0, 4]
    bounds = review.bounds(p)
    a = data(p, t)
    # Split the center, change triangle order, cycle the first corner, and introduce float noise.
    b = data(p + [(0.5000001, 0.5, 0.1)], [4, 3, 0, 3, 5, 2, 1, 2, 5, 4, 0, 1])
    assert qa.same_geometry(a, b, bounds)
    assert qa.same_geometry(b, a, bounds)
    assert not qa.same_geometry(a, data(p[:-1] + [(0.4, 0.5, 0.1)], t), bounds)
    assert not qa.same_geometry(a, data(p, [1, 0, 4] + t[3:]), bounds)
    assert not qa.same_geometry(a, data(p, t[3:6] + t[3:]), bounds)
    assert not qa.same_geometry(a, data(p, t[:-3]), bounds)
    part = dict(name="Test", bounds=bounds, triangles=4)
    summary = dict(meshes=[part], bounds=bounds, triangles=4)
    result = review.compare(summary, summary, {"Test": a}, {"Test": data(p, [1, 0, 4] + t[3:])})
    assert not result["passed"] and result["geometry_mismatched_parts"] == ["Test"]
    assert result["triangle_delta"] == result["part_bounds_max_error"] == 0


def solid(*parts):
    """Join boxes given as (center, size, inward) into one bmesh."""
    bm = bmesh.new()
    for center, size, inward in parts:
        made = bmesh.ops.create_cube(bm, size=size, matrix=Matrix.Translation(center))["verts"]
        if inward:
            bmesh.ops.reverse_faces(bm, faces=list({f for v in made for f in v.link_faces}))
    return bm


def test_flipped_shells():
    def count(*parts, edit=None):
        bm = solid(*parts)
        if edit:
            bm.faces.ensure_lookup_table()
            edit(bm)
        found = qa.flipped_shells(bm)
        bm.free()
        return found

    body, far = ((0, 0, 0), 2, False), (500, 500, 500)
    assert count(body) == 0
    assert count(((0, 0, 0), 2, True)) == 1
    assert count((far, .01, False)) == 0 and count((far, .01, True)) == 1
    # One reversed face keeps every edge manifold.
    assert count(body, edit=lambda bm: bm.faces[0].normal_flip()) == 1
    # The wall of a cavity faces inward on purpose. A reversed part that sticks out does not.
    assert count(body, ((0, 0, 0), 1, True)) == 0
    assert count(body, ((1, 0, 0), 1, True)) == 1
    assert count(body, ((5, 0, 0), 1, True), ((8, 0, 0), 1, True)) == 2
    # A stray sliver is ignored next to its part, but a small bolt is not.
    assert count(body, ((5, 0, 0), .001, True)) == 0
    assert count(body, ((5, 0, 0), .01, True)) == 1
    # An open shell has no inside.
    assert count(((0, 0, 0), 2, True), edit=lambda bm: bm.faces.remove(bm.faces[0])) == 0


def test_flipped_warning(work):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    cube("Plain", 0)
    cube("Cuff", 4).data.flip_normals()
    # A mirrored object is corrected before measuring.
    cube("Mirror", 8).scale.x = -1
    save(work / "flipped.blend")
    audit = run_review(work, "flipped.blend", "flipped")
    assert audit["warnings"] == ["Source flipped_shells: 1 in Cuff"], audit["warnings"]
    assert {m["name"]: m["flipped_shells"] for m in audit["source"]["meshes"]} == dict(Plain=0, Cuff=1, Mirror=0)
    assert audit["source"]["non_manifold_edges"] == 0 and audit["roundtrip"]["passed"]


def save(path):
    assert not path.exists()
    assert "FINISHED" in bpy.ops.wm.save_as_mainfile(filepath=str(path))


def cube(name, x):
    bpy.ops.mesh.primitive_cube_add(location=(x, 0, 0))
    obj = bpy.context.object
    obj.name = name
    obj.data.materials.append(bpy.data.materials.new(name))
    return obj


def make_fixtures(work):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    names = ["Vertex", "Face", "Effect", "Matrix", "Plain", "Shader", "Removed", "Hidden"]
    objs = {name: cube(name, i * 3.0) for i, name in enumerate(names)}
    objs["Effect"].modifiers.new("Round", "BEVEL").width = 0.1
    hidden = bpy.data.collections.new("Part")
    bpy.context.scene.collection.children.link(hidden)
    hidden.objects.link(objs["Hidden"])
    bpy.context.scene.collection.objects.unlink(objs["Hidden"])
    save(work / "original.blend")
    review.write_json(work / "locks.json", names + ["Added"])
    objs["Vertex"].data.vertices[0].co.x += 0.1
    objs["Face"].data.polygons[0].flip()
    objs["Effect"].modifiers[0].width = 0.15
    objs["Matrix"].location.y += 0.02
    objs["Plain"].active_material.diffuse_color[0] = 0.2
    nodes = objs["Shader"].active_material.node_tree.nodes
    nodes.get("Principled BSDF").inputs["Roughness"].default_value = 0.17
    objs["Removed"].name = "Added"
    hidden.hide_render = True
    bpy.context.view_layer.update()
    save(work / "modified.blend")
    objs["Vertex"].modifiers.new("ViewportOnly", "BEVEL").show_render = False
    objs["Face"].modifiers.new("RenderOnly", "BEVEL").show_viewport = False
    sub = objs["Matrix"].modifiers.new("Subdiv", "SUBSURF")
    sub.levels, sub.render_levels = 1, 2
    save(work / "mismatch.blend")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    obj = cube("A", 0)
    disabled = obj.modifiers.new("Dormant", "SUBSURF")
    disabled.show_viewport = disabled.show_render = False
    cube("B", 2.001)
    cube("C", 5)
    cube("D", -1.5)
    save(work / "contact.blend")
    review.write_json(work / "pairs.json", [
        dict(a="A", b=b, tolerance=0.002) for b in ("B", "C", "D", "Unknown")
    ])


def run_review(work, blend, target, *args):
    out = work / target
    sys.argv = ["blender", "--", "--blend", str(work / blend), "--out", str(out),
                "--size", "96", *map(str, args)]
    review.main()
    return json.loads((out / "audit.json").read_text(encoding="utf-8"))


def test_locks(work):
    try:
        run_review(work, "modified.blend", "changed", "--baseline", work / "original.blend",
                   "--locks", work / "locks.json")
        raise AssertionError("Changed protected parts passed")
    except RuntimeError as exc:
        assert "Protected mesh mismatch" in str(exc)
    locks = json.loads((work / "changed" / "audit.json").read_text(encoding="utf-8"))["locks"]
    assert not locks["passed"] and locks["missing_baseline"] == ["Added"]
    assert locks["missing_refined"] == ["Removed"]
    fields = {row["name"]: row["fields"] for row in locks["changed"]}
    for key, expected in {"Vertex": "vertices", "Face": "faces", "Effect": "evaluated_vertices",
                          "Matrix": "world_transform", "Plain": "materials", "Shader": "materials",
                          "Hidden": "visibility"}.items():
        assert expected in fields[key], (key, fields)


def test_modifiers(work):
    try:
        run_review(work, "mismatch.blend", "conflicts")
        raise AssertionError("Modifier conflict passed")
    except ValueError as exc:
        for expected in ("Vertex / ViewportOnly", "Face / RenderOnly", "Matrix / Subdiv", "render_levels=2"):
            assert expected in str(exc), exc
    assert not (work / "conflicts").exists()


def test_contacts(work):
    audit = run_review(work, "contact.blend", "review", "--contacts", work / "pairs.json", "--alpha")
    assert audit["roundtrip"]["passed"] and audit["roundtrip"]["geometry_checked_parts"] == 4
    assert len(audit["warnings"]) == 3 and audit["locks"] is None
    assert [p["status"] for p in audit["contacts"]] == ["near", "gap", "overlap", "missing"]
    assert abs(audit["contacts"][0]["gap_estimate"] - 0.001) < 1e-6
    for name in (*review.VIEWS, "roundtrip"):
        png = work / "review" / (name + ".png")
        assert png.read_bytes()[25] == 6
        alpha = bpy.data.images.load(str(png)).pixels[3::4]
        assert min(alpha) == 0 and max(alpha) > 0.99


def test_scene_units(work):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    a = cube("A", 0)
    b = cube("B", 4)
    units = bpy.context.scene.unit_settings
    units.system, units.scale_length = "NONE", .001
    assert qa.meters_per_unit(bpy.context.scene) == 1.0
    assert review.anchor_positions([], 1.0) == {}
    for names in ([a.name], ["Missing.Anchor"]):
        try:
            review.anchor_positions(names, 1.0)
        except ValueError:
            pass
        else:
            raise AssertionError("Only named Empties may be anchors")
    units.system = "METRIC"
    original = review.protected_state([a.name])
    units.scale_length = .002
    new = review.protected_state([a.name])
    check = qa.compare_locks("mm", [a.name], original, new)
    assert not check["passed"] and "meters_per_unit" in check["changed"][0]["fields"]
    units.scale_length = .001
    shape = lighten.Surface(b, bpy.context.evaluated_depsgraph_get())
    assert abs(shape.box["min"][0] - .003) < 1e-8
    save(work / "millimeters.blend")
    review.write_json(work / "mm.json", [dict(a="A", b="B", tolerance=.1)])
    audit = run_review(work, "millimeters.blend", "mm", "--contacts", work / "mm.json")
    assert not (work / "mm" / "anchors.json").exists()
    pair, = audit["contacts"]
    assert pair["status"] == "gap" and pair["tolerance"] == .1, pair
    assert abs(pair["gap_estimate"] - 2) < 1e-5 and len(audit["warnings"]) == 1
    assert abs(audit["meters_per_unit"] - .001) < 1e-9


def test_winding_failure(work):
    original = review.snapshot
    count = 0

    def inject():
        nonlocal count
        scene = original()
        count += 1
        if count == 2:
            mesh = scene.objects["B"].data
            mesh.polygons[0].flip()
            mesh.update()
        return scene

    review.snapshot = inject
    try:
        run_review(work, "contact.blend", "winding")
        raise AssertionError("Changed reimport winding passed")
    except RuntimeError as exc:
        assert "GLB round trip failed" in str(exc)
    finally:
        review.snapshot = original
    result = json.loads((work / "winding" / "audit.json").read_text(encoding="utf-8"))["roundtrip"]
    assert not result["passed"] and result["geometry_mismatched_parts"] == ["B"]
    assert result["triangle_delta"] == result["part_bounds_max_error"] == 0


if __name__ == "__main__":
    assert bpy.app.background
    output = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    output.mkdir()
    test_geometry()
    test_flipped_shells()
    make_fixtures(output)
    test_locks(output)
    test_modifiers(output)
    test_contacts(output)
    test_scene_units(output)
    test_winding_failure(output)
    test_flipped_warning(output)
    print("Geometry QA tests passed")
