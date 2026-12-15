"""Search → review → verify → snapshot. Blender-specific assertions live in blender_parts.py."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
import json
import os
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import assembly
import catalog
import job
import library
import parts
import records
import sources

if __package__:
    from .test_part_schema import DOC, SOURCE
else:
    from test_part_schema import DOC, SOURCE


class CatalogPipeline(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.local = self.home / "library"
        self.repo = self.root / "store"
        self.name = DOC["id"]
        self.package = self.repo / "parts" / self.name
        self.package.mkdir(parents=True)
        (self.package / "part.py").write_text(SOURCE, encoding="utf-8")
        (self.package / "angle.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(32))
        hashes = {p.name: records.digest(p) for p in self.package.iterdir()}
        m = dict(DOC, files=hashes, preview="angle.png")
        records.write(self.package / "manifest.json", m)
        item = dict(m, path="parts/" + self.name, files=dict(hashes, **{
            "manifest.json": records.digest(self.package / "manifest.json")}))
        records.write(self.repo / "catalog.json", dict(schema=1, items=[item], files={}))
        self.source = sources.sync(self.home, "studio", self.repo)
        self.key = "studio:" + self.name
        self.recipe = {"instances": [dict(name="Test", part=self.name, params={"width": 325})]}

    def search(self, query="", **kw):
        return catalog.search(self.home, self.local, query, **kw)

    def test_aliases_filters_unicode_db_recovery_and_offline(self):
        self.assertEqual([m["key"] for m in self.search("바퀴 허브", params={"width": 300})], [self.key])
        self.assertFalse(self.search("걸쇠 바퀴"))
        self.assertFalse(self.search("wheel", params={"width": 390}))
        self.assertFalse(self.search("wheel", params={"bolts": 8.1}))
        self.assertFalse(self.search("wheel", kind="model"))
        self.assertFalse(self.search("wheel", source="other"))
        self.assertFalse((self.home / "sources" / "cache").exists())
        db = catalog.index(self.home, self.local)
        db.write_bytes(b"damaged file".ljust(2048))
        self.assertEqual(self.search("타이어")[0]["id"], self.name)
        db.unlink()
        self.repo.rename(self.root / "unavailable")
        self.assertEqual(len(self.search("wheel")), 1)
        with self.assertRaises(ValueError):
            catalog.resolve(self.home, self.local, self.key, revision="0" * 64)
        sources.unlink(self.home, "studio")
        self.assertFalse(self.search())

    def test_verified_job_seed_cannot_be_changed_before_first_execution(self):
        self.verify()
        work = self.root / "pinned"
        (work / "base").mkdir(parents=True)
        (work / "image.png").write_bytes(b"reference")
        records.write(work / "job.json", dict(references={"image.png": records.digest(work / "image.png")}))
        base = assembly.seed(self.home, work, self.recipe)
        spec = records.checked_spec(work)
        self.assertEqual(len(spec["inputs"]), 3)
        lock = records.read(base / "recipe.lock.json")
        lock["instances"][0]["params"]["width"] = 310
        records.write(base / "recipe.lock.json", lock, replace=True)
        with self.assertRaises(ValueError):
            records.checked_spec(work)

    def test_registry_controls_fetch_even_if_db_fields_are_modified(self):
        import sqlite3
        hit = self.search(self.key)[0]
        hit["files"] = {"../../rogue.py": "0" * 64}
        hit["path"] = "../../other"
        db = sqlite3.connect(catalog.index(self.home, self.local))
        with db:
            db.execute("UPDATE items SET data=?", [json.dumps(hit)])
        db.close()
        m, path = catalog.resolve(self.home, self.local, self.key)
        self.assertEqual(m["path"], "parts/" + self.name)
        self.assertEqual(m["files"]["part.py"], records.digest(path / "part.py"))

    def test_autorefresh_opt_in_time_and_failure_preserves_index(self):
        self.assertEqual(catalog.auto_refresh(self.home), [])
        catalog.configure(self.home, self.source, 24)
        with mock.patch("catalog.sources.sync", side_effect=OSError("offline")) as refresh:
            self.assertEqual(catalog.auto_refresh(self.home), [])
            refresh.assert_not_called()
            self.assertIn("offline", catalog.auto_refresh(self.home, now=1e11)[0])
        self.assertEqual(len(self.search()), 1)
        catalog.configure(self.home, self.source, 0)
        self.assertFalse(catalog.auto_refresh(self.home, now=1e11))

    def test_no_execution_and_no_silent_replacement(self):
        state = parts.intake(self.home, self.key, self.source["revision"])
        self.assertEqual(state["status"], "candidate")
        self.assertEqual(parts.propose(self.home, self.package), state)
        with mock.patch("parts.worker", side_effect=AssertionError("must not run")):
            for reviewed, sha in ((False, state["manifest"]), (True, "0" * 64)):
                with self.assertRaises(ValueError):
                    parts.certify(self.home, self.name, reviewed, sha)
            with self.assertRaises(ValueError):
                assembly.freeze(self.home, self.recipe, self.root / "unverified")
            with self.assertRaises(ValueError):
                catalog.rebuild(self.home, self.local, self.key, self.root / "out", "rev", False)
        self.assertFalse(self.search(source="verified"))
        records.write(self.package / "manifest.json", dict(DOC, title="different"), replace=True)
        with self.assertRaises(ValueError):
            parts.propose(self.home, self.package)

    def test_failed_verification_stays_out_of_results(self):
        st = parts.propose(self.home, self.package)
        with mock.patch("parts.worker", side_effect=ValueError("GLB failed")):
            with self.assertRaisesRegex(ValueError, "GLB failed"):
                parts.certify(self.home, self.name, True, st["manifest"])
        self.assertEqual(parts.state_of(parts.folder(self.home, self.name))["status"], "candidate")
        self.assertFalse(self.search(source="verified"))

    def verify(self):
        st = parts.intake(self.home, self.key, None)

        def fixture(root, rows):
            out = root / "result"
            out.mkdir(parents=True)
            (out / "angle.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(32))
            instances = [dict(name=r["name"], params=r["params"], signature="a" * 64) for r in rows]
            audit = dict(passed=True, reimport=dict(passed=True), locks=dict(passed=True),
                         blender="test", instances=instances)
            records.write(out / "audit.json", audit)
            return audit

        with mock.patch("parts.worker", side_effect=fixture) as worker:
            parts.certify(self.home, self.name, True, st["manifest"])
            self.assertEqual(worker.call_count, 2)
            self.assertEqual(len(worker.call_args.args[1]), 5)

    def test_archive_restore_tamper_and_clean_pack(self):
        self.verify()
        self.assertEqual(self.search("바퀴")[0]["source"], "verified")
        parts.transition(self.home, self.name, "archive")
        self.assertFalse(self.search(source="verified"))
        parts.transition(self.home, self.name, "restore")
        target = Path(parts.pack(self.home, self.name, self.root / "pack")["folder"])
        self.assertEqual({p.name for p in target.iterdir()}, {"part.py", "manifest.json", "angle.png"})
        self.assertNotIn("origin", records.read(target / "manifest.json"))
        (parts.folder(self.home, self.name) / "part.py").write_text("raise Exception()", encoding="utf-8")
        with self.assertRaises(ValueError):
            parts.verified(self.home, self.name)

    def test_snapshot_hashes_defaults_and_replay_guard(self):
        self.verify()
        out = self.root / "frozen"
        assembly.freeze(self.home, self.recipe, out)
        lock = records.read(out / "recipe.lock.json")
        self.assertNotIn(str(self.root), json.dumps(lock))
        self.assertEqual(lock["instances"][0]["params"], {"width": 325, "bolts": 8})
        self.assertEqual(len(assembly.snapshot(out)), 3)
        with self.assertRaises(ValueError):
            assembly.assemble(self.home, self.root / "copy", replay=out)
        with self.assertRaises(ValueError):
            assembly.freeze(self.home, {"instances": [dict(name="T", part=self.name, params={"bolts": 7.5})]},
                            self.root / "bad")
        (out / "parts" / self.name / "part.py").write_text("# edited", encoding="utf-8")
        with self.assertRaises(ValueError):
            assembly.snapshot(out)

    def test_discovery_only_proposes(self):
        work = self.root / "job"
        work.mkdir()
        model = self.root / "model-store" / "items" / "box-v001"
        records.copy(self.package / "part.py", model / "base.py")
        for f in ("part.py", "manifest.json"):
            records.copy(self.package / f, model / "parts" / self.name / f)
        with mock.patch.dict(os.environ, MESHRECIPE_HOME=str(self.home)), redirect_stdout(StringIO()):
            report = library.discover(self.root / "model-store", "box-v001", work)
        self.assertEqual(report["packages"], [dict(id=self.name, status="candidate")])
        self.assertTrue((work / "part-candidates.json").exists())
        self.assertFalse(self.search(source="verified"))

    def test_fresh_skips_search_sync_and_seed(self):
        args = SimpleNamespace(job=self.root / "job", library=self.local, route="simple", part=[], reuse=None,
                               from_code=False, reference=self.package / "angle.png", views=None, fresh=True,
                               masks=None, title="바퀴", tag=[], reason="test", family=None,
                               no_library=True, description=None)
        with mock.patch.dict(os.environ, MESHRECIPE_HOME=str(self.home)), redirect_stdout(StringIO()), \
                mock.patch("catalog.auto_refresh") as refresh, mock.patch("catalog.search") as search:
            job.start(args)
            refresh.assert_not_called()
            search.assert_not_called()
        with self.assertRaises(ValueError):
            assembly.seed(self.home, args.job, self.recipe)
        self.assertFalse((args.job / "base" / "parts").exists())

    def test_rebuild_requires_artifacts_and_leaves_failed_destination_free(self):
        target = self.root / "attempt"
        directory = self.root / "cache" / "models" / "box-v001"
        directory.mkdir(parents=True)
        (directory / "base.py").write_text("# fixture", encoding="utf8")
        driver = directory.parents[1] / "rebuild.py"
        driver.write_text("# fixture", encoding="utf8")
        rev = "a" * 40
        model = dict(kind="model", path="models/box-v001", files={"base.py": records.digest(directory / "base.py")})
        source = dict(files={"rebuild.py": records.digest(driver)}, revision=rev, repo="org/models")
        with (mock.patch("catalog.resolve", return_value=(model, directory)),
              mock.patch("sources.get_source", return_value=source),
              mock.patch("job.blender_exe", return_value="test"),
              mock.patch("job.invoke") as invoke):
            for simulate in ("missing", "broken", "changed"):
                def run(_, script, args, workdir, log):
                    if simulate == "missing":
                        return
                    result = Path(args[-1]) / args[0]
                    result.mkdir()
                    (result / "model.blend").write_bytes(b"BLENDER" + bytes(120))
                    (result / "model.glb").write_bytes(b"bad")
                    if simulate == "changed":
                        script.write_bytes(b"# changed")
                invoke.side_effect = run
                with self.assertRaises((OSError, ValueError)):
                    catalog.rebuild(self.home, self.local, "team:box-v001", target, rev, True)
                self.assertFalse(target.exists())
            self.assertEqual(invoke.call_count, 3)

    def test_switch_ref_keeps_automatic_refresh_in_sync(self):
        catalog.configure(self.home, self.source, 24)
        with (mock.patch.object(sys, "argv", ["catalog.py", "--home", str(self.home), "sync",
                                              "studio", str(self.repo), "--ref", "next"]),
              redirect_stdout(StringIO())):
            catalog.main()
        with mock.patch("sources.sync", wraps=sources.sync) as sync:
            self.assertEqual(catalog.auto_refresh(self.home, now=1e11), [])
            self.assertEqual(sync.call_args.args[3], "next")
            self.assertEqual(catalog.auto_refresh(self.home, now=1e11+30), [])
            self.assertEqual(sync.call_count, 1)

    def test_bad_preview_does_not_disable_search_or_other_packages(self):
        sources.sync(self.home, "other", self.repo)
        _, cache = catalog.resolve(self.home, self.local, self.key, preview_only=True)
        (cache / "angle.png").write_bytes(b"bad")
        with redirect_stderr(StringIO()):
            rows = self.search("wheel")
        self.assertEqual(len(rows), 2)
        self.assertFalse(next(m for m in rows if m["key"] == self.key)["preview_path"])
        with redirect_stderr(StringIO()), self.assertRaises(ValueError):
            catalog.resolve(self.home, self.local, self.key, preview_only=True)
        _, path = catalog.resolve(self.home, self.local, "other:" + self.name, preview_only=True)
        self.assertEqual(records.digest(path / "angle.png"), records.digest(self.package / "angle.png"))

    def test_corrupt_registry_does_not_remove_valid_source_hits(self):
        sources.sync(self.home, "other", self.repo)
        (self.home / "sources" / "other.json").write_text("{}", encoding="utf8")
        with redirect_stderr(StringIO()) as warnings:
            self.assertEqual([m["key"] for m in self.search("wheel")], [self.key])
        self.assertIn("other", warnings.getvalue())
        with self.assertRaises((OSError, ValueError)):
            catalog.resolve(self.home, self.local, "other:" + self.name)

    def test_failed_seed_can_be_retried(self):
        self.verify()
        work = self.root / "retry"
        (work / "base").mkdir(parents=True)
        (work / "image.png").write_bytes(b"reference")
        records.write(work / "job.json", dict(references={"image.png": records.digest(work / "image.png")}))
        def fail(path, *args, **kwargs):
            if path.name == "job.json":
                raise OSError("write error")
            return records.write(path, *args, **kwargs)
        with mock.patch("assembly.write", side_effect=fail), self.assertRaises(OSError):
            assembly.seed(self.home, work, self.recipe)
        self.assertFalse(list((work / "base").iterdir()))
        assembly.seed(self.home, work, self.recipe)
        self.assertEqual(len(records.checked_spec(work)["inputs"]), 3)

    def test_same_part_freezes_once_and_rejects_unlisted_package(self):
        self.verify()
        out = self.root / "frozen"
        rows = self.recipe["instances"]
        with mock.patch("parts.state_of", wraps=parts.state_of) as state:
            assembly.freeze(self.home, {"instances": [*rows, dict(rows[0], name="Right")]}, out)
            self.assertEqual(state.call_count, 1)
        extra = out / "parts" / "other-v001"
        records.copy(self.package / "part.py", extra / "part.py")
        records.write(extra / "manifest.json", dict(DOC, id=extra.name))
        with self.assertRaises(ValueError):
            assembly.snapshot(out)

    def test_damaged_fts_table_is_rebuilt_on_query(self):
        import sqlite3
        db = sqlite3.connect(catalog.index(self.home, self.local))
        try:
            if not db.execute("SELECT fts FROM v1").fetchone()[0]:
                self.skipTest("FTS5 not installed")
            with db:
                db.execute("DROP TABLE terms")
        finally:
            db.close()
        self.assertEqual(self.search("바퀴")[0]["key"], self.key)

    def test_refresh_continues_after_a_source_is_unavailable(self):
        import shutil
        offline = self.root / "offline"
        shutil.copytree(self.repo, offline)
        old = sources.sync(self.home, "first", offline)
        offline.rename(self.root / "disconnected")
        doc = records.read(self.repo / "catalog.json")
        doc["items"][0]["title"] = "Updated"
        records.write(self.repo / "catalog.json", doc, replace=True)
        with mock.patch.object(sys, "argv", ["catalog.py", "--home", str(self.home), "refresh"]):
            with self.assertRaisesRegex(ValueError, "first"):
                catalog.main()
        self.assertEqual(sources.get_source(self.home, "first"), old)
        self.assertEqual(sources.get_source(self.home, "studio")["items"][0]["title"], "Updated")

    def test_model_hits_do_not_hide_part_hints_at_job_start(self):
        # Local models already have their own list in job.json. Exclude them before truncation.
        models = [dict(id=f"wheel{i}-v001", title="Wheel", tags=["wheel"], parts=["hub"],
                       description="Test", hashes={"model.blend": "a"*64, "angle.png": "b"*64})
                  for i in range(12)]
        args = SimpleNamespace(job=self.root / "job", library=self.local, route="simple", part=[], reuse=None,
                               from_code=False, reference=self.package / "angle.png", views=None, fresh=False,
                               masks=None, title="wheel", tag=[], reason="wheel", family="wheel",
                               no_library=True, description=None)
        with (mock.patch.dict(os.environ, MESHRECIPE_HOME=str(self.home)), redirect_stdout(StringIO()),
              mock.patch("library.search", return_value=[]), mock.patch("library.entries", return_value=models)):
            job.start(args)
        hits = records.read(args.job / "job.json")["catalog_matches"]
        self.assertEqual([m["key"] for m in hits], [self.key])
