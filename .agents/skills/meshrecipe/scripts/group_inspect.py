"""Read-only bounds and optional group drafts for static MeshRecipe GLBs."""
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import chain
import json
import math
from pathlib import Path
import struct

import game_parts
import mesh_batch
from records import digest, staged_output, write


def arguments(parser):
    parser.add_argument("--groups", type=Path, help="--glb에서 먼저 적용할 game 그룹 JSON")
    parser.add_argument("--group-by-prefix", action="store_true",
                        help="--glb의 미지정 노드를 첫 마침표 앞 이름으로 묶은 초안 생성")
    parser.add_argument("--previous-groups", type=Path, metavar="JSON",
                        help="이전 수동 피벗 설정 및 노드 구성과 대조할 그룹 파일. 기존 설정 적용은 --groups 사용")
    parser.add_argument("--node-bounds", action="store_true", help="GLB 노드별 경계와 중심 및 크기를 포함")
    parser.add_argument("--out", type=Path, help="--glb 검사 JSON과 선택적 그룹 초안을 저장할 새 폴더")


def _branch(name):
    """Tern.WingL.Panel and Tern.WingL.Hinge share a branch, unlike Tern.Winglet."""
    return ".".join(name.casefold().split(".", 2)[:2])


def _prefix(name):
    parts = name.split(".")
    if len(parts) < 2 or any(not s or s != s.strip() for s in parts):
        return None
    return parts[0]


def _prefix_collisions(names, explicit=()):
    """Use the first segment of both aliases and nodes. Share one list per collision."""
    prefixes = defaultdict(set)
    for name in chain(names, explicit):
        key = name.partition(".")[0]
        prefixes[key.casefold()].add(key)
    return {folded: sorted(variants) for folded, variants in prefixes.items() if len(variants) > 1}


def prefix_draft(names, explicit):
    """Reserve explicit nodes first. Ambiguities stay outside the proposed groups."""
    draft = deepcopy(explicit)
    members = {key: game_parts.group_nodes(key, entry) for key, entry in draft.items()}
    reserved = {n for group in members.values() for n in group}
    labels = Counter(n.casefold() for n in names)
    collisions = _prefix_collisions(names, draft)
    conflicts = {key for key, group in members.items()
                 if any(n.partition(".")[0] != key for n in group)
                 or (isinstance(draft[key], dict) and draft[key].get("parent"))}
    # Standalone pivots such as Door reserve Door.* even when their alias is Door.
    children = {_branch(key) for key in explicit if "." in key}
    children.update(_branch(n) for key, group in members.items() for n in group
                    if "." not in n or n.partition(".")[0] != key)
    issues = []
    for name in names:
        if name in reserved:
            continue
        prefix = _prefix(name)
        if prefix is None:
            issues.append(dict(node=name, reason="missing_or_invalid_prefix"))
            continue
        folded = prefix.casefold()
        if folded in collisions:
            issues.append(dict(node=name, reason="prefix_collision",
                               prefixes=collisions[folded]))
        elif labels[name.casefold()] > 1:
            issues.append(dict(node=name, reason="name_collision"))
        elif prefix in conflicts or folded in children or _branch(name) in children:
            issues.append(dict(node=name, reason="explicit_group_conflict"))
        else:
            if prefix not in draft:
                members[prefix] = []
                draft[prefix] = dict(kind="generic", nodes=members[prefix])
            members[prefix].append(name)
    return draft, issues


def _manual(entry):
    if not isinstance(entry, dict):
        return {}
    values = {}
    if "center" in entry:
        values["center"] = game_parts._vector(entry["center"])
    if "axis" in entry:
        values["axis"] = game_parts._vector(entry["axis"], axis=True)
    if "parent" in entry:
        if not isinstance(entry["parent"], str):
            raise ValueError("그룹의 parent는 문자열이어야 합니다.")
        values["parent"] = entry["parent"]
    return values


def merge_membership(names, explicit):
    """Classify static candidates without re-inferring joints from unassigned nodes."""
    draft, _ = prefix_draft(names, explicit)
    parts, protected = game_parts.group_hierarchy(explicit)
    missing = protected.difference(names)
    if missing:
        raise ValueError(f"그룹에서 노드를 찾을 수 없습니다. {sorted(missing)}")
    for entry in explicit.values():
        _manual(entry)
    # A partial draft may omit a parent supplied by a real, unambiguous prefix.
    game_parts.parent_order(parts, implicit_roots=draft.keys() - explicit.keys())
    owners = {n: key for key, entry in draft.items() for n in game_parts.group_nodes(key, entry)}
    return owners, protected


