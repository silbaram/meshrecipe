"""Synthetic material search metadata, independent of registered data and Blender."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
from material_terms import match, terms


def swatch(title="Test", category="surface", tags=(), measured=None, target=None):
    return dict(title=title, category=category, tags=list(tags), mapping={"kind":"tile"},
                reference={"target_srgb":target} if target else {},
                images={"color":{"mean_srgb":measured} if measured else {}},
                maps={"base_color":"color"})


class MaterialTermsTest(unittest.TestCase):
    def test_measured_color_wins_both_hex_codes_are_searchable(self):
        row = swatch(measured="#58726F", target="#FF0000")
        words = set(terms(row).split())
        self.assertTrue({"#58726f", "#ff0000", "청록색", "teal"} <= words)
        self.assertTrue({"red", "빨강"}.isdisjoint(words))
        self.assertIn("orange", terms(swatch(target="#f56C12")).split())

    def test_surface_labels_and_grain(self):
        row = swatch("Brushed steel", "metal", measured="#C1B9AF")
        row["mapping"]["grain"] = "u"
        self.assertTrue({"헤어라인", "가로결", "horizontal", "은색", "금속"} <= set(terms(row).split()))
        row = swatch("분체 도장", "paint", tags=["마모", "청록"])
        self.assertTrue({"powder", "coating", "worn", "teal", "분체도장"} <= set(terms(row).split()))
        self.assertNotIn("metal", terms(swatch("metallurgy", "paint")).split())

    def test_dark_neutral_and_distinct_surface_types(self):
        charcoal = set(terms(swatch("차콜", "고무", measured="#313232")).split())
        self.assertTrue({"gray", "grey", "dark", "검정", "charcoal", "rubber"} <= charcoal)
        self.assertNotIn("teal", charcoal)
        light = set(terms(swatch("Ceramic", tags=["새틴"], measured="#E6D7BD")).split())
        self.assertTrue({"베이지", "satin", "세라믹"} <= light)
        self.assertNotIn("orange", light)

    def test_only_bound_channels_contribute(self):
        row = swatch(measured="#FF0000")
        row["maps"] = {"normal":"detail", "roughness":"grain"}
        row["images"].update(detail={}, grain={})
        words = set(terms(row).split())
        self.assertTrue({"거칠기", "노멀", "roughness", "normal"} <= words)
        self.assertTrue({"금속성", "기본색", "#ff0000", "red"}.isdisjoint(words))

    def test_metallic_map_does_not_imply_a_metal_substrate(self):
        row = swatch("Cured", "rubber")
        row["maps"]["metallic"] = "mask"
        words = set(terms(row).split())
        metal = ["metal", *terms(swatch(category="metal")).split()]
        for term in ("metal", "금속", "메탈"):
            self.assertFalse(match(term, words))
            self.assertTrue(match(term, metal))
        for term in ("metallic", "금속성", "메탈릭"):
            self.assertTrue(match(term, words))

    def test_compound_labels_are_searchable_as_words(self):
        aliases = set(terms(swatch("BrushedNickel", tags=["무광도장", "가황고무"])).split())
        self.assertTrue({"brushed", "nickel", "니켈", "무광", "도장", "rubber", "고무"} <= aliases)

    def test_aliases_never_come_from_raw_instructions(self):
        row = swatch("Cured", "rubber")
        baseline = terms(row)
        row.update(description="No tread pattern, silver metal, scratches or exposed steel",
                   rights={"attribution":"private-author"},
                   steps={"ai":{"requested_prompt":"orange paint", "parameters":{"seed":7315}}})
        row["mapping"]["note"] = "contains red"
        row["images"]["color"]["path"] = "archive/blue.png"
        self.assertEqual(terms(row), baseline)
        self.assertEqual(len(baseline.split()), len(set(baseline.split())))


if __name__ == "__main__":
    unittest.main()
