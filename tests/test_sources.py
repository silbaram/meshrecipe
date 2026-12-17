"""Offline coverage for read-only catalogs. No account, Git command or Blender required."""
import copy
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "meshrecipe" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import catalog
import sources


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(data, bytes):
        data = json.dumps(data, ensure_ascii=False).encode("utf-8")
    path.write_bytes(data)
    return sha256(data).hexdigest()


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "사용자"
        self.repo = self.base / "로컬 미러"
        self.key = "box-v001"
        self.alias = "demo"
        self.marker = self.base / "unexpected-execution"
        script = f"from pathlib import Path\nPath({str(self.marker)!r}).touch()\n".encode()
        self.catalog = dict(schema=1, files={"rebuild.py": write(self.repo / "rebuild.py", script)}, items=[])
        for name, kind in ((self.key, "model"), ("wheel-v001", "part")):
            path = f"{kind}s/{name}"
            root = self.repo / path
            files = {"angle.png": write(root / "angle.png", b"\x89PNG\r\n\x1a\n")}
            if kind == "model":
                for rel in ("base.py", "refine.py", "reuse/latches.py"):
                    files[rel] = write(root / rel, script)
                files["reuse/parts.json"] = write(root / "reuse/parts.json", ["Lever"])
            else:
                files["part.py"] = write(root / "part.py", script)
            item = dict(schema=1, id=name, kind=kind, title=name, category="tool", tags=["부품"],
                        description="샘플", parts=["Lever"], files=files, preview="angle.png")
            if kind == "part":
                item.update(parameters={}, mount={}, components=["rim"])
            files["manifest.json"] = write(root / "manifest.json", item)
            self.catalog["items"].append(dict(item, path=path))
        self.input = self.repo / "catalog.json"
        self.revision = write(self.input, self.catalog)
        self.folder = self.repo / self.catalog["items"][0]["path"]

    def sync(self):
        return sources.sync(self.home, self.alias, self.repo)

    def fetch(self, **kw):
        return sources.fetch(self.home, self.alias, self.key, **kw)

    def test_multiple_sources_preview_upgrade_offline_and_unlink(self):
        self.assertEqual(sources.list_sources(self.home), [])
        self.assertFalse(self.home.exists())
        record = self.sync()
        self.assertEqual(record["revision"], self.revision)
        self.assertEqual(self.sync(), record)
        second = sources.sync(self.home, "another", str(self.repo))
        self.assertEqual(sources.list_sources(self.home), [second, record])
        self.assertEqual(list(self.home.rglob("*.py")), [])
        target = self.fetch(preview_only=True)
        self.assertEqual([p.name for p in target.iterdir()], ["angle.png"])
        self.assertFalse((target.parents[1] / "rebuild.py").exists())
        self.assertEqual(target, self.fetch(revision=self.revision))
        self.assertTrue((target.parents[1] / "rebuild.py").is_file())
        self.assertTrue((target / "reuse/latches.py").is_file())
        self.assertFalse((target.parents[1] / "parts").exists())
        part = sources.fetch(self.home, self.alias, "wheel-v001")
        self.assertTrue((part / "part.py").is_file())
        self.repo.rename(self.base / "now-offline")
        self.assertEqual(target, self.fetch())
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(sources.get_source(self.home, self.alias), record)
        sources.unlink(self.home, self.alias)
        self.assertEqual(sources.list_sources(self.home), [second])
        self.assertTrue((target / "base.py").is_file())
        with self.assertRaises(FileNotFoundError):
            self.fetch()
        self.assertFalse(self.marker.exists())

    def test_failed_refresh_respects_interval_and_keeps_snapshot(self):
        original = self.sync()
        with patch("catalog.time.time", return_value=0):
            catalog.configure(self.home, original, 24)
        day = 24 * 3600
        with patch("sources.sync", side_effect=OSError("offline")) as sync:
            self.assertEqual(catalog.auto_refresh(self.home, now=day - 1), [])
            sync.assert_not_called()
            self.assertIn("offline", catalog.auto_refresh(self.home, now=day)[0])
            self.assertEqual(catalog.auto_refresh(self.home, now=day + 1), [])
            self.assertEqual(catalog.auto_refresh(self.home, now=2 * day - 1), [])
            sync.assert_called_once()
        self.assertEqual(sources.get_source(self.home, self.alias), original)
        updated = write(self.input, dict(self.catalog, items=[]))
        self.assertEqual(catalog.auto_refresh(self.home, now=2 * day), [])
        self.assertEqual(sources.get_source(self.home, self.alias)["revision"], updated)

    def test_revision_change_and_cache_tampering(self):
        self.sync()
        old = self.fetch()
        write(self.input, json.dumps(self.catalog, indent=4).encode())
        self.assertNotEqual(self.sync()["revision"], self.revision)
        with self.assertRaises(ValueError):
            self.fetch(revision=self.revision)
        new = self.fetch()
        self.assertNotEqual(old, new)
        (new / "reuse/latches.py").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.fetch()
        self.assertNotEqual((old / "reuse/latches.py").read_bytes(), b"changed")
        with self.assertRaises(ValueError):
            sources.fetch(self.home, self.alias, "../not-a-model")

    def test_failed_download_does_not_publish_partial_package(self):
        self.sync()
        (self.folder / "reuse/latches.py").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.fetch()
        self.assertEqual(list(self.home.rglob("*.py")), [])
        self.assertEqual(list(self.home.rglob("*.png")), [])
        self.assertFalse(self.marker.exists())

    def test_content_must_match_manifest_and_preview_signature(self):
        files = self.catalog["items"][0]["files"]
        files["manifest.json"] = write(self.folder / "manifest.json", {"id": "wrong"})
        write(self.input, self.catalog)
        self.sync()
        with self.assertRaisesRegex(ValueError, "manifest.json"):
            self.fetch()
        files["angle.png"] = write(self.folder / "angle.png", b"not PNG")
        write(self.input, self.catalog)
        self.sync()
        with self.assertRaisesRegex(ValueError, "PNG"):
            self.fetch(preview_only=True)
        self.assertFalse(self.marker.exists())

    def test_strict_names_and_immutable_alias(self):
        self.sync()
        for alias in ("local", "verified", "../x", "CON", "a\\b", "bad.name", "0:/", "bad:"):
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                sources.sync(self.home, alias, self.repo)
        for repo in ("https://github.com/demo/repo", "git@github.com:owner/repo", "relative", "owner/.."):
            with self.subTest(repo=repo), self.assertRaises(ValueError):
                sources.sync(self.home, "test", repo)
        with self.assertRaises(ValueError):
            sources.sync(self.home, self.alias, "another/repo")
        with self.assertRaises(ValueError):
            sources.sync(self.home, self.alias, self.repo, "../main")
        registry = self.home / "sources" / "demo.json"
        data = json.loads(registry.read_bytes())
        data["repo"] = "other/repo"
        write(registry, data)
        with self.assertRaises(ValueError):
            self.fetch()

    def test_invalid_catalog_keeps_prior_record(self):
        previous = self.sync()
        for name in ("../other.py", r"..\other.py", "/abs.py", "c:bad.py", "CON.py", "module./foo.py",
                     "model.blend", "Base.py", "base.py/evil.py", "deep//file.py"):
            data = copy.deepcopy(self.catalog)
            data["items"][0]["files"][name] = "a" * 64
            write(self.input, data)
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.sync()
        for data in (b'{"schema":1,"schema":1,"items":[]}', b"[]", b"null", b'{"schema":1,"items":[NaN]}',
                     dict(self.catalog, schema=True), dict(self.catalog, items=self.catalog["items"] * 2),
                     dict(self.catalog, files={"../rebuild.py": "a" * 64})):
            write(self.input, data)
            with self.assertRaises(ValueError):
                self.sync()
        self.assertEqual(sources.get_source(self.home, self.alias), previous)

    def test_limits(self):
        with patch.object(sources, "CATALOG_LIMIT", 10), self.assertRaises(ValueError):
            self.sync()
        self.sync()
        with patch.object(sources, "PACKAGE_LIMIT", 50), self.assertRaises(ValueError):
            self.fetch()
        self.assertFalse(self.marker.exists())

    def test_malformed_items_do_not_replace_good_catalog(self):
        previous = self.sync()
        key = "wheel-v" + "1" * 255
        integer = dict(type="integer", min=1, default=2, max=3)
        for change in (dict(schema=True), dict(schema=2), dict(title="  "),
                       dict(id=key, path="parts/" + key),
                       dict(parameters={"teeth": {"type": "integer"}}),
                       dict(parameters={"teeth": dict(integer, default=2.5)}),
                       dict(parameters={"teeth": dict(integer, type="unknown")})):
            data = copy.deepcopy(self.catalog)
            data["items"][1].update(change)
            write(self.input, data)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.sync()
        self.assertEqual(sources.get_source(self.home, self.alias), previous)

    def test_manifest_cannot_substitute_boolean_for_schema_version(self):
        path = self.folder / "manifest.json"
        data = json.loads(path.read_bytes())
        data["schema"] = True
        self.catalog["items"][0]["files"]["manifest.json"] = write(path, data)
        write(self.input, self.catalog)
        self.sync()
        with self.assertRaisesRegex(ValueError, "manifest.json"):
            self.fetch()
        self.assertFalse((self.home / "sources/cache").exists())

    def test_part_fetch_is_independent_of_model_rebuilder(self):
        def read(revision, name, limit):
            if name == "rebuild.py":
                raise OSError("model scripts unavailable")
            return (self.repo / name).read_bytes()

        with patch.object(sources._GitHub, "head", return_value="a" * 40), \
                patch.object(sources._GitHub, "read", side_effect=read) as get:
            sources.sync(self.home, self.alias, "org/recipes")
            part = sources.fetch(self.home, self.alias, "wheel-v001")
            self.assertTrue((part / "part.py").is_file())
            self.assertFalse((part.parents[1] / "rebuild.py").exists())
            get.reset_mock()
            self.assertEqual(sources.fetch(self.home, self.alias, "wheel-v001"), part)
            get.assert_not_called()
            with self.assertRaisesRegex(OSError, "model scripts"):
                self.fetch()

    def test_invalid_refs_and_mismatched_commit_are_not_published(self):
        repo = "org/recipes"
        with patch.object(sources._GitHub, "head", return_value="a" * 40) as head, \
                patch.object(sources._GitHub, "read", return_value=self.input.read_bytes()) as get:
            for ref in ("heads/.hidden", "main.lock", "release.lock/test"):
                with self.subTest(ref=ref), self.assertRaises(ValueError):
                    sources.sync(self.home, self.alias, repo, ref)
            head.assert_not_called()
            with self.assertRaises(ValueError):
                sources.sync(self.home, self.alias, repo, "b" * 40)
            get.assert_not_called()
            self.assertEqual(sources.list_sources(self.home), [])

    def test_first_sync_does_not_overwrite_alias_registered_during_download(self):
        def read(revision, name, limit):
            self.sync()
            return self.input.read_bytes()

        with patch.object(sources._GitHub, "head", return_value="a" * 40), \
                patch.object(sources._GitHub, "read", side_effect=read), self.assertRaises(ValueError):
            sources.sync(self.home, self.alias, "org/recipes")
        self.assertEqual(sources.get_source(self.home, self.alias)["repo"], str(self.repo))

    def test_linked_source_root_cannot_redirect_refresh(self):
        previous = self.sync()
        original = Path.lstat

        def lstat(path):
            if path == self.repo:
                return SimpleNamespace(st_mode=stat.S_IFDIR,
                                       st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        with patch.object(Path, "lstat", lstat), self.assertRaisesRegex(ValueError, "링크"):
            self.sync()
        self.assertEqual(sources.get_source(self.home, self.alias), previous)

    def test_short_http_response_preserves_last_snapshot(self):
        repo = "org/recipes"
        payload = self.input.read_bytes()
        with patch.object(sources._GitHub, "head", side_effect=["a" * 40, "b" * 40]), \
                patch.object(sources, "_token", return_value=""), patch.object(sources, "build_opener") as opener:
            # Even valid JSON can be an incomplete HTTP response.
            valid = io.BytesIO(payload)
            short = io.BytesIO(b'{"schema":1,"items":[]}')
            for stream in (valid, short):
                stream.status = 200
                stream.headers = {"Content-Length": str(len(payload))}
            opener.return_value.open.side_effect = [valid, short]
            previous = sources.sync(self.home, self.alias, repo)
            with self.assertRaises(OSError):
                sources.sync(self.home, self.alias, repo)
        self.assertEqual(sources.get_source(self.home, self.alias), previous)

    def test_github_pinning_and_lazy_reads(self):
        commit = "a" * 40
        def read(revision, name, limit):
            self.assertEqual(revision, commit)
            return (self.repo / name).read_bytes()
        repo = "org/recipes"
        with patch.object(sources._GitHub, "head", return_value=commit) as head, \
                patch.object(sources._GitHub, "read", side_effect=read) as get:
            record = sources.sync(self.home, self.alias, repo)
            self.assertEqual(sources.sync(self.home, self.alias, repo), record)
            self.assertEqual(head.call_count, 2)
            self.assertEqual(get.call_count, 1)
            self.assertEqual(get.call_args.args[1], "catalog.json")
            sources.sync(self.home, self.alias, repo, ref="release")
            self.assertEqual(get.call_count, 1)
            sources.sync(self.home, self.alias, repo, force=True)
            self.assertEqual(get.call_count, 2)
            self.fetch(preview_only=True)
            self.assertEqual(get.call_args.args[1], f"models/{self.key}/angle.png")
            self.assertEqual(get.call_count, 3)
            self.fetch()
            get.reset_mock()
            self.fetch()
            get.assert_not_called()
            head.side_effect = OSError("offline")
            with self.assertRaises(OSError):
                sources.sync(self.home, self.alias, repo)
            self.assertEqual(sources.get_source(self.home, self.alias), record)
            self.fetch()
            get.assert_not_called()

    def test_bootstrap_is_bound_to_one_repo_and_one_commit(self):
        repo, commit = sources.LEGACY
        with patch.object(sources._GitHub, "head", return_value=commit) as head, \
                patch.object(sources._GitHub, "read", side_effect=OSError("missing")) as get:
            record = sources.sync(self.home, self.alias, repo)
            self.assertEqual([x["id"] for x in record["items"]], ["bathys-07-v001", "port-12-v001"])
            self.assertIn("reuse/latches.py", record["items"][0]["files"])
            get.assert_not_called()
            with self.assertRaises(OSError):
                sources.sync(self.home, "different", "another/recipes")
            head.return_value = "e" * 40
            with self.assertRaises(OSError):
                sources.sync(self.home, self.alias, repo)
            self.assertEqual(sources.get_source(self.home, self.alias), record)

    def test_credentials_omitted_from_errors_and_redirects(self):
        token = "test_secret"
        with patch.dict(os.environ, GH_TOKEN=token), patch.object(sources, "build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError("url", 401, token, {}, io.BytesIO())
            with self.assertRaises(OSError) as err:
                sources.sync(self.home, self.alias, "org/recipes", "refs/heads/main")
            self.assertNotIn(token, str(err.exception))
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, "https://api.github.com/repos/org/recipes/commits/refs%2Fheads%2Fmain")
            self.assertEqual(request.get_header("Authorization"), f"Bearer {token}")
            self.assertIsNone(opener.call_args.args[0]().redirect_request(None))

    def test_helpers_do_not_inherit_debug_logs_or_repository_overrides(self):
        unsafe = dict(GIT_TRACE="1", GIT_DIR="unrelated", GH_DEBUG="api", GCM_TRACE="1",
                      GIT_CONFIG_COUNT="1", SSH_ASKPASS="gui")
        with patch.dict(os.environ, unsafe), patch.object(sources.subprocess, "run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout="test\n")
            self.assertEqual(sources._credential(["git", "credential", "fill"]), "test")
            env = run.call_args.kwargs["env"]
            self.assertTrue(unsafe.keys().isdisjoint(env))
            self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(env["GIT_CEILING_DIRECTORIES"], str(SCRIPTS.parent))

    def test_auth_helper_order(self):
        with patch.dict(os.environ, GH_TOKEN="", GITHUB_TOKEN=""), \
                patch.object(sources, "_credential", side_effect=["", "username=name\npassword=git_token"]) as helper:
            self.assertEqual(sources._token("org/recipes"), "git_token")
            self.assertEqual(helper.call_args_list[0].args[0][:3], ["gh", "auth", "token"])
            self.assertEqual(helper.call_args_list[1].args[0][-2:], ["credential", "fill"])


if __name__ == "__main__":
    unittest.main()
