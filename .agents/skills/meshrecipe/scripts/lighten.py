# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reversible reduction trials for a static MeshRecipe scene, in background Blender."""
import argparse
from itertools import chain
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix
from mathutils.bvhtree import BVHTree

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import review
import targets
from records import read, write


class Surface:
    """World-space samples. Never retain evaluated Blender references across graph updates."""

    def __init__(self, obj, graph, *, count_corners=True):
        ev = obj.evaluated_get(graph)
        mesh = ev.data
        # The review frame, GLB bounds and pixel-size threshold are all in metres.
        world = ev.matrix_world
        scale = review.meters_per_unit(bpy.context.scene)
        if scale != 1.0:
            world = Matrix.Scale(scale, 4) @ world
        self.points = [world @ v.co for v in mesh.vertices]
        self.faces = [t.vertices[:] for t in mesh.loop_triangles]
        self.box = review.bounds(self.points) if self.points else None
        self.count = len(self.faces)
        # The GLB exporter splits positions at discontinuous corner normals.
        # This ignores UV seams. The exported file is measured independently.
        self.corners = None
        if count_corners:
            self.corners = len({(loop.vertex_index, *normal.vector)
                                for loop, normal in zip(mesh.loops, mesh.corner_normals)})
        self.euler = len(mesh.vertices) - len(mesh.edges) + len(mesh.polygons)
        self.tree = None

    def distance_to(self, other, limit):
        if other.tree is None:
            other.tree = BVHTree.FromPolygons(other.points, other.faces, all_triangles=True)
        v = self.points
        centers = ((v[a] + v[b] + v[c]) / 3 for a, b, c in self.faces)
        maximum = 0.0
        for pt in chain(v, centers):
            dist = other.tree.find_nearest(pt, limit)[3]
            if dist is None or not math.isfinite(dist):
                return math.inf
            maximum = max(maximum, dist)
        return maximum

    def deviation(self, other, pixel):
        if not 4 <= other.count < self.count or self.euler != other.euler:
            return None
        extent = math.dist(self.box["min"], self.box["max"])
        limit = min(1.25 * pixel, .012 * extent)
        if limit <= 0 or any(abs(a - b) > limit for k in self.box
                             for a, b in zip(self.box[k], other.box[k])):
            return None
        first = self.distance_to(other, limit)
        if first <= limit:
            error = max(first, other.distance_to(self, limit))
            if error <= limit:
                return error
        return None


class Part:
    def __init__(self, obj, surface):
        self.obj, self.original = obj, surface
        self.bevel = next((m for m in reversed(list(obj.modifiers))
                           if m.type == "BEVEL" and m.show_viewport and m.segments > 1), None)
        self.segments = self.bevel.segments if self.bevel else 0
        self.trials = []
        self.reducer = None

    def configure(self, method, value):
        if self.bevel:
            self.bevel.segments = value if method == "bevel" else self.segments
        if method == "collapse":
            if self.reducer is None:
                self.reducer = self.obj.modifiers.new("MeshRecipe · Triangle budget", "DECIMATE")
                self.reducer.decimate_type = "COLLAPSE"
                self.reducer.use_collapse_triangulate = False
                # Final normal weighting must run on the simplified surface.
                stack = self.obj.modifiers
                index = len(stack) - 1
                while index and stack[index - 1].type == "WEIGHTED_NORMAL":
                    index -= 1
                if index < len(stack) - 1:
                    stack.move(len(stack) - 1, index)
            self.reducer.ratio = value
        elif self.reducer is not None:
            self.obj.modifiers.remove(self.reducer)
            self.reducer = None


def graph_update():
    bpy.context.view_layer.update()
    return bpy.context.evaluated_depsgraph_get()


