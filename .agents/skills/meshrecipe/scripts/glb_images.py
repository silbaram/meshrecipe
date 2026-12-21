# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender worker for embedded PBR images. Never re-export the source geometry."""
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import glb_stats
import pbr_maps
import targets
from records import copy, digest, write


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def views(path):
    doc, binary, total = glb_stats.document(path)
    return doc, _parts(path, doc, binary, total)


def measured_views(path):
    doc, binary, total, stats = glb_stats.measured_document(path)
    return doc, _parts(path, doc, binary, total), stats


def _parts(path, doc, binary, total):
    length = doc["buffers"][0]["byteLength"]
    with path.open("rb") as stream:
        stream.seek(total - binary)
        data = memoryview(stream.read(length))
    parts = []
    for view in doc["bufferViews"]:
        start = view.get("byteOffset", 0)
        end = start + view["byteLength"]
        check(view["buffer"] == 0 and start % 4 == 0 and 0 <= start < end <= len(data),
              "GLB bufferView 범위 오류")
        parts.append(data[start:end])
    return parts


def inspect(doc):
    allowed = {"KHR_materials_ior", "KHR_materials_transmission", "KHR_materials_emissive_strength"}
    check(not doc.get("animations") and not doc.get("skins") and len(doc["scenes"]) == 1
          and set(doc.get("extensionsUsed", [])) <= allowed
          and set(doc.get("extensionsRequired", [])) <= allowed, "지원하지 않는 GLB 확장 또는 동적 장면")
    images = doc.get("images", [])
    slots = {im["bufferView"] for im in images if "uri" not in im}
    check(images and len(slots) == len(images) and all(0 <= i < len(doc["bufferViews"]) for i in slots),
          "서로 다른 내장 이미지 버퍼가 필요합니다.")
    for acc in doc["accessors"]:
        check("sparse" not in acc and acc["bufferView"] not in slots, "지원하지 않는 GLB 접근자")
    bindings, required = {}, {}
    for index, mat in enumerate(doc.get("materials", [])):
        pbr = mat.get("pbrMetallicRoughness", {})
        ext = mat.get("extensions", {})
        check("emissiveTexture" not in mat and "occlusionTexture" not in mat and ext.keys() <= allowed
              and "transmissionTexture" not in ext.get("KHR_materials_transmission", {}),
              "기본색·금속성/거칠기·노멀 맵만 지원합니다.")
        for key, ref in (("base_color", pbr.get("baseColorTexture")),
                         ("metallic_roughness", pbr.get("metallicRoughnessTexture")),
                         ("normal", mat.get("normalTexture"))):
            if ref is None:
                continue
            uv, tex = ref.get("texCoord", 0), ref["index"]
            check(uv in (0, 1) and not ref.get("extensions") and 0 <= tex < len(doc["textures"]),
                  "텍스처 참조 또는 UV 형식 오류")
            src = doc["textures"][tex]["source"]
            row = bindings.setdefault(src, dict(role=key, bindings=[]))
            check(row["role"] == key, "한 이미지를 여러 종류의 맵으로 사용할 수 없습니다.")
            row["bindings"].append(dict(material=mat.get("name", index), material_index=index, texCoord=uv))
            required.setdefault(index, set()).add(f"TEXCOORD_{uv}")
    check(bindings.keys() == set(range(len(images))), "연결되지 않은 이미지 또는 잘못된 참조")
    shapes = []
    for mesh in doc["meshes"]:
        count, layers = 0, set()
        for prim in mesh["primitives"]:
            attrs = prim["attributes"]
            check(prim.get("mode", 4) == 4 and not prim.get("targets") and not prim.get("extensions")
                  and required.get(prim.get("material"), set()) <= attrs.keys(), "삼각형 또는 UV 참조 오류")
            n = doc["accessors"][prim.get("indices", attrs["POSITION"])]["count"]
            check(n > 0 and n % 3 == 0, "잘못된 삼각형 수")
            count += n // 3
            layers.update(k for k in attrs if k.startswith("TEXCOORD_"))
        shapes.append((count, len(layers)))
    objects = Counter(shapes[node["mesh"]] for node in doc["nodes"] if "mesh" in node)
    return bindings, objects


