# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run with blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P tests/blender_review_aids.py."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import board_blender
import clash
import clash_blender


def part(*boxes, missing_side=False):
    """Millimetre boxes (low corner, high corner) joined in one mesh."""
    vertices, faces = [], []
    for low, high in boxes:
        start = len(vertices)
        vertices += [tuple(v / 1000 for v in (x, y, z)) for z in (low[2], high[2]) for x, y in
                     ((low[0], low[1]), (high[0], low[1]), (high[0], high[1]), (low[0], high[1]))]
        sides = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        faces += [tuple(start + i for i in f) for f in sides[missing_side:]]
    mesh = bpy.data.meshes.new("part")
    mesh.from_pydata(vertices, [], faces)
    mesh.calc_loop_triangles()
    return clash_blender.Part(mesh)


def report(before, after, skip=()):
    return clash.summary(dict(clash_blender.compare(before, after, skip), open=sorted(skip)))


def test_buried_latch():
    plate, thick = part(((0, 0, 0), (200, 20, 200))), part(((0, -9, 0), (200, 20, 200)))
    latch, bolt = part(((80, -10, 80), (120, 2, 120))), part(((10, -6, 10), (16, 2, 16)))
    before = dict(Plate=plate, Latch=latch, Bolt=bolt)
    assert report(before, dict(before)) == dict(edited=0, hidden=[], crossed=[])
    result = report(before, dict(before, Plate=thick))
    assert result["edited"] == 1, result
    rows = {r["part"]: r for r in result["hidden"]}
    # The bolt disappears completely. The latch keeps only its front face.
    assert set(rows) == {"Bolt", "Latch"} and result["hidden"][0]["part"] == "Bolt", result
    assert rows["Bolt"]["visible"][1] == 0 and rows["Bolt"]["blocked_by"] == ["Plate"], rows
    assert rows["Latch"]["visible"][0] > rows["Latch"]["visible"][1] > 0, rows
    # Both already touched the plate, so neither is a new crossing.
    assert result["crossed"] == [], result


def test_new_crossing_and_cover():
    arm, ring = part(((0, 0, 0), (40, 40, 200))), part(((60, 0, 90), (100, 40, 110)))
    before = dict(Arm=arm, Ring=ring)
    moved = report(before, dict(Arm=arm, Ring=part(((30, 0, 90), (70, 40, 110)))))
    row, = moved["crossed"]
    assert {row["a"], row["b"]} == {"Arm", "Ring"} and 9 < row["depth_mm"] <= 10, moved
    # A cover hides without touching, and a part absent from the draft is not reported by itself.
    cover = part(((-60, -60, -60), (200, -50, 260)), ((-60, 90, -60), (200, 100, 260)),
                 ((-60, -60, -60), (-50, 100, 260)), ((190, -60, -60), (200, 100, 260)))
    covered = report(before, dict(before, Cover=cover))
    assert {r["part"] for r in covered["hidden"]} == {"Arm", "Ring"} and covered["crossed"] == [], covered
    assert covered["hidden"][0]["blocked_by"][0] == "Cover", covered
    assert report(dict(before, Cover=cover), before)["removed"] == ["Cover"]


def test_containment():
    double = part(((0, 0, 0), (60, 60, 60)), ((30, 30, 30), (90, 90, 90)))
    for point, inside in (((10, 10, 10), True), ((45, 45, 45), True), ((80, 80, 80), True),
                          ((80, 10, 10), False), ((95, 95, 95), False)):
        assert double.contains(clash_blender.Vector(v / 1000 for v in point)) == inside, point
    # A thin sheet cannot contain anything. Its volume must not be guessed.
    tray, block = part(((0, 0, 0), (60, 60, 60)), missing_side=True), part(((20, 20, 70), (40, 40, 90)))
    lowered = part(((20, 20, 20), (40, 40, 40)))
    result = report(dict(Tray=tray, Block=block), dict(Tray=tray, Block=lowered), {"Tray"})
    assert result["crossed"] == [] and result["open"] == ["Tray"], result
    dense = part(*[((x, 0, 0), (x + 1, 1, 1)) for x in range(0, 40, 2)], ((100, 0, 0), (140, 40, 40)))
    share = sum(p.x > .09 for p in dense.points) / len(dense.points)
    area = 6 * 40 * 40 / (6 * 40 * 40 + 20 * 6)
    assert abs(share - area) < .01, (share, area)


def save(path, pixels):
    h, w = pixels.shape[:2]
    image = bpy.data.images.new(path.stem, w, h, alpha=True)
    image.pixels.foreach_set(pixels[::-1].astype(np.float32).ravel())
    image.filepath_raw, image.file_format = str(path), "PNG"
    image.save()


def test_board():
    def picture(w, h, box, color, backdrop):
        pixels = np.empty((h, w, 4))
        pixels[:] = backdrop
        pixels[box[1]:box[3], box[0]:box[2]] = (*color, 1)
        return pixels
    with TemporaryDirectory() as folder:
        root = Path(folder)
        # The model render is twice as large as the reference, offset, and lacks its right quarter.
        save(root / "art.png", picture(60, 60, (10, 10, 50, 50), (1, .4, 0), (.9, .9, 1, 1)))
        save(root / "mask.png", picture(60, 60, (10, 10, 50, 50), (1, 1, 1), (0, 0, 0, 1)))
        save(root / "base.png", picture(200, 200, (40, 60, 120, 140), (.4, .16, 0), (0, 0, 0, 0)))
        save(root / "next.png", picture(200, 200, (40, 60, 100, 140), (.4, .16, 0), (0, 0, 0, 0)))
        images = board_blender.panels(dict(reference=root / "art.png", mask=root / "mask.png",
                                           renders=[root / "base.png", root / "next.png"]), 400, 4000)
        assert len(images) == 4 and len({i.shape for i in images}) == 1, [i.shape for i in images]
        art, base, following, diff = images
        h, w = art.shape[:2]
        assert h == 400
        middle, side = art[h//2, w//2], base[h//2, w//2]
        assert np.allclose(middle, (1, .4, 0), atol=.01), middle
        # Brighter, but still the same hue.
        assert side[0] > .5 and abs(side[1] / side[0] - .4) < .02, side
        assert np.allclose(base[2, 2], np.array(board_blender.BACKDROP) / 255, atol=.01), base[2, 2]
        right = round(w * .85)
        assert np.allclose(following[h//2, right], base[2, 2], atol=.01), following[h//2, right]
        assert np.allclose(diff[h//2, right] * 255, board_blender.MISSING, atol=1), diff[h//2, right]
        assert np.allclose(diff[h//2, w//2] * 255, board_blender.SHARED, atol=1), diff[h//2, w//2]
        assert np.allclose(diff[2, 2], 1), diff[2, 2]
        # Without a mask, only the aligned renders are joined.
        pair = board_blender.panels(dict(renders=[root / "base.png", root / "next.png"]), 400, 4000)
        assert len(pair) == 2
        narrow = board_blender.panels(dict(renders=[root / "base.png"] * 3, crop=False), 400, 300)
        assert len(narrow) == 3 and narrow[0].shape[:2] == (90, 90), narrow[0].shape
        board_blender.write_png(root / "out.png", art)
        assert np.allclose(board_blender.load(root / "out.png")[..., :3], art, atol=.01)


if __name__ == "__main__":
    assert bpy.app.background
    for test in (test_buried_latch, test_new_crossing_and_cover, test_containment, test_board):
        test()
    print("Review aid tests passed")
