"""Synthetic v1 material tests. No registered library or Blender is required."""
from contextlib import redirect_stderr
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import material_catalog
from material_format import MAX_IMAGE_BYTES, MAX_PIXELS, validate_binding, validate_image, validate_manifest
from material_library import Library


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(stream, size=(2, 1), depth=8, mode=0, interlace=0, palette=b"", split=False):
    header = struct.pack(">IIBBBBB", *size, depth, mode, 0, 0, interlace)
    parts = (stream[:3], stream[3:]) if split else (stream,)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header) + palette +
            b"".join(png_chunk(b"IDAT", part) for part in parts) + png_chunk(b"IEND", b""))


PNG = png(zlib.compress(b"\0\0\xff"))
# Tiny one-component JPEG, with an APP segment before its frame dimensions.
JPEG = (bytes.fromhex("ffd8 ffe1 0004 0000 ffdb 0043 00") + bytes([1])*64 +
        bytes.fromhex("ffc0 000b 08 0001 0002 01 01 11 00 ffc4 0026") +
        b"\x00\x01"+bytes(16)+b"\x10\x01"+bytes(16) +
        bytes.fromhex("ffda 0008 01 01 00 00 3f 00 3f ffd9"))
IMAGE = dict(path="src/base.png", sha256=sha256(PNG).hexdigest(), bytes=len(PNG),
             size=[2, 1], step="origin", encoding="srgb")
DOC = dict(schema=1, kind="material", id="paint-v001", title="Paint", category="enamel", tags=["도장"],
           mapping=dict(kind="tile", seams="untested"), rights=dict(license=None, redistribution="unknown"),
           steps=dict(origin=dict(method="future-tool", inputs=[], requested_size=[2048, 2048]),
                      derived=dict(method="estimated", inputs=["base"])),
           images=dict(base=IMAGE, rough=dict(IMAGE, path="r.png", encoding="scalar_r", step="derived")),
           maps=dict(base_color="base", roughness="rough"))
SLOT = dict(id=DOC["id"], manifest_sha256="a"*64, channels=["base_color", "roughness"])
BINDING = dict(schema=1, kind="material-binding", model="test", source_sha256="b"*64,
               status="comparison", slots={"06 • Paint": SLOT})