def resize(blob, mime, row, limit, folder, *, cap=None):
    png = mime == "image/png"
    check((png and blob.startswith(b"\x89PNG\r\n\x1a\n") and len(blob) >= 33)
          or (mime == "image/jpeg" and blob.startswith(b"\xff\xd8\xff")), "내장 PNG/JPEG 형식 오류")
    row.update(after=row["before"], before_bytes=len(blob), mime=mime)
    if max(row["before"]) <= row["limit"]:
        return blob
    if png:
        # _read supplies opaque RGB. Never discard PNG alpha or palette transparency.
        offset = 8
        check(blob[25] in (0, 2, 3), "알파 PNG는 축소할 수 없습니다.")
        while offset < len(blob):
            check(blob[offset+4:offset+8] != b"tRNS", "투명 PNG는 축소할 수 없습니다.")
            offset += 12 + int.from_bytes(blob[offset:offset+4], "big")
    else:
        check(row["role"] == "base_color", "JPEG 데이터 맵의 손실 재압축은 지원하지 않습니다.")
    path = folder / ("map.png" if png else "map.jpg")
    path.write_bytes(blob)
    pixels, high = pbr_maps._read(path)
    check(list(pixels.shape[1::-1]) == row["before"], "입력 이미지 해상도 불일치")
    result = pbr_maps.resize(pixels, row["role"], limit, row["tier"], consume=True, cap=cap)
    del pixels
    h, w = result.shape[:2]
    row["after"] = [w, h]
    if png:
        pbr_maps._save_rgb(path, result, high)
    else:
        image = bpy.data.images.new("Base color", width=w, height=h, alpha=False, is_data=True)
        try:
            image.pixels.foreach_set(result.ravel())
            image.filepath_raw = str(path)
            image.file_format = "JPEG"
            image.save(quality={2048: 93, 4096: 96}.get(limit, 90))
        finally:
            bpy.data.images.remove(image)
    return path.read_bytes()


def pack(path, doc, parts):
    size = 0
    for view, data in zip(doc["bufferViews"], parts):
        view.update(byteOffset=size, byteLength=len(data))
        size += len(data) + (-len(data) % 4)
    doc["buffers"][0]["byteLength"] = size
    chunks = glb_stats.encoded_chunks(doc, parts)
    with path.open("xb") as out:
        out.writelines(chunks)