def group_changes(previous, current, *, applied=False):
    """Compare explicit overrides, even if an inferred center happens to match."""
    membership, pivots = {}, {}
    parents, used = game_parts.group_hierarchy(previous)
    if not applied:
        # A partial draft may rely on an old prefix that disappeared from the current GLB.
        names = used | previous.keys()
        collisions = _prefix_collisions(names)
        # A reserved, undotted node also blocks its entire branch in prefix_draft.
        roots = {p for p in map(_prefix, names)
                 if p and p not in names and p.casefold() not in collisions}
        game_parts.parent_order(parents, implicit_roots=roots)
    old_nodes = {g["name"]: set(g["nodes"]) for g in parents}
    for key in sorted(previous.keys() | current.keys()):
        old, new = previous.get(key), current.get(key)
        before = old_nodes.get(key, set())
        after = set(game_parts.group_nodes(key, new)) if key in current else set()
        if before != after:
            membership[key] = dict(before=len(before), after=len(after),
                                   added=sorted(after - before), removed=sorted(before - after))
        left, right = _manual(old), _manual(new)
        changes = {field: dict(before=left.get(field), after=right.get(field))
                   for field in ("center", "axis", "parent") if left.get(field) != right.get(field)}
        if "axis" in left and "axis" in right and math.dist(left["axis"], right["axis"]) <= 1e-12:
            changes.pop("axis", None)
        if changes:
            pivots[key] = changes
    return dict(membership=membership, manual_pivots=pivots)


def inspect(source, groups, by_prefix=False, *, previous=None, node_bounds=False):
    """Use game pivot rules, but never infer a moving part from an unrequested group."""
    if not source.is_file() or source.suffix.lower() != ".glb":
        raise ValueError("정적 GLB 파일을 지정하세요.")
    original = digest(source)
    try:
        doc, _, nodes, _, stats = mesh_batch._read(source, allow_instances=True)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError, struct.error) as exc:
        raise ValueError(f"GLB 필드 또는 참조 오류  {exc}") from exc
    if by_prefix and previous is None:
        previous = groups
    applied = by_prefix and previous == groups
    if groups is None:
        groups = {}
    issues = []
    if by_prefix:
        groups, issues = prefix_draft(nodes, groups)
    parts, body, bounds = game_parts.resolve(doc, nodes, groups)
    counts = game_parts.triangle_counts(doc, parts, stats["triangles"])
    report = dict(schema=1, source_sha256=original, coordinates="glTF Y-up", unit="m",
                  includes_children=False, triangles=stats["triangles"], issues=issues,
                  bounds=game_parts.box_bounds(bounds, nodes), groups={},
                  body=dict(nodes=[n for n in nodes if n in body], triangles=counts["body_triangles"],
                            bounds=game_parts.box_bounds(bounds, body) if body else None))
    for part in parts:
        name, pivot = part["name"], part["center"]
        box = game_parts.box_bounds(bounds, part["nodes"])
        report["groups"][name] = dict(
            nodes=part["nodes"], parent=part["parent"], kind=part["kind"],
            pivot=pivot, axis=part["axis"], bounds=box,
            pivot_to_center=[x - p for x, p in zip(box["center"], pivot)],
            triangles=counts["group_triangles"][name])
    if by_prefix:
        report["group_draft"] = groups
    if previous is not None:
        # For the applied settings, resolve() already checked parents after prefix expansion.
        report["group_changes"] = group_changes(previous, groups, applied=applied)
    if node_bounds:
        report["node_bounds"] = {name: game_parts.box_bounds(bounds, [name]) for name in nodes}
    if digest(source) != original:
        raise ValueError("검사 중 원본 GLB가 변경되었습니다.")
    return report


def run(args):
    if args.stage or args.brief or args.ground_z is not None or args.surface or args.mesh:
        raise ValueError("--stage, --brief, --ground-z, --surface, --mesh는 --job과 함께 사용하세요.")
    if args.previous_groups and not (args.groups or args.group_by_prefix):
        raise ValueError("--previous-groups에는 --groups 또는 --group-by-prefix가 필요합니다.")
    groups = game_parts.load_groups(args.groups) if args.groups else None
    previous = game_parts.load_groups(args.previous_groups) if args.previous_groups else None
    report = inspect(args.glb, groups, args.group_by_prefix,
                     previous=previous, node_bounds=args.node_bounds)
    if args.out:
        out = args.out.absolute()
        with staged_output(out, ".inspect-") as stage:
            write(stage / "inspect.json", report)
            if args.group_by_prefix:
                write(stage / "groups.json", report["group_draft"])
        changes = report.get("group_changes")
        report = dict(inspect=str(out / "inspect.json"), triangles=report["triangles"],
                      issues=report["issues"])
        if changes is not None:
            report["changed_groups"] = {key: len(value) for key, value in changes.items()}
        if args.group_by_prefix:
            report["groups"] = str(out / "groups.json")
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=None if args.compact else 2,
                     separators=(",", ":") if args.compact else None))
