"""Exercise the public material sync commands with only a disposable local Git remote."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from .test_material_format import BINDING, DOC, PNG
else:
    from test_material_format import BINDING, DOC, PNG

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"
sys.path.insert(0, str(SCRIPTS))
import catalog
from material_library import Library


def raw_json(doc):
    return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").replace("\n", "\r\n").encode("utf-8-sig")


@unittest.skipUnless(shutil.which("git"), "requires Git")
class MaterialSyncCliTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.remote = self.root / "local remote.git"
        self.remote.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
                        GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test", PYTHONUTF8="1",
                        GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_EMAIL="test@example.invalid")
        self.git("init", "--bare", "-b", "main")
        blob = self.git("hash-object", "-w", "--stdin", data=b"keep me")
        tree = self.git("mktree", data=b"100644 blob " + blob + b"\tREADME.md\n")
        self.seed = self.git("commit-tree", tree.decode(), "-m", "seed")
        self.git("update-ref", "refs/heads/main", self.seed.decode())

    def command(self, *args, data=None):
        proc = subprocess.run(args, cwd=self.root, env=self.env, input=data, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
        return proc.stdout.strip()

    def git(self, *args, data=None):
        return self.command("git", "-C", self.remote, *args, data=data)

    def sync(self, home, action, *args):
        return json.loads(self.command(sys.executable, "-B", SCRIPTS / "material_sync.py",
                                       "--home", home, action, self.remote, *args))

    def test_approved_binding_round_trip(self):
        sender, receiver = self.root / "sender", self.root / "receiver"
        bundle = self.root / "bundle"
        name = DOC["id"]
        item = bundle / "materials" / name
        (item / "src").mkdir(parents=True)
        (bundle / "bindings").mkdir()
        manifest = raw_json(dict(DOC, rights=dict(license="Synthetic test fixture", redistribution="permitted")))
        (item / "manifest.json").write_bytes(manifest)
        for row in DOC["images"].values():
            (item / row["path"]).write_bytes(PNG)
        link = deepcopy(BINDING)
        link["slots"]["06 • Paint"]["manifest_sha256"] = sha256(manifest).hexdigest()
        binding = raw_json(link)
        key = sha256(binding).hexdigest()
        (bundle / "bindings/base-roughness.json").write_bytes(binding)
        Library(sender).register(bundle)
        catalog.index(sender, sender / "library")

        self.assertEqual(self.sync(sender, "status")["local_only"], [name])
        approval = self.sync(sender, "push", "--binding", key)["approval"]
        self.assertRegex(approval, r"^[a-f0-9]{64}$")
        self.assertEqual(self.git("rev-parse", "main"), self.seed)
        self.sync(sender, "push", "--binding", key, "--apply", approval)
        self.assertIsNone(self.sync(sender, "push", "--binding", key)["approval"])
        self.assertEqual(self.git("rev-parse", "main^"), self.seed)
        self.assertEqual(self.git("show", "main:README.md"), b"keep me")
        tree = self.git("ls-tree", "-r", "main")
        self.assertNotRegex(tree, rb"receipt\.|catalog\.sqlite3|\tindex/")
        self.assertEqual(tree.count(self.git("hash-object", "--stdin", data=PNG)), 1)

        status = self.sync(receiver, "status")
        self.assertEqual((status["remote_only"], status["conflicts"]), ([name], []))
        self.assertEqual(Library(receiver).count, 0)
        selective = self.root / "material only"
        self.sync(selective, "pull", "--id", name)
        selected = Library(selective).verify()
        self.assertEqual((selected["ids"], selected["bindings"]), ([name], []))

        self.sync(receiver, "pull", "--binding", key)
        lib = Library(receiver)
        check = lib.verify()
        self.assertEqual((check["ids"], check["images"], check["image_references"]), ([name], 1, 2))
        record, = check["bindings"]
        self.assertEqual((record["key"], record["name"]), (key, "base-roughness"))
        lib.restore(name, self.root / "restored")
        self.assertEqual((self.root / "restored/manifest.json").read_bytes(), manifest)
        lib.export(key, self.root / "export")
        self.assertEqual((self.root / "export/binding.json").read_bytes(), binding)
        exported, = (self.root / "export/maps").iterdir()
        self.assertEqual(exported.read_bytes(), PNG)
        row, = catalog.search(receiver, receiver / "library", "도장", kind="material")
        self.assertEqual((row["id"], row["models"]), (name, [link["model"]]))
        self.sync(receiver, "pull", "--all")
        self.assertEqual(Library(receiver).count, lib.count)


if __name__ == "__main__":
    unittest.main()
