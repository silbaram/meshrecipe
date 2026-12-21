# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run with blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P tests/blender_surface.py."""
import json
import math
from pathlib import Path
import sys

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import surface_probe


def mesh(scene, name, vertices, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata([(x / 1000, y / 1000, z / 1000) for x, y, z in vertices], [], faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    scene.collection.objects.link(obj)
    return obj


def box(scene, name, bottom, top, *, left=-10, right=10, slope=0,
        missing_side=False, reverse=False, second_layer=False):
    # Separate vertices per face mimic hard edges and UV splits on GLB import.
    corners = [(x, y, z + slope * x) for z in (bottom, top)
               for x, y in ((left, -5), (right, -5), (right, 5), (left, 5))]
    sides = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
             (2, 3, 7, 6), (3, 0, 4, 7)]
    if missing_side:
        sides.pop()
    vertices = [corners[i] for face in sides for i in (reversed(face) if reverse else face)]
    if second_layer:
        vertices += [(x, y, z - 10) for x, y, z in vertices]
    return mesh(scene, name, vertices, [tuple(range(i, i + 4)) for i in range(0, len(vertices), 4)])


def rays(*xs):
    return [[x, 0, 50] for x in xs]


def expect(scene, check, status, values=None):
    row, = surface_probe.measure(scene, [check])
    json.dumps(row, allow_nan=False)
    assert row["status"] == status and row["note"], row
    if status == "unresolved":
        assert row["values"] == [], row
    if values is not None:
        assert len(values) == len(row["values"]), row
        assert all(abs(x - y) < 1e-4 for x, y in zip(values, row["values"])), row
    return row


def test_depth():
    scene = bpy.data.scenes.new("Depth")
    box(scene, "lip", -2, 5, right=-4)
    box(scene, "well", -2, 2, left=-3)
    box(scene, "behind", -8, -5)
    depth = dict(name="홈", kind="depth", rim="lip", floor="well", points_mm=rays(-8, 0, 7),
                 direction=[0, 0, -8], range_mm=[2.9, 3.1])
    expect(scene, depth, "pass", [3, 3])
    for magnitude in (1e-25, 1e25):
        expect(scene, dict(depth, direction=[0, 0, -magnitude]), "pass", [3, 3])
    expect(scene, dict(depth, range_mm=[4, 5]), "review", [3, 3])
    expect(scene, dict(depth, rim="well", floor="lip", points_mm=rays(0, -8)), "review", [-3])
    expect(scene, dict(depth, points_mm=rays(-8, 0, 12)), "unresolved")
    expect(scene, dict(depth, floor="Well"), "unresolved")
    box(scene, "cover", 6, 7, left=5)
    expect(scene, depth, "unresolved")
    box(scene, "coincident", -2, 5, right=-4)
    expect(scene, dict(depth, points_mm=rays(-8, 0)), "unresolved")


def test_fit():
    scene = bpy.data.scenes.new("Fit")
    box(scene, "seat", -4, 0)
    box(scene, "flush", 0, 4)
    box(scene, "reversed", 6, 8)
    box(scene, "same_front", 2, 4)
    box(scene, "tilt", 0.3, 4, slope=0.125)
    box(scene, "high", 1, 4)
    box(scene, "open", 0, 4, missing_side=True)
    box(scene, "inverted", 0, 4, reverse=True)
    box(scene, "multiple", 0, 4, second_layer=True)
    fit = dict(name="판", kind="fit", panel="flush", seat="seat", points_mm=rays(-8, 0, 8),
               direction=[0, 0, -3], range_mm=[0, 0.5])
    expect(scene, fit, "pass", [0, 0, 0])
    for height in (2500, 5000):
        expect(scene, dict(fit, points_mm=[[0, 0, height]]), "pass", [0])
    for seat in ("reversed", "same_front"):
        expect(scene, dict(fit, seat=seat, range_mm=[-10, 0]), "unresolved")
    tilted = expect(scene, dict(fit, panel="tilt"), "review", [-0.7, 0.3, 1.3])
    assert "1번" in tilted["note"] and "3번" in tilted["note"], tilted
    expect(scene, dict(fit, panel="tilt", range_mm=[-0.7, 1.3]), "pass", [-0.7, 0.3, 1.3])
    expect(scene, dict(fit, panel="high", points_mm=[[0, -37.5, 50]], direction=[0, 3, -4]),
           "review", [1.25])
    for panel in ("missing", "open", "inverted", "multiple"):
        expect(scene, dict(fit, panel=panel), "unresolved")
    expect(scene, dict(fit, seat="inverted"), "unresolved")
    expect(scene, dict(fit, points_mm=[[0, 0, 2]]), "unresolved")


def test_curve():
    scene = bpy.data.scenes.new("Curve")

    def patch(name, profile, offset):
        verts = [(x + offset, y, z) for x, z in profile for y in (-5, 5)]
        faces = [(i, i + 2, i + 3, i + 1) for i in range(0, len(verts) - 2, 2)]
        obj = mesh(scene, name, verts, faces)
        for p in obj.data.polygons:
            p.use_smooth = True
        points = rays(*(offset + (a[0] + b[0]) / 2 for a, b in zip(profile, profile[1:])))
        return dict(name=name, kind="curve", mesh=name, direction=[0, 0, -2], points_mm=points,
                    max_step_deg=12, min_turn_deg=40)

    arc = [(10 * math.sin(math.radians(a)), 10 * math.cos(math.radians(a))) for a in range(-40, 41, 10)]
    rounded = patch("round", arc, 0)
    flat = patch("flat", [(-10, 0), (-2, 0), (2, 0), (10, 0)], 30)
    chamfer = patch("chamfer", [(-10, 0), (-2, 4), (2, 4), (10, 0)], 60)
    zigzag = patch("zigzag", [(i, (i % 2) * 0.08) for i in range(8)], 90)
    row = expect(scene, rounded, "pass", [10] * 7)
    assert abs(row["details"]["turn_deg"] - 70) < 1e-4, row
    expect(scene, dict(name="single", kind="depth", rim="round", floor="round",
                       points_mm=rays(1, 6), direction=[0, 0, -1], range_mm=[1.8, 2.1]), "pass")
    expect(scene, flat, "review", [0, 0])
    expect(scene, dict(flat, min_turn_deg=1e-6), "review", [0, 0])
    expect(scene, chamfer, "review", [26.56505, 26.56505])
    expect(scene, zigzag, "review")
    expect(scene, dict(rounded, points_mm=rays(-4, 0, 4)), "unresolved")
    box(scene, "cover", 11, 12, left=2, right=5)
    checks = [flat, rounded, chamfer]
    rows = surface_probe.measure(scene, checks)
    assert [r["name"] for r in rows] == [c["name"] for c in checks]
    assert [r["status"] for r in rows] == ["review", "unresolved", "review"], rows
    assert surface_probe.measure(scene, []) == []


if __name__ == "__main__":
    assert bpy.app.background
    test_depth()
    test_fit()
    test_curve()
    print("Surface probe tests passed")
