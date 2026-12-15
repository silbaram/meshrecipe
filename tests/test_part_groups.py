"""Ranking must preserve versions and verify constraints before cutting pages."""
from contextlib import closing
import sqlite3
from unittest import TestCase, mock

if __package__:
    from . import test_suggestions as fixtures
else:
    import test_suggestions as fixtures
import catalog
import part_groups
import records


def row(i, design, category="handle", *, mm=80, color="은색"):
    item = fixtures.sample(i, f"장식 {design} · {color} · {mm}mm")
    return dict(item, category=category, tags=["장식", color],
                description=f"장식용 판재. 전체 길이 {mm}mm.",
                parameters={"length_mm": dict(type="integer", min=mm, default=mm, max=mm)})


class DesignTest(TestCase):
    def test_unlabelled_names_do_not_merge(self):
        self.assertIsNone(part_groups.design(fixtures.sample(1)))
        base = row(1, "핸들")
        same = row(2, "핸들", color="청동색", mm=120)
        self.assertEqual(part_groups.design(base), part_groups.design(same))
        for change in [dict(source="another"), dict(category="hinge"), dict(id="part-v002"),
                       dict(mount={"axis": "X"}), dict(checks={"counts": {"Spoke_": 8}}),
                       dict(components=["ring"]), dict(title="6스포크 · 은색 · 80mm"),
                       dict(tags=["황동"]), dict(description="다른 단면")]:
            self.assertNotEqual(part_groups.design(base), part_groups.design(dict(same, **change)))

    def test_scoped_explicit_groups(self):
        original = dict(row(1, "제품"), design_id="panel-pull")
        same = dict(row(2, "형제", category="손잡이"), design_id="panel-pull")
        self.assertEqual(part_groups.design(original), part_groups.design(same))
        for change in (dict(source="other"), dict(category="hinge"), dict(design_id="panel")):
            self.assertNotEqual(part_groups.design(original), part_groups.design(dict(same, **change)))
        self.assertIsNone(part_groups.design(dict(original, kind="model")))

    def test_routing(self):
        for text, target in [("연속 경첩으로", "hinge"), ("ＨＩＮＧＥＳ", "hinge"),
                             ("경첩용 손잡이", None), ("스크래치", None), ("wheelchair", None),
                             ("손잡이와 래치", None), ("손잡이 없는 문", None),
                             ("손잡이를 돌려서 문을 여는 방식", None), ("바퀴처럼 생긴 기구", None),
                             ("drawer with a handle", None), ("타이어와 바퀴", "wheel"), ("플레이트", None)]:
            self.assertEqual(part_groups.infer(text), target, text)


class CategoryTest(TestCase):
    setUp = fixtures.SuggestionTest.setUp
    query = fixtures.SuggestionTest.query
    cli = fixtures.SuggestionTest.cli
    start = fixtures.SuggestionTest.start

    def prepare(self):
        self.rows.clear()
        for j in range(10):
            for k in range(10):
                self.rows.append(row(10*j+k, f"판재{j}", mm=80+k))
        self.rows.extend([row(111, "경첩 손잡이", "힌지"), row(113, "손잡이 경첩", "latch")])
        self.db = catalog.index(self.home, self.library, force=True)

    def test_cutoff_after_grouping_and_compatibility(self):
        self.prepare()
        result = self.query("장식", category="손잡이")
        self.assertEqual(len(result), 8)
        self.assertEqual(len({part_groups.design(m) for m in result}), 8)
        raw = self.cli("장식", "--category", "handle", "--variants")
        self.assertEqual([r["key"] for r in raw["candidates"]], [m["key"] for m in
                         self.query("장식", category="handle", variants=True)[:3]])
        for m in self.query("장식", category="handle", params={"length_mm": 89}):
            self.assertIn("89mm", m["title"])
        self.assertEqual(len(self.query("장식", category="handle", params={"length_mm": 89})), 8)
        self.assertFalse(self.query("장식", category="handle", params={"length_mm": 120}))
        self.assertEqual(len(catalog.search(self.home, self.library, category="손잡이", limit=None)), 100)
        self.assertEqual(len(catalog.search(self.home, self.library, category="hinge")), 1)
        self.assertEqual([m["title"] for m in self.query("장식 89 mm", category="handle")],
                         [m["title"] for m in self.query("장식", category="handle", params={"length_mm": 89})])

    def test_auto_explicit_and_no_fts(self):
        self.prepare()
        for state in (True, False):
            if not state:
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.execute("UPDATE v1 SET fts=0")
            self.assertEqual(len(self.query("힌지")), 1)
            auto = self.query("장식 경첩")
            self.assertEqual([r["category"] for r in auto], ["힌지"])
            self.assertEqual(self.cli("장식", "--category", "걸쇠")["candidates"][0]["key"], "studio:sample-113-v001")
            self.assertEqual(self.cli("장식", "--category", "미등록")["status"], "abstain")
            self.assertEqual(len(self.query("장식", category="손잡이")), 8)

    def test_category_aliases_in_phrases(self):
        self.rows[:] = [row(1, "panel", "hinge"), row(2, "pull", "handle"), row(3, "lock", "latch")]
        dbpath = catalog.index(self.home, self.library, force=True)
        for fallback in (False, True):
            if fallback:
                with closing(sqlite3.connect(dbpath)) as db, db:
                    db.execute("UPDATE v1 SET fts=0")
            for text, category in [("경첩 추천", "hinge"), ("힌지를 찾아줘", "hinge"),
                                   ("노브 추천", "handle"), ("빗장 추천", "latch")]:
                with self.subTest(text=text, fallback=fallback):
                    hits = self.query(text)
                    self.assertEqual([m["category"] for m in hits], [category])
                    self.assertEqual(hits, self.query(category))
                    self.assertEqual(hits, self.query(text, category=category))
            self.assertFalse(self.query("경첩 추천", category="latch"))

    def test_job_category_and_hidden_second_page(self):
        self.prepare()
        path, spec, _ = self.start("장식", "--part-category", "손잡이")
        self.assertEqual(spec["part_category"], "handle")
        found = spec["catalog_matches"] + records.read(path / spec["catalog_more"])
        self.assertEqual([x["key"] for x in found], [m["key"] for m in self.query("장식", category="handle")])
        self.assertEqual(len(found), 8)
