"""Offline checks for GLB storage metrics."""
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
from glb_stats import encoded_chunks, measure


def document():
    return dict(
        asset=dict(version="2.0"),
        meshes=[dict(primitives=[dict(attributes=dict(POSITION=i)) for i in indices])
                for indices in ((0, 0), (0, 1))],
        nodes=[dict(mesh=0), dict(mesh=0), dict(mesh=1)],
        accessors=[dict(bufferView=i, type="VEC3", componentType=5126, count=n)
                   for i, n in enumerate((3, 6, 3))],
        bufferViews=[dict(buffer=0, byteLength=36),
                     dict(buffer=0, byteOffset=36, byteLength=92, byteStride=16),
                     dict(buffer=0, byteOffset=128, byteLength=36)],
        buffers=[dict(byteLength=164)])


def encode(doc):
    raw = json.dumps(doc).encode()
    raw += b" " * (-len(raw) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, len(raw) + 28 + 164, len(raw), b"JSON")
            + raw + struct.pack("<I4s", 164, b"BIN\0") + bytes(164))


class GlbStatsTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "model.glb"

    def test_shared_positions_count_once_and_unreferenced_data_is_ignored(self):
        blob = encode(document())
        self.path.write_bytes(blob)
        self.assertEqual(measure(self.path), dict(bytes=len(blob), vertices=9, primitives=4))

    def test_encoded_chunks_preserve_declared_length_and_pad_each_part(self):
        for length in (9, 12):
            doc = dict(name="본체", buffers=[dict(byteLength=length)])
            parts = [memoryview(b"abc"), bytearray(b"12345")]
            meta = ('{"name":"본체","buffers":[{"byteLength":%d}]}' % length).encode()
            meta += b" " * (-len(meta) % 4)
            expected = (struct.pack("<4sIII4s", b"glTF", 2, 40 + len(meta), len(meta), b"JSON")
                        + meta + struct.pack("<I4s", 12, b"BIN\0") + b"abc\x0012345\x00\x00\x00")
            with self.subTest(length=length):
                self.assertEqual(b"".join(encoded_chunks(doc, parts)), expected)
                self.assertEqual(doc["buffers"][0]["byteLength"], length)

    def test_encoder_rejects_nonfinite_json(self):
        with self.assertRaises(ValueError):
            encoded_chunks(dict(buffers=[dict(byteLength=4)], value=float("nan")), [b"data"])

    def test_invalid_container(self):
        blob = encode(document())
        for data in (blob[:12], blob[:-1], blob + b"    ", b"bad!" + blob[4:],
                     blob[:4] + bytes(4) + blob[8:], blob.replace(b"JSON", b"TEXT"),
                     blob.replace(b"BIN\0", b"junk"), blob[:20] + b"!" + blob[21:],
                     blob[:12] + b"\xff" * 4 + blob[16:]):
            with self.subTest(header=data[:24]), self.assertRaises(ValueError):
                self.path.write_bytes(data)
                measure(self.path)

    def test_invalid_metadata(self):
        position = ("meshes", 0, "primitives", 0, "attributes", "POSITION")
        for path, value in [
            (("meshes",), []), (("meshes", 0, "primitives"), []),
            (("buffers", 0, "byteLength"), 100), (("bufferViews", 1, "byteStride"), 8),
            (("bufferViews", 1, "byteLength"), 91), (("accessors", 0, "type"), "SCALAR"),
            (("accessors", 0, "bufferView"), -1), (("accessors", 0, "count"), 0),
            (("accessors", 0, "count"), True), (("accessors", 0, "count"), 1.5),
            (position, -1), (position, 3), (position, True), (position, "0"), (position, None),
        ]:
            doc = document()
            target = doc
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                self.path.write_bytes(encode(doc))
                measure(self.path)
