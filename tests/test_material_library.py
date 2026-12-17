"""Material package round trips with disposable 2x2 PNGs, no real assets required."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import material_library as lib
from records import digest, read, write
from texture import recipes

if __package__:
    from .test_silhouette import write_png
else:
    from test_silhouette import write_png


class LibraryTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.bundle = self.home / "묶음"
        self.name = "paint-v001"
        self.item = self.bundle / "materials" / self.name
        self.item.mkdir(parents=True)
        self.manifest = self.item / "manifest.json"
        self.binding = self.bundle / "bindings/test.json"
        self.binding.parent.mkdir()
        self.library = lib.Library(self.home)
        self.base = dict(schema=1, kind="material", id=self.name, category="paint", tags=[], title="페인트",
                         mapping=dict(kind="tile", seams="untested"),
                         rights=dict(license=None, redistribution="unknown"),
                         steps=dict(local=dict(method="local", inputs=[])),
                         images=dict(paint=self.image("05.png", 1), rough=self.image("rough.png", 2, "scalar_r")),
                         maps=dict(base_color="paint", roughness="rough"))
        # Intentionally keep a noncanonical order, UTF-8 BOM and CRLF in the original.
        self.manifest.write_bytes(b"\xef\xbb\xbf"+json.dumps(self.base, ensure_ascii=False).encode()+b"\r\n")
        self.slot = "06 • Orange"
        self.link = dict(schema=1, kind="material-binding", status="comparison", model="Test",
                         source_sha256=digest(self.item/"05.png"), slots={self.slot:dict(
                             id=self.name, manifest_sha256=digest(self.manifest), channels=["base_color"])})
        write(self.binding, self.link)

    def image(self, file, value, encoding="srgb"):
        p = self.item / file
        write_png(p, (2,2), lambda x,y: bytes([value]*3), mode=2)
        return dict(path=file, sha256=digest(p), size=[2,2], bytes=p.stat().st_size,
                    encoding=encoding, step="local")

    def edit(self, name):
        self.item = self.home / ("작업-" + name)
        self.library.restore(name, self.item)
        self.manifest = self.item / "manifest.json"
        self.base = read(self.manifest)

    def test_two_pinned_bindings_and_no_op(self):
        self.link["slots"][self.slot]["channels"].append("roughness")
        write(self.binding.with_name("full.json"),self.link)
        result = self.library.register(self.bundle)
        self.assertEqual((result["added_images"],result["added_bindings"]), (2,2))
        other = lib.Library(self.home)
        again = other.register(self.bundle)
        self.assertEqual((again["added_images"],again["added_bytes"],again["registered"]), (0,0,[]))
        self.assertEqual(other.count,1)
        self.assertEqual(len(other.verify()["bindings"]),2)
        out = self.home / "apply"
        with self.assertRaisesRegex(ValueError,"모델"):
            other.export(digest(self.binding), out, self.manifest)
        self.assertFalse(out.exists())
        other.export(digest(self.binding), out, self.item/"05.png")
        self.assertEqual(digest(out/"binding.json"),digest(self.binding))
        actual = recipes(out/"materials.json")
        self.assertEqual(list(actual[self.slot]),["base_color"])
        self.assertEqual(digest(actual[self.slot]["base_color"]),digest(self.item/"05.png"))
        # Work files cannot mutate registered versions.
        actual[self.slot]["base_color"].write_bytes(b"edited")
        (self.item/"05.png").write_bytes(b"edited")
        other.verify()

    def test_one_image_changed_and_previous_version_restored(self):
        self.library.register(self.bundle)
        first = digest(self.manifest)
        self.edit(self.name)
        self.base["images"]["paint"] = self.image("05.png", 33)
        write(self.manifest, self.base, replace=True)
        with self.assertRaisesRegex(ValueError, "ID"):
            self.library.register(self.item)
        moved = self.library.register(self.item, revise=True)
        self.assertEqual(moved["registered"],["paint-v002"])
        self.assertEqual(moved["added_images"],1)
        self.assertEqual(self.library.register(self.item, revise=True)["registered"],[])
        lib2 = lib.Library(self.home)
        self.assertEqual(lib2.history("paint"), [self.name, "paint-v002"])
        self.assertEqual(lib2.verify()["saved_bytes"], self.base["images"]["rough"]["bytes"])
        self.base["title"]="changed again"
        write(self.manifest, self.base, replace=True)
        with self.assertRaisesRegex(ValueError,"최신"):
            lib2.register(self.item, revise=True)
        original = self.home/"restored"
        lib2.restore(self.name,original)
        self.assertEqual(digest(original/"manifest.json"), first)
        self.assertNotEqual(digest(original/"05.png"),digest(self.item/"05.png"))
        with self.assertRaises(FileExistsError):
            lib2.restore("paint-v002",original)
        lib2.export(digest(self.binding),self.home/"pinned")
        self.assertEqual(digest(recipes(self.home/"pinned/materials.json")[self.slot]["base_color"]),
                         digest(original/"05.png"))

    def test_meta_only_revision_and_duplicate_images(self):
        self.base["images"]["second"] = self.image("same.png",1)
        write(self.manifest, self.base, replace=True)
        self.assertEqual(self.library.register(self.item)["added_images"],2)
        self.edit(self.name)
        self.base["steps"]["local"]["parameters"]={"strength":1}
        write(self.manifest, self.base, replace=True)
        self.assertEqual(self.library.register(self.item,revise=True)["added_bytes"],0)
        self.edit("paint-v002")
        self.base["steps"]["local"]["parameters"]={"strength":True}
        write(self.manifest, self.base, replace=True)
        self.assertEqual(self.library.register(self.item,revise=True)["registered"],["paint-v003"])
        with patch.object(lib, "validate_image", wraps=lib.validate_image) as check:
            stats = self.library.verify()
            self.assertEqual((stats["images"],stats["image_references"]), (2,9))
            self.assertEqual(check.call_count, 2)
            self.library.verify()
            self.assertEqual(check.call_count, 4)

    def test_revision_requires_matching_parent_even_across_two_libraries(self):
        self.library.register(self.item)
        second = lib.Library(self.home / "other")
        identical = lib.Library(self.home / "mirror")
        identical.register(self.item)
        self.base["images"]["paint"] = self.image("05.png", 42)
        write(self.manifest, self.base, replace=True)
        second.register(self.item)
        self.edit(self.name)
        self.base["description"] = "수정본"
        write(self.manifest, self.base, replace=True)
        with self.assertRaisesRegex(ValueError, "해시"):
            second.register(self.item, revise=True)
        self.assertEqual(lib.Library(self.home / "other").verify()["ids"], [self.name])
        self.assertEqual(identical.register(self.item, revise=True)["registered"], ["paint-v002"])
        self.assertFalse(identical.register(self.item, revise=True)["registered"])

    def test_no_parent_record_cannot_start_a_changed_revision(self):
        self.library.register(self.item)
        self.assertFalse(self.library.register(self.item, revise=True)["registered"])
        self.base["title"] = "changed"
        write(self.manifest, self.base, replace=True)
        with self.assertRaisesRegex(ValueError, "restore"):
            self.library.register(self.item, revise=True)
        self.edit(self.name)
        pin = self.item / lib.PARENT_FILE
        write(pin, dict(read(pin), id="different-v001"), replace=True)
        with self.assertRaisesRegex(ValueError, "ID"):
            self.library.register(self.item, revise=True)
        self.assertEqual(self.library.verify()["ids"], [self.name])

    def test_export_preserves_model_uv_requirements_even_without_source(self):
        self.base["mapping"] = dict(kind="model_uv", source_sha256=self.link["source_sha256"],
                                    uv_name="DecalUV")
        write(self.manifest, self.base, replace=True)
        self.link["slots"][self.slot]["manifest_sha256"] = digest(self.manifest)
        write(self.binding, self.link, replace=True)
        self.library.register(self.bundle)
        out = self.home / "output"
        result = self.library.export(digest(self.binding), out)
        self.assertFalse(result["source_checked"])
        self.assertEqual(read(out / "materials.json")["model_uv"],
                         dict(source_sha256=self.link["source_sha256"], slots={self.slot:"DecalUV"}))

    def test_reject_bad_binding_without_partial_registration(self):
        ref=self.link["slots"][self.slot]
        for change in (dict(manifest_sha256="0"*64),dict(id="other-v001"),dict(channels=["normal"])):
            mod=dict(self.link,slots={self.slot:dict(ref,**change)})
            write(self.binding,mod,replace=True)
            with self.assertRaises(ValueError):
                self.library.register(self.bundle)
        self.base["mapping"]=dict(kind="model_uv",source_sha256="f"*64,uv_name="UV0")
        write(self.manifest,self.base,replace=True)
        ref["manifest_sha256"]=digest(self.manifest)
        write(self.binding,self.link,replace=True)
        with self.assertRaisesRegex(ValueError,"UV"):
            self.library.register(self.bundle)
        self.assertEqual(lib.Library(self.home).count,0)

    def test_interrupted_copy_and_concurrent_writer(self):
        stale = lib.Library(self.home)
        put = lib.put

        def fail_image(path, data):
            if path.parent.name == "images":
                raise OSError("disk")
            put(path, data)

        with patch.object(lib, "put", side_effect=fail_image):
            with self.assertRaisesRegex(OSError,"disk"):
                self.library.register(self.bundle)
        self.assertEqual(list(self.library.root.iterdir()),[])
        self.library.register(self.bundle)
        with self.assertRaises(FileExistsError):
            stale.register(self.bundle)
        self.assertEqual(lib.Library(self.home).verify()["revisions"],1)

    def test_revision_aborts_on_damaged_parent_even_when_replacing_that_blob(self):
        self.library.register(self.bundle)
        self.edit(self.name)
        self.library._blob(self.base["images"]["paint"]).write_bytes(b"corrupt")
        self.base["images"]["paint"] = self.image("05.png", 42)
        write(self.manifest, self.base, replace=True)
        with self.assertRaises(ValueError):
            self.library.register(self.item, revise=True)
        self.assertEqual(lib.Library(self.home).history(), [self.name])

    def test_receipt_changed_since_open_blocks_append(self):
        self.library.register(self.bundle)
        self.edit(self.name)
        self.base["title"] = "Edited"
        write(self.manifest, self.base, replace=True)
        (self.library.root / "00000001/receipt.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.library.register(self.item, revise=True)
        self.assertEqual([p.name for p in self.library.root.iterdir()], ["00000001"])

    def test_damaged_item_does_not_silently_drop_a_revision(self):
        (self.item.parent / "other-v001").write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError, "other-v001"):
            self.library.register(self.bundle)
        self.assertFalse(self.library.root.exists())

    def test_damaged_bindings_directory_does_not_silently_drop_links(self):
        self.binding.rename(self.home / "saved.json")
        self.binding.parent.rmdir()
        self.binding.parent.write_text("damaged", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "bindings"):
            self.library.register(self.bundle)
        self.assertFalse(self.library.root.exists())

    def test_reject_malformed_receipts_even_with_correct_checksum(self):
        self.library.register(self.bundle)
        folder = self.library.root / "00000001"
        receipt = folder / "receipt.json"
        original = read(receipt)
        for change in ({"schema": True}, {"items": []}, {"items": {self.name: None}},
                       {"images": []}, {"bindings": {digest(self.binding): []}}, {"unknown": 1}):
            with self.subTest(change=change):
                write(receipt, dict(original, **change), replace=True)
                (folder / "receipt.sha256").write_bytes(digest(receipt).encode("ascii"))
                with self.assertRaises(ValueError):
                    lib.Library(self.home)

    def test_restore_and_export_do_not_copy_unbounded_damaged_blobs(self):
        self.library.register(self.bundle)
        self.library._blob(self.base["images"]["paint"]).write_bytes(bytes(65536))
        out = self.home / "out"
        with patch.object(lib, "put", wraps=lib.put) as staged:
            with self.assertRaises(ValueError):
                self.library.restore(self.name, out)
            self.assertFalse(out.exists())
            with self.assertRaises(ValueError):
                self.library.export(digest(self.binding), out)
            self.assertFalse(out.exists())
        self.assertFalse(any(len(call.args[1]) == 65536 for call in staged.call_args_list))

    def test_corrupt_archive_cannot_be_reused(self):
        self.library.register(self.bundle)
        image = self.library._blob(self.base["images"]["paint"])
        image.write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            self.library.register(self.bundle)
        with self.assertRaises(ValueError):
            self.library.verify()
        with self.assertRaises(ValueError):
            self.library.restore(self.name,self.home/"restore")
        self.assertFalse((self.home/"restore").exists())

    def test_two_materials_share_files_across_registrations(self):
        self.library.register(self.item)
        self.base["id"] = "other-v001"
        self.base["title"] = "공유 테스트"
        write(self.manifest, self.base, replace=True)
        result = self.library.register(self.item)
        self.assertEqual(result["registered"], ["other-v001"])
        self.assertEqual(result["added_bytes"], 0)
        check = lib.Library(self.home).verify()
        self.assertEqual((check["families"],check["images"],check["image_references"]), (2,2,4))

    def test_bad_version_and_corrupt_receipt(self):
        self.library.register(self.bundle)
        for bad in ["paint-v000","paint-v0001"]:
            self.base["id"]=bad
            write(self.manifest,self.base,replace=True)
            with self.assertRaises(ValueError):
                self.library.register(self.item)
        (self.library.root/"00000001/receipt.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.library.verify()
        with self.assertRaises(ValueError):
            lib.Library(self.home)


if __name__ == "__main__":
    unittest.main()
