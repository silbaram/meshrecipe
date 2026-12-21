# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Export and independently reimport static GLBs in one disposable Blender process."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack, contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bpy
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import glb_images
from batch_check import declared
from glb_images import check
from glb_stats import measure
from pbr_uv import _buffer
from records import digest, write


def snapshot(shapes):
    """Preserve corner order so a UV swap, a flipped face or a material swap fails."""
    bpy.context.view_layer.update()
    scene = bpy.context.scene
    rows, groups, names = {}, defaultdict(set), set()
    for obj in scene.objects:
        check(obj.type == "MESH", f"정적 메시만 지원합니다  {obj.name}")
        mesh = obj.data
        groups[mesh].add(obj.name)
        check(len(mesh.loops) == 3 * len(mesh.polygons) > 0, f"삼각형 오류  {obj.name}")
        xyz = _buffer(mesh.vertices, "co", 3)
        matrix = np.asarray(obj.matrix_world, dtype=np.float64)
        world = xyz @ matrix[:3, :3].T + matrix[:3, 3]
        indices = _buffer(mesh.loops, "vertex_index", 1, np.int32).ravel()
        normals = _buffer(mesh.corner_normals, "vector", 3) @ np.linalg.inv(matrix[:3, :3])
        lengths = np.linalg.norm(normals, axis=1, keepdims=True)
        check(np.all(lengths > 1e-12), f"방향이 없는 법선  {obj.name}")
        normals /= lengths
        uv = [_buffer(layer.uv, "vector", 2) for layer in mesh.uv_layers]
        coords = np.hstack(uv) if uv else np.empty((len(indices), 0))
        check(all(np.isfinite(a).all() for a in (world, normals, coords)), f"좌표 또는 법선 오류  {obj.name}")
        slots = [s.material.name if s.material else None for s in obj.material_slots]
        materials = np.asarray(slots or [None], dtype=object)
        faces = _buffer(mesh.polygons, "material_index", 1, np.int32).ravel()
        assigned = materials[faces]
        names.update(assigned)
        rows[obj.name] = world[indices], coords, assigned, normals
    images = glb_images.capture(scene, shapes)
    stats = dict(objects=len(rows), meshes=len(groups), materials=len(names - {None}),
                 triangles=sum(len(m) for _, _, m, _ in rows.values()), image_bindings=len(images),
                 uv_triangles=sum(len(m) for _, uv, m, _ in rows.values() if uv.size))
    return rows, set(map(frozenset, groups.values())), images, stats


def compare(before, after):
    rows, groups, images, _ = before
    other, shared, packed, _ = after
    check(rows and rows.keys() == other.keys(), "FBX 메시 이름 또는 개수 불일치")
    check(groups == shared, "FBX 메시 인스턴스 공유 불일치")
    distance = uv_error = normal_error = 0.
    for name, (xyz, uv, materials, normals) in rows.items():
        pos, coords, labels, restored = other[name]
        check(np.array_equal(materials, labels), f"FBX 삼각형별 재질 불일치  {name}")
        check(pos.shape == xyz.shape and np.allclose(pos, xyz, atol=2e-6, rtol=2e-6),
              f"FBX 월드 좌표 불일치  {name}")
        check(uv.shape == coords.shape and np.allclose(uv, coords, atol=2e-7, rtol=1.2e-7),
              f"FBX UV 불일치  {name}")
        # Allow one degree for split-normal quantization during FBX reimport.
        check(normals.shape == restored.shape and
              np.all(np.sum(normals * restored, axis=1) >= np.cos(np.deg2rad(1.0))),
              f"FBX 법선 방향 불일치  {name}")
        distance = max(distance, float(np.max(np.abs(pos - xyz))))
        uv_error = max(uv_error, float(np.max(np.abs(coords - uv), initial=0)))
        normal_error = max(normal_error, float(np.max(np.abs(normals - restored))))
    expected = {k: v for k, v in images.items() if k[1] != "metallic_roughness"}
    check(packed == expected, "FBX의 재질별 내장 기본색·노멀 맵, UV 또는 색 공간 불일치")
    return dict(max_world_component_error=distance, max_uv_error=uv_error,
                max_normal_component_error=normal_error,
                embedded_images=len({v[0] for v in packed.values()}))


