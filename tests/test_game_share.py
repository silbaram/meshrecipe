"""Translated mesh sharing, round-trip checks and conservative fallbacks."""
from io import BytesIO
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import game_share
import glb_stats
from test_mesh_batch import encode, fixture, PNG


def offset(doc, mesh, key):
    p = doc["meshes"][mesh]["primitives"][0]
    ref = p["indices"] if key == "indices" else p["attributes"][key]
    return doc["bufferViews"][doc["accessors"][ref]["bufferView"]]["byteOffset"]


class GameShareTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name) / "source.glb"
        self.dst = Path(tmp.name) / "shared.glb"

    def run_share(self, doc, data):
        original = encode(doc, data)
        self.src.write_bytes(original)
        result = game_share.share(self.src, self.dst)
        self.assertEqual(self.src.read_bytes(), original)
        self.assertTrue(result["passed"])
        json.dumps(result, allow_nan=False)
        return result

    def test_translated_index_widths_both_uv_sets_and_embedded_image(self):
        doc, data = fixture(pbr=True)
        doc["meshes"][0]["name"] = "bolt"
        with patch.object(glb_stats, "document", wraps=glb_stats.document) as parse:
            result = self.run_share(doc, data)
        self.assertEqual(parse.call_args_list, [call(self.src), call(self.dst)])
        self.assertEqual(result["groups"], [dict(master="Deck", nodes=["Deck", "Wheel", "Trim"])])
        self.assertEqual(result["duplicate_nodes"], 2)
        self.assertEqual((result["meshes_before"], result["meshes_after"]), (4, 2))
        self.assertLess(result["bytes_after"], result["bytes_before"])
        self.assertEqual(glb_stats.measure(self.dst)["vertices"], 6)
        out = glb_stats.document(self.dst)[0]
        self.assertEqual(out["nodes"], [
            dict(name="Deck", mesh=0), dict(name="Wheel", mesh=0, translation=[1, 0, 0]),
            dict(name="Trim", mesh=0, translation=[2, 0, 0]), dict(name="Glass", mesh=1)])
        self.assertEqual(out["meshes"][0]["name"], "bolt")
        self.assertEqual(len(out["accessors"]), 10)
        self.assertEqual(out["materials"], doc["materials"])
        self.assertEqual(self.dst.read_bytes().count(PNG), 1)

    def test_reordered_scene_and_vertex_tables_preserve_world_corners(self):
        doc, data = fixture(pbr=True)
        doc["scenes"][0]["nodes"] = [2, 3, 1, 0]
        for key, width in (("POSITION", 12), ("TEXCOORD_0", 8), ("TEXCOORD_1", 8)):
            i = offset(doc, 1, key)
            data[i:i + 2 * width] = data[i + width:i + 2 * width] + data[i:i + width]
        struct.pack_into("<3H", data, offset(doc, 1, "indices"), 1, 0, 2)
        result = self.run_share(doc, data)
        self.assertEqual(result["duplicate_nodes"], 2)
        out = glb_stats.document(self.dst)[0]
        self.assertEqual(out["scenes"], doc["scenes"])
        self.assertEqual([n["translation"] for n in out["nodes"][:2]], [[-2, 0, 0], [-1, 0, 0]])

    def test_float32_noise_only_and_unassigned_material(self):
        doc, data = fixture()
        del doc["materials"]
        for mesh in doc["meshes"]:
            del mesh["primitives"][0]["material"]
        struct.pack_into("<f", data, offset(doc, 1, "POSITION") + 12, 1.0000001)
        struct.pack_into("<f", data, offset(doc, 2, "POSITION") + 12, 2.00001)
        struct.pack_into("<3H", data, offset(doc, 3, "indices"), 0, 2, 1)
        result = self.run_share(doc, data)
        self.assertEqual(result["duplicate_nodes"], 1)
        self.assertEqual(result["groups"][0]["nodes"], ["Deck", "Wheel"])

    def test_all_primitives_must_use_one_translation(self):
        for delta in (0, 1):
            doc, data = fixture()
            start = offset(doc, 3, "POSITION")
            for i in range(3):
                struct.pack_into("<f", data, start + i * 12, 3 + delta)
            doc["meshes"][2]["primitives"][0]["material"] = 1
            for i in range(2):
                doc["meshes"][i]["primitives"].extend(doc["meshes"][i + 2]["primitives"])
            doc["meshes"] = doc["meshes"][:2]
            doc["nodes"] = doc["nodes"][:2]
            doc["scenes"][0]["nodes"] = [0, 1]
            with self.subTest(delta=delta):
                result = self.run_share(doc, data)
                self.assertEqual(result["duplicate_nodes"], 1 if delta == 0 else 0)
            self.dst.unlink()

    def test_attribute_mismatch_even_unused_uv_is_a_byte_exact_noop(self):
        doc, data = fixture(pbr=True)
        struct.pack_into("<f", data, offset(doc, 1, "TEXCOORD_0") + 16, .125)
        struct.pack_into("<f", data, offset(doc, 2, "TEXCOORD_1") + 16, .5)
        struct.pack_into("<f", data, offset(doc, 2, "NORMAL") + 24, -1)
        result = self.run_share(doc, data)
        self.assertEqual(result["shape_candidates"], 2)
        self.assertEqual(result["duplicate_nodes"], 0)
        self.assertEqual(result["groups"], [])
        self.assertEqual(self.dst.read_bytes(), self.src.read_bytes())
        self.assertEqual(result["skipped_by_attribute"]["TEXCOORD_0"], 1)
        self.assertIn("NORMAL+TEXCOORD_1", result["skipped_by_attribute"])

    def test_material_name_texture_binding_or_parameter_change_prevents_sharing(self):
        for override in (dict(name="custom"), dict(emissiveTexture=dict(index=0, texCoord=0)),
                         dict(doubleSided=True), dict()):
            doc, data = fixture(pbr=True)
            doc["materials"].append(dict(doc["materials"][0], **override))
            doc["meshes"][1]["primitives"][0]["material"] = 2
            with self.subTest(override=override):
                result = self.run_share(doc, data)
                self.assertEqual(result["duplicate_nodes"], 1 if override else 2)
            self.dst.unlink()

    def test_unsupported_input_and_existing_destination(self):
        doc, data = fixture()
        doc["nodes"][0]["translation"] = [1, 2, 3]
        self.src.write_bytes(encode(doc, data))
        with self.assertRaises(ValueError):
            game_share.share(self.src, self.dst)
        self.assertFalse(self.dst.exists())
        self.src.write_bytes(encode(*fixture()))
        self.dst.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            game_share.share(self.src, self.dst)
        self.assertEqual(self.dst.read_bytes(), b"existing")

    def test_corrupt_translation_or_image_on_readback_removes_incomplete_file(self):
        self.src.write_bytes(encode(*fixture(pbr=True)))
        write = game_share._write
        for needle, replacement in ((b'"translation":[1.', b'"translation":[3.'), (PNG, bytes(len(PNG)))):
            def corrupt(stream, *args):
                buffer = BytesIO()
                write(buffer, *args)
                self.assertIn(needle, buffer.getvalue())
                stream.write(buffer.getvalue().replace(needle, replacement, 1))

            with self.subTest(needle=needle), patch.object(game_share, "_write", corrupt):
                with self.assertRaises(ValueError):
                    game_share.share(self.src, self.dst)
                self.assertFalse(self.dst.exists())