class MaterialFormatTest(unittest.TestCase):
    def check_blob(self, data, name="b.png", size=(2, 1)):
        with tempfile.TemporaryDirectory() as root:
            blob = Path(root) / "이미지"
            blob.write_bytes(data)
            row = dict(IMAGE, path=name, size=list(size), bytes=len(data), sha256=sha256(data).hexdigest())
            self.assertEqual(validate_image(blob, row), data)

    def test_png_stream_with_matching_crc_and_sha(self):
        valid = zlib.compress(b"\0\0\xff")
        for stream in (b"corrupt stream", valid[:-1], valid + b"extra", zlib.compress(b"\0\0"),
                       zlib.compress(bytes(100_000)), zlib.compress(b"\x05\0\0")):
            with self.subTest(stream=stream), self.assertRaisesRegex(ValueError, "PNG"):
                self.check_blob(png(stream))
        with self.assertRaisesRegex(ValueError, "픽셀 수"):
            self.check_blob(png(valid, size=(65535, 65535)), size=(65535, 65535))
        with patch("material_format._png_pixels", side_effect=AssertionError("premature decode")):
            with self.assertRaisesRegex(ValueError, "크기"):
                self.check_blob(png(valid, size=(8192, 8192)))

    def test_adam7_high_depth_and_packed_palette(self):
        # A 3x3 Adam7 image has six non-empty rows across five passes.
        rows = b"".join(bytes([i % 5]) + bytes(2 * w) for i, w in enumerate((1, 1, 2, 1, 1, 3)))
        self.check_blob(png(zlib.compress(rows), (3, 3), 16, interlace=1, split=True), size=(3, 3))
        palette = png_chunk(b"PLTE", bytes(6))
        packed = zlib.compress(b"\0\x1f")  # 0, 1, then unused padding bits.
        self.check_blob(png(packed, depth=2, mode=3, palette=palette))
        with self.assertRaisesRegex(ValueError, "PLTE"):
            self.check_blob(png(packed, depth=2, mode=3))
        with self.assertRaisesRegex(ValueError, "팔레트"):
            self.check_blob(png(zlib.compress(b"\x01\x01\x01"), mode=3, palette=palette))

    def test_bad_png_chunk_and_transparency_with_valid_crc(self):
        stream = zlib.compress(b"\0\0\xff")
        transparent = png_chunk(b"tRNS", b"\0\xff")
        self.check_blob(png(stream, palette=transparent))
        for chunks in (png_chunk(b"a123", b""), png_chunk(b"tRNS", b"\0"),
                       png_chunk(b"tRNS", b"\x01\0"), transparent * 2):
            with self.subTest(chunks=chunks), self.assertRaisesRegex(ValueError, "PNG"):
                self.check_blob(png(stream, palette=chunks))
        palette = png_chunk(b"PLTE", bytes(3))
        with self.assertRaisesRegex(ValueError, "PNG"):
            self.check_blob(png(zlib.compress(bytes(3)), mode=3, palette=palette+transparent))

    def test_jpeg_single_complete_frame_ignores_metadata_markers(self):
        self.check_blob(JPEG.replace(b"\xff\xe1\0\x04\0\0", b"\xff\xe1\0\x04\xff\xd9"), "b.jpg")
        for bad in (JPEG+JPEG, JPEG[:-3]+b"\xff\xd9\xff\xd9", JPEG[:-3]+b"\xff\xd0\xff\xd9"):
            with self.subTest(size=len(bad)), self.assertRaisesRegex(ValueError, "JPEG"):
                self.check_blob(bad, "b.jpg")

    def test_jpeg_requires_a_successful_decode(self):
        # Keep SOF/SOS/EOI and segment lengths intact, invalidate the quantization table.
        with self.assertRaisesRegex(ValueError, "JPEG"):
            self.check_blob(JPEG.replace(b"\xff\xdb", b"\xff\xe1"), "b.jpg")
        with patch.dict(sys.modules, PIL=None), patch("material_format._WIC_CHECKED", set()), \
             patch("material_format.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError, "Pillow"):
                self.check_blob(JPEG, "b.jpg")

    def test_bad_pixels_rejected_on_import_verify_and_preview(self):
        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            folder = home / "input"
            (folder / "src").mkdir(parents=True)
            bad = png(b"corrupt stream")
            doc = deepcopy(DOC)
            doc["images"]["base"].update(bytes=len(bad), sha256=sha256(bad).hexdigest())
            (folder / "src/base.png").write_bytes(bad)
            (folder / "r.png").write_bytes(PNG)
            (folder / "manifest.json").write_text(json.dumps(doc), encoding="utf-8")
            library = Library(home)
            with self.assertRaisesRegex(ValueError, "PNG"):
                library.register(folder)
            self.assertFalse(library.root.exists())
            # Simulate an older registration that trusted checksums alone.
            with patch("material_library.validate_image"):
                library.register(folder)
            with self.assertRaisesRegex(ValueError, "PNG"):
                library.verify()
            row, = material_catalog.rows(home)
            with redirect_stderr(StringIO()):
                self.assertEqual(set(material_catalog.previews(library, row)), {"roughness"})

    def test_valid_without_mutation(self):
        for check, value in ((validate_manifest, DOC), (validate_binding, BINDING)):
            original = deepcopy(value)
            check(value)
            self.assertEqual(original, value)
        validate_manifest(dict(DOC, mapping=dict(kind="model_uv", source_sha256="a"*64, uv_name="UV")))
        validate_manifest(dict(DOC, maps=dict(roughness="rough")))

    def test_invalid_fields_paths_and_graph(self):
        for key, invalid in (
            ("schema", True), ("kind", "part"), ("tags", ["x", "x"]), ("id", "../paint-v001"),
            ("mapping", {"kind":"model_uv"}), ("mapping.width_mm", float("inf")),
            ("rights.redistribution", "permitted"), ("reference", {"roughness":-0.3}),
            ("images.base.path", "D:/a.png"), ("images.base.path", "CON/a.jpg"),
            ("images.base.path", "../a.png"), ("images.base.path", "R.png"),
            ("images.base.size", [2, True]), ("images.base.step", "missing"),
            ("images.base.sha256", "bad"), ("images.base.bytes", 0),
            ("images.base.bytes", MAX_IMAGE_BYTES+1), ("images.base.size", [MAX_PIXELS+1, 1]),
            ("maps.base_color", "rough"), ("maps.normal", "missing"), ("maps.x", "base"),
            ("steps.derived.inputs", ["missing"]), ("steps.origin.inputs", ["rough"]),
            ("steps.origin.parameters", {"n":float("nan")}), ("steps.origin.requested_size", [0, 2]),
        ):
            with self.subTest(key=key, value=invalid), self.assertRaises(ValueError):
                doc = deepcopy(DOC)
                *parents, field = key.split(".")
                row = doc
                for k in parents:
                    row = row[k]
                row[field] = invalid
                validate_manifest(doc)

    def test_mismatched_scalar_sizes(self):
        doc = deepcopy(DOC)
        doc["images"]["metal"] = dict(IMAGE, path="m.png", size=[1, 2], sha256="b"*64, encoding="scalar_r")
        doc["maps"]["metallic"] = "metal"
        with self.assertRaisesRegex(ValueError, "roughness / metallic"):
            validate_manifest(doc)

    def test_shared_bytes_cannot_have_conflicting_sizes_or_formats(self):
        for change in (dict(bytes=1), dict(size=[1, 2]), dict(path="b.jpg")):
            doc = deepcopy(DOC)
            doc["images"]["rough"].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "같은 이미지"):
                validate_manifest(doc)

    def test_shared_processing_steps_and_cycles(self):
        doc = deepcopy(DOC)
        doc["images"]["source"] = dict(IMAGE, path="source.png")
        doc["steps"]["derived"]["inputs"].append("source")
        doc["images"]["second"] = dict(doc["images"]["rough"], path="second.png")
        validate_manifest(doc)
        doc["steps"]["origin"]["inputs"].append("second")
        with self.assertRaisesRegex(ValueError, "cycle"):
            validate_manifest(doc)

    def test_binding_contract(self):
        for change in [dict(slots={}), dict(status="recommended"), dict(source_sha256="x"), dict(schema=2)]:
            with self.assertRaises(ValueError):
                validate_binding(dict(BINDING, **change))
        for change in [dict(manifest_sha256=""), dict(channels=[]), dict(channels=["normal"]*2),
                       dict(channels=[[]]), dict(id="paint")]:
            with self.assertRaises(ValueError):
                validate_binding(dict(BINDING, slots={"slot":dict(SLOT, **change)}))

    def test_blob_identity_and_container(self):
        with tempfile.TemporaryDirectory() as root:
            blob = Path(root) / "blob"
            for name, data in (("b.png", PNG), ("b.jpg", JPEG), ("b.jpeg", JPEG)):
                with self.subTest(name=name):
                    blob.write_bytes(data)
                    row = dict(IMAGE, path=name, bytes=len(data), sha256=sha256(data).hexdigest())
                    validate_image(blob, row)
                    for mismatch in (dict(size=[1, 2]), dict(bytes=1), dict(sha256="e"*64),
                                     dict(path="b.jpg" if data == PNG else "b.png")):
                        with self.assertRaises(ValueError):
                            validate_image(blob, dict(row, **mismatch))
                    for bad in (data[:16], data[:-1], data[:10]+b"\xff\xff"+data[12:]):
                        blob.write_bytes(bad)
                        broken = dict(row, bytes=len(bad), sha256=sha256(bad).hexdigest())
                        with self.assertRaises(ValueError):
                            validate_image(blob, broken)


if __name__ == "__main__":
    unittest.main()
