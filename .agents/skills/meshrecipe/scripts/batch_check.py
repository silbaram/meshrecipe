# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reimport an already screened pair of local, static GLBs in a disposable Blender."""
import argparse
from collections import Counter
from pathlib import Path
import sys

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from glb_stats import document
from mesh_batch import STATIC, prefix_triangles
from records import write


def declared(doc):
    """Keep glTF indices distinct even when material names are absent or duplicated."""
    rows, slots = {}, {}
    for node in doc["nodes"]:
        if "mesh" not in node:
            continue
        groups = Counter()
        primitives = doc["meshes"][node["mesh"]]["primitives"]
        slots[node["name"]] = [prim.get("material") for prim in primitives]
        for prim in primitives:
            attrs = prim["attributes"]
            uv = sum(key.startswith("TEXCOORD_") for key in attrs)
            count = doc["accessors"][prim.get("indices", attrs["POSITION"])]["count"]
            if count <= 0 or count % 3 or prim.get("mode", 4) != 4:
                raise ValueError(f"삼각형 그룹 오류  {node['name']}")
            groups[prim.get("material"), uv] += count // 3
        if not groups or node["name"] in rows:
            raise ValueError(f"빈 메시 또는 이름 중복  {node['name']}")
        rows[node["name"]] = groups
    return rows, slots


def inspect(path, report, *, by_prefix=False):
    doc = document(path)[0]
    expected, slots = declared(doc)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Keep one slot per primitive so Blender's automatic renaming is immaterial.
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(path), import_merge_material_slots=False):
        raise ValueError(f"GLB 불러오기 실패  {path.name}")
    rows, totals, materials = {}, Counter(), Counter()
    bindings = {}
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH":
            continue
        refs = slots[obj.name]
        if len(obj.material_slots) != len(refs) and (obj.material_slots or any(r is not None for r in refs)):
            raise ValueError(f"재질 슬롯 개수 불일치  {obj.name}")
        for ref, slot in zip(refs, obj.material_slots):
            mat = slot.material
            if (ref is None) != (mat is None) or bindings.setdefault(ref, mat) != mat:
                raise ValueError(f"재질 슬롯 연결 불일치  {obj.name}")
        uv = len(obj.data.uv_layers)
        groups = Counter()
        for index, count in Counter(t.material_index for t in obj.data.loop_triangles).items():
            ref = refs[index]
            groups[ref, uv] += count
            label = "(default)" if ref is None else f"{ref} · {doc['materials'][ref].get('name', '')}"
            materials[label] += count
        rows[obj.name] = groups
        totals.update(groups)
    report.update(objects=len(rows), triangles=totals.total(), materials=len(materials),
                  triangles_by_material=dict(sorted(materials.items())),
                  uv_triangles=sum(n for (_, uv), n in totals.items() if uv))
    if not rows or rows != expected or len(bindings) != len(set(bindings.values())):
        raise ValueError(f"GLB 재수입 후 메시 이름·재질별 삼각형 수·UV 불일치  {path.name}")
    if by_prefix:
        report["prefix_triangles"] = prefix_triangles({n: c.total() for n, c in rows.items()})
    return rows, totals


def main():
    parser = argparse.ArgumentParser()
    for key in ("source", "merged", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--by-prefix", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    report = dict(passed=False, before={}, after={})
    try:
        source, before = inspect(args.source, report["before"], by_prefix=args.by_prefix)
        merged, after = inspect(args.merged, report["after"], by_prefix=args.by_prefix)
        if args.by_prefix:
            # New batch names never reuse source names, even if a .Static node already exists.
            report["kept"] = sorted(source.keys() & merged.keys())
            if report["before"]["prefix_triangles"] != report["after"]["prefix_triangles"]:
                raise ValueError("GLB 재수입 후 접두사별 삼각형 수 불일치")
        else:
            if STATIC in source or STATIC not in merged:
                raise ValueError(f"병합 메시 이름 중복 또는 누락  {STATIC}")
            report["kept"] = sorted(merged.keys() - {STATIC})
        for name in report["kept"]:
            if source.get(name) != merged[name]:
                raise ValueError(f"분리 부품의 이름·재질·삼각형 수·UV 불일치  {name}")
        if before != after:
            raise ValueError("병합 전후 재질별 삼각형 수 또는 UV 불일치")
        report["passed"] = True
    except (ValueError, RuntimeError, KeyError, IndexError, TypeError) as exc:
        report["error"] = str(exc)
        write(args.out, report)
        raise ValueError(str(exc)) from exc
    write(args.out, report)


if __name__ == "__main__":
    main()
