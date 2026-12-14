"""Exercise library reuse with isolated, disposable metadata and input files."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "meshrecipe" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import library
from records import checked_spec, digest, read, write


class TestLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.job = Path(self.tmp.name) / "variant"
        self.collection = Path(self.tmp.name) / "library"
        for family, title, parts in (("industrial-crate", "화물 상자", ["Lever", "Lever.001"]),
                                     ("mecha-helmet", "Helmet", ["Visor"])):
            key = family + "-v001"
            folder = library.item_dir(self.collection, key)
            folder.mkdir(parents=True)
            hashes = {}
            for name in ("base.py", "model.blend", "model.glb", "angle.png", "audit.json", "report.md"):
                path = folder / name
                path.write_bytes(b"\x89PNG\r\n\x1a\n" if name == "angle.png" else name.encode())
                hashes[name] = digest(path)
            write(folder / "manifest.json", dict(id=key, family=family, title=title, version=1,
                  stage="base", tags=[], description=title, parts=parts, hashes=hashes,
                  warnings=[], created="2026-01-01"))

    def start(self, *flags, ok=True):
        r = subprocess.run([sys.executable, "-B", str(SCRIPTS / "job.py"), "start",
                            "--job",str(self.job),"--route","simple","--reason","test",
                            "--library", str(self.collection), "--no-library", *flags], capture_output=True)
        self.assertEqual(r.returncode == 0, ok, r.stderr)
        return checked_spec(self.job) if ok else None

    def test_renamed_project_keeps_original_receipts(self):
        original = self.job.parent / "blender-fourview"
        spec = {"library": str(original / "library")}
        new = self.job.parent / "meshrecipe" / "library"
        self.assertEqual(library.job_library(spec), original / "library")
        (new / "items").mkdir(parents=True)
        (new / "index.html").touch()
        self.assertEqual(library.job_library(spec), new)
        self.assertEqual(spec["library"], str(original / "library"))
        original.mkdir()
        self.assertEqual(library.job_library(spec), original / "library")

    def test_search(self):
        for query, key in (("화물 상자", "industrial-crate"), ("visor","mecha-helmet")):
            self.assertTrue(any(r["id"].startswith(key) for r in library.search(self.collection, query, 500)))

    def test_explicit_reuse_does_not_scan_unrelated_versions(self):
        (self.collection / "items/unrelated-v001").mkdir()
        key = "industrial-crate-v001"
        spec = self.start("--reuse", key)
        self.assertEqual(spec["reuse"]["id"], key)
        self.assertEqual(spec["matches"], [key])
        self.assertFalse(spec["save_library"])
        self.assertEqual(spec["reference_kind"], "library_preview")

    def test_code(self):
        key = "mecha-helmet-v001"
        spec = self.start("--reuse",key,"--from-code")
        item = library.item_dir(self.collection,key)
        self.assertEqual(spec["reuse"]["mode"],"code")
        cp = self.job/"base"/"base.py"
        self.assertEqual(digest(cp), digest(item/"base.py"))
        cp.write_text("changed local recipe", encoding="utf-8")
        self.assertNotEqual(digest(cp), digest(item/"base.py"))
        library.read_entry(self.collection,key)

    def test_parts_and_immutable_input(self):
        key = "industrial-crate-v001"
        spec = self.start("--reuse",key,"--part","Lever","--part","Lever.001")
        self.assertEqual(spec["reuse"]["mode"],"parts")
        names = self.job/"base"/"reuse"/"parts.json"
        self.assertEqual(read(names),["Lever","Lever.001"])
        names.write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError):
            checked_spec(self.job)

    def test_missing_part(self):
        self.start("--reuse","industrial-crate-v001","--part","Not present",ok=False)
        self.assertFalse(self.job.exists())

    def test_fresh(self):
        ref = library.item_dir(self.collection,"mecha-helmet-v001")/"angle.png"
        spec = self.start("--fresh","--reference",str(ref))
        self.assertIsNone(spec["reuse"])
        self.assertEqual(spec["matches"],[])
        self.assertFalse((self.job/"base"/"base.py").exists())

    def test_invalid_version(self):
        self.start("--reuse","../unknown",ok=False)
        self.assertFalse(self.job.exists())


if __name__ == "__main__":
    unittest.main()