def reduce_parts(plan):
    protected = set(plan["protected"])
    frame = plan["frame"]
    pixel = frame["ortho_scale"] / frame["size"]
    required = plan["before_triangles"] - plan["budget"]
    graph = graph_update()
    parts, skipped = [], []
    objects = set(review.visible_meshes(bpy.context.view_layer.layer_collection))
    for obj in sorted(objects, key=lambda o: o.name):
        if obj.name in protected:
            continue
        if (obj.library or obj.data.shape_keys or obj.animation_data or len(obj.material_slots) > 1
                or any(m.type in {"ARMATURE", "NODES"} for m in obj.modifiers)):
            skipped.append(obj.name)
            continue
        src = Surface(obj, graph)
        if src.count < 32:
            skipped.append(obj.name)
            continue
        parts.append(Part(obj, src))

    def trial(group, method, setting):
        for p in group:
            p.configure(method, setting(p))
        graph = graph_update()
        for p in group:
            shape = Surface(p.obj, graph)
            error = p.original.deviation(shape, pixel)
            if error is not None:
                p.trials.append(targets.Candidate(p.original.count - shape.count,
                                                   p.original.corners - shape.corners,
                                                   error, method, setting(p)))

    def select():
        return targets.choose({p.obj.name: p.trials for p in parts}, required,
                              plan.get("max_save"), minimum=plan.get("min_save"))

    def sufficient():
        return sum(t.saved for t in choices.values() if t.fewer_vertices >= 0) >= required

    # Prefer a shallower bevel to a topology change. Trial the entire stack together.
    choices = {}
    rounded = [p for p in parts if p.bevel]
    for step in (1, 2, None):
        if not rounded or sufficient():
            break
        group = [p for p in rounded if p.segments > (step or 3)]
        trial(group, "bevel", lambda p: p.segments - step if step else 1)
        choices = select()

    editable = sum(p.original.count for p in parts)
    ratio = max(.06, 1 - required / max(1, editable))
    # A small first step is important for a single dense component and close-up presets.
    for fraction in dict.fromkeys([ratio, ratio * .97, max(.06, ratio * .65), .2, .35, .55, .78, .9]):
        if sufficient() or not parts:
            break
        trial(parts, "collapse", lambda p: fraction)
        choices = select()

    for p in parts:
        t = choices.get(p.obj.name)
        if t:
            p.configure(t.method, t.value)
        else:
            p.configure("keep", 0)
            skipped.append(p.obj.name)

    # Recheck the actual combination. A dependent modifier can evaluate
    # differently after another object's trial setting changes.
    graph = graph_update()
    changed = []
    for p in parts:
        t = choices.get(p.obj.name)
        if not t:
            continue
        count = p.original.count - t.saved
        actual = Surface(p.obj, graph)
        error = p.original.deviation(actual, pixel)
        if error is None or actual.count != count:
            raise ValueError(f"Combined geometry differs from reduction trial: {p.obj.name}")
        changed.append(dict(name=p.obj.name, before=p.original.count, after=count,
                            method=t.method, setting=t.value, sampled_error=error,
                            estimated_vertex_saving=p.original.corners - actual.corners))
    return dict(changed=changed, kept=skipped, pixel_size=pixel)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    out = args.work / "model.blend"
    if not bpy.app.background or out.exists():
        raise ValueError("Expected a fresh output in background Blender")
    plan = read(args.work / "plan.json")
    review.open_blend(args.source)
    baseline = review.material_snapshot()
    stats = reduce_parts(plan)
    stats["source_materials"] = baseline
    if not stats["changed"]:
        write(args.work / "changes.json", stats)
        return
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(out)):
        raise RuntimeError("Could not save lightweight candidate")
    # Render both scenes with alpha to avoid inferring shape from shaded RGB.
    review.open_blend(args.source)
    source = args.work / "baseline"
    source.mkdir()
    review.render(review.snapshot(), plan["frame"], source, alpha=True)
    stats["baseline_image_sha256"] = review.view_hashes(source)
    write(args.work / "changes.json", stats)


if __name__ == "__main__":
    main()
