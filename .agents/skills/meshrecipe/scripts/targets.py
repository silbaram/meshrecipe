"""Usage hints for modeling and reduction. Percentages refer to unprotected triangles."""
from typing import NamedTuple


class Preset(NamedTuple):
    label: str
    low: int
    target: int
    high: int
    radial_segments: int
    bevel_segments: int


# Starting points for a visible round detail, not caps or device performance guarantees.
PRESETS = {
    "film": Preset("영상·렌더링", 0, 5, 10, 64, 4),
    "product": Preset("제품 시각화", 10, 15, 20, 48, 3),
    "pc-main": Preset("PC 게임 주요 오브젝트", 20, 30, 40, 32, 3),
    "pc-background": Preset("PC 게임 배경", 40, 50, 60, 24, 2),
    "mobile": Preset("모바일 게임", 50, 60, 70, 16, 2),
    "lod": Preset("원거리 LOD", 70, 80, 90, 12, 1),
}


class Prop(NamedTuple):
    label: str
    triangles: int | None
    texture_limit: int
    radial_segments: int
    bevel_segments: int


# These budgets describe one prop. A hero asset keeps its geometry unless capped explicitly.
PROPS = {
    "hero": Prop("주요 소품 · 극근접", None, 4096, 48, 3),
    "detail": Prop("근접 상호작용 소품", 10000, 2048, 24, 2),
    "standard": Prop("일반 게임 소품", 10000, 1024, 24, 2),
    "light": Prop("작게 보이는 반복 소품", 5000, 1024, 12, 1),
}
PURPOSES = (*PROPS, *PRESETS)
TEXTURE_LIMITS = (1024, 2048, 4096)
_LEGACY_LIMITS = {"film": 4096, "product": 4096, "pc-main": 2048,
                  "pc-background": 1024, "mobile": 1024, "lod": 1024}


def texture_limit(purpose, override=None):
    if purpose is not None and purpose not in PURPOSES:
        raise ValueError("지원하지 않는 사용 목적입니다.")
    if override is not None:
        if type(override) is not int or override not in TEXTURE_LIMITS:
            raise ValueError("텍스처 상한은 1024, 2048, 4096 중 선택하세요.")
        return override
    return PROPS[purpose].texture_limit if purpose in PROPS else _LEGACY_LIMITS.get(purpose)


def map_limit(role, limit, tier=0):
    if limit is None:
        return None
    # Largest material, trim, small accents. Keep 4K close-ups conservative.
    table = {
        1024: ((1024, 1024, 512), (768, 768, 512), (512, 512, 512)),
        2048: ((2048, 1536, 1024), (1280, 1024, 1024), (1024, 768, 768)),
        4096: ((4096, 2048, 2048), (2560, 1536, 1536), (2048, 1024, 1024)),
    }
    return table[limit][tier][("base_color", "metallic_roughness", "normal").index(role)]


def tiers(areas):
    largest = max(areas.values(), default=0)
    return {k: 0 if a <= 0 or a >= largest * .5 else 1 if a >= largest * .2 else 2
            for k, a in areas.items()}


def brief(request, purpose):
    """Only a numeric cap overrides the purpose. Opting out is handled before start."""
    limit = texture_limit(purpose)
    if type(request) is int and 0 < request <= 2**63 - 1:
        priority = "absolute"
    elif request == "auto":
        priority = "prop" if purpose in PROPS else "purpose" if purpose else "auto"
    else:
        raise ValueError("잘못된 삼각형 예산")
    result = dict(purpose=purpose, priority=priority)
    if purpose:
        preset = PROPS[purpose] if purpose in PROPS else PRESETS[purpose]
        result.update(label=preset.label, radial_segments=preset.radial_segments,
                      bevel_segments=preset.bevel_segments, texture_limit=limit)
    if priority == "prop":
        result["triangle_limit"] = preset.triangles
        if purpose == "hero":
            result["triangle_guide"] = 20000
    if priority in ("purpose", "auto"):
        result["target_percent"] = PRESETS[purpose].target if purpose else 30
    if priority == "purpose":
        result["range_percent"] = [preset.low, preset.high]
    return result


