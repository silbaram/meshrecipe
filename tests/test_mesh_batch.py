"""Offline GLB batching, independent of Blender and external assets."""
from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/meshrecipe/scripts"))
import glb_stats
import group_inspect
import mesh_batch

PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def fixture(pbr=False, large=False, mixed=False):
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[0, 1, 2, 3])],
               nodes=[], meshes=[], accessors=[], bufferViews=[],
               materials=[dict(name="paint"), dict(name="glass", alphaMode="BLEND")])
    data = bytearray()

    def view(raw):
        data.extend(bytes(-len(data) % 4))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(data), byteLength=len(raw)))
        data.extend(raw)
        return len(doc["bufferViews"]) - 1

    def add(raw, kind, count, component=5126):
        doc["accessors"].append(dict(bufferView=view(raw), componentType=component, count=count, type=kind))
        return len(doc["accessors"]) - 1

    if pbr:
        doc["images"] = [dict(bufferView=view(PNG), mimeType="image/png")]
        doc["textures"] = [dict(source=0)]
        doc["extensionsUsed"] = ["KHR_materials_emissive_strength"]
        doc["materials"][0].update(emissiveTexture=dict(index=0, texCoord=1),
                                   extensions=dict(KHR_materials_emissive_strength=dict(emissiveStrength=3)))
    names = ["Deck", "Wheel", "Trim", "Glass"]
    if mixed:
        names.append("Glass rim")
    for i, name in enumerate(names):
        n = 65534 if large and i == 0 else 3
        xyz = struct.pack("<9f", i, 0, 0, i, 1, 0, i, 0, 1) + bytes(12 * (n - 3))
        attrs = dict(POSITION=add(xyz, "VEC3", n), NORMAL=add(struct.pack("<3f", 1, 0, 0) * n, "VEC3", n))
        if pbr:
            attrs.update(TEXCOORD_0=add(struct.pack("<6f", 0, 0, 1, 0, 0, 1), "VEC2", n),
                         TEXCOORD_1=add(struct.pack("<6f", 0.125, 0.25, 0, 1, 1, 0), "VEC2", n))
        ix = (add(struct.pack("<3I", 0, 1, 2), "SCALAR", 3, 5125) if i == 2 else
              add(struct.pack("<3H", 0, 1, 2), "SCALAR", 3, 5123))
        doc["meshes"].append(dict(primitives=[dict(material=int(i == 3), attributes=attrs, indices=ix)]))
        doc["nodes"].append(dict(mesh=i, name=name))
    if mixed:
        doc["nodes"].pop()
        doc["meshes"][3]["primitives"].extend(doc["meshes"].pop()["primitives"])
    doc["buffers"] = [dict(byteLength=len(data))]
    data.extend(bytes(-len(data) % 4))
    return doc, data


def encode(doc, data):
    meta = json.dumps(doc).encode()
    meta += b" " * (-len(meta) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(data), len(meta), b"JSON")
            + meta + struct.pack("<I4s", len(data), b"BIN\0") + data)


def prefix_fixture(names=("Island.Rock", "Drift.Board", "Island.Sand", "Drift.Rope")):
    doc, data = fixture()
    doc["materials"] = doc["materials"][:1]
    for node, name in zip(doc["nodes"], names, strict=True):
        node["name"] = name
        i = node["mesh"]
        primitive = doc["meshes"][i]["primitives"][0]
        primitive["material"] = 0
        doc["accessors"][primitive["attributes"]["POSITION"]].update(min=[i, 0, 0], max=[i, 1, 1])
    return encode(doc, data)


class MeshBatchTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src, self.dst = (Path(tmp.name) / name for name in ("source.glb", "merged.glb"))

    def test_flat_keep_wheel_and_whole_blended_node(self):
        doc, data = fixture(mixed=True)
        doc["meshes"][1]["name"] = "Wheel.021"
        self.src.write_bytes(encode(doc, data))
        original = self.src.read_bytes()
        report = mesh_batch.merge(self.src, self.dst, {"Wheel"})
        self.assertEqual(self.src.read_bytes(), original)
        self.assertEqual(report["kept"], ["Wheel", "Glass"])
        self.assertEqual(report["merged"], ["Deck", "Trim"])
        self.assertEqual(report["before"]["primitives"], 5)
        self.assertEqual(report["after"]["primitives"], 4)
        self.assertEqual(report["checks"]["corners_compared"], 15)
        out, _, nodes, _, _ = mesh_batch._read(self.dst)
        self.assertEqual(out["meshes"][0]["name"], "Wheel.021")
        self.assertNotIn("name", out["meshes"][1])
        self.assertEqual([n["name"] for n in out["nodes"]], ["Wheel", "Glass", mesh_batch.STATIC])
        self.assertEqual([row[0] for row in nodes["Glass"]], [1, 0])
        self.assertEqual(list(nodes[mesh_batch.STATIC][0][2]), [0, 1, 2, 3, 4, 5])

    def test_prefix_batch_keeps_inspect_groups_and_matches_interleaved_nodes(self):
        original = prefix_fixture()
        self.src.write_bytes(original)
        report = mesh_batch.merge(self.src, self.dst, set(), by_prefix=True)
        self.assertEqual(self.src.read_bytes(), original)
        self.assertEqual(report["node_map"], {
            "Island.Rock": "Island.Static", "Island.Sand": "Island.Static",
            "Drift.Board": "Drift.Static", "Drift.Rope": "Drift.Static"})
        self.assertTrue(report["checks"]["prefix_triangles_equal"])
        for path, key in ((self.src, "before"), (self.dst, "after")):
            info = group_inspect.inspect(path, {}, by_prefix=True)
            self.assertEqual(info["issues"], [])
            self.assertEqual(info["body"]["triangles"], 0)
            self.assertEqual({p: g["triangles"] for p, g in info["groups"].items()}, {"Drift": 2, "Island": 2})
            self.assertEqual(report[key]["prefix_triangles"], {"Drift": 2, "Island": 2})
        self.assertEqual(set(mesh_batch._read(self.dst)[2]), {"Island.Static", "Drift.Static"})
        legacy = self.dst.with_name("legacy.glb")
        mesh_batch.merge(self.src, legacy, set())
        self.assertEqual(set(mesh_batch._read(legacy)[2]), {mesh_batch.STATIC})

    def test_prefix_batch_reserves_protected_and_transparent_names(self):
        doc, data = fixture()
        for node, name in zip(doc["nodes"], ("Boat.Hull.L", "Boat.Hull.R", "Boat.static", "Boat.Glass")):
            node["name"] = name
        self.src.write_bytes(encode(doc, data))
        report = mesh_batch.merge(self.src, self.dst, {"Boat.static"}, by_prefix=True)
        self.assertEqual(report["kept"], ["Boat.static", "Boat.Glass"])
        self.assertEqual(report["node_map"], {
            "Boat.Hull.L": "Boat.Static_001", "Boat.Hull.R": "Boat.Static_001",
            "Boat.static": "Boat.static", "Boat.Glass": "Boat.Glass"})
        self.assertEqual(report["after"]["prefix_triangles"], {"Boat": 4})

    def test_prefix_batch_avoids_protected_child_branches_when_reinspected(self):
        fixed = ("Tern.Body", "Tern.Rock")
        kept = ("Tern.Static.Hinge", "Tern.sTaTiC_001.Pin")
        self.src.write_bytes(prefix_fixture((*fixed, *kept)))
        groups = {"Arm": dict(nodes=list(kept), parent="Tern", kind="hinge")}
        before = group_inspect.inspect(self.src, groups, True)
        audit = mesh_batch.merge(self.src, self.dst, set(kept), by_prefix=True)
        after = group_inspect.inspect(self.dst, groups, True)
        self.assertEqual(audit["node_map"]["Tern.Body"], "Tern.Static_002")
        self.assertEqual(after["issues"], [])
        self.assertEqual(after["groups"]["Arm"], before["groups"]["Arm"])
        self.assertEqual(after["groups"]["Tern"]["triangles"], 2)

    def test_prefix_batch_leaves_ungrouped_or_single_nodes_and_skips_ambiguous_pairs(self):
        for names in (("Sea.A", "Sea.B", "SEA.C", "Wave.D"),
                      ("Sea.A", "Sea.a", "Sea.C", "Wave.D"),
                      ("Sea.A", "Sea..B", "Wave.C", "Wave. D")):
            self.src.write_bytes(prefix_fixture(names))
            with self.subTest(names=names), self.assertRaises(mesh_batch.NoStaticPair):
                mesh_batch.merge(self.src, self.dst, set(), by_prefix=True)
            self.assertFalse(self.dst.exists())
        for i, name in enumerate(("Body", "Island..Hull", mesh_batch.STATIC, ".Rock")):
            self.src.write_bytes(prefix_fixture(("Island.A", "Island.B", name, "Drift.Top")))
            result = mesh_batch.merge(self.src, self.dst.with_name(f"{i}.glb"), set(), by_prefix=True)
            self.assertEqual(result["kept"], [name, "Drift.Top"])
            count = 3 if name == "Island..Hull" else 2
            self.assertEqual(result["after"]["prefix_triangles"], {"Island": count, "Drift": 1})

    def test_prefix_counts_include_ambiguous_names_kept_for_loader(self):
        self.src.write_bytes(prefix_fixture(("Island.Rock", "Island.rock", "Island.Sand", "Island.Soil")))
        report = mesh_batch.merge(self.src, self.dst, set(), by_prefix=True)
        self.assertEqual(set(report["kept"]), {"Island.Rock", "Island.rock"})
        for key in ("before", "after"):
            self.assertEqual(report[key]["prefix_triangles"], {"Island": 4})

    def test_prefix_batch_rejects_invalid_groups_before_writing(self):
        self.src.write_bytes(prefix_fixture(("Boat.Hinge", "Boat.Deck", "Boat.Trim", "Boat.Core")))
        for groups in ({"Wing": ["Boat.Missing"]},
                       {"Wing": ["Boat.Hinge"], "Arm": ["Boat.Hinge"]},
                       {"Wing": dict(nodes=["Boat.Hinge"], axis=[0, 0, 0])},
                       {"Wing": dict(nodes=["Boat.Hinge"], parent="Missing")},
                       {"Wing": dict(nodes=["Boat.Hinge"], parent="Boat"),
                        "Boat": dict(nodes=["Boat.Core"], parent="Wing")}):
            with self.subTest(groups=groups), patch.object(mesh_batch, "_write") as writer:
                with self.assertRaises(ValueError) as error:
                    mesh_batch.merge(self.src, self.dst, set(), by_prefix=True, groups=groups)
                self.assertNotIsInstance(error.exception, mesh_batch.NoStaticPair)
                writer.assert_not_called()
                self.assertFalse(self.dst.exists())

    def test_prefix_batch_detects_silent_reassignment_within_one_prefix(self):
        names = ("Tern.WingL.Hinge", "Tern.WingL.Panel", "Tern.Body", "Tern.Tail")
        self.src.write_bytes(prefix_fixture(names))
        groups = {"Wing": dict(nodes=[names[0]], parent="Tern")}
        wrong = dict.fromkeys(names[1:], "Tern.Static")
        with patch.object(mesh_batch, "_targets", return_value=wrong), self.assertRaisesRegex(
                ValueError, "그룹 소속 변경.*Tern.WingL.Panel"):
            mesh_batch.merge(self.src, self.dst, set(), by_prefix=True, groups=groups)
        self.assertFalse(self.dst.exists())

    def test_prefix_batch_detects_misrouted_geometry_even_with_equal_triangle_counts(self):
        self.src.write_bytes(prefix_fixture())
        writer = mesh_batch._write

        def swap(stream, doc, images, nodes, keep, targets):
            wrong = dict(targets)
            wrong["Island.Rock"], wrong["Drift.Board"] = wrong["Drift.Board"], wrong["Island.Rock"]
            writer(stream, doc, images, nodes, keep, wrong)

        with patch.object(mesh_batch, "_write", swap), self.assertRaises(ValueError):
            mesh_batch.merge(self.src, self.dst, set(), by_prefix=True)
        self.assertFalse(self.dst.exists())

    def test_pbr_two_uv_sets_emission_and_image(self):
        doc, data = fixture(pbr=True)
        self.src.write_bytes(encode(doc, data))
        report = mesh_batch.merge(self.src, self.dst, set())
        self.assertEqual(report["after"]["images"], 1)
        out, blobs, nodes, _, _ = mesh_batch._read(self.dst)
        self.assertEqual(out["materials"], doc["materials"])
        self.assertEqual(blobs, [PNG])
        attrs = nodes[mesh_batch.STATIC][0][1]
        self.assertEqual(attrs["TEXCOORD_1"], struct.pack("<6f", 0.125, 0.25, 0, 1, 1, 0) * 3)
        self.assertNotEqual(attrs["TEXCOORD_0"], attrs["TEXCOORD_1"])

    def test_final_index_padding_stays_outside_declared_buffer(self):
        self.src.write_bytes(encode(*fixture()))
        mesh_batch.merge(self.src, self.dst, set())
        doc, binary, _ = glb_stats.document(self.dst)
        last = doc["bufferViews"][-1]
        used = last["byteOffset"] + last["byteLength"]
        self.assertEqual(doc["buffers"][0]["byteLength"], used)
        self.assertEqual(binary, used + 2)
        self.assertEqual(self.dst.read_bytes()[-2:], b"\0\0")

    def test_rebase_switches_to_uint32(self):
        self.src.write_bytes(encode(*fixture(large=True)))
        mesh_batch.merge(self.src, self.dst, {"Wheel"})
        out, _, _ = glb_stats.document(self.dst)
        ref = out["meshes"][-1]["primitives"][0]["indices"]
        self.assertEqual(out["accessors"][ref]["componentType"], 5125)
        ix = mesh_batch._read(self.dst)[2][mesh_batch.STATIC][0][2]
        self.assertEqual(list(ix), [0, 1, 2, 65534, 65535, 65536])

    def test_group_by_material_and_keep_transmission(self):
        doc, data = fixture()
        doc["materials"][1] = dict(name="glass", extensions=dict(
            KHR_materials_transmission=dict(transmissionFactor=0.75)))
        doc["extensionsUsed"] = ["KHR_materials_transmission"]
        doc["materials"].append(dict(name="rubber"))
        doc["meshes"][1]["primitives"][0]["material"] = 2
        self.src.write_bytes(encode(doc, data))
        report = mesh_batch.merge(self.src, self.dst, set())
        self.assertEqual(report["kept"], ["Glass"])
        rows = mesh_batch._read(self.dst)[2][mesh_batch.STATIC]
        self.assertEqual([(mat, len(ix)) for mat, _, ix in rows], [(0, 6), (2, 3)])

    def test_default_material_without_material_table(self):
        doc, data = fixture()
        del doc["materials"]
        for mesh in doc["meshes"]:
            del mesh["primitives"][0]["material"]
        self.src.write_bytes(encode(doc, data))
        report = mesh_batch.merge(self.src, self.dst, {"Wheel"})
        self.assertEqual(report["kept"], ["Wheel"])
        self.assertEqual(report["after"]["materials"], 0)
        self.assertEqual(report["after"]["primitives"], 2)
        out, _, nodes, _, _ = mesh_batch._read(self.dst)
        self.assertNotIn("materials", out)
        for mesh in out["meshes"]:
            self.assertNotIn("material", mesh["primitives"][0])
        self.assertEqual(len(nodes[mesh_batch.STATIC][0][2]), 9)

    def test_default_material_is_distinct_from_material_zero(self):
        doc, data = fixture(mixed=True)
        for i in (0, 2, 3):
            del doc["meshes"][i]["primitives"][-1]["material"]
        self.src.write_bytes(encode(doc, data))
        report = mesh_batch.merge(self.src, self.dst, set())
        self.assertEqual(report["kept"], ["Glass"])
        out, _, nodes, _, _ = mesh_batch._read(self.dst)
        self.assertEqual(out["materials"], doc["materials"])
        self.assertEqual([row[0] for row in nodes["Glass"]], [1, None])
        self.assertEqual([(mat, len(ix)) for mat, _, ix in nodes[mesh_batch.STATIC]], [(None, 6), (0, 3)])

    def test_fully_clipped_mask_keeps_entire_node(self):
        doc, data = fixture(mixed=True)
        doc["materials"][1].update(alphaMode="MASK", pbrMetallicRoughness=dict(baseColorFactor=[1, 1, 1, 0]))
        doc["materials"].append(dict(doc["materials"][1], name="Visible mask", alphaCutoff=0))
        doc["meshes"][0]["primitives"][0]["material"] = 2
        self.src.write_bytes(encode(doc, data))
        report = mesh_batch.merge(self.src, self.dst, set())
        self.assertEqual(report["kept"], ["Glass"])
        self.assertEqual(report["merged"], ["Deck", "Wheel", "Trim"])
        self.assertEqual([row[0] for row in mesh_batch._read(self.dst)[2]["Glass"]], [1, 0])

    def test_missing_protected_name_nothing_to_batch_or_existing_destination(self):
        self.src.write_bytes(encode(*fixture()))
        for keep in ({"Missing"}, {"Deck", "Wheel"}):
            with self.subTest(keep=keep), self.assertRaises(ValueError):
                mesh_batch.merge(self.src, self.dst, keep)
            self.assertFalse(self.dst.exists())
        self.dst.write_bytes(b"untouched")
        with self.assertRaises(FileExistsError):
            mesh_batch.merge(self.src, self.dst, set())
        self.assertEqual(self.dst.read_bytes(), b"untouched")

    def test_unsupported_or_invalid_geometry_leaves_no_file(self):
        prim = ("meshes", 0, "primitives", 0)
        for keys, value in [
            (("animations",), [{}]), (("nodes", 0, "translation"), [1, 0, 0]),
            (("nodes", 0, "mesh"), 1), (("nodes", 0, "name"), "Trim"),
            (("nodes", 0, "name"), mesh_batch.STATIC),
            (("bufferViews", 1, "byteStride"), 12), (("accessors", 0, "sparse"), {}),
            (("accessors", 1, "count"), 2), (("accessors", 4, "componentType"), 5121),
            (("images", 0, "uri"), "external.png"), (("textures", 0, "source"), -1),
            (prim + ("mode",), 5), (prim + ("attributes", "TANGENT"), 0),
            (prim + ("attributes",), dict(POSITION=0, NORMAL=1)), (prim + ("material",), -1),
            (prim + ("material",), None),
        ]:
            doc, data = fixture(pbr=True)
            target = doc
            for key in keys[:-1]:
                target = target[key]
            target[keys[-1]] = value
            self.src.write_bytes(encode(doc, data))
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                mesh_batch.merge(self.src, self.dst, set())
            self.assertFalse(self.dst.exists())

    def test_out_of_range_indices_and_nonfinite_positions(self):
        for accessor, fmt, value in ((2, "<H", 3), (0, "<f", float("nan"))):
            doc, data = fixture()
            view = doc["bufferViews"][doc["accessors"][accessor]["bufferView"]]
            struct.pack_into(fmt, data, view["byteOffset"], value)
            self.src.write_bytes(encode(doc, data))
            with self.subTest(value=value), self.assertRaises(ValueError):
                mesh_batch.merge(self.src, self.dst, set())
            self.assertFalse(self.dst.exists())

    def test_readback_detects_winding_uv_or_image_corruption(self):
        self.src.write_bytes(encode(*fixture(pbr=True)))
        write = mesh_batch._write
        for needle, replacement in [
            (struct.pack("<6H", 0, 1, 2, 3, 4, 5), struct.pack("<6H", 0, 2, 1, 3, 4, 5)),
            (struct.pack("<2f", 0.125, 0.25), struct.pack("<2f", 0.25, 0.125)),
            (PNG, PNG[:-1] + b"\x00"),
        ]:
            def corrupt(stream, *args):
                buf = BytesIO()
                write(buf, *args)
                self.assertIn(needle, buf.getvalue())
                stream.write(buf.getvalue().replace(needle, replacement, 1))

            with self.subTest(needle=needle), patch.object(mesh_batch, "_write", corrupt), self.assertRaises(ValueError):
                mesh_batch.merge(self.src, self.dst, {"Wheel"})
            self.assertFalse(self.dst.exists())
