"""Optional captured viewpoints and fixed part framing. No Blender required."""
import base64
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import compare
import handoff
from material_format import _jpeg_size
from records import digest, write
import surface
from test_material_format import JPEG
from test_silhouette import rectangle


class CapturesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for view in compare.VIEWS:
            rectangle(self.root / f"{view}.png")
        self.args = SimpleNamespace(base=self.root, refined=self.root, labels=["초안", "보강본"],
                                    reference=self.root / "front.png", game_views=self.root / "game.json",
                                    out=self.root / "plus.html")

    def test_duplicated_capture_field_does_not_silently_replace_image(self):
        self.args.game_views.write_text(
            '[{"name":"a","base":"front.png","base":"back.png"}]', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "중복"):
            compare.build(self.args)
        self.assertFalse(self.args.out.exists())

    def test_side_by_side_and_missing(self):
        # The captured viewport can have different dimensions from the static review renders.
        rectangle(self.root / "screen.PNG", size=(24, 14))
        (self.root / "game.jpg").write_bytes(JPEG)
        write(self.args.game_views, [
            dict(name="출발", refined="game.jpg", caption="돛 <바위> & 수면"),
            dict(name="절벽 옆", base="screen.PNG", refined="game.jpg"),
            dict(name='접안"</script>', base="screen.PNG", refined=None),
            dict(name="섬 아래", base="missing.png", refined="screen.PNG"),
        ])
        compare.build(self.args)
        page = self.args.out.read_text(encoding="utf-8")
        captures = page.split('<section id="game"')[1].split("</section>")[0]
        self.assertIn('id="stage"', page)
        self.assertIn("돛 &lt;바위&gt; &amp; 수면", captures)
        self.assertNotIn("</script>", captures)
        self.assertEqual(captures.count("data:image/jpeg"), 2)
        self.assertEqual(captures.count("data:image/png"), 3)
        self.assertEqual(captures.count("미확인"), 3)
        self.assertEqual(captures.count('data-status="unverified"'), 4)
        self.assertIn("미확인 · 파일 없음", captures)
        self.assertLess(captures.index("미확인"), captures.index("data:image/jpeg"))
        self.assertNotIn(str(self.root), page)

    def test_capture_metadata_independent_of_size(self):
        rectangle(self.root / "game.png", size=(1280, 720))
        a = dict(camera_matrix=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 2, 5, 1],
                 fov_deg=55, subject_position_m=[10, 0, 12])
        shot = dict(base="game.png", refined="game.png", base_meta=a)
        write(self.args.game_views, [
            dict(shot, name="same", refined_meta=dict(a, fov_deg=55.0000001)),
            dict(shot, name="fov only", refined_meta=dict(a, fov_deg=65), caption="화각 <변경>"),
            dict(shot, name="boat", refined_meta=dict(a, subject_position_m=[10.5, 0, 12])),
            dict(shot, name="camera", refined_meta=dict(a, camera_matrix=a["camera_matrix"][:-2] + [7, 1])),
            dict(shot, name="missing"),
            dict(shot, name="partial", refined_meta={"fov_deg": 55}),
            dict(shot, name="missing image", refined="gone.png", refined_meta=a),
            dict(shot, name="resolution", refined="angle.png", refined_meta=a),
        ])
        compare.build(self.args)
        page = self.args.out.read_text(encoding="utf-8")
        articles = [part.split("</article>")[0] for part in page.split("<article>")[1:]]
        for article, expected in zip(articles, ["match", "mismatch", "mismatch", "mismatch", "unverified",
                                                 "unverified", "unverified", "mismatch"], strict=True):
            self.assertIn(f'data-status="{expected}"', article)
        self.assertIn("화각 불일치 (55° / 65°)", articles[1])
        self.assertIn("화각 &lt;변경&gt;", articles[1])
        self.assertNotIn("피사체 위치 불일치", articles[1])
        self.assertIn("피사체 위치 불일치 (최대 차이 0.5 m)", articles[2])
        self.assertIn("카메라 행렬 불일치", articles[3])
        self.assertEqual(articles[4].count("data:image/png"), 2)
        self.assertIn("1280×720", articles[7])

    def test_capture_tolerance_includes_decimal_boundary(self):
        a = dict(camera_matrix=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 2, 5, 1],
                 fov_deg=20, subject_position_m=[-3, 0, 12])
        b = dict(camera_matrix=a["camera_matrix"][:-2] + [5.000001, 1],
                 fov_deg=20.000001, subject_position_m=[-3.000001, 0, 12])
        for change in [{}, dict(camera_matrix=b["camera_matrix"][:-2] + [5.0000010001, 1]),
                       dict(fov_deg=20.0000010001), dict(subject_position_m=[-3.0000010001, 0, 12])]:
            with self.subTest(change=change):
                row = dict(name="test", base="front.png", refined="angle.png", base_meta=a,
                           refined_meta=dict(b, **change))
                write(self.args.game_views, [row], replace=True)
                page = compare.game_views(self.args.game_views, self.args.labels)
                expected = "mismatch" if change else "match"
                self.assertIn(f'data-status="{expected}"', page)
                self.assertEqual(page.count("불일치"), 2 if change else 0)

    def test_capture_preserves_json_digits_through_tolerance_comparison(self):
        # Literal JSON avoids rounding the fixture to binary floats before the test.
        def meta(value):
            return ('{"camera_matrix":[1,0,0,0,0,1,0,0,0,0,1,0,0,0,V,1],'
                    '"fov_deg":V,"subject_position_m":[-V,0,0]}').replace("V", value)

        for a, b, status in [
            ("15.123456789012345", "15.123457789012345", "match"),
            ("55", "55.000001000000001", "mismatch"),
            ("55", "55.000001000000000000000000000000000001", "mismatch"),
        ]:
            with self.subTest(a=a, b=b):
                self.args.game_views.write_text(
                    '[{"name":"test","base":"front.png","refined":"angle.png",'
                    '"base_meta":' + meta(a) + ',"refined_meta":' + meta(b) + '}]', encoding="utf-8-sig")
                page = compare.game_views(self.args.game_views, self.args.labels)
                self.assertIn(f'data-status="{status}"', page)
                self.assertEqual(page.count("불일치"), 4 if status == "mismatch" else 0)

    def test_jpeg_orientation_keeps_photo_but_can_prevent_match(self):
        def exif(tiff):
            payload = b"Exif\0\0" + tiff
            return JPEG[:2] + b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload + JPEG[8:]

        def oriented(order, value):
            marker = b"II" if order == "<" else b"MM"
            return exif(marker + struct.pack(order + "HIHHHIHHI", 42, 8, 1, 274, 3, 1, value, 0, 0))

        meta = dict(camera_matrix=[1] * 16, fov_deg=55, subject_position_m=[0, 0, 0])
        (self.root / "a.jpg").write_bytes(JPEG)
        write(self.args.game_views, [dict(name="test", base="a.jpg", refined="b.jpg",
                                          base_meta=meta, refined_meta=meta)])
        for name, data, status in [
            ("no EXIF", JPEG, "match"), ("upright", oriented(">", 1), "match"),
            ("no tag", exif(bytes.fromhex("49492a00 08000000 0000 00000000")), "match"),
            ("rotated", oriented("<", 6), "unverified"), ("mirrored", oriented(">", 2), "unverified"),
            ("invalid", oriented("<", 0), "unverified"), ("truncated", exif(b"II"), "unverified"),
            ("bad offset", exif(bytes.fromhex("49492a00 ffffffff")), "unverified"),
        ]:
            with self.subTest(name=name):
                image = self.root / "b.jpg"
                image.write_bytes(data)
                page = compare.game_views(self.args.game_views, self.args.labels)
                self.assertIn(f'data-status="{status}"', page)
                self.assertEqual(_jpeg_size(data), [2, 1])  # Material checks still use the stored size.
                self.assertIn(base64.b64encode(data).decode("ascii"), page)
                self.assertEqual(page.count("data:image/jpeg"), 2)

    def test_invalid_capture_metadata_leaves_no_page(self):
        for meta in [1, [], {"extra": 0}, dict(camera_matrix=[1] * 15),
                     dict(camera_matrix=[0] * 15 + [True]), dict(subject_position_m=[1, 2]),
                     dict(subject_position_m=[None, 0, 0]), dict(fov_deg=True),
                     dict(fov_deg=0), dict(fov_deg=180), dict(fov_deg="60")]:
            with self.subTest(meta=meta), self.assertRaisesRegex(ValueError, "refined_meta"):
                write(self.args.game_views, [dict(name="x", refined_meta=meta)], replace=True)
                compare.build(self.args)
            self.assertFalse(self.args.out.exists())

    def test_static_frame_preflight_and_rerender_guidance(self):
        self.args.game_views = None
        b = self.args.refined = self.root / "B"
        b.mkdir()
        frame = dict(center=[0, 0, 0], size=96, ortho_scale=2)
        write(self.root / "audit.json", dict(frame=frame))
        write(b / "frame.json", dict(frame, size=128))
        with self.assertRaisesRegex(ValueError, r"A frame.size 96 .* B frame.size 128.*--size.*--frame"):
            compare.build(self.args)
        write(b / "frame.json", dict(frame, center=[1, 0, 0]), replace=True)
        for v in compare.VIEWS:
            rectangle(self.root / f"{v}.png", size=(96, 96))
            rectangle(b / f"{v}.png", size=(96, 96))
        rectangle(b / "roundtrip.png", size=(100, 96))
        with patch.object(compare, "embed", side_effect=AssertionError("encoded before preflight")):
            with self.assertRaisesRegex(ValueError, "B/roundtrip.png 100×96.*review.py"):
                compare.build(self.args)
        self.assertFalse(self.args.out.exists())
        rectangle(b / "roundtrip.png", size=(96, 96))
        errors = StringIO()
        with redirect_stderr(errors):
            compare.build(self.args)
        self.assertIn("center", errors.getvalue())
        page = self.args.out.read_text(encoding="utf-8")
        self.assertIn("center", page)
        self.assertIn("--frame", page)
        self.assertNotIn(str(self.root), page)

    def test_truncated_static_render_never_reaches_html(self):
        self.args.game_views = None
        image = self.root / "angle.png"
        png = image.read_bytes()
        for incomplete in (png[:33], png[:-12]):
            with self.subTest(size=len(incomplete)):
                self.args.out = self.root / f"truncated-{len(incomplete)}.html"
                image.write_bytes(incomplete)
                with self.assertRaisesRegex(ValueError, "angle.png"):
                    compare.build(self.args)
                self.assertFalse(self.args.out.exists())

    def test_static_images_must_match_their_own_review(self):
        self.args.game_views = None
        b = self.args.refined = self.root / "B"
        b.mkdir()
        for view in compare.VIEWS:
            rectangle(b / f"{view}.png")
        rectangle(b / "angle.png", xywh=(1, 1, 5, 5))
        hashes = {p.name: digest(p) for p in b.glob("*.png")}
        audit = b / "audit.json"
        write(audit, dict(image_sha256=hashes))
        # A legacy A without hashes can still be compared to a new B.
        compare.build(self.args)
        self.assertTrue(self.args.out.exists())
        self.args.out = self.root / "wrong.html"
        front = b / "front.png"
        front.write_bytes((b / "angle.png").read_bytes())
        for record in (hashes, {}, None, {**hashes, "front.png": None}):
            write(audit, dict(image_sha256=record), replace=True)
            with self.subTest(record=record), self.assertRaisesRegex(ValueError, "front.png"):
                compare.build(self.args)
            self.assertFalse(self.args.out.exists())

    def test_partial_camera_records_do_not_imply_a_changed_camera(self):
        self.args.game_views = None
        b = self.args.refined = self.root / "B"
        b.mkdir()
        for v in compare.VIEWS:
            rectangle(b / f"{v}.png")
        write(self.root / "frame.json", dict(size=12, views=dict(front=[0, -1, 0])))
        with redirect_stderr(StringIO()) as missing:
            compare.build(self.args)
        self.assertIn("카메라 기록이 불완전", missing.getvalue())
        for changed in (False, True):
            self.args.out = self.root / f"compare-{changed}.html"
            views = dict(front=[0, 1 if changed else -1, 0], left=[1, 0, 0])
            write(b / "frame.json", dict(size=12, center=[0, 0, 0], views=views), replace=True)
            errors = StringIO()
            with self.subTest(changed=changed), redirect_stderr(errors):
                compare.build(self.args)
                for text in (errors.getvalue(), self.args.out.read_text(encoding="utf-8")):
                    if changed:
                        self.assertIn("카메라 설정이 다릅니다 (views)", text)
                    else:
                        self.assertNotIn("카메라 설정이 다릅니다", text)
                        self.assertIn("카메라 기록이 불완전", text)

    def test_inconsistent_frame_records_block_output(self):
        self.args.game_views = None
        write(self.root / "frame.json", dict(size=96))
        with self.assertRaisesRegex(ValueError, "A/front.png.*frame.size 96"):
            compare.build(self.args)
        write(self.root / "audit.json", dict(frame=dict(size=128)))
        with self.assertRaisesRegex(ValueError, "frame.json.*audit.json"):
            compare.build(self.args)
        self.assertFalse(self.args.out.exists())

    def test_partial_frame_records_combine_fields_and_view_names(self):
        self.args.game_views = None
        b = self.args.refined = self.root / "B"
        b.mkdir()
        for v in compare.VIEWS:
            rectangle(b / f"{v}.png")
        views = dict(front=[0, -1, 0], back=[0, 1, 0], left=[-1, 0, 0])
        full = dict(size=12, center=[0, 0, 0], views=views)
        write(self.root / "frame.json", full)
        write(self.root / "audit.json", dict(frame=dict(size=12, center=full["center"])))
        write(b / "frame.json", dict(center=full["center"], views=dict(front=views["front"], left=views["left"])))
        write(b / "audit.json", dict(frame=dict(size=12, views=dict(front=views["front"], back=views["back"]))))
        errors = StringIO()
        with redirect_stderr(errors):
            compare.build(self.args)
        self.assertEqual(errors.getvalue(), "")
        self.assertTrue(self.args.out.is_file())

    def test_partial_frames_still_check_shared_views_and_audit_size(self):
        self.args.game_views = None
        write(self.root / "frame.json", dict(views=dict(front=[0, -1, 0], left=[-1, 0, 0])))
        write(self.root / "audit.json", dict(frame=dict(size=12, views=dict(front=[0, 1, 0]))))
        with self.assertRaisesRegex(ValueError, "frame.json.*audit.json"):
            compare.build(self.args)
        write(self.root / "audit.json", dict(frame=dict(size=96)), replace=True)
        with self.assertRaisesRegex(ValueError, "A/front.png.*frame.size 96"):
            compare.build(self.args)
        self.assertFalse(self.args.out.exists())

    def test_validate_each_frame_before_comparing_records(self):
        self.args.game_views = None
        frame = dict(size=12, center=[0, 0, 0], ortho_scale=1, views={"front": [0, -1, 0]})
        for bad in [None, {}, dict(frame, center=[False, 0, 0]), dict(frame, ortho_scale=True),
                    dict(frame, views={"front": [0, -1, False]}), dict(frame, size=12.0)]:
            with self.subTest(bad=bad), patch.object(compare, "embed", side_effect=AssertionError("invalid audit")):
                write(self.root / "frame.json", frame, replace=True)
                write(self.root / "audit.json", dict(frame=bad), replace=True)
                with self.assertRaisesRegex(ValueError, "audit.json"):
                    compare.build(self.args)
                self.assertFalse(self.args.out.exists())

    def test_bad_standalone_frames_and_legacy_omissions(self):
        self.args.game_views = None
        write(self.root / "audit.json", {"clipping_risk": []})
        for bad in [None, {}, dict(center=[0, 0]), dict(center=[0, "0", 0]), dict(distance=-1),
                    dict(ortho_scale=0), dict(views=[]), dict(views={"front": [0, 0, 0]})]:
            with self.subTest(bad=bad), patch.object(compare, "embed", side_effect=AssertionError("invalid frame")):
                write(self.root / "frame.json", bad, replace=True)
                with self.assertRaisesRegex(ValueError, "frame.json"):
                    compare.build(self.args)
                self.assertFalse(self.args.out.exists())
        write(self.root / "frame.json", dict(size=12), replace=True)
        compare.build(self.args)
        self.assertTrue(self.args.out.is_file())

    def test_small_conflict_in_frame_records_does_not_round_away(self):
        self.args.game_views = None
        write(self.root / "frame.json", dict(center=[1, 0, 0]))
        (self.root / "audit.json").write_text(
            '{"frame":{"center":[1.00000000000000001,0,0]}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "frame.json.*audit.json"):
            compare.build(self.args)
        self.assertFalse(self.args.out.exists())

    def test_optional_and_write_once(self):
        config = self.args.game_views
        del self.args.game_views
        compare.build(self.args)
        self.assertNotIn('id="game"', self.args.out.read_text(encoding="utf-8"))
        approved = digest(self.args.out)
        write(config, [dict(name="게임", base="front.png")])
        self.args.game_views = config
        with self.assertRaises(FileExistsError):
            compare.build(self.args)
        self.assertEqual(approved, digest(self.args.out))

    def test_invalid_input_leaves_no_page(self):
        (self.root / "bad.jpg").write_bytes(b"oops")
        (self.root / "partial.jpg").write_bytes(JPEG[:-2])
        (self.root / "partial.png").write_bytes((self.root / "front.png").read_bytes()[:-12])
        for rows in ([], [None], [{"name": " "}], [{"name": "x"}, {"name": "x"}],
                     [dict(name="x", bogus=True)], [dict(name="x", caption=[])],
                     [dict(name="x", base=1)], [dict(name="x", refined="bad.jpg")],
                     [dict(name="x", base="model.glb")], [dict(name="x", base="partial.png")],
                     [dict(name="x", refined="partial.jpg")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                write(self.args.game_views, rows, replace=True)
                compare.build(self.args)
            self.assertFalse(self.args.out.exists())


class PartViewTest(unittest.TestCase):
    def test_collection_handoff_rejects_reorganized_blend_with_same_glb(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        (root / "base").mkdir()
        rectangle(root / "base/01.png")
        images = {"01.png": digest(root / "base/01.png")}
        hashes = {"model.blend": "a" * 64, "review/model.glb": "b" * 64}
        write(root / "checks.json", dict(views=[dict(name="left", eye=[1, 0, 0], collection="Sea")], checks=[]))
        raw = dict(rows=[], objects=1, glb_sha256=hashes["review/model.glb"],
                   checks_sha256=digest(root / "checks.json"), blend_sha256=hashes["model.blend"])
        write(root / "base/measurements.json", raw)
        write(root / "surface.json", dict(base=dict(raw, images=images)))
        with self.assertRaisesRegex(ValueError, "카메라"):
            handoff._closeups(root, hashes, {"Whale": {}}, set(), [])
        camera = dict(eye=[1, 0, 0], center_mm=[0, 0, 0], span_mm=100, distance_mm=500)
        raw["views"] = [dict(name="left", camera=camera, meshes=["Whale"], clipping_risk=True)]
        write(root / "base/measurements.json", raw, replace=True)
        write(root / "surface.json", dict(base=dict(raw, images=images)), replace=True)
        selected = set()
        summary = handoff._closeups(root, hashes, {"Whale": {}}, selected, [])
        self.assertEqual(summary["rows"], [])
        self.assertEqual(selected, {"Whale"})
        self.assertEqual(summary["clipping_risk"], ["left"])
        hashes["model.blend"] = "c" * 64
        with self.assertRaisesRegex(ValueError, "컬렉션"):
            handoff._closeups(root, hashes, {"Whale": {}}, set(), [])

    def test_manual_and_group_views(self):
        manual = dict(name="whole", eye=[0, -1, 0], center_mm=[0, 0, 0], span_mm=500)
        prefix = dict(name="left", prefix="Whale", eye=[1, 0, 0], hide_others=True)
        collection = dict(name="angle", collection="Garden", eye=[0, -1, .3], span_mm=1200)
        surface.validate(dict(views=[manual, prefix, collection], checks=[]))
        for change in (dict(prefix=" "), dict(collection="both"), dict(hide_others=1),
                       dict(eye=[0, 0, 0]), dict(span_mm=None), dict(center_mm=[None] * 3),
                       dict(extra=22)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                surface.validate(dict(views=[dict(prefix, **change)], checks=[]))
        with self.assertRaises(ValueError):
            surface.validate(dict(views=[dict(manual, hide_others=True), prefix], checks=[]))

    def test_frame_lock_and_selected_names(self):
        plan = dict(views=[dict(name="angle", prefix="Bloom", eye=[0, -1, 0])], checks=[])
        meshes = {"Bloom.Leaf", "Whale"}
        camera = dict(center_mm=[0, 10, 0], span_mm=100, distance_mm=5000, eye=[0, -1, 0])
        view = dict(name="angle", meshes=["Bloom.Leaf"], camera=camera, clipping_risk=False)
        pinned = surface.validate_views(plan, [view], None, meshes)
        surface.validate_views(plan, [dict(view, clipping_risk=True)], pinned, meshes)
        for change in (dict(camera=dict(camera, distance_mm=5100)), dict(camera=dict(camera, span_mm=99)),
                       dict(camera=dict(camera, center_mm=[0, 9, 0])), dict(meshes=[]),
                       dict(meshes=["Bloom.Leaf", "Whale"]), dict(name="other")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                surface.validate_views(plan, [dict(view, **change)], pinned, meshes)


if __name__ == "__main__":
    unittest.main()
