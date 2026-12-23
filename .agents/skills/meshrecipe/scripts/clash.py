"""Report parts that a refinement hid from view or newly pushed into another part."""
from pathlib import Path

from records import digest, read, write

# Below 15%, the loss mostly follows ordinary reshaping. Small models scale the depth limit down.
MIN_LOSS = 0.15
MIN_VISIBLE = 0.1
MIN_DEPTH = 0.002
SHOWN = 16


def _open_parts(audit):
    return {m["name"] for m in audit["source"]["meshes"] if m.get("boundary_edges") or m.get("non_manifold_edges")}


def measure(before, after, out, exe, invoke):
    """Compare two reviewed folders and keep the full measurements next to the candidate."""
    audits = [read(folder / "review/audit.json") for folder in (before, after)]
    glbs = [folder / "review/model.glb" for folder in (before, after)]
    plan = out.with_name("clash-plan.json")
    write(plan, dict(before=str(glbs[0]), after=str(glbs[1]), open=sorted(set().union(*map(_open_parts, audits)))))
    try:
        invoke(exe, Path(__file__).resolve().with_name("clash_blender.py"), [plan, out], out.parent,
               out.with_name("clash.log"))
    finally:
        plan.unlink()
    data = read(out)
    if [data["before_sha256"], data["after_sha256"]] != [digest(p) for p in glbs]:
        raise ValueError("겹침 비교 중 GLB가 변경됐습니다.")
    return summary(data)


def summary(data):
    """Keep only the changes a reviewer should look at, largest first."""
    hidden = [dict(part=r["part"], visible=[round(r["before"], 2), round(r["after"], 2)], blocked_by=r["blocked_by"])
              for r in sorted(data["parts"], key=lambda r: (r["after"] / r["before"], r["part"]))
              if r["before"] >= MIN_VISIBLE and 1 - r["after"] / r["before"] >= MIN_LOSS]
    limit = data["size_mm"] * MIN_DEPTH
    fresh = [r for r in data["pairs"] if r["before_mm"] <= limit / 4]
    crossed = [dict(a=r["a"], b=r["b"], depth_mm=round(r["after_mm"], 1))
               for r in sorted(fresh, key=lambda r: (-r["after_mm"], r["a"], r["b"])) if r["after_mm"] >= limit]
    # Below a fifth of the limit, contact and sampling noise look the same.
    shallow = sum(r["after_mm"] < limit and r["after_mm"] - r["before_mm"] >= limit / 5 for r in fresh)
    report = dict(edited=len(data["edited"]), hidden=hidden[:SHOWN], crossed=crossed[:SHOWN])
    for key, rows in (("hidden", hidden), ("crossed", crossed)):
        if len(rows) > SHOWN:
            report[key + "_omitted"] = len(rows) - SHOWN
    if shallow:
        report["crossed_shallow"] = shallow
    for key in ("removed", "open"):
        if data[key]:
            report[key] = data[key]
    return report
