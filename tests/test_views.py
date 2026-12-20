"""Optional captured viewpoints and fixed part framing. No Blender required."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import compare
import handoff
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
        self.assertIn("미확인 · 파일 없음", captures)
        self.assertLess(captures.index("미확인"), captures.index("data:image/jpeg"))
        self.assertNotIn(str(self.root), page)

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