def prepare_media(doc, parts, slots, images, folder):
    """Use generated names exclusively. Never resolve a path from a glTF name."""
    files = {}
    for i, image in enumerate(doc.get("images", [])):
        data = parts[image["bufferView"]]
        sha = sha256(data).hexdigest()
        role = slots[i]["role"]
        ext = {"image/png": "png", "image/jpeg": "jpg"}[image["mimeType"]]
        path = f"model.fbm/{i:03d}_{role}.{ext}"
        row = dict(file=path, sha256=sha, role=role, embedded=role != "metallic_roughness")
        files.setdefault((sha, role), (row, data))
    check({(v[0], k[1]) for k, v in images.items()} == files.keys(), "GLB 내장 이미지 불일치")
    bindings = {}
    for (name, role, uv, _, _), (sha, _) in images.items():
        bindings.setdefault(name, {})[role] = dict(file=files[sha, role][0]["file"], uv=uv)
    for image in bpy.data.images:
        if image.packed_file:
            role = "base_color" if image.colorspace_settings.name == "sRGB" else "normal"
            key = sha256(image.packed_file.data).hexdigest(), role
            if key in files:
                image.filepath_raw = str(folder / files[key][0]["file"])
    return files.values(), bindings


def portable_paths(files):
    """Blender COPY also writes the build machine path to Video and Texture fields."""
    if not files:
        return nullcontext()
    from io_scene_fbx import export_fbx_bin
    original = getattr(export_fbx_bin, "_gen_vid_path", None)
    if not callable(original):
        return nullcontext()  # Other exporter versions still have to pass the path check.
    allowed = {row["file"] for row, _ in files}

    def relative(image, scene_data):
        _, name = original(image, scene_data)
        name = Path(name).as_posix()
        check(name in allowed, f"FBX 이미지 상대 경로 불일치  {name}")
        return name, name

    # Only affect this export in the disposable background process.
    return patch.object(export_fbx_bin, "_gen_vid_path", relative)


def corner_basis(points, uv, normals, corners):
    """Reconstruct only missing MikkTSpace corners from the same triangle's UV derivatives."""
    tri = corners // 3
    p = points.reshape(-1, 3, 3)[tri].astype(np.float64)
    q = uv.reshape(-1, 3, 2)[tri].astype(np.float64)
    a, b = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    u, v = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]
    det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    if np.any(np.abs(det) <= 1e-12):
        return None
    du = (a * v[:, 1:] - b * u[:, 1:]) / det[:, None]
    dv = (b * u[:, :1] - a * v[:, :1]) / det[:, None]
    n = normals[corners].astype(np.float64)
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    t = du - n * np.sum(n * du, axis=1, keepdims=True)
    length = np.linalg.norm(t, axis=1, keepdims=True)
    if np.any(length <= 1e-12):
        return None
    t /= length
    bitangent = np.cross(n, t)
    orientation = np.sum(bitangent * dv, axis=1, keepdims=True)
    if not np.isfinite(orientation).all() or np.any(np.abs(orientation) <= 1e-12):
        return None
    return t, bitangent * np.sign(orientation)


