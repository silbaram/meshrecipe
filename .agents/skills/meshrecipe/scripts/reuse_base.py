# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This MeshRecipe starter is free software. You can redistribute it and/or
# modify it under the terms of the GNU General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY, without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# A copy of the license is included in MeshRecipe under LICENSES/.
# If you did not receive one, see https://www.gnu.org/licenses/.

"""Editable Blender starter. Work on a local copy of a chosen library version."""
import argparse
from pathlib import Path
import sys
import json
import bpy


def adapt(scene):
    # Replace this body with project-specific changes before building the new version.
    # Select named objects, use local coordinates, keep unrelated objects untouched.
    pass


def check_dependencies(keep):
    # Collections (e.g. Boolean operands) and node groups can reference more objects.
    # A scene reference alone does not imply a dependency on every object in it.
    dependencies = {}
    for target, owners in bpy.data.user_map().items():
        if not isinstance(target, bpy.types.Scene):
            for owner in owners:
                dependencies.setdefault(owner, []).append(target)
    # The library exposes renderable meshes only. Retain dependencies such as
    # empty parents and hidden cutters without adding unrelated visible parts.
    def displayed(layer):
        if not layer.is_visible or layer.collection.hide_render:
            return
        for obj in layer.collection.objects:
            if obj.type == "MESH" and not obj.hide_render and obj.visible_get():
                yield obj
        for child in layer.children:
            yield from displayed(child)

    visible = set(displayed(bpy.context.view_layer.layer_collection))
    pending = list(keep)
    seen = set(keep)
    missing = set()
    while pending:
        for target in dependencies.get(pending.pop(), ()):
            if target in seen:
                continue
            seen.add(target)
            if isinstance(target, bpy.types.Object):
                if target in visible:
                    missing.add(target.name)
                    continue
                keep.add(target)
            pending.append(target)
    if missing:
        raise ValueError(f"의존 부품도 함께 선택하세요  {sorted(missing)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if not bpy.app.background or not args.out.is_absolute() or args.out.exists():
        parser.error("새 파일의 절대 경로와 Blender 백그라운드 실행이 필요합니다.")
    source = Path(__file__).resolve().parent / "reuse"
    names = json.loads((source / "parts.json").read_text(encoding="utf-8"))
    if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=str(source / "model.blend"),
                                                   load_ui=False, use_scripts=False):
        raise RuntimeError("재사용 사본 열기 실패")
    scene = bpy.context.scene
    if names:
        current = {o.name: o for o in scene.objects}
        missing = set(names) - current.keys()
        if missing:
            raise ValueError(f"없는 부품  {sorted(missing)}")
        keep = {current[n] for n in names}
        check_dependencies(keep)
        for obj in list(bpy.data.objects):
            if obj not in keep:
                bpy.data.objects.remove(obj, do_unlink=True)
    adapt(scene)
    bpy.context.view_layer.update()
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(args.out)):
        raise RuntimeError("저장 실패")


if __name__ == "__main__":
    main()
