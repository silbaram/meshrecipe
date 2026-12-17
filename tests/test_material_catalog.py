"""Offline integration tests for SQLite and pinned local material previews."""
from contextlib import closing, redirect_stderr, redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from .test_material_format import BINDING, DOC, JPEG, PNG
else:
    from test_material_format import BINDING, DOC, JPEG, PNG

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import catalog
import material_catalog
from material_library import Library
from records import digest, write


class MaterialCatalogTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.models = self.home / "library"
        self.store = Library(self.home)
        self.bundle = self.home / "입력"
        self.doc = deepcopy(DOC)
        self.doc["reference"] = {"target_srgb": "#F56C12"}
        self.doc["images"]["base"]["mean_srgb"] = "#EC6817"
        self.doc["images"]["rough"].update(path="rough.jpg", bytes=len(JPEG), sha256=sha256(JPEG).hexdigest())
        self.doc["steps"]["origin"].update(requested_prompt="privateprompt", parameters={"key":"secretvalue"})
        self.folder = self.bundle / "materials" / self.doc["id"]
        (self.folder / "src").mkdir(parents=True)
        (self.folder / "src/base.png").write_bytes(PNG)
        (self.folder / "rough.jpg").write_bytes(JPEG)
        self.manifest = self.folder / "manifest.json"
        write(self.manifest, self.doc)
        self.key = "material/" + self.doc["id"]

    def bind(self, *models):
        (self.bundle / "bindings").mkdir()
        for i, model in enumerate(models or ["Rover-99"]):
            binding = deepcopy(BINDING)
            binding["model"] = model
            binding["slots"]["06 • Paint"]["manifest_sha256"] = digest(self.manifest)
            write(self.bundle / f"bindings/test{i}.json", binding)
        self.store.register(self.bundle)

    def revise(self):
        restored = self.home / "work" / self.doc["id"]
        self.store.restore(self.doc["id"], restored)
        write(restored / "manifest.json", self.doc, replace=True)
        self.store.register(restored, revise=True)

    def search(self, query="", **kw):
        return catalog.search(self.home, self.models, query, kind="material", **kw)

    def test_registration_binding_and_new_revision_invalidate_cache(self):
        self.assertFalse(self.search())
        self.store.register(self.folder)
        self.assertFalse(self.search("Rover-99"))
        self.bind()
        self.assertEqual(self.search("Rover-99")[0]["models"], ["Rover-99"])
        self.doc["tags"].append("newfinish")
        self.revise()
        fresh, old = self.search("paint")
        self.assertEqual([fresh["id"], old["id"]], ["paint-v002", "paint-v001"])
        self.assertEqual(self.search("newfinish")[0]["id"], "paint-v002")
        self.assertEqual(fresh["models"], [])
        self.assertEqual(self.search("Rover-99")[0]["key"], self.key)
        self.assertEqual(self.search(self.key), self.search(key=self.key))
        self.assertEqual(self.search(self.key), self.search("  MATERIAL/PAINT-V001  "))
        self.assertEqual(self.search(self.key)[0]["revision"], old["revision"])
        self.assertEqual(fresh["previews"], old["previews"])  # Shared blobs live in the earlier batch.
        self.assertEqual(Path(fresh["previews"]["roughness"]).read_bytes(), JPEG)

    def test_model_codes_and_word_boundaries_with_and_without_fts(self):
        self.doc.update(title="Cured rubber", category="rubber", tags=["고경도가황고무", "01", "12"])
        write(self.manifest, self.doc, replace=True)
        self.bind("Rover-99", "VEGA-06-v001", "Demo DRILL-07-v003 test")
        self.doc.update(title="Red rubber", tags=[])
        self.revise()
        db = catalog.index(self.home, self.models)
        for fallback in (False, True):
            if fallback:
                with closing(sqlite3.connect(db)) as conn, conn:
                    conn.execute("UPDATE v1 SET fts=0")
            for query in ("VEGA-01", "VEGA-06-v002", "Rover-01", "Rover-12", "Rover-9", "Rover-06",
                          "DRILL-07-v001", "DRILL-06"):
                with self.subTest(query=query, fallback=fallback):
                    self.assertFalse(self.search(query, previews=False))
            for query in ("Rover", "rov", "ROVER-99", "VEGA-06", "vega-06-v001", "VEGA-06 rubber",
                          "가황", "가황고무", "cured rub", "paint-v001", "DRILL-07", "Demo DRILL-07-v003 test"):
                with self.subTest(query=query, fallback=fallback):
                    self.assertEqual([m["key"] for m in self.search(query, previews=False)], [self.key])
            for query in ("red rubber", "red", "paint-v002"):
                with self.subTest(query=query, fallback=fallback):
                    self.assertEqual([m["id"] for m in self.search(query, previews=False)], ["paint-v002"])

    def test_cached_model_names_cannot_create_bindings(self):
        self.bind()
        original, = self.search()
        fake = dict(original, models=["Rover-12"])
        with self.assertRaises(ValueError):
            material_catalog.previews(self.store, fake)
        db = catalog.index(self.home, self.models)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE items SET data=?,body=body||' rover-12'", (json.dumps(fake),))
        for previews in (True, False):
            self.assertFalse(self.search("Rover-12", previews=previews))
            for query in ("", self.key, "Rover-99"):
                row, = self.search(query, previews=previews)
                self.assertEqual(row["models"], ["Rover-99"])
                if not previews:
                    self.assertTrue({"previews", "preview_path"}.isdisjoint(row))

    def test_shared_map_success_and_failure_verified_once_per_query(self):
        self.bind()
        for i in range(1, 5):
            self.doc["id"] = f"paint-v{i:03d}"
            self.doc["tags"].append(f"revision-{i}")
            self.revise()
        with patch.object(material_catalog, "validate_image", wraps=material_catalog.validate_image) as verify:
            rows = self.search()
            self.assertEqual(len(rows), 5)
            self.assertTrue(all(m["previews"] == rows[0]["previews"] for m in rows))
            self.assertEqual(verify.call_count, 2)
            Path(rows[0]["previews"]["roughness"]).write_bytes(bytes(len(JPEG)))
            with redirect_stderr(StringIO()):
                rows = self.search()
            self.assertEqual(verify.call_count, 4)
            self.assertEqual(len(rows), 5)
            for row in rows:
                self.assertEqual(set(row["previews"]), {"base_color"})

    def test_search_uses_only_registered_public_fields_and_the_requested_key(self):
        self.bind()
        original, = self.search()
        self.doc["title"] = "Later paint"
        self.revise()
        other, = self.search("paint-v002")
        db = catalog.index(self.home, self.models)
        for modified in (dict(original, mean_srgb="#AABBCC", distribution="permitted", mapping=None,
                              steps={"origin":{"requested_prompt":"privateprompt"}}), other):
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("UPDATE items SET data=? WHERE key=?", (json.dumps(modified), self.key))
            with redirect_stderr(StringIO()):
                row, = self.search(self.key)
            for field in ("key", "title", "distribution", "mean_srgb", "mapping"):
                self.assertEqual(row[field], original[field])
            self.assertNotIn("steps", row)
            if modified is other:
                self.assertFalse(row["previews"])
                self.assertFalse(row["models"])
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE items SET data=?,source='studio',category='metal' WHERE key=?",
                         (json.dumps(original), self.key))
        self.assertFalse(self.search(source="studio"))
        self.assertFalse(self.search(category="metal"))

    def test_manifest_corruption_with_preserved_timestamp_is_not_a_live_match(self):
        self.bind()
        self.assertTrue(self.search())
        manifest = self.store.root / "00000001/items/paint-v001/manifest.json"
        stat = manifest.stat()
        manifest.write_bytes(b" " * stat.st_size)
        os.utime(manifest, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with redirect_stderr(StringIO()):
            self.assertFalse(self.search("paint", previews=False))

    def test_full_checks_raw_inputs_and_map_identity(self):
        self.doc["maps"] = {"roughness": "rough"}
        self.doc["images"]["base"]["encoding"] = "raw"
        write(self.manifest, self.doc, replace=True)
        self.store.register(self.folder)
        row, = self.search()
        cache = {}
        self.assertEqual(material_catalog.previews(self.store, row, full=True, cache=cache), row["previews"])
        info = self.doc["images"]["base"]
        for changes in (dict(path="wrong.jpg"), dict(size=[1, 2]), dict(bytes=len(PNG) + 1)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                material_catalog._image(self.store, dict(info, **changes), cache)
        self.store._blob(info).unlink()
        self.assertEqual(material_catalog.previews(self.store, row), row["previews"])
        with self.assertRaises(ValueError):
            material_catalog.previews(self.store, row, full=True)

    def test_cli_aliases_category_privacy_and_rebuild(self):
        self.bind()
        for query in ("#EC6817", "#f56c12", "주황색 도장", "거칠기", "albedo", self.key):
            with self.subTest(query=query):
                self.assertEqual([m["key"] for m in self.search(query, category="Enamel")], [self.key])
        self.assertFalse(self.search(category="rubber"))
        self.assertFalse(catalog.search(self.home, self.models, category="enamel"))
        output = StringIO()
        with patch.object(sys, "argv", ["catalog.py", "--home", str(self.home), "search",
                                       "Rover-99", "--kind", "material"]), redirect_stdout(output):
            catalog.main()
        row, = json.loads(output.getvalue())
        self.assertEqual(row["key"], self.key)
        self.assertEqual(row["mean_srgb"], "#EC6817")
        db = catalog.index(self.home, self.models)
        for secret in ("privateprompt", "secretvalue", "rough.jpg"):
            self.assertNotIn(secret.encode(), db.read_bytes())
            self.assertNotIn(secret, output.getvalue())
        db.write_bytes(b"broken disposable cache")
        self.assertEqual(self.search(self.key)[0]["revision"], digest(self.manifest))

    def test_corrupt_or_missing_map_does_not_hide_remaining_channels(self):
        self.bind()
        row, = self.search()
        base = Path(row["previews"]["base_color"])
        base.write_bytes(bytes(len(PNG)))
        with redirect_stderr(StringIO()):
            damaged, = self.search()
            self.assertEqual(set(damaged["previews"]), {"roughness"})
            self.assertNotEqual(damaged["preview_path"], str(base))
            Path(row["previews"]["roughness"]).unlink()
            missing, = self.search()
            self.assertFalse(missing["previews"])
            self.assertIsNone(missing["preview_path"])

    def test_single_roughness_map_without_albedo(self):
        self.doc["maps"] = {"roughness": "rough"}
        write(self.manifest, self.doc, replace=True)
        self.store.register(self.folder)
        row, = self.search("roughness")
        self.assertEqual(set(row["previews"]), {"roughness"})
        self.assertEqual(row["preview_path"], row["previews"]["roughness"])
        self.assertIsNone(row["mean_srgb"])
        self.assertFalse(self.search("albedo"))

    def test_matching_model_id_does_not_shadow_material(self):
        self.bind()
        model = dict(id="paint-v001", title="Paint", tags=[], parts=[], description="",
                     hashes={"model.blend": "f"*64, "angle.png": "a"*64})
        with patch.object(catalog.library, "entries", return_value=[model]):
            rows = catalog.search(self.home, self.models, "paint")
        self.assertEqual({r["key"] for r in rows}, {"local:paint-v001", self.key})
        self.assertEqual(catalog.search(self.home, self.models, self.key)[0]["kind"], "material")
        self.assertEqual(catalog.search(self.home, self.models, "local:paint-v001")[0]["kind"], "model")

    def test_untrusted_preview_paths_or_revision_in_cache(self):
        self.bind()
        original, = self.search()
        db = catalog.index(self.home, self.models)
        fake = self.home / "unrelated.png"
        fake.write_bytes(PNG)
        for stale in (False, True):
            with closing(sqlite3.connect(db)) as conn, conn:
                data = json.loads(conn.execute("SELECT data FROM items WHERE key=?", (self.key,)).fetchone()[0])
                data.update(preview_path=str(fake), previews={"base_color":str(fake)})
                if stale:
                    data["revision"] = "0"*64
                conn.execute("UPDATE items SET data=? WHERE key=?", (json.dumps(data), self.key))
            with redirect_stderr(StringIO()):
                row, = self.search(self.key)
            self.assertEqual(row["previews"], {} if stale else original["previews"])
            self.assertEqual(row["preview_path"], None if stale else original["preview_path"])
            self.assertEqual(row["models"], [] if stale else original["models"])

    def test_materials_are_never_geometry_candidates_or_remote_packages(self):
        self.bind()
        db = catalog.index(self.home, self.models)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE v1 SET fts=0")
            conn.execute("UPDATE items SET hints='paint enamel' WHERE key=?", (self.key,))
        self.assertEqual(self.search("paint")[0]["key"], self.key)
        self.assertFalse(catalog.suggest(self.home, self.models, "paint enamel", kind=None))
        with patch.object(catalog.sources, "fetch") as fetch:
            with self.assertRaises(ValueError):
                catalog.resolve(self.home, self.models, self.key, preview_only=True)
            fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
