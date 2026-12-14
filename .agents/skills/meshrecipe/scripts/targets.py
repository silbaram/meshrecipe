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


def brief(request, purpose):
    """Only a numeric cap overrides the purpose. Opting out is handled before start."""
    if purpose is not None and purpose not in PRESETS:
        raise ValueError("지원하지 않는 사용 목적입니다.")
    if type(request) is int and 0 < request <= 2**63 - 1:
        priority = "absolute"
    elif request == "auto":
        priority = "purpose" if purpose else "auto"
    else:
        raise ValueError("잘못된 삼각형 예산")
    result = dict(purpose=purpose, priority=priority)
    if purpose:
        preset = PRESETS[purpose]
        result.update(label=preset.label, radial_segments=preset.radial_segments,
                      bevel_segments=preset.bevel_segments)
    if priority != "absolute":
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
    for pool in (safe, ordered):
        candidates.append(_fit(pool, required, ceiling))
        if meets_target(candidates[-1]):
            return candidates[-1]
        # A small early edit can prevent a larger edit that fits on its own.
        largest = sorted(pool, key=lambda row: -row[1].saved)
        candidates.append(_fit(largest, required, ceiling))
        singles = [(abs(t.saved - required), i) for i, (_, t) in enumerate(pool)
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
            *_, name, t = min(last)
            current[name] = t
    return current
