"""Offline tests for the material handoff. No providers, UI or Blender required."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import material_plan as plan
from records import read, write
import texture


class MaterialPlanTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.pack = self.root / "plan"
        self.inbox = self.pack / "incoming"
        self.brief = self.root / "brief.json"
        self.args = argparse.Namespace(job=None, blend=self.root / "object.blend",
                                       provider="chatgpt", out=self.pack, size=1024, brief=None)
        plain = dict(rgba=[.073, .145, .192, 1], metallic=.71, roughness=.4,
                     mode="OPAQUE", emission=[0, 0, 0], transmission=0.)
        self.rows = plan.inventory(dict(
            values={"Steel": plain, "Unused": plain, "Glass": dict(plain, transmission=.4),
                    "Lamp": dict(plain, emission=[.2, 0, 0]), "Tint": dict(plain, mode="BLEND")},
            bindings={"bolt": {"Steel": 3}, "shell": {"Steel": 80, "": 1},
                      "box": {"Glass": 2, "Lamp": 2, "Tint": 1}}))

    def make(self, title="sample"):
        with contextlib.redirect_stdout(io.StringIO()):
            plan.prepare(self.args, title, "original", self.rows)
        return read(self.pack / "plan.json")

    def receive(self):
        with TemporaryDirectory(dir=self.root) as tmp:
            return read(plan.receive(self.pack, "original", Path(tmp)))["materials"]

    def test_choices_and_no_network_actions(self):
        self.assertEqual(list(plan.CHOICES), ["blender", "free-pbr", "chatgpt", "nano-banana",
                                              "other", "local", "skip"])
        self.args.out = None
        for method in ("blender", "skip"):
            self.args.provider = method
            with contextlib.redirect_stdout(io.StringIO()) as response:
                plan.run(self.args, None, None)
            self.assertIn(plan.CHOICES[method], response.getvalue())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_used_materials_and_default_subset(self):
        self.assertEqual(len(self.rows), 4)
        self.assertEqual(plan.srgb([0, 1, .5]), "#00FFBC")
        items = self.make()["items"]
        self.assertEqual([row["name"] for row in items], ["Steel"])
        self.assertEqual(items[0]["parts"], ["shell", "bolt"])
        self.assertEqual(items[0]["color"], "#4C6A79")
        self.assertEqual(items[0]["count"], 2)
        self.assertFalse(items[0]["parts_truncated"])
        self.assertEqual(items[0]["file"], "01-base_color.png")
        with self.assertRaises(FileExistsError):
            self.make()

    def test_all_parts_expands_the_blend_inventory_without_changing_the_order(self):
        parser = argparse.ArgumentParser()
        plan.arguments(parser.add_subparsers())
        self.args.blend.write_bytes(b"fixture")
        names = [f"Group{g}.Panel{n}" for g in range(7) for n in range(3)]
        counts = {name: {"Gold": 3 - i % 3} for i, name in enumerate(names)}
        gold = dict(rgba=[1, .8, .4, 1], mode="OPAQUE", emission=[0, 0, 0],
                    transmission=0, metallic=1, roughness=.35)

        def scan(exe, script, args, cwd, log):
            self.assertEqual(script.name, "material_scan.py")
            self.assertEqual(args[0], self.args.blend)
            write(args[1], dict(values={"Gold": gold}, bindings=counts))

        def inventory(*flags):
            args = parser.parse_args(["materials", "--blend", str(self.args.blend), "--no-suggest", *flags])
            with contextlib.redirect_stdout(io.StringIO()) as out:
                plan.run(args, lambda: "blender", scan)
            row, = json.loads(out.getvalue())["materials"]
            return row

        sample, full = inventory(), inventory("--all-parts")
        self.assertEqual(full["count"], 21)
        self.assertEqual(full["parts"], names[::3] + names[1::3] + names[2::3])
        self.assertFalse(full["parts_truncated"])
        self.assertEqual(sample, dict(full, parts=full["parts"][:4], parts_truncated=True))

    def test_brief_and_web_prompts(self):
        self.args.brief = self.brief
        write(self.brief, {"materials": {"Tint": "subtle\n dots", "Steel": "fine grain"}})
        self.args.provider = "nano-banana"
        data = self.make("</script><script>alert(1)</script>")
        self.assertEqual([i["name"] for i in data["items"]], ["Tint", "Steel"])
        html = (self.pack / "prompts.html").read_text(encoding="utf-8")
        self.assertNotIn("__PACK_JSON__", html)
        self.assertNotIn("<script>alert", html)
        prompts = data["items"][0]["prompts"]
        self.assertEqual(set(prompts), set(plan.WEB))
        self.assertEqual(len(set(prompts.values())), 3)
        for prompt in prompts.values():
            for phrase in ("subtle dots", "1024", "#4C6A79", "base color", "opposite edges"):
                self.assertIn(phrase, prompt)
            self.assertNotIn(str(self.root), prompt)
            self.assertNotIn("shell", prompt)
        self.assertIn(prompts["nano-banana"], (self.pack / "prompts.txt").read_text(encoding="utf-8"))

    def test_bad_brief_does_not_publish(self):
        self.args.brief = self.brief
        for body in ('{"materials":{"Steel":"x","Steel":"y"}}', '{"materials":{"Steel":"  "}}',
                     '{"materials":{"steel":"x"}}', '{"materials":{}}', '{"materials":{"Steel":2}}'):
            self.brief.write_text(body, encoding="utf-8")
            with self.assertRaises(ValueError):
                self.make()
            self.assertFalse(self.pack.exists())

    def test_resuming_uses_original_model_and_plan(self):
        self.make()
        with self.assertRaisesRegex(ValueError, "원본"):
            plan.receive(self.pack, "wrong", self.root)
        (self.pack / "plan.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "계획 파일"):
            self.receive()

    def test_web_accepts_one_color_only(self):
        self.make()
        with self.assertRaisesRegex(ValueError, "누락"):
            self.receive()
        (self.inbox / "01-BASE_COLOR.JpG").write_bytes(b"a")
        self.assertEqual(self.receive(), {"Steel": {"base_color": "01-base_color.jpg"}})
        for name in ("01-base_color.png", "02-base_color.png", "01-base_color.webp",
                     "01-roughness.png", "01-metallic.jpg", "bad.png", "other.txt"):
            path = self.inbox / name
            path.touch()
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.receive()
            path.unlink()

    def test_local_supports_partial_pbr(self):
        self.args.provider = "local"
        self.make()
        self.assertFalse((self.pack / "prompts.html").exists())
        self.assertTrue((self.pack / "files.txt").is_file())
        for attr in ("roughness", "normal"):
            (self.inbox / f"01-{attr}.png").write_bytes(b"map")
        manifest = plan.receive(self.pack, "original", self.root)
        self.assertEqual(set(texture.recipes(manifest)["Steel"]), {"roughness", "normal"})

    def test_free_materials_are_local_files(self):
        self.args.provider = "free-pbr"
        self.make()
        self.assertFalse((self.pack / "prompts.txt").exists())
        (self.inbox / "01-base_color.jpeg").write_bytes(b"map")
        self.assertEqual(self.receive(), {"Steel": {"base_color": "01-base_color.jpeg"}})

    def test_reserved_output_locations(self):
        from records import digest
        job = self.root / "job"
        job.mkdir()
        (job / "ref.png").write_bytes(b"ref")
        library = self.root / "saved"
        write(job / "job.json", dict(library=str(library), references={"ref.png": digest(job / "ref.png")}))
        self.args.job = job
        self.args.provider = "local"
        for out in (job / "base/v01/parts/pack", job / "refined/v01/pack", job / "retry/maps",
                    job / "optimized/light", job / "final/plan", library / "items/prop-v1/pack"):
            self.args.out = out
            with self.subTest(out=out), self.assertRaises(ValueError):
                plan.prepare(self.args, "sample", "original", self.rows)
            self.assertFalse(out.exists())

    def test_same_purpose_does_not_discard_an_explicit_pack_limit(self):
        self.args.purpose = "hero"
        self.args.texture_limit = 1024
        self.make()
        (self.inbox / "01-base_color.png").write_bytes(b"sample")
        for purpose, limit, expected in (("hero", None, 1024), ("hero", 2048, 2048), ("detail", None, 2048)):
            with TemporaryDirectory(dir=self.root) as tmp:
                options = argparse.Namespace(purpose=purpose, texture_limit=limit)
                plan.receive(self.pack, "original", Path(tmp), options=options)
                self.assertEqual(texture.settings(options, {})[1], expected)

    def test_profile_guides_prompts_and_roundtrips_without_changing_render_size(self):
        self.args.provider = "chatgpt"
        self.args.purpose = "standard"
        self.args.size = None
        data = self.make()
        self.assertEqual(data["size"], 1024)
        self.assertIn("1024 × 1024", data["items"][0]["prompts"]["chatgpt"])
        (self.inbox / "01-base_color.png").write_bytes(b"sample")
        for explicit, expected in ((None, "standard"), ("hero", "hero")):
            with TemporaryDirectory(dir=self.root) as tmp:
                options = argparse.Namespace(purpose=explicit, texture_limit=None, size=128)
                plan.receive(self.pack, "original", Path(tmp), options=options)
                self.assertEqual((options.purpose, options.size), (expected, 128))
                self.assertEqual(texture.settings(options, {})[1], 4096 if explicit else 1024)


if __name__ == "__main__":
    unittest.main()
