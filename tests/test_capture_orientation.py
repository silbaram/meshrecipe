"""Keep PNG game captures visible when their displayed orientation is uncertain."""
from base64 import b64encode
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import compare
from records import write
from test_silhouette import rectangle


def exif(tiff):
    chunk = b"eXIf" + tiff
    return struct.pack(">I", len(tiff)) + chunk + struct.pack(">I", zlib.crc32(chunk))


def orientation(value, order="<"):
    marker = b"II" if order == "<" else b"MM"
    return exif(marker + struct.pack(order + "HIHHHIHHI", 42, 8, 1, 274, 3, 1, value, 0, 0))


class CaptureOrientationTest(unittest.TestCase):
    def test_png_exif_controls_game_comparison_only(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        rectangle(root / "a.png", size=(128, 64))
        png = (root / "a.png").read_bytes()
        meta = dict(camera_matrix=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
                    fov_deg=60, subject_position_m=[0, 0, 0])
        write(root / "shots.json", [dict(name="test", base="a.png", refined="b.png",
                                         base_meta=meta, refined_meta=meta)])
        upright = orientation(1)
        cases = [
            ("none", b"", "match"),
            ("no orientation tag", exif(bytes.fromhex("49492a00 08000000 0000 00000000")), "match"),
            ("upright", upright, "match"),
            ("big endian", orientation(1, ">"), "match"),
            ("rotated", orientation(6), "unverified"),
            ("mirrored", orientation(2, ">"), "unverified"),
            ("invalid orientation", orientation(0), "unverified"),
            ("truncated directory", exif(b"II*\0"), "unverified"),
            ("invalid offset", exif(bytes.fromhex("49492a00 ffffffff")), "unverified"),
            ("invalid chunk length", b"\xff" * 4 + upright[4:], "unverified"),
            ("invalid CRC", upright[:-1] + bytes([upright[-1] ^ 1]), "unverified"),
            ("duplicate chunks", upright + upright, "unverified"),
            ("conflicting chunks", upright + orientation(8), "unverified"),
        ]
        for name, chunk, status in cases:
            with self.subTest(case=name):
                # PNG eXIf can follow the IHDR or the IDAT sequence.
                offset = -12 if name == "mirrored" else 33
                image = png[:offset] + chunk + png[offset:]
                path = root / "b.png"
                path.write_bytes(image)
                page = compare.game_views(root / "shots.json", ["A", "B"])
                self.assertIn(f'data-status="{status}"', page)
                self.assertIn(b64encode(image).decode("ascii"), page)
                self.assertEqual(compare.embed(path)[1], (128, 64))
                self.assertEqual(path.read_bytes(), image)