@contextmanager
def repaired_layers(repairs):
    """Replace sparse entries at export time. Blender loop tangents are read-only."""
    if not repairs:
        yield
        return
    from io_scene_fbx import export_fbx_bin as fbx
    write_mesh = fbx.fbx_data_mesh_elements
    write_array = fbx.elem_data_single_float64_array
    pending = set(repairs)

    def emit(root, obj, scene, done):
        key, mesh, _ = scene.data_meshes[obj]
        if key in done or mesh not in repairs:
            return write_mesh(root, obj, scene, done)
        check(not obj.use_bake_space_transform(scene), "탄젠트 보정은 메시 로컬 좌표가 필요합니다.")
        indices, (tangent, bitangent) = repairs[mesh]
        layers = {b"Tangents": tangent, b"Binormals": bitangent}

        def array(parent, name, values):
            if name in layers:
                vectors = np.array(values, dtype=np.float64, copy=True).reshape(-1, 3)
                check(len(vectors) == len(mesh.loops), "FBX 탄젠트 레이어 크기 불일치")
                vectors[indices] = layers.pop(name)
                check(np.isfinite(vectors).all() and np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5),
                      "유효하지 않은 FBX 탄젠트 레이어")
                values = vectors.ravel()
            return write_array(parent, name, values)

        with patch.object(fbx, "elem_data_single_float64_array", array):
            result = write_mesh(root, obj, scene, done)
        check(not layers, "FBX 탄젠트 또는 바이노멀 보정 누락")
        pending.discard(mesh)
        return result

    with patch.object(fbx, "fbx_data_mesh_elements", emit):
        yield
    check(not pending, "FBX 탄젠트 보정 대상 메시 누락")


def tangent_check():
    """Only export a tangent layer when every mesh has a usable basis."""
    repairs = {}
    checked = set()
    for obj in bpy.context.scene.objects:
        mesh = obj.data
        if mesh in checked:
            continue
        checked.add(mesh)
        if len(mesh.uv_layers) != 1:
            return False, "requires_one_uv", {}
        uv = _buffer(mesh.uv_layers[0].uv, "vector", 2).reshape(-1, 3, 2)
        a, b = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
        if np.any(np.abs(a[:, 0]*b[:, 1] - a[:, 1]*b[:, 0]) <= 1e-12):
            return False, "degenerate_uv", {}
        try:
            mesh.calc_tangents()
            t = _buffer(mesh.loops, "tangent", 3)
            n = _buffer(mesh.corner_normals, "vector", 3)
            b = _buffer(mesh.loops, "bitangent", 3)
            cross = np.cross(n, t)
            valid = (np.isfinite(t).all(axis=1) & np.isfinite(b).all(axis=1)
                     & (np.linalg.norm(cross, axis=1) >= .99)
                     & (np.abs(np.sum(cross * b, axis=1)) >= .99))
            corners = np.flatnonzero(~valid)
            if len(corners):
                xyz = _buffer(mesh.vertices, "co", 3)
                indices = _buffer(mesh.loops, "vertex_index", 1, np.int32).ravel()
                basis = corner_basis(xyz[indices], uv, n, corners)
                if basis is None:
                    return False, "invalid_basis", {}
                repairs[mesh] = corners, basis
        except RuntimeError:
            return False, "unsupported_basis", {}
        finally:
            mesh.free_tangents()
    return True, "repaired" if repairs else "verified", repairs