def load_scene(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    check("FINISHED" in bpy.ops.import_scene.gltf(filepath=str(path), merge_vertices=False),
          "GLB 재입력 실패")
    return bpy.context.scene


def capture(scene, objects):
    """Record actual shader connections once per Blender material and UV layout."""
    meshes = [o.data for o in scene.objects if o.type == "MESH"]
    check(objects == Counter((len(m.loop_triangles), len(m.uv_layers)) for m in meshes),
          "GLB 재입력 후 오브젝트별 삼각형 또는 UV 레이어 수 불일치")
    actual, hashes, seen = {}, {}, set()
    for mesh in meshes:
        layout = tuple(layer.name for layer in mesh.uv_layers)
        for mat in mesh.materials:
            if not mat or not mat.node_tree or (mat, layout) in seen:
                continue
            seen.add((mat, layout))
            for node in mat.node_tree.nodes:
                if node.type != "TEX_IMAGE":
                    continue
                image, vector = node.image, node.inputs["Vector"]
                check(image and image.packed_file and min(image.size) > 0, "재입력 이미지 누락")
                if image not in hashes:
                    hashes[image] = sha256(image.packed_file.data).hexdigest()
                uv = 0
                if vector.is_linked:
                    source = vector.links[0].from_node
                    check(source.type == "UVMAP", "지원하지 않는 UV 변환")
                    uv = mesh.uv_layers.find(source.uv_map)
                links = tuple(sorted((link.to_node.type, link.to_socket.identifier)
                                     for link in node.outputs["Color"].links))
                check(links and 0 <= uv < len(layout), "재질 이미지 또는 UV 연결 누락")
                space = image.colorspace_settings.name
                role = "base_color" if space == "sRGB" else (
                    "normal" if any(kind == "NORMAL_MAP" for kind, _ in links) else "metallic_roughness")
                key = (mat.name, role, uv, space, links)
                value = (hashes[image], tuple(image.size))
                check(actual.setdefault(key, value) == value, "서로 다른 이미지 연결 충돌")
    return actual


def source_images(path, objects, bindings, doc, parts):
    scene = load_scene(path)
    actual = capture(scene, objects)
    # glTF names are optional and non-unique. Match the encoded bytes on the
    # imported materials instead, including every user of a shared texture.
    tiers = pbr_maps.material_tiers(scene, {key[0] for key in actual})
    users = {}
    for (name, role, uv, space, _), (signature, size) in actual.items():
        check(space == ("sRGB" if role == "base_color" else "Non-Color"), "이미지 색 공간 오류")
        key = (signature, role, uv)
        user = (tiers[name], size)
        users[key] = min(users.get(key, user), user)
    for index, row in bindings.items():
        slot = doc["images"][index]["bufferView"]
        signature = sha256(parts[slot]).hexdigest()
        matches = []
        for b in row["bindings"]:
            found = users.get((signature, row["role"], b["texCoord"]))
            check(found, "원본 GLB의 재질·맵·UV 연결 불일치")
            matches.append(found)
        tier, size = min(matches)
        row.update(source_sha256=signature, tier=tier, before=list(size))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return actual


def reimport(path, objects, rows, source):
    actual = capture(load_scene(path), objects)
    replacements = {(row["source_sha256"], row["role"], binding["texCoord"]):
                    (row["sha256"], tuple(row["after"]))
                    for row in rows for binding in row["bindings"]}
    expected = {key: replacements[(signature, key[1], key[2])] for key, (signature, _) in source.items()}
    check(actual == expected, "재입력한 재질별 이미지·색 공간·UV 연결 불일치")
    return dict(passed=True, objects=sum(objects.values()), image_bindings=len(actual))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, choices=targets.TEXTURE_LIMITS, required=True)
    parser.add_argument("--budget", type=int)
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    src, out = args.source, args.out
    check(bpy.app.background and all(p.name == "build.log" for p in out.iterdir()), "새 작업 폴더가 필요합니다.")
    source_sha = digest(src)
    doc, parts, before = measured_views(src)
    bindings, objects = inspect(doc)
    triangles = sum(n * count for (n, _), count in objects.items())
    check(triangles and (args.budget is None or triangles <= args.budget),
          f"삼각형 {triangles:,}개가 상한 {args.budget}개를 초과합니다. 이미지 최적화는 형상을 변경하지 않습니다.")
    source = source_images(src, objects, bindings, doc, parts)
    rows = []
    with TemporaryDirectory(dir=out) as scratch:
        folder = Path(scratch)
        for i, im in enumerate(doc["images"]):
            slot, row = im["bufferView"], bindings[i]
            row["limit"] = targets.map_limit(row["role"], args.limit, row["tier"])
            data = resize(bytes(parts[slot]), im["mimeType"], row, args.limit, folder)
            parts[slot] = data
            rows.append(dict(row, index=i, after_bytes=len(data), sha256=sha256(data).hexdigest()))
        candidate = folder / "model.glb"
        if any(r["before"] != r["after"] for r in rows):
            pack(candidate, doc, parts)
        else:
            copy(src, candidate)
        actual, binary, total, after = glb_stats.measured_document(candidate)
        check(after["bytes"] <= before["bytes"], "재포장한 GLB 용량이 증가해 원본을 유지합니다.")
        check((actual, _parts(candidate, actual, binary, total)) == (doc, parts),
              "GLB 메타데이터 또는 버퍼 검증 실패")
        result = reimport(candidate, objects, rows, source)
        check(source_sha == digest(src), "작업 중 원본 GLB가 변경되었습니다.")
        candidate.rename(out / "model.glb")
    write(out / "audit.json", dict(passed=True, source_sha256=source_sha, triangles=triangles,
          before_glb=before, after_glb=after, images=rows, limit=args.limit, budget=args.budget,
          roundtrip=result, glb_sha256=digest(out / "model.glb")))


if __name__ == "__main__":
    main()
