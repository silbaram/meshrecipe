"""Local recommendation tests with disposable receipts, maps and model slots."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from .test_material_format import DOC, PNG, JPEG, png_chunk
else:
    from test_material_format import DOC, PNG, JPEG, png_chunk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import material_plan as plan
import material_suggest as match
from material_library import Library
from records import write


class MaterialSuggestionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.lib = Library(self.home)
        self.slot = dict(name="Panel", color="#F56C12", metallic=.25, roughness=.31, default=True)

    def add(self, name="paint-v001", color="#EC6817", category="enamel", tags=("도장",),
            rough=.30, metallic=.25, mapping=None, *, base=True, measured=True, extra=None):
        doc = deepcopy(DOC)
        doc.update(id=name, title=name.rsplit("-v", 1)[0], category=category, tags=list(tags))
        doc["reference"] = dict(target_srgb=color, roughness=rough, metallic=metallic)
        if mapping:
            doc["mapping"] = mapping
        if measured:
            doc["images"]["base"]["mean_srgb"] = color
        if not base:
            del doc["maps"]["base_color"]
        doc["images"]["rough"].update(path="r.jpg", bytes=len(JPEG), sha256=sha256(JPEG).hexdigest())
        folder = self.home / "input" / name
        (folder / "src").mkdir(parents=True)
        (folder / "src/base.png").write_bytes(PNG)
        (folder / "r.jpg").write_bytes(JPEG)
        if extra:
            data = PNG[:-12] + png_chunk(b"tEXt", b"version\0" + name.encode()) + PNG[-12:]
            (folder / "extra.png").write_bytes(data)
            encoding = "raw" if extra == "raw" else "normal_gl"
            doc["images"][extra] = dict(doc["images"]["base"], path="extra.png", encoding=encoding,
                                        bytes=len(data), sha256=sha256(data).hexdigest())
            if extra == "normal":
                doc["maps"]["normal"] = extra
        write(folder / "manifest.json", doc)
        self.lib.register(folder)

    def pick(self, note="안전 주황 도장", **changes):
        slot = dict(self.slot, **changes)
        return match.suggest([(slot, note)], self.home)[slot["name"]]

    def test_read_only_and_bilingual(self):
        self.assertEqual(match.suggest([(self.slot, "")], self.home), {})
        self.assertFalse((self.home / "index").exists())
        self.add()
        def files():
            return {p:p.read_bytes() for p in self.lib.root.rglob("*") if p.is_file()}
        before = files()
        for note in ("안전 주황 도장", "orange enamel with no exposed metal or wood", "도장, 나무 제외"):
            hit = self.pick(note)
            self.assertEqual(hit["status"], "recommend")
            best, = hit["candidates"]
            self.assertEqual(best["id"], "paint-v001")
            self.assertIn("paint", best["matched"])
            self.assertEqual(best["size"], [2, 1])
            self.assertEqual(best["redistribution"], "unknown")
            self.assertNotIn(str(self.home), json.dumps(hit))
        self.assertEqual(files(), before)

    def test_brief_overrides_placeholder_and_excludes_optics(self):
        self.add()
        for note in ("orange plastic", "고무", "금속 위 고무 코팅, 도장 없음", "wood, no weathering",
                     "no paint", "도장 제외"):
            self.assertEqual(self.pick(note, name="Paint")["status"], "new")
        for changes in (dict(default=False), dict(name="Stop lamp"), dict(name="전조등"), dict(name="Lens")):
            self.assertEqual(self.pick(**changes)["status"], "skip")
        self.assertEqual(self.pick("orange")["status"], "review")

    def test_brief_overrides_same_class_and_partial_slot_hints(self):
        self.add("copper-v001", category="metal", tags=["구리"])
        self.add("nickel-v001", category="metal", tags=["니켈"],
                 mapping=dict(kind="tile", seams="verified", grain="v"))
        self.add("gloss-paint-v001", tags=["유광"])
        self.add("matte-paint-v001", tags=["무광"])
        for name, note, expected in (
            ("Copper", "nickel", "nickel-v001"),
            ("가로결 니켈", "세로결 니켈", "nickel-v001"),
            ("horizontal nickel", "vertical", "nickel-v001"),
            ("Gloss paint", "matte paint", "matte-paint-v001"),
            ("Gloss paint", "무광", "matte-paint-v001"),
            ("Nickel", "금속 니켈 제외", "copper-v001"),
            ("Nickel", "금속, 니켈은 제외", "copper-v001"),
            ("Nickel", "니켈을 제외한 금속", "copper-v001"),
            ("Nickel", "metal without nickel", "copper-v001"),
            ("Matte paint", "paint, no matte", "gloss-paint-v001"),
            ("Matte paint", "무광 도장 제외", "gloss-paint-v001"),
        ):
            with self.subTest(name=name, note=note):
                hit = self.pick(note, name=name)
                self.assertEqual(hit["status"], "recommend", hit)
                self.assertEqual([m["id"] for m in hit["candidates"]], [expected])
        self.assertEqual(self.pick("매끄러운 플라스틱", name="Copper")["status"], "new")

    def test_compound_slot_names_and_optical_candidates(self):
        self.add("paint-v001")
        for name in ("LampGlass.001", "LEDLight", "전조등유리", "카메라렌즈", "헤드라이트", "Lens01", "LED2"):
            with self.subTest(name=name):
                self.assertEqual(self.pick(name=name)["status"], "skip")
        self.assertEqual(self.pick("불투명 도장")["status"], "recommend")
        self.add("lens-v001", tags=["SensorLens"])
        hit = self.pick()
        self.assertEqual([m["id"] for m in hit["candidates"]], ["paint-v001"])

    def test_same_name_cannot_confirm_a_material_absent_from_the_manifest(self):
        self.add("panel-v001", category="surface", tags=[])
        hit = self.pick("rubber")
        self.assertEqual(hit["status"], "review")
        self.assertIn("재료 확인", hit["candidates"][0]["checks"])
        self.assertEqual(self.pick("")["status"], "recommend")

    def test_finish_updates_keep_other_qualifiers_and_parse_compounds(self):
        self.add("baked-v001", tags=["소부 도장", "무광"])
        self.add("powder-v001", tags=["분체 도장", "무광"])
        for name in ("Gloss baked paint", "GlossBakedPaint"):
            with self.subTest(name=name):
                hit = self.pick("무광", name=name)
                self.assertEqual(hit["status"], "recommend", hit)
                self.assertEqual(hit["candidates"][0]["id"], "baked-v001")
        self.assertEqual(self.pick("가황고무")["status"], "new")
        self.assertEqual(self.pick("유광도장")["status"], "new")

    def test_roughness_and_metallic_thresholds_are_inclusive(self):
        self.add(rough=.31, metallic=.24)
        self.assertEqual(self.pick(roughness=.56, metallic=.56)["status"], "review")
        self.assertEqual(self.pick(roughness=.561)["status"], "new")
        self.assertEqual(self.pick(metallic=.561)["status"], "new")
        self.assertEqual(self.pick(roughness=.43, metallic=.40)["status"], "recommend")

    def test_unreadable_metadata_does_not_mean_new_materials_are_needed(self):
        self.add()
        (self.lib.root / "00000001/items/paint-v001/manifest.json").write_bytes(b"bad")
        with redirect_stderr(StringIO()):
            self.assertEqual(match.suggest([(self.slot, "paint")], self.home), {})

    def test_excluded_finish_does_not_remove_the_entire_surface(self):
        self.add("baked-v001", tags=["소부 도장"])
        self.add("powder-v001", tags=["분체 도장"])
        for note, expected in (("소부 제외 도장", "powder-v001"), ("소부도장 제외", "powder-v001"),
                               ("분체 도장 제외", "baked-v001"), ("paint, no powder coating", "baked-v001"),
                               ("no baked enamel, use paint", "powder-v001")):
            with self.subTest(note=note):
                hit = self.pick(note, name="Baked paint")
                self.assertEqual(hit["status"], "recommend", hit)
                self.assertEqual([m["id"] for m in hit["candidates"]], [expected])

    def test_english_exclusion_lists_do_not_add_materials_or_finishes(self):
        self.add("orange-v001", tags=["소부 도장"])
        self.add("worn-v001", tags=["소부 도장", "마모"])
        for note in ("baked enamel. No stripes, symbols, seams or large wear marks",
                     "baked paint without mud, rust, chipped paint, seams or wear"):
            with self.subTest(note=note):
                hit = self.pick(note)
                self.assertEqual(hit["status"], "recommend", hit)
                self.assertEqual([m["id"] for m in hit["candidates"]], ["orange-v001"])

    def test_explicit_no_wear_excludes_a_named_traction_tile(self):
        self.add("traction-v001", category="rubber", tags=["마모"])
        for note in ("고무, 마모 없음", "마모가 없는 고무", "rubber no wear", "rubber without wear"):
            with self.subTest(note=note):
                self.assertEqual(self.pick(note, name="Traction")["status"], "new")
        self.add("cured-v001", category="rubber", tags=["가황 고무"])
        for note in ("고무, 마모 없음", "rubber no wear", "no wear, use rubber"):
            with self.subTest(note=note):
                hit = self.pick(note, name="Traction")
                self.assertEqual(hit["status"], "recommend", hit)
                self.assertEqual([m["id"] for m in hit["candidates"]], ["cured-v001"])

    def test_measured_color_and_physical_limits(self):
        self.add()
        for changes in (dict(color="#0022EE"), dict(metallic=.91), dict(roughness=.83)):
            self.assertEqual(self.pick(**changes)["status"], "new")
        self.assertEqual(self.pick(roughness=.49)["status"], "review")
        self.add("deck-v001", "#66817B")
        self.assertEqual(self.pick("도장", color="#838461")["status"], "new")
        self.assertIn("색조 차이", self.pick("도장", color="#5F7E8B")["candidates"][0]["checks"])

    def test_ambiguous_same_family_and_lazy_map_verification(self):
        self.add()
        self.add("paint-v002")
        self.add("other-v001")
        self.add("unrelated-v001", "#0000FF")
        match.catalog.index(self.home, self.home / "library")
        verify = match.material_catalog.previews
        with patch.object(match.material_catalog, "previews", wraps=verify) as called, \
             patch.object(match.material_catalog, "Library", return_value=self.lib) as opened, \
             patch.object(self.lib, "_material", wraps=self.lib._material) as read:
            suggestions = match.suggest([(dict(self.slot, name=str(i)), "enamel") for i in range(7)], self.home)
            opened.assert_called_once()
            self.assertEqual(read.call_count, 4)
            self.assertEqual(called.call_count, 2)
        for result in suggestions.values():
            self.assertEqual(result["status"], "review")
            self.assertEqual([m["id"] for m in result["candidates"]], ["other-v001", "paint-v002"])

    def test_grain_seam_and_metal_subtype(self):
        self.add("brushed-v001", category="metal", tags=["니켈", "헤어라인"],
                 mapping=dict(kind="tile", seams="verified", grain="u"))
        self.assertEqual(self.pick("brushed nickel, horizontal")["status"], "recommend")
        for note in ("세로방향 니켈", "vertical nickel", "결 없는 니켈"):
            self.assertIn("결 방향 확인", self.pick(note)["candidates"][0]["checks"])
        for note in ("copper", "구리", "연마 니켈", "니켈, 가로 결 제외", "nickel without horizontal grain"):
            self.assertEqual(self.pick(note)["status"], "new")
        self.add("brushed-v002", category="metal", tags=["니켈", "헤어라인"],
                 mapping=dict(kind="tile", seams="review", grain="u"))
        hit = self.pick("니켈")
        self.assertEqual(hit["status"], "review")
        self.assertIn("반복 경계 확인", hit["candidates"][0]["checks"])

    def test_uv_only_absent_albedo_and_estimated_color(self):
        self.add("specific-v001", mapping=dict(kind="model_uv", source_sha256="0"*64, uv_name="UVMap"))
        self.add("rough-v001", base=False)
        self.assertEqual(self.pick()["status"], "new")
        self.add(measured=False)
        result = self.pick()
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["candidates"][0]["id"], "paint-v001")

    def test_worn_and_cured_rubber_with_similar_dark_swatch(self):
        self.add("road-v001", "#393939", "rubber", ["마모"], .585, 0)
        self.add("seal-v001", "#313232", "rubber", ["가황 고무"], .69, .01)
        for words, rough, expected in [("slightly worn rubber", .58, "road-v001"),
                                       ("가황 고무", .70, "seal-v001")]:
            hit = self.pick(words, color="#343536", metallic=.01, roughness=rough)
            self.assertEqual(hit["status"], "recommend")
            self.assertEqual(hit["candidates"][0]["id"], expected)

    def test_summary_is_compact_and_does_not_change_provider_packs(self):
        self.add()
        surface = dict(rgba=[.91, .15, .005, 1], mode="OPAQUE", emission=[0, 0, 0],
                       transmission=0, metallic=.25, roughness=.31)
        snapshot = dict(values={"Paint":surface}, bindings={"Shell":{"Paint":2}})
        with patch.object(match, "data_home", return_value=self.home), redirect_stdout(StringIO()) as out:
            plan.announce(dict(materials=dict(source=snapshot, passed=True)))
        self.assertIn("paint-v001", out.getvalue())
        args = SimpleNamespace(provider="local", brief=None, out=self.home / "pack",
                               job=None, blend=self.home / "part.blend", size=None)
        data = ("test", "a"*64, plan.inventory(snapshot), False)
        with patch.object(plan, "inspect_source", return_value=data), redirect_stdout(StringIO()), \
             patch.object(match, "suggest", side_effect=AssertionError("must not read library")):
            plan.run(args, None, None)
        self.assertNotIn("suggestions", (args.out / "plan.json").read_text(encoding="utf-8"))
        self.assertFalse(any((args.out / "incoming").iterdir()))

    def test_corrupt_extra_map_and_unbound_source_fall_back_to_restorable_version(self):
        self.add()
        self.add("paint-v002", extra="raw")
        self.add("paint-v003", extra="normal")
        self.assertEqual(self.pick()["candidates"][0]["id"], "paint-v003")
        for n in (3, 2):
            with self.subTest(version=n), redirect_stderr(StringIO()):
                blob, = (self.lib.root / f"{n:08d}" / "images").iterdir()
                blob.write_bytes(bytes(blob.stat().st_size))
                with self.assertRaises(ValueError):
                    self.lib.restore(f"paint-v{n:03d}", self.home / "damaged")
                hit = self.pick()
                self.assertEqual(hit["status"], "recommend", hit)
                best, = hit["candidates"]
                self.assertEqual(best["id"], f"paint-v{n-1:03d}")
                self.lib.restore(best["id"], self.home / best["id"])

    def test_corrupt_channel_and_nonfatal_sqlite_outage(self):
        self.add()
        with redirect_stderr(StringIO()):
            image = self.lib.root / "00000001/images"
            (image / sha256(JPEG).hexdigest()).write_bytes(b"bad")
            self.assertEqual(self.pick()["status"], "new")
            (image / sha256(JPEG).hexdigest()).write_bytes(JPEG)
            (image / sha256(PNG).hexdigest()).write_bytes(b"bad")
            self.assertEqual(self.pick()["status"], "new")
            with patch.object(match, "data_home", return_value=self.home), \
                 patch.object(match.catalog, "search", side_effect=sqlite3.DatabaseError("offline")):
                self.assertEqual(match.optional([(self.slot, "paint")]), {})

    def test_materials_command_brief_fresh_and_opt_out(self):
        self.add()
        brief = self.home / "brief.json"
        write(brief, {"materials":{"Panel":"도장"}})
        args = SimpleNamespace(provider=None, out=None, brief=brief, no_suggest=False)
        rows = [self.slot, dict(self.slot, name="Other")]
        def run(fresh=False):
            with patch.object(plan, "inspect_source", return_value=("item", "a"*64, rows, fresh)), \
                 patch.object(match, "data_home", return_value=self.home), redirect_stdout(StringIO()) as output:
                plan.run(args, None, None)
                return json.loads(output.getvalue())
        report = run()
        self.assertEqual(report["materials"], rows)
        self.assertEqual(list(report["suggestions"]), ["Panel"])
        self.assertEqual(report["suggestions"]["Panel"]["status"], "recommend")
        with patch.object(match, "suggest", side_effect=AssertionError("must not read library")):
            self.assertNotIn("suggestions", run(True))
            args.no_suggest = True
            self.assertNotIn("suggestions", run())
        write(brief, {"materials":{"Unknown":"도장"}}, replace=True)
        with self.assertRaises(ValueError):
            run()


if __name__ == "__main__":
    unittest.main()