def export(src, folder):
    source_sha = digest(src)
    measure(src)
    doc, parts = glb_images.views(src)
    check(not any(doc.get(k) for k in ("skins", "animations", "cameras"))
          and len(doc["scenes"]) == 1 and all(n.keys() <= {"mesh", "name", "translation"}
                                                and "mesh" in n for n in doc["nodes"]),
          "정적 루트 메시와 이동 인스턴스만 지원합니다.")
    if doc.get("images"):
        slots, shapes = glb_images.inspect(doc)
    else:
        slots = {}
        shapes = Counter((groups.total(), max(uv for _, uv in groups)) for groups in declared(doc)[0].values())
    glb_images.load_scene(src)
    before = snapshot(shapes)
    groups = defaultdict(set)
    for node in doc["nodes"]:
        groups[node["mesh"]].add(node["name"])
    check(len(doc["nodes"]) == len(before[0]) and set(map(frozenset, groups.values())) == before[1],
          "GLB 노드 이름 또는 메시 공유 불일치")
    files, bindings = prepare_media(doc, parts, slots, before[2], folder)
    path = folder / "model.fbx"
    tangents, basis, repairs = tangent_check()
    repaired = sum(len(indices) for indices, _ in repairs.values())
    with portable_paths(files), repaired_layers(repairs):
        check("FINISHED" in bpy.ops.export_scene.fbx(
            filepath=str(path), object_types={"MESH"}, use_mesh_modifiers=False, bake_anim=False,
            mesh_smooth_type="FACE", use_tspace=tangents, path_mode="COPY", embed_textures=True), "FBX 내보내기 실패")
    with path.open("rb") as stream:
        layers = stream.read()
        check(b"LayerElementSmoothing" in layers, "FBX 스무딩 레이어 누락")
        if tangents:
            check(b"LayerElementTangent" in layers and b"LayerElementBinormal" in layers, "FBX 탄젠트 누락")
        del layers
    if files:
        raw = path.read_bytes()
        check(all(p.encode("utf-8") not in raw for p in (str(folder), folder.as_posix())),
              "FBX에 제작 폴더의 절대 경로가 남았습니다. GLB로 배포하거나 Blender 버전을 확인하세요.")
        del raw

    # Check the embedded files before writing any external copies.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    check("FINISHED" in bpy.ops.wm.fbx_import(filepath=str(path), use_anim=False), "FBX 재입력 실패")
    after = snapshot(shapes)
    metrics = compare(before, after)
    textures = [row for row, _ in files]
    if files:
        (folder / "model.fbm").mkdir()
    for row, data in files:
        target = folder / row["file"]
        target.write_bytes(data)
        check(digest(target) == row["sha256"], "FBX 외부 이미지 검증 실패")
    check(source_sha == digest(src), "작업 도중 GLB가 변경됐습니다.")
    warnings = ["FBX는 PBR 수치·발광·투명도의 동일한 표현을 보장하지 않습니다. GLB를 기준으로 확인하세요."]
    if any(not row["embedded"] for row in textures):
        warnings.append("금속도·거칠기 맵은 별도 제공됩니다. bindings의 이미지에서 G는 거칠기, B는 금속도입니다.")
    return dict(passed=True, source_sha256=source_sha, fbx_sha256=digest(path), smoothing="FACE",
                export_tangents=tangents, tangent_check=basis, repaired_corners=repaired,
                before=before[3], after=after[3], **after[3], textures=textures, bindings=bindings,
                metrics=metrics, warnings=warnings, checks=dict(world_corners=True, uv=True,
                normal_directions=True, face_materials=True, mesh_sharing=True,
                embedded_base_normal=True, texture_files=True))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--glb", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, nargs="+", required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    sources = [p.resolve(strict=True) for p in args.glb]
    outputs = [p.resolve(strict=True) for p in args.out]
    check(len(sources) == len(outputs) == len(set(outputs)), "GLB마다 서로 다른 출력 폴더가 필요합니다.")
    for src, out in zip(sources, outputs):
        check(bpy.app.background and src.is_file() and src.suffix.lower() == ".glb" and out.is_dir(),
              "Blender 배경 실행과 GLB·출력 폴더가 필요합니다.")
        for name in ("model.fbx", "model.fbm", "fbx.json"):
            if (out / name).exists() or (out / name).is_symlink():
                raise FileExistsError(out / name)

    # Each export resets the scene for both imports. Publish only after every level passes.
    with ExitStack() as stack:
        stages = [Path(stack.enter_context(TemporaryDirectory(dir=out))) for out in outputs]
        for src, stage in zip(sources, stages):
            print(f"FBX  {src}", flush=True)
            write(stage / "fbx.json", export(src, stage))
        for stage, out in zip(stages, outputs):
            for path in stage.iterdir():
                path.rename(out / path.name)


if __name__ == "__main__":
    main()
