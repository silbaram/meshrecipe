"""Offline checks for optional design IDs on local and published parts."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main, mock

if __package__:
    from .test_part_schema import DOC, SOURCE, parts
else:
    from test_part_schema import DOC, SOURCE, parts
import records
import sources


def public_part(**metadata):
    return dict(DOC, preview="angle.png", files={"part.py": "a" * 64, "angle.png": "b" * 64}, **metadata)


def catalog_item(doc, raw):
    return dict(doc, path="parts/" + doc["id"],
                files={**doc["files"], "manifest.json": sha256(raw).hexdigest()})


def audit_fixture(root, rows):
    out = root / "result"
    out.mkdir(parents=True)
    (out / "angle.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(32))
    instances = [dict(name=r["name"], params=r["params"], signature="a" * 64) for r in rows]
    audit = dict(passed=True, reimport=dict(passed=True), locks=dict(passed=True),
                 blender="fixture", instances=instances)
    records.write(out / "audit.json", audit)
    return audit


class PartDesignManifestTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.src = self.root / "input"
        self.src.mkdir()
        (self.src / "part.py").write_bytes(SOURCE.encode())

    def round_trip(self, **metadata):
        home, repo, other = (self.root / name for name in ("home", "repo", "other"))
        records.write(self.src / "manifest.json", dict(DOC, **metadata))
        candidate = parts.propose(home, self.src)
        name = candidate["id"]
        stored = parts.folder(home, name) / "manifest.json"
        with mock.patch.object(parts, "worker", side_effect=audit_fixture):
            verified = parts.certify(home, name, True, candidate["manifest"])
        self.assertEqual(verified["status"], "verified")
        package = Path(parts.pack(home, name, repo)["folder"])
        raw = (package / "manifest.json").read_bytes()
        public = json.loads(raw)
        records.verify(package, public["files"])
        records.write(repo / "catalog.json", dict(schema=1, items=[catalog_item(public, raw)]))
        source = sources.sync(other, "studio", repo)
        imported = parts.intake(other, "studio:" + name, source["revision"])
        self.assertEqual(imported["status"], "candidate")
        received = records.read(parts.folder(other, name) / "manifest.json")
        local = records.read(stored)
        self.assertEqual(received, local)
        for doc in (local, public, source["items"][0], received):
            self.assertEqual(doc["category"], DOC["category"])
            if "design_id" in metadata:
                self.assertEqual(doc["design_id"], metadata["design_id"])
            else:
                self.assertNotIn("design_id", doc)

    def test_design_survives_verification_pack_and_intake(self):
        self.round_trip(design_id="산업용-wheel-04")

    def test_legacy_part_stays_without_design_id(self):
        self.round_trip()

    def test_valid_slug_boundaries(self):
        for value in ("0", "가" * 64):
            with self.subTest(value=value):
                doc = dict(DOC, design_id=value)
                records.write(self.src / "manifest.json", doc, replace=True)
                self.assertEqual(parts.validate(self.src)["design_id"], value)
                public = public_part(design_id=value)
                item = catalog_item(public, json.dumps(public).encode())
                items, _ = sources._catalog(dict(schema=1, items=[item]))
                self.assertEqual(items[0]["design_id"], value)

    def test_invalid_design_rejected_locally_and_in_catalog(self):
        for value in (None, False, 7, [], {}, "", "  ", "a" * 65, "-wheel", "Wheel",
                      "wheel_1", "wheel 1", "../wheel", "wheel\n"):
            doc = dict(DOC, design_id=value)
            records.write(self.src / "manifest.json", doc, replace=True)
            with self.subTest(value=value, stage="local"), self.assertRaises(ValueError):
                parts.validate(self.src)
            public = public_part(design_id=value)
            item = catalog_item(public, json.dumps(public).encode())
            with self.subTest(value=value, stage="catalog"), self.assertRaises(ValueError):
                sources._catalog(dict(schema=1, items=[item]))

    def test_catalog_and_manifest_must_agree_on_design_presence_and_value(self):
        base = public_part()
        tagged = dict(base, design_id="wheel-a")
        for published, manifest in ((tagged, base), (base, tagged), (tagged, dict(base, design_id="wheel-b"))):
            raw = json.dumps(manifest).encode()
            item = catalog_item(published, raw)
            with self.subTest(catalog=published.get("design_id"), manifest=manifest.get("design_id")):
                sources._catalog(dict(schema=1, items=[item]))
                with self.assertRaises(ValueError):
                    sources._manifest(raw, item)


if __name__ == "__main__":
    main()
