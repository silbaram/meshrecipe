"""Run with python -B test_silhouette.py. Fixtures contain synthetic silhouettes."""
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import zlib

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / ".agents" / "skills" / "meshrecipe" / "scripts"))
import silhouette as s


def write_png(path, size, pixel, mode=6):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    w, h = size
    content = b"".join(b"\0" + b"".join(pixel(x, y) for x in range(w)) for y in range(h))
    header = struct.pack(">IIBBBBB", w, h, 8, mode, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                     + chunk(b"IDAT", zlib.compress(content)) + chunk(b"IEND", b""))


def rectangle(path, xywh=(4, 4, 4, 4), mode=6, size=(12, 12), color=None):
    x, y, w, h = xywh
    colors = color or {0: (b"\0", b"\xff"), 2: (b"\0"*3, b"\xff"*3),
                       4: (b"\x80\x7f", b"\x80\x80"),
                       6: (b"\xaa\xbb\xcc\0", b"\x31\x42\x53\xff")}[mode]
    write_png(path, size, lambda i, j: colors[x <= i < x+w and y <= j < y+h], mode)


class SilhouetteTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dirs = self.ref, self.a, self.b = [self.root / d for d in ("ref", "a", "b")]
        self.frame = dict(size=12, center=[0, 0, 0], views=s.VIEWS, ortho_scale=2)
        for directory in self.dirs:
            directory.mkdir()
            if directory != self.ref:
                (directory / "frame.json").write_text(json.dumps(self.frame), encoding="utf-8")
            rectangle(directory / "front.png", mode=0 if directory == self.ref else 6)

    def test_opaque_and_alpha_masks(self):
        for mode in (0, 2, 4, 6):
            rectangle(self.ref / "front.png", mode=mode)
            report = s.compare(*self.dirs)
            self.assertEqual((report["base_iou"], report["refined_iou"], report["delta"]), (1, 1, 0))
            self.assertEqual(list(report["views"]), ["front"])

    def test_opaque_cutouts_still_require_binary_grayscale(self):
        path = self.ref / "front.png"
        for n, mode in ((2, 4), (4, 6)):
            rectangle(path, mode=mode, color=(b"\0"*(n-1) + b"\xff", b"\xff"*n))
            self.assertEqual(s.load_mask(path).pixels.count(1), 16)
            rectangle(path, mode=mode, color=(b"\0"*(n-1) + b"\xff", b"\xfe" + b"\xff"*(n-1)))
            with self.assertRaisesRegex(ValueError, "white"):
                s.load_mask(path)

    def test_filtered_rows_preserve_channels_and_alpha(self):
        # None, Sub, Up, Average, Paeth, then two exact copies of the previous row.
        raw = bytes([0, 13, 128, 210, 127, 25, 221,
                     1, 15, 127, 222, 1, 1, 127,
                     2, 254, 1, 0, 255, 1, 1,
                     3, 7, 63, 100, 1, 110, 3,
                     4, 1, 2, 3, 4, 5, 6,
                     4, 0, 0, 0, 0, 0, 0,
                     2, 0, 0, 0, 0, 0, 0])
        pixels = s._unfilter(raw, 3, 2)
        self.assertEqual(pixels, bytes([13, 128, 210, 127, 25, 221,
                                        15, 127, 237, 128, 238, 255,
                                        13, 128, 237, 127, 239, 0,
                                        13, 127, 225, 128, 86, 67])
                         + bytes([14, 129, 228, 133, 91, 73]) * 3)
        self.assertEqual(s._unfilter(raw, 3, 2, alpha_only=True), pixels[1::2])

    def test_no_independent_refit(self):
        rectangle(self.ref / "front.png", (1, 6, 2, 2), mode=0, size=(6, 10))
        rectangle(self.b / "front.png", (5, 4, 4, 4))
        row = s.compare(*self.dirs)["views"]["front"]
        self.assertEqual(row["alignment"]["scale"], 2)
        self.assertEqual(row["base_iou"], 1)
        self.assertEqual(row["refined_iou"], 12/20)
        self.assertAlmostEqual(row["delta"], -0.4)

    def test_preserves_aspect_and_rewards_improvement(self):
        rectangle(self.ref / "front.png", (4, 4, 4, 2), mode=0)
        rectangle(self.b / "front.png", (4, 5, 4, 2))
        report = s.compare(*self.dirs)
        self.assertEqual((report["base_iou"], report["refined_iou"], report["delta"]), (0.5, 1, 0.5))

    def test_aggregate_regression(self):
        for name in ("left", "right", "back"):
            for directory in self.dirs:
                rectangle(directory / (name + ".png"))
        rectangle(self.b / "right.png", (6, 4, 4, 4))
        report = s.compare(*self.dirs)
        self.assertAlmostEqual(report["refined_iou"], (3 + 1/3)/4)
        self.assertEqual(len(report["warnings"]), 1)
        self.assertIn("right", report["warnings"][0])

    def test_warns_only_when_the_loss_is_visible_in_the_report(self):
        size = 160
        self.frame["size"] = size
        for folder in self.dirs:
            (folder / "frame.json").write_text(json.dumps(self.frame), encoding="utf-8")
            rectangle(folder / "front.png", (5, 5, 150, 150), size=(size, size))
        # One pixel of 22,500 is 0.004 percentage points. Three pixels are 0.013.
        for missing, expected in ((1, 0), (3, 1)):
            with self.subTest(missing=missing):
                write_png(self.b / "front.png", (size, size), lambda x, y: (
                    b"\0\0\0\xff" if 5 <= x < 155 and 5 <= y < 155 and not (y == 80 and 80 <= x < 80+missing)
                    else b"\0\0\0\0"))
                report = s.compare(*self.dirs)
                self.assertAlmostEqual(report["delta"], -missing/22500)
                self.assertEqual(sum("decreased" in w for w in report["warnings"]), expected)

    def landmark_fixture(self, center=None):
        self.frame.update(ortho_scale=12, center=center or [0, 0, 0])
        for i, folder in enumerate((self.a, self.b)):
            # The two boxes have a combined center at (1, 2, 1), then (2, 1, 1).
            meshes = [dict(name=name, bounds=dict(min=[i, -1-i, -1], max=[x+i, y-i, 3]))
                      for name, x, y in (("Tray", 1, 2), ("Lid", 2, 5))]
            audit = dict(frame=self.frame, source=dict(meshes=meshes))
            (folder / "audit.json").write_text(json.dumps(audit), encoding="utf-8")
            (folder / "frame.json").write_text(json.dumps(self.frame), encoding="utf-8")
        return self.ref / "landmarks.json", dict(name="Case", nodes=["Tray", "Lid"], point=[8, 5])

    def test_landmark_group_centers_and_view_directions(self):
        path, case = self.landmark_fixture()
        for view in ("left", "right", "back"):
            for directory in self.dirs:
                rectangle(directory / (view + ".png"))
        data = {v: [dict(case, point=[x, 5])] for v, x in (("front", 8), ("back", 5), ("left", 8), ("right", 4))}
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertNotIn("landmarks", s.compare(*self.dirs))
        result = s.compare(*self.dirs, landmarks=path)
        self.assertEqual(result["warnings"], [])  # Regressions remain advisory.
        stats = result["landmarks"]
        self.assertEqual(stats["count"], 4)
        self.assertAlmostEqual(stats["base_mean_px"], 0.25)
        self.assertAlmostEqual(stats["refined_mean_px"], 0.75)
        self.assertAlmostEqual(stats["base_max_px"], 1)
        self.assertAlmostEqual(stats["refined_max_px"], 1)
        by_view = {p["view"]: p for p in stats["points"]}
        for view, x, changed in (("front", 7, 8), ("back", 5, 4), ("left", 8, 7), ("right", 4, 5)):
            row = by_view[view]
            self.assertEqual(row["name"], "Case")
            self.assertEqual(row["point"], data[view][0]["point"])
            self.assertEqual(row["base_px"], [x, 5])
            self.assertEqual(row["refined_px"], [changed, 5])
            self.assertEqual(row["delta_px"], -1 if view == "front" else 1)

    def test_landmark_cli_inverts_fixed_alignment(self):
        path, case = self.landmark_fixture(center=[1, 2, 1])
        rectangle(self.ref / "front.png", (1, 6, 2, 2), mode=0, size=(6, 10))
        rectangle(self.b / "front.png", (5, 4, 4, 4))
        path.write_text(json.dumps({"front": [dict(case, point=[2.5, 7])]}), encoding="utf-8")
        out = self.root / "report.json"
        subprocess.run([sys.executable, "-B", s.__file__, "--masks", self.ref, "--base", self.a,
                        "--refined", self.b, "--landmarks", path, "--out", out], check=True, capture_output=True)
        row, = json.loads(out.read_text(encoding="utf-8"))["landmarks"]["points"]
        self.assertEqual(row["base_px"], [2, 7])
        self.assertEqual(row["refined_px"], [2.5, 7])
        self.assertEqual((row["base_error_px"], row["refined_error_px"], row["delta_px"]), (0.5, 0, -0.5))

    def test_invalid_landmark_input(self):
        path, case = self.landmark_fixture()
        invalid = [None, {}, {"front": []}, {"left": [case]}, {"front": [case, case]}, {"front": [None]}]
        for kwargs in (dict(name=" "), dict(nodes=[]), dict(nodes=["Tray", "Tray"]), dict(nodes=["Missing"]),
                       dict(nodes="Tray"), dict(point=[0]), dict(point=[True, 1]), dict(point=[1, 12]),
                       dict(point=[-1, 1]), dict(point=[float("nan"), 1]), dict(point=[1, float("inf")])):
            invalid.append({"front": [dict(case, **kwargs)]})
        for data in invalid:
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.subTest(data=data), self.assertRaises(ValueError):
                s.compare(*self.dirs, landmarks=path)
        path.write_text('{"front": [], "front": []}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate key"):
            s.compare(*self.dirs, landmarks=path)

    def test_landmark_requires_matching_mesh_audits(self):
        path, case = self.landmark_fixture()
        path.write_text(json.dumps({"front": [case]}), encoding="utf-8")
        audit = self.b / "audit.json"
        data = json.loads(audit.read_text(encoding="utf-8"))
        meshes = data["source"]["meshes"]
        for replacement in (dict(data, frame={}), dict(data, source=dict(meshes=meshes[:1])),
                            dict(data, source=dict(meshes=meshes + meshes))):
            audit.write_text(json.dumps(replacement), encoding="utf-8")
            with self.assertRaises(ValueError):
                s.compare(*self.dirs, landmarks=path)

    def test_unclear_reference_or_missing(self):
        file = self.ref / "front.png"
        for color in ((b"\0", b"\xfe"), (b"\xff", b"\0"), (b"\0", b"\0")):
            rectangle(file, mode=0, color=color)
            with self.assertRaises(ValueError):
                s.compare(*self.dirs)
        file.rename(self.ref / "angle.png")
        with self.assertRaisesRegex(ValueError, "at least one"):
            s.compare(*self.dirs)

    def test_frame_mismatch_or_clip(self):
        rectangle(self.b / "front.png", (0, 4, 4, 4))
        with self.assertRaisesRegex(ValueError, "edge"):
            s.compare(*self.dirs)
        rectangle(self.b / "front.png", size=(12, 13))
        with self.assertRaisesRegex(ValueError, "dimensions"):
            s.compare(*self.dirs)
        self.frame["center"][1] = 0.1
        (self.b / "frame.json").write_text(json.dumps(self.frame), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Different frame"):
            s.compare(*self.dirs)

    def test_legacy_is_explicit(self):
        for directory in (self.a, self.b):
            rectangle(directory / "front.png", mode=2, color=(b"CLU", b"\x80"*3))
        with self.assertRaisesRegex(ValueError, "--alpha"):
            s.compare(*self.dirs)
        report = s.compare(*self.dirs, legacy_rgb=True)
        self.assertEqual(report["refined_iou"], 1)
        self.assertIn("Approximate", report["warnings"][0])
        rectangle(self.b / "front.png", mode=2, color=(b"CLU", b"HLU"))
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            s.compare(*self.dirs, legacy_rgb=True)
        rectangle(self.b / "front.png", mode=2)
        with self.assertRaisesRegex(ValueError, "background"):
            s.compare(*self.dirs, legacy_rgb=True)

    def test_cli_new_file_only(self):
        out = self.root / "results" / "silhouette.json"
        cmd = [sys.executable, "-B", s.__file__, "--masks", self.ref, "--base", self.a,
               "--refined", self.b, "--out", out]
        subprocess.run(cmd, check=True, capture_output=True)
        data = out.read_bytes()
        self.assertEqual(json.loads(data)["base_iou"], 1)
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.assertEqual(out.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
