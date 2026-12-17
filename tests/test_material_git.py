"""Disposable local repositories only. No credentials, network, checkout, or external pushes."""
from base64 import b64encode
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
from material_git import Snapshot


CATALOG = "materials/catalog.json"
ITEM = "materials/items/황동-v001/manifest.json"


@unittest.skipUnless(shutil.which("git"), "Git required")
class GitTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / "재질 저장소.git"
        self.repo.mkdir()
        self.git("init", "--bare", "--template=", "--object-format=sha1", "-b", "main")
        self.other = self.git("hash-object", "-w", "--stdin", data=b"keep me")
        self.initial = self.seed("100755 blob " + self.other + "\tmodel.py")

    def git(self, *args, data=b""):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                              input=data, capture_output=True, cwd=self.repo, env=env, check=True).stdout.decode().strip()

    def seed(self, entry):
        tree = self.git("mktree", data=(entry + "\n").encode())
        rev = self.git("commit-tree", tree, "-m", "test")
        self.git("update-ref", "refs/heads/main", rev)
        return rev

    def test_round_trip_raw_bytes_lazy_fetch_preserves_other_tree_and_local_state(self):
        self.git("config", "uploadpack.allowFilter", "true")
        self.git("config", "uploadpack.allowAnySHA1InWant", "true")
        hooks = self.repo / "hooks"
        hooks.mkdir()
        hook = hooks / "pre-receive"
        hook.write_bytes(b"#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        source = self.base / "map.png"
        source.write_bytes(b"\0\xff\r\nblob\n")
        image = "materials/images/" + sha256(source.read_bytes()).hexdigest()
        files = {ITEM: b"\xef\xbb\xbf{}\r\n", image: source, CATALOG: b"v1",
                 "materials/.gitattributes": b"* text eol=lf\n"}
        with patch.dict(os.environ, GIT_DIR="bad", GIT_INDEX_FILE=str(self.base / "unexpected")):
            with Snapshot(self.repo) as remote:
                self.assertEqual((remote.files, remote.revision), ({}, self.initial))
                first = remote.publish(files)
                self.assertEqual(remote.revision, self.initial)
        self.assertFalse((self.base / "unexpected").exists())
        self.assertEqual(self.git("rev-parse", "main^"), self.initial)
        self.assertEqual(self.git("ls-tree", "main", "model.py"), "100755 blob " + self.other + "\tmodel.py")
        with Snapshot(self.repo) as remote:
            self.assertEqual(remote.revision, first)
            self.assertEqual(remote.files.keys(), files.keys())
            self.assertEqual(remote.files[ITEM], self.git("rev-parse", "main:" + ITEM))
            remote.prefetch([ITEM, ITEM, CATALOG])
            self.assertEqual(remote.read(ITEM, len(files[ITEM])), files[ITEM])
            self.assertEqual(remote.read(CATALOG, 2), b"v1")
            missing = remote._git("rev-list", "--objects", "--missing=print", first)
            self.assertIn(b"?" + remote.files[image].encode(), missing)
            self.assertIn(b"?" + self.other.encode(), missing)
            with self.assertRaises(ValueError):
                remote.publish({ITEM: b"change"})
            second = remote.publish({CATALOG: b"v2", "materials/new": b"new"})
            missing = remote._git("rev-list", "--objects", "--missing=print", second)
            self.assertIn(b"?" + self.other.encode(), missing)
            self.assertIn(b"?" + remote.files[image].encode(), missing)
            self.assertEqual(remote.read(CATALOG, 2), b"v1")
            with self.assertRaisesRegex(ValueError, "크기"):
                remote.read(image, 2)
            self.assertEqual(remote.read(image, source.stat().st_size), source.read_bytes())
        self.assertEqual(self.git("rev-parse", "main"), second)
        self.assertEqual(self.git("rev-parse", "main^"), first)
        self.assertEqual(self.git("show", "main:" + CATALOG), "v2")
        self.assertEqual(self.git("show", "main:materials/new"), "new")

    def test_exact_repository_and_branch_required(self):
        # Git may append .git to a missing path or resolve a tag/nested branch by suffix.
        with self.assertRaises((ValueError, OSError)), Snapshot(self.repo.with_suffix("")):
            self.fail("opened a different repository")
        for name in ("tags", "heads"):
            self.git("update-ref", f"refs/{name}/refs/heads/{name}", self.initial)
            with self.assertRaises((ValueError, OSError)), Snapshot(self.repo, name):
                self.fail("opened a different ref")

    def test_local_writes_require_direct_branch_in_bare_repository(self):
        self.git("symbolic-ref", "refs/heads/alias", "refs/heads/main")
        with Snapshot(self.repo, "alias") as remote:
            with self.assertRaises(ValueError):
                remote.publish({CATALOG: b"misdirected"})
        self.assertEqual(self.git("rev-parse", "main"), self.initial)
        work = self.base / "working copy"
        self.git("clone", "--no-checkout", "--template=", str(self.repo), str(work))
        self.git("-C", str(work), "branch", "other")
        with Snapshot(work, "other") as remote:
            self.assertEqual(remote.revision, self.initial)
            with self.assertRaises(ValueError):
                remote.publish({CATALOG: b"unintended"})
        self.assertEqual(self.git("-C", str(work), "rev-parse", "other"), self.initial)

    def test_reject_duplicate_paths_and_case_collisions_including_root(self):
        entry = f"100644 blob {self.other}\tcatalog.json\n"
        tree = self.git("mktree", data=(entry * 2).encode())
        self.seed("040000 tree " + tree + "\tmaterials")
        with self.assertRaises((ValueError, OSError)), Snapshot(self.repo):
            self.fail("accepted duplicate catalog entries")
        self.git("update-ref", "refs/heads/main", self.initial)
        with Snapshot(self.repo) as remote:
            with self.assertRaises(ValueError):
                remote.publish({CATALOG: b"a", "materials/Catalog.json": b"b"})
            with self.assertRaises(ValueError):
                remote.publish({ITEM: b"a", "materials/Items": b"b"})
        original = self.seed(f"100644 blob {self.other}\tMaterials")
        with Snapshot(self.repo) as remote:
            with self.assertRaises(ValueError):
                remote.publish({CATALOG: b"ambiguous"})
        self.assertEqual(self.git("rev-parse", "main"), original)

    def test_changed_or_deleted_head_cannot_be_overwritten(self):
        branch = "sync/demo"
        ref = "refs/heads/" + branch
        self.git("update-ref", ref, self.initial)
        with Snapshot(self.repo, branch) as stale, Snapshot(self.repo, branch) as fresh:
            current = fresh.publish({CATALOG: b"current"})
            with self.assertRaises(OSError):
                stale.publish({CATALOG: b"lost"})
            self.assertEqual(self.git("rev-parse", ref), current)
            stale.prefetch([])
        with Snapshot(self.repo, branch) as stale:
            stale.prefetch([CATALOG])
            self.git("update-ref", "-d", ref)
            self.assertEqual(stale.read(CATALOG, 7), b"current")
            with self.assertRaises(OSError):
                stale.publish({CATALOG: b"recreate"})
        self.assertEqual(self.git("branch", "--list", branch), "")
        self.assertEqual(self.git("rev-parse", "main"), self.initial)

    def test_reject_links_and_gitlinks_including_root(self):
        for target in (f"120000 blob {self.other}", f"160000 commit {self.initial}"):
            tree = self.git("mktree", data=(target + "\tbad\n").encode())
            for entry in (target, "040000 tree " + tree):
                self.seed(entry + "\tmaterials")
                with self.assertRaisesRegex(ValueError, "링크"), Snapshot(self.repo):
                    self.fail("non-regular material entry accepted")

    def test_reject_unlisted_paths_collisions_and_changed_image(self):
        for ref in ("-main", "refs/tags/v1", self.initial, "../branch"):
            with self.assertRaises(ValueError):
                Snapshot(self.repo, ref)
        with Snapshot(self.repo) as remote:
            for name in ("model.py", "../materials/a", "materials//a", "materials/./b", "materials/../b",
                         "materials/.git/x", "materials/a\\b", "materials/x:y", "materials/x\0a", "materials/nul"):
                with self.assertRaises(ValueError):
                    remote.publish({name: b"bad"})
                with self.assertRaises(ValueError):
                    remote.read(name, 100)
            with self.assertRaises(ValueError):
                remote.prefetch(["model.py"])
            with self.assertRaises(ValueError):
                remote.publish({ITEM: b"file", "materials/items": b"other"})
            image = self.base / "changed.png"
            image.write_bytes(b"different")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                remote.publish({"materials/images/" + "a"*64: image})
        self.assertEqual(self.git("rev-parse", "main"), self.initial)


class AuthTest(unittest.TestCase):
    def test_github_auth_never_enters_arguments_or_errors(self):
        token = "test-not-a-real-token"
        basic = b64encode(("x-access-token:" + token).encode()).decode()
        with patch.dict(os.environ, GH_TOKEN=token, GIT_TRACE="1", GIT_SSL_NO_VERIFY="true"), \
                patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "git", stderr=basic)) as run:
            with self.assertRaises(OSError) as err, Snapshot("Owner/Repo"):
                self.fail("should not connect")
        env = run.call_args.kwargs["env"]
        self.assertNotIn(token, str(run.call_args.args) + str(err.exception))
        self.assertNotIn(basic, str(run.call_args.args) + str(err.exception))
        self.assertTrue({"GIT_TRACE", "GIT_SSL_NO_VERIFY", "GH_TOKEN"}.isdisjoint(env))
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")
        config = {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))}
        self.assertEqual(config["http.followRedirects"], "false")
        self.assertEqual(config["http.https://github.com/.extraHeader"], "Authorization: Basic " + basic)


if __name__ == "__main__":
    unittest.main()
