"""Material exchange policy, atomicity and content pins, without network or Git processes."""
from copy import deepcopy
from hashlib import sha1, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import unittest

if __package__:
    from .test_material_format import BINDING, DOC, PNG
else:
    from test_material_format import BINDING, DOC, PNG
import material_sync as sync
from material_library import Library, put


class MemoryRemote:
    repo, ref, revision = "test/materials", "main", "a"*40

    def __init__(self):
        self.data, self.files, self.reads = {}, {}, []

    def publish(self, files):
        for path, value in files.items():
            raw = value.read_bytes() if isinstance(value, Path) else value
            self.files[path] = sha1(f"blob {len(raw)}\0".encode()+raw, usedforsecurity=False).hexdigest()
            self.data[path] = raw
        self.revision = "b"*40
        return self.revision

    def prefetch(self, paths):
        for name in paths:
            if name not in self.files:
                raise AssertionError(name)

    def read(self, path, limit):
        self.reads.append(path)
        raw = self.data[path]
        if len(raw) > limit:
            raise ValueError("size")
        return raw


class MaterialSyncTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.source, self.dest = Library(self.base/"A"), Library(self.base/"B")
        self.remote = MemoryRemote()
        self.name = "도장-v001"
        self.pin = DOC["images"]["base"]["sha256"]
        self.image = sync.image_path(self.pin)

    def register(self, name, rights="permitted", *, lib=None, title="도장"):
        doc = deepcopy(DOC)
        doc.update(id=name, title=title, rights=dict(license="test fixture", redistribution=rights))
        doc["steps"]["origin"].update(requested_prompt="private prompt", parameters={"url":"private data"})
        with TemporaryDirectory(dir=self.base) as tmp:
            src = Path(tmp)
            put(src/"manifest.json", sync.encode(doc))
            for row in doc["images"].values():
                put(src/row["path"], PNG)
            (lib or self.source).register(src)

    def send(self, names, apply=None):
        return sync.push(self.source, self.remote, sync.inventory(self.remote), names, [], apply)

    def publish(self, *names):
        token = self.send(names)["approval"]
        self.assertIsNotNone(token)
        self.assertTrue(self.send(names, token)["published"])

    def get(self, *names, bindings=()):
        return sync.pull(self.dest, self.remote, sync.inventory(self.remote), names, bindings)

    def test_rights_block_whole_selection_and_no_prompt_in_preview(self):
        self.register(self.name)
        self.register("a-v001", "unknown")
        self.register("b-v001", "prohibited")
        plan = self.send(self.source.items)
        self.assertEqual(plan["blocked"], {"a-v001":"unknown", "b-v001":"prohibited"})
        self.assertIsNone(plan["approval"])
        self.assertIn(self.name, plan["contains_prompts"])
        self.assertNotIn("private", json.dumps(plan))
        with self.assertRaisesRegex(ValueError, "재배포"):
            self.send(self.source.items, "x")
        self.assertFalse(self.remote.data)
        self.publish(self.name)
        self.assertEqual(list(sync.inventory(self.remote)["items"]), [self.name])

    def test_approval_pins_selection_and_destination(self):
        self.register(self.name)
        self.register("other-v001")
        token = self.send([self.name])["approval"]
        with self.assertRaisesRegex(ValueError, "계획"):
            self.send(self.source.items, token)
        for key in ("revision", "repo", "ref"):
            saved = getattr(self.remote, key)
            setattr(self.remote, key, "changed")
            with self.assertRaisesRegex(ValueError, "계획"):
                self.send([self.name], token)
            setattr(self.remote, key, saved)
        self.assertFalse(self.remote.data)

    def test_binding_only_preview_excludes_previously_shared_prompt_and_originals(self):
        self.register(self.name)
        self.publish(self.name)
        link = deepcopy(BINDING)
        link["slots"]["06 • Paint"].update(id=self.name, manifest_sha256=self.source.items[self.name][1])
        raw = sync.encode(link)
        key = sha256(raw).hexdigest()
        self.source._commit({}, {}, {key: ("paint", raw)})
        plan = sync.push(self.source, self.remote, sync.inventory(self.remote), [], [key])
        self.assertEqual(plan["selected"], [self.name])
        self.assertEqual(plan["new_bindings"], {key:"paint"})
        self.assertEqual(plan["contains_prompts"], [])
        self.assertFalse(plan["includes_originals_and_steps"])
        self.assertEqual(plan["image_bytes"], 0)

    def test_two_versions_use_one_image_and_no_second_image_read(self):
        self.register(self.name)
        self.publish(self.name)
        self.assertEqual(self.get(self.name)["added_images"], 1)
        other = "도장-v002"
        self.register(other)
        self.assertEqual(self.send([other])["new_images"], 0)
        self.publish(other)
        self.assertEqual(self.get(other)["added_bytes"], 0)
        blob = self.dest._blob(DOC["images"]["base"])
        opened = []
        original = Path.open
        def tracked(file, *args, **kwargs):
            if file == blob:
                opened.append(file)
            return original(file, *args, **kwargs)
        with patch.object(Path, "open", tracked):
            self.assertEqual(self.get(self.name, other)["registered"], [])
        self.assertEqual(opened, [blob])
        self.assertEqual(self.remote.reads.count(self.image), 1)
        self.assertEqual(self.dest.history(), [self.name, other])
        self.assertEqual(self.dest.verify()["images"], 1)
        self.assertEqual(sync.status(self.dest, sync.inventory(self.remote))["matched"], 2)

    def test_conflicting_revision_prevents_whole_batch_in_both_directions(self):
        self.register(self.name, lib=self.dest, title="local")
        self.register(self.name)
        self.register("other-v001")
        self.publish(self.name, "other-v001")
        index = sync.inventory(self.remote)
        self.assertEqual(sync.status(self.dest, index)["conflicts"], [self.name])
        with self.assertRaisesRegex(ValueError, "충돌"):
            self.get(self.name, "other-v001")
        with self.assertRaisesRegex(ValueError, "충돌"):
            sync.push(self.dest, self.remote, index, [self.name], [])
        self.assertEqual(self.dest.count, 1)
        self.assertNotIn(self.image, self.remote.reads)
        self.assertEqual(self.dest._material(self.name)[1]["title"], "local")

    def test_tampered_files_or_bad_binding_are_never_committed(self):
        self.register(self.name)
        self.publish(self.name)
        for path in (sync.item_path(self.name), self.image):
            data = self.remote.data[path]
            self.remote.publish({path: data[:-1]+b"!"})
            with self.assertRaises(ValueError):
                self.get(self.name)
            self.remote.publish({path: data})
            self.assertFalse((self.dest.root / "00000001").exists())
            self.assertEqual(Library(self.base/"B").count, 0)
        link = deepcopy(BINDING)
        link["slots"]["06 • Paint"]["id"] = self.name
        raw = sync.encode(link)
        pin = sha256(raw).hexdigest()
        index = sync.inventory(self.remote)
        index["bindings"][pin] = "untrusted"
        self.remote.publish({sync.binding_path(pin): raw, sync.CATALOG: sync.encode(index)})
        with self.assertRaisesRegex(ValueError, "해시"):
            self.get(bindings=[pin])
        self.assertEqual(self.dest.count, 0)

    def test_reused_object_must_match_git_and_local_bytes(self):
        self.register(self.name)
        self.publish(self.name)
        self.get(self.name)
        self.remote.publish({self.image: b"bad"})
        with self.assertRaisesRegex(ValueError, "Git"):
            self.get(self.name)
        self.remote.publish({self.image: PNG})
        self.dest._blob(DOC["images"]["base"]).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            self.get(self.name)

    def test_orphan_remote_blob_and_blank_local_binding_label(self):
        self.register(self.name)
        self.publish(self.name)
        index = sync.inventory(self.remote)
        extra = sha256(b"other").hexdigest()
        index["images"][extra] = 5
        self.remote.publish({sync.CATALOG: sync.encode(index), sync.image_path(extra): b"other"})
        with self.assertRaisesRegex(ValueError, "사용처"):
            self.get(self.name)
        self.assertEqual(self.dest.count, 0)
        link = deepcopy(BINDING)
        link["slots"]["06 • Paint"].update(id=self.name, manifest_sha256=self.source.items[self.name][1])
        raw = sync.encode(link)
        key = sha256(raw).hexdigest()
        self.source._commit({}, {}, {key: (" ", raw)})
        with self.assertRaisesRegex(ValueError, "이름"):
            sync.push(self.source, self.remote, index, [], [key])

    def test_incomplete_or_invalid_catalog_is_not_an_empty_library(self):
        self.register(self.name)
        self.publish(self.name)
        good = self.remote.data[sync.CATALOG]
        for raw in (b"{}", good.replace(b'"schema": 1', b'"schema": true'),
                    good.replace(self.name.encode(), b"../bad"), b'{"a":1,"a":2}'):
            self.remote.publish({sync.CATALOG: raw})
            with self.assertRaises(ValueError):
                sync.inventory(self.remote)
        self.remote.publish({sync.CATALOG: good})
        del self.remote.files[self.image]
        with self.assertRaisesRegex(ValueError, "목록"):
            sync.inventory(self.remote)


if __name__ == "__main__":
    unittest.main()
