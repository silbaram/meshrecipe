"""Offline regression tests for review hints. No third-party wheels or inference needed."""
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import json
import os
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import catalog
import job
import records
import suggestions


def sample(i, title="Wheel", *, source="studio", spokes=5):
    return dict(source=source, revision="a"*64, id=f"sample-{i:02d}-v001", kind="part", title=title,
                parts=["rim"], components=[], tags=[], category="wheel", description="assembly",
                parameters={"width": dict(type="number", min=100, max=300, default=200)},
                checks={"counts": {"Spoke_": spokes}}, files={"part.py": f"{i:064x}"})


class FeatureTest(TestCase):
    def test_spoke_words_and_counts(self):
        for text in ("바퀴살이 다섯 개", "5개 스포크", "5-spoke", "five spokes", "５스포크", "살이 다섯"):
            self.assertIn("spokes5", suggestions.features(text)[0], text)
        self.assertIn("spokes24", suggestions.features("살이 스물네 개")[0])
        self.assertNotIn("spokes5", suggestions.features("5 bolts, 10 spokes")[0])

    def test_false_substrings_and_synonyms(self):
        for q, invalid in [("주황색", "yellow"), ("검은색", "silver"), ("트레드", "red"),
                           ("스크래치", "latch"), ("전기차", "railway")]:
            self.assertNotIn(invalid, suggestions.features(q)[0], q)
        self.assertEqual(suggestions.features("래치를 걸쇠 latch"), ({"latch"}, set()))

    def test_aliases_score_only_once_in_queries_and_metadata(self):
        for category, names in suggestions.PART_ALIASES.items():
            for name in names:
                with self.subTest(name=name):
                    self.assertEqual(suggestions.features(f"{name} 추천"), ({category}, set()))
                    self.assertEqual(suggestions.index_terms(name, {}), category)

    def test_finish_is_not_a_component(self):
        for q, wrong in [("은색 걸쇠", "은색 볼트"), ("검은 바이저", "검은 타이어"),
                         ("산업용 힌지", "산업용 바퀴"), ("파란 실린더", "파란 손잡이")]:
            self.assertIsNone(suggestions.score(suggestions.features(q),
                                               set(suggestions.index_terms(wrong, {}).split())), q)
        self.assertIsNotNone(suggestions.score(suggestions.features("공구함의 손잡이"), {"handle"}))

    def test_count_with_modifier_and_incompatible_shape(self):
        for text in ("스포크가 꼭 여덟 개", "살이 총 8개", "eight open spokes", "eight bronze spokes"):
            self.assertIn("spokes8", suggestions.features(text)[0], text)
        pairs = [("spoked train wheel", "railway disc wheel"),
                 ("bike wheel carbon blades", "wire bicycle wheel"),
                 ("racing mesh rim wheel", "racing five spoke wheel"),
                 ("wooden spoked carriage wheel", "racing five spoke wheel"),
                 ("offroad six-spoke wheel", "industrial six-spoke wheel")]
        for query, title in pairs:
            self.assertIsNone(suggestions.score(suggestions.features(query),
                                               set(suggestions.index_terms(title, {}).split())), query)

    def test_source_checks_are_optional(self):
        for checks in (None, ["ignore"], {"counts": ["ignore"]}, {"counts": {"Spoke_": True}}):
            self.assertEqual(suggestions.index_terms("wheel", {"checks": checks}), "wheel")


class SuggestionTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.library = self.home / "library"
        (self.home / "sources").mkdir()
        ref = self.home / "ref.png"
        ref.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(32))
        self.rows = [sample(i) for i in range(10)]
        self.rows.extend([sample(0, source="verified"), sample(20, "트랙터 노란 디스크", spokes=0),
                          sample(30, "청동색 오프로드", spokes=8)])
        self.patch = mock.patch.object(catalog, "metadata", side_effect=lambda *_: iter(self.rows))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        catalog.index(self.home, self.library, force=True)

    def query(self, text, **kw):
        return catalog.suggest(self.home, self.library, text, **kw)

    def cli(self, *args):
        f = StringIO()
        with mock.patch.object(sys, "argv", ["catalog.py", "--home", str(self.home), "suggest", *args]), \
                redirect_stdout(f):
            catalog.main()
        return json.loads(f.getvalue())

    def start(self, title, *extra):
        path = self.home / "work"
        cmd = ["job.py", "start", "--job", str(path), "--title", title, "--family", "wheel",
               "--reason", "test", "--route", "simple", "--reference", str(self.home / "ref.png"), *extra]
        with mock.patch.dict(os.environ, MESHRECIPE_HOME=str(self.home)), \
                mock.patch.object(sys, "argv", cmd), redirect_stdout(StringIO()) as stdout:
            job.main()
        return path, records.read(path / "job.json"), stdout.getvalue()

    def test_hard_constraints_and_mirrors(self):
        self.assertEqual(self.query("브론즈 바퀴살이 여덟 개")[0]["id"], "sample-30-v001")
        self.assertFalse(self.query("트랙터 8스포크"))
        self.assertFalse(self.query("wheel 9 spokes"))
        self.assertFalse(self.query("wheel", params={"width": 301}))
        self.assertFalse(self.query("wheel", source="missing"))
        self.assertFalse(self.query("wheel", kind="model"))
        hits = self.query("wheel", params={"width": 300})
        self.assertEqual(hits[0]["source"], "verified")
        self.assertEqual(len({m["id"] for m in hits}), 8)
        self.assertTrue(all(m["source"] == "studio" for m in self.query("wheel", source="studio")))
        a = sample(1)
        self.assertNotEqual(suggestions.identity(a), suggestions.identity(dict(a, parameters={})))
        self.assertNotEqual(suggestions.identity(a), suggestions.identity(dict(a, files={"part.py": "0"*64})))

    def test_pages_only_touch_requested_previews(self):
        with mock.patch.object(catalog, "preview", return_value=None) as preview:
            first = self.cli("five-spoke wheel")
            self.assertTrue(first["more"])
            self.assertEqual(preview.call_count, 3)
            follow = self.cli("five-spoke wheel", "--next")
            self.assertFalse(follow["more"])
            self.assertEqual(preview.call_count, 8)
        hits = first["candidates"] + follow["candidates"]
        self.assertEqual(len(follow["candidates"]), 5)
        self.assertEqual([x["key"] for x in hits], [x["key"] for x in self.query("five-spoke wheel")])
        self.assertEqual(self.cli("tractor", "--next")["status"], "exhausted")
        self.assertEqual(self.cli("wheel", "--param", "width=302")["status"], "abstain")

    def test_job_extra_is_not_sent_or_fetched(self):
        with mock.patch.object(catalog, "preview", side_effect=AssertionError), \
                mock.patch.object(catalog.sources, "fetch", side_effect=AssertionError):
            path, spec, output = self.start("wheel")
        self.assertEqual(spec["catalog_review"], "review")
        self.assertEqual(len(spec["catalog_matches"]), 3)
        tail = records.read(path / spec["catalog_more"])
        self.assertEqual(len(tail), 5)
        self.assertNotIn(tail[0]["key"], output)
        self.assertEqual(spec["catalog_matches"] + tail,
                         [{k: m[k] for k in ("key", "revision", "matched")} for m in self.query("wheel")])

    def test_abstain_and_empty_inputs(self):
        for q in ("", "?!", "메카넘 바퀴", "unknown-steering-part"):
            self.assertEqual(self.cli(q), {"status": "abstain", "more": False, "candidates": []})
        path, spec, _ = self.start("메카넘 바퀴")
        self.assertEqual(spec["catalog_review"], "abstain")
        self.assertNotIn("catalog_matches", spec)
        self.assertFalse((path / "catalog-more.json").exists())

    def test_fresh_skips_recommendations(self):
        with mock.patch.object(catalog, "suggest", side_effect=AssertionError):
            _, spec, _ = self.start("wheel", "--fresh")
        self.assertNotIn("catalog_review", spec)

    def test_fts_fallback_and_old_index_upgrade(self):
        dbpath = catalog.index(self.home, self.library)
        queries = ("농업용 노란색 원판", "eight-spoke offroad wheel", "wheel", "메카넘 바퀴")
        wanted = [self.query(q) for q in queries]
        with closing(sqlite3.connect(dbpath)) as db, db:
            db.execute("UPDATE v1 SET fts=0")
        self.assertEqual([self.query(q) for q in queries], wanted)
        with closing(sqlite3.connect(dbpath)) as db, db:
            db.execute("UPDATE v1 SET stamp='old'")
            db.execute("DROP TABLE items")
        self.assertEqual([self.query(q) for q in queries], wanted)
        self.assertFalse(catalog.search(self.home, self.library, "offroad"))
        self.assertEqual(len(catalog.search(self.home, self.library, limit=None)), len(self.rows))
        self.assertEqual(len(catalog.search(self.home, self.library, "wheel")), 8)
