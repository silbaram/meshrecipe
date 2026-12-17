"""Offline checks for the opt-in PBR stage. No Blender install required."""
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import texture


class TextureTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.file = self.root / "maps.json"
        (self.root / "steel.png").write_bytes(b"sample")

    def manifest(self, group):
        self.file.write_text(json.dumps({"materials": {"본체": group}}), encoding="utf-8-sig")
        return texture.recipes(self.file)

    def test_relative_to_manifest(self):
        self.assertEqual(texture.recipes(None), {})
        self.assertEqual(self.manifest({"normal": "steel.png"}),
                         {"본체": {"normal": self.root.resolve() / "steel.png"}})

    def test_model_uv_requires_declared_slot_and_matching_source(self):
        base = {"materials":{"본체":{"base_color":"steel.png"}}}
        pin = dict(source_sha256="a"*64, slots={"본체":"DecalUV"})
        for invalid in (None, {}, dict(pin, source_sha256="invalid"), dict(pin, slots={}),
                        dict(pin, slots={"다른 재질":"UVMap"}), dict(pin, slots={"본체":" "})):
            self.file.write_text(json.dumps(dict(base, model_uv=invalid)), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "전용 UV"):
                texture.read_plan(self.file)
        self.file.write_text(json.dumps(dict(base, model_uv=pin)), encoding="utf-8")
        plans, uv = texture.read_plan(self.file)
        self.assertEqual(uv, pin)
        self.assertIn("본체", plans)
        texture.check_model_uv(uv, "a"*64, "keep")
        with self.assertRaisesRegex(ValueError, "모델"):
            texture.check_model_uv(uv, "b"*64, "auto")
        with self.assertRaisesRegex(ValueError, "replace"):
            texture.check_model_uv(uv, "a"*64, "replace")

    def test_one_uv_set_per_mesh_for_assigned_faces(self):
        uv = dict(slots={"Paint":"UVMap", "Label":"DecalUV"})
        faces = {"Body":{"Paint":10, "Label":0}, "Sign":{"Label":2}, "Glass":{"Glass":6}}
        self.assertEqual(texture.required_layers(uv, faces), {"Body":"UVMap", "Sign":"DecalUV"})
        with self.assertRaisesRegex(ValueError, "Label"):
            texture.required_layers(uv, {"Body":faces["Body"]})
        faces["Body"]["Label"] = 1
        with self.assertRaisesRegex(ValueError, "Body"):
            texture.required_layers(uv, faces)

    def test_bad_manifest(self):
        for val in ["../steel.png", "../x/steel.png", "C:\\steel.png", "//server/z.png",
                    str(self.root / "steel.png"), "https://x/q.png", "", "missing.png", 1]:
            with self.subTest(val=val), self.assertRaises(ValueError):
                self.manifest({"metallic": val})
        for invalid in [{}, None, {"color": "steel.png"}, {"normal": "maps.json"}]:
            with self.subTest(group=invalid), self.assertRaises(ValueError):
                self.manifest(invalid)
        self.file.write_text('{"materials":{"Paint":{},"Paint":{}}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "중복"):
            texture.recipes(self.file)

    def test_worker_must_apply_requested_files_and_packed_channels(self):
        plans = {"Shell":{"roughness":"r", "metallic":"m", "normal":"n"}}
        hashes = {k: sha256(k.encode()).hexdigest() for k in "rmn"}
        inputs = {k: hashes[f] for k, f in plans["Shell"].items()}
        maps = {"metallic_roughness":"packed", "normal":"normal"}
        report = {"inputs":{"Shell":inputs}, "glb":{"maps":{"Shell":maps}}}
        texture._check_maps(report, plans, hashes)
        inputs["normal"] = hashes["m"]
        with self.assertRaisesRegex(ValueError, "원본 이미지"):
            texture._check_maps(report, plans, hashes)
        inputs["normal"] = hashes["n"]
        del maps["normal"]
        with self.assertRaisesRegex(ValueError, "맵 종류"):
            texture._check_maps(report, plans, hashes)

    def test_embedded_image_binding_and_uv(self):
        # Only BIN offsets, hashes and declarations matter here. Blender checks the pixels.
        binary = bytes(60) + b"abcd"
        attrs = {"POSITION": 0, "TEXCOORD_0": 1}
        image = {"mimeType": "image/png", "bufferView": 2}
        normal = {"index": 0}
        doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": len(binary)}],
               "bufferViews": [{"buffer": 0, "byteLength": 36},
                               {"buffer": 0, "byteOffset": 36, "byteLength": 24},
                               {"buffer": 0, "byteOffset": 60, "byteLength": 4}],
               "accessors": [{"bufferView": i, "type": field, "componentType": 5126, "count": 3}
                             for i, field in enumerate(("VEC3", "VEC2"))],
               "images": [image], "textures": [{"source": 0}],
               "materials": [{"name": "Shell", "normalTexture": normal}],
               "meshes": [{"primitives": [{"attributes": attrs, "material": 0}]}]}

        def check(signature=sha256(b"abcd").hexdigest()):
            data = json.dumps(doc).encode()
            data += b" " * (-len(data) % 4)
            head = struct.pack("<4sIII4s", b"glTF", 2, 28+len(data)+len(binary), len(data), b"JSON")
            path = self.root / "model.glb"
            path.write_bytes(head + data + struct.pack("<I4s", len(binary), b"BIN\0") + binary)
            return texture.inspect_glb(path, {"Shell": {"normal": signature}})

        with patch.object(texture.glb_stats, "document", wraps=texture.glb_stats.document) as parse:
            self.assertEqual(check()["embedded_images"], 1)
        parse.assert_called_once_with(self.root / "model.glb")
        with self.assertRaises(ValueError):
            check("wrong")
        for field, key, value in [
            (normal, "index", -1), (normal, "index", False), (normal, "index", 99),
            (doc["textures"][0], "source", False), (image, "bufferView", -1),
            (attrs, "TEXCOORD_0", -1), (attrs, "TEXCOORD_0", True),
            (doc["accessors"][1], "bufferView", -1), (doc["bufferViews"][1], "byteLength", 23),
            (doc["buffers"][0], "byteLength", 63),
        ]:
            old, field[key] = field[key], value
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                check()
            field[key] = old
        for field, key, value in [(normal, "texCoord", 1), (image, "uri", "map.png")]:
            field[key] = value
            with self.assertRaises(ValueError):
                check()
            del field[key]
        del attrs["TEXCOORD_0"]
        with self.assertRaises(ValueError):
            check()


if __name__ == "__main__":
    unittest.main()
