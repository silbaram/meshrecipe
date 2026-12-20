"""Read-only bounds and optional group drafts for static MeshRecipe GLBs."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path
import struct

import game_parts
import mesh_batch
from records import digest, staged_output, write


def arguments(parser):
    parser.add_argument("--groups", type=Path, help="--glb에서 먼저 적용할 game 그룹 JSON")
    parser.add_argument("--group-by-prefix", action="store_true",
                        help="--glb의 미지정 노드를 첫 마침표 앞 이름으로 묶은 초안 생성")
    parser.add_argument("--out", type=Path, help="--glb 검사 JSON과 선택적 그룹 초안을 저장할 새 폴더")


def _branch(name):
    """Tern.WingL.Panel and Tern.WingL.Hinge share a branch, unlike Tern.Winglet."""
    return ".".join(name.casefold().split(".", 2)[:2])


def prefix_draft(names, explicit):
    """Reserve explicit nodes first. Ambiguities stay outside the proposed groups."""
    draft = deepcopy(explicit)
    members = {key: game_parts.group_nodes(key, entry) for key, entry in draft.items()}
    reserved = {n for group in members.values() for n in group}
    labels = Counter(n.casefold() for n in names)
    prefixes = defaultdict(set)
    for key in draft:
        prefixes[key.casefold()].add(key)
    for name in names:
        key = name.partition(".")[0]
        prefixes[key.casefold()].add(key)
    conflicts = {key for key, group in members.items()
                 if any(n.partition(".")[0] != key for n in group)
                 or (isinstance(draft[key], dict) and draft[key].get("parent"))}
    # Reserve the branch even when the artist gave the moving group a custom name.
    children = {_branch(key) for key in explicit if "." in key}
    children.update(_branch(n) for key, group in members.items() for n in group if n.partition(".")[0] != key)
    issues = []
    for name in names:
        if name in reserved:
            continue
        parts = name.split(".")
        prefix = parts[0]
        folded = prefix.casefold()
        if len(parts) < 2 or any(not s or s != s.strip() for s in parts):
            issues.append(dict(node=name, reason="missing_or_invalid_prefix"))
        elif len(prefixes[folded]) > 1:
            issues.append(dict(node=name, reason="prefix_collision",
                               prefixes=sorted(prefixes[folded])))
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


def inspect(source, groups, by_prefix=False):
    """Use game pivot rules, but never infer a moving part from an unrequested group."""
    if not source.is_file() or source.suffix.lower() != ".glb":
        raise ValueError("정적 GLB 파일을 지정하세요.")
    original = digest(source)
    try:
        doc, _, nodes, _, stats = mesh_batch._read(source, allow_instances=True)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError, struct.error) as exc:
        raise ValueError(f"GLB 필드 또는 참조 오류  {exc}") from exc
    if groups is None:
        groups = {}
    issues = []
    if by_prefix:
        groups, issues = prefix_draft(nodes, groups)
    parts, body, bounds = game_parts.resolve(doc, nodes, groups)
    counts = game_parts.triangle_counts(doc, parts, stats["triangles"])
    report = dict(schema=1, source_sha256=original, coordinates="glTF Y-up", unit="m",
                  includes_children=False, triangles=stats["triangles"],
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
        report.update(group_draft=groups, issues=issues)
    if digest(source) != original:
        raise ValueError("검사 중 원본 GLB가 변경되었습니다.")
    return report


def run(args):
    if args.stage or args.brief or args.ground_z is not None or args.surface or args.mesh:
        raise ValueError("--stage, --brief, --ground-z, --surface, --mesh는 --job과 함께 사용하세요.")
    groups = game_parts.load_groups(args.groups) if args.groups else {}
    report = inspect(args.glb, groups, args.group_by_prefix)
    if args.out:
        out = args.out.absolute()
        with staged_output(out, ".inspect-") as stage:
            write(stage / "inspect.json", report)
            if args.group_by_prefix:
                write(stage / "groups.json", report["group_draft"])
        report = dict(inspect=str(out / "inspect.json"), triangles=report["triangles"],
                      issues=report.get("issues", []))
        if args.group_by_prefix:
            report["groups"] = str(out / "groups.json")
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=None if args.compact else 2,
                     separators=(",", ":") if args.compact else None))
