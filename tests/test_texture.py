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