def folder_name(request, purpose):
    brief(request, purpose)
    if purpose:
        return purpose if request == "auto" else f"{purpose}-{request}"
    return str(request)


def limits(total, protected, request, purpose):
    options = brief(request, purpose)
    adjustable = total - protected
    if options["priority"] == "absolute":
        return dict(**options, budget=request)
    if options["priority"] == "prop":
        return dict(**options, budget=options["triangle_limit"] or total)
    desired = adjustable * options["target_percent"] // 100
    result = dict(**options, budget=total - desired)
    if options["priority"] == "purpose":
        low, high = options["range_percent"]
        # A fraction of a triangle cannot be removed. Do not exceed the upper rate.
        result.update(min_save=max(1, (adjustable * low + 99) // 100), max_save=adjustable * high // 100)
    return result


class Candidate(NamedTuple):
    saved: int
    fewer_vertices: int
    error: float
    method: str
    value: float


def choose(trials, required, ceiling=None, *, minimum=None):
    """Select incremental, non-destructive edits. Keeping a part costs nothing."""
    def quality(row):
        name, item = row
        return (item.fewer_vertices < 0, item.method != "bevel", item.error,
                -item.fewer_vertices / item.saved, -item.saved, name)

    ordered = sorted(((name, t) for name, items in trials.items() for t in items), key=quality)
    floor = minimum if minimum is not None else required

    def rank(selection):
        saved = sum(x.saved for x in selection.values())
        gain = sum(x.fewer_vertices for x in selection.values())
        # Prefer an allowed preset result to an estimated increase in stored vertices.
        return saved < floor, gain < 0, saved < required, abs(required - saved), -gain

    def meets_target(selection):
        below_floor, adds_vertices, below_target, *_ = rank(selection)
        return not (below_floor or adds_vertices or below_target)

    safe = [row for row in ordered if row[1].fewer_vertices >= 0]
    candidates = []
    for pool in ((safe,) if len(safe) == len(ordered) else (safe, ordered)):
        candidates.append(_fit(pool, required, ceiling))
        if meets_target(candidates[-1]) and sum(t.saved for t in candidates[-1].values()) == required:
            return candidates[-1]
        # A greedy first edit may block a better fit, or force an unnecessary extra cut.
        for reverse in (True, False):
            by_size = sorted(pool, key=lambda row: row[1].saved, reverse=reverse)
            candidates.append(_fit(by_size, required, ceiling))
        singles = [(rank({name: t}), i) for i, (name, t) in enumerate(pool)
                   if ceiling is None or t.saved <= ceiling]
        if singles:
            name, item = pool[min(singles)[1]]
            candidates.append({name: item})
        if any(meets_target(c) for c in candidates):
            break
    return min(candidates, key=rank)


def _fit(ordered, required, ceiling):
    current = {}
    saved = 0
    for name, t in ordered:
        if saved >= required:
            break
        prev = current.get(name)
        delta = t.saved - (prev.saved if prev else 0)
        if delta <= 0 or (ceiling is not None and saved + delta > ceiling):
            continue
        # If one coarse step would overshoot, try smaller cuts first.
        if saved + delta > required:
            continue
        current[name] = t
        saved += delta
    if saved < required:
        last = []
        for index, (name, t) in enumerate(ordered):
            prev = current.get(name)
            count = saved + t.saved - (prev.saved if prev else 0)
            if count >= required and (ceiling is None or count <= ceiling):
                last.append((t.fewer_vertices < 0, count, index, name, t))
        if last:
            _, saved, _, name, t = min(last)
            current[name] = t
            # If the last step covered earlier cuts, restore those parts.
            for other, item in sorted(current.items(), key=lambda row: -row[1].saved):
                if saved - item.saved >= required:
                    saved -= item.saved
                    del current[other]
    return current
