"""Offline shortlist for opaque Blender slots. No changes to materials, jobs or bindings."""
from functools import lru_cache
import math
import re
import sqlite3
import sys

import catalog
import material_catalog
from material_format import version
from material_terms import expand, label_words
from records import data_home


# Distances are in 100 × OKLab units, not percentages or learned probabilities.
@lru_cache(maxsize=1024)
def _lab(color):
    def linear(byte):
        c = byte / 255
        return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4
    r, g, b = map(linear, bytes.fromhex(color[1:]))
    l = (.4122214708*r + .5363325363*g + .0514459929*b)**(1/3)
    m = (.2119034982*r + .6806995451*g + .1073969566*b)**(1/3)
    s = (.0883024619*r + .2817188376*g + .6299787005*b)**(1/3)
    return (.2104542553*l + .793617785*m - .0040720468*s,
            1.9779984951*l - 2.428592205*m + .4505937099*s,
            .0259040371*l + .7827717662*m - .808675766*s)


def _distance(a, b):
    return 100 * math.dist(_lab(a), _lab(b))


def _hue_delta(a, b):
    # Similar lightness can mask olive vs teal. Hue is unstable near neutral gray.
    _, x, y = _lab(a)
    _, u, v = _lab(b)
    if min(math.hypot(x, y), math.hypot(u, v)) < .02:
        return 0
    return abs(math.degrees(math.remainder(math.atan2(y, x) - math.atan2(v, u), math.tau)))


OPTICAL = {"glass", "lamp", "diffuser", "lens", "optical", "emissive", "led", "transparent",
           "headlamp", "headlight", "taillight", "유리", "램프", "등화", "디퓨저", "렌즈",
           "헤드램프", "헤드라이트", "전조등", "후미등", "광학", "발광", "투명"}
OPTICAL_SUFFIXES = ("유리", "렌즈", "램프", "전조등", "후미등", "헤드라이트", "디퓨저")
METALS = {"steel", "nickel", "aluminum", "titanium", "brass", "copper"}
SURFACES = {"rubber", "ceramic", "plastic", "wood", "fabric", "leather", "carbon", "stone"}
SYNONYMS = {"티타늄":"titanium", "황동":"brass", "구리":"copper", "카본":"carbon",
            "탄소섬유":"carbon", "석재":"stone", "매끄러운":"smooth", "거친":"rough",
            "무방향":"nondirectional", "isotropic":"nondirectional",
            "가로":"horizontal", "가로결":"horizontal", "가로방향":"horizontal",
            "세로":"vertical", "세로결":"vertical", "세로방향":"vertical"}
FINISH = {"brushed", "polished", "matte", "gloss", "worn", "satin", "powder", "baked",
          "vulcanized", "smooth", "rough"}
DIRECTIONS = {"nondirectional": "none", "horizontal": "u", "vertical": "v"}
QUALIFIERS = FINISH | METALS | DIRECTIONS.keys()
FINISH_GROUPS = ({"matte", "gloss", "satin"}, {"brushed", "polished"}, {"powder", "baked"}, {"smooth", "rough"})
NEGATIVE = re.compile(r"\b(?:no|not|avoid|without|exclude|excluding|except)\b"
                      r"([^.;\n]*?)(?=\b(?:but|use|prefer|instead|with)\b|[.;\n]|$)", re.I)
NEGATIVE_KO = re.compile(r"\b(?:([가-힣]+)\s+)?([가-힣]+?)(?:은|는|이|가|을|를)?\s*"
                         r"(?:없는|없음|제외(?:한|하고)?|금지|없이|말고)\b")


def _words(text):
    return expand({SYNONYMS.get(w, w) for w in label_words(text)})


def _optical(words):
    for word in words:
        stem = word.rstrip("0123456789")
        if stem in OPTICAL or stem.endswith(OPTICAL_SUFFIXES):
            return True
    return False


def _surface(words):
    # A painted metal housing should match the visible finish.
    if words & {"enamel", "paint", "powder", "baked"}:
        return {"paint"}
    known = words & SURFACES
    if known:
        return known
    if "metal" in words or words & METALS:
        return {"metal"}
    return set()


def _brief(note):
    """Keep negated qualifiers separate from affirmative material hints."""
    excluded = set()

    def remove_en(match):
        for phrase in re.split(r",|\b(?:and|or|nor)\b", match[1], flags=re.I):
            words = _words(phrase)
            # "No baked enamel" excludes the baked finish. An unknown modifier
            # such as "chipped paint" is not a ban on every paint either.
            if words & QUALIFIERS:
                excluded.update(words & QUALIFIERS)
            elif len(phrase.split()) == 1:
                excluded.update(_surface(words))
        return " "

    def remove_ko(match):
        prefix, noun = match[1] or "", _words(match[2])
        modifier = _words(prefix) & QUALIFIERS
        # In "분체 도장 제외" the modifier is excluded. In "금속 니켈 제외"
        # the leading material remains an affirmative request.
        if modifier and _surface(noun) and not noun & QUALIFIERS:
            excluded.update(modifier)
            return " "
        excluded.update((noun & QUALIFIERS) or _surface(noun))
        return prefix + " "

    note = re.sub(r"\b(가로|세로)\s+(결|방향)", r"\1\2", note)
    note = re.sub(r"\b(?:결이?\s*없(?:는|음|이)|(?:no|without)\s+grain)\b", "무방향", note, flags=re.I)
    note = NEGATIVE_KO.sub(remove_ko, NEGATIVE.sub(remove_en, note))
    return _words(note), excluded


def _profile(row):
    words = _words(" ".join([row["category"], row["title"], *row["tags"]]))
    if _optical(words):
        return None
    return row, words, _surface(words), _words(row["title"])


def _rank(slot, slot_title, words, surface, item):
    row, labels, kind, title = item
    if surface and kind and surface.isdisjoint(kind):
        return None
    if kind == {"metal"} and words & METALS and labels & METALS and not words & labels & METALS:
        return None
    if any(words & group and labels & group and not words & labels & group for group in FINISH_GROUPS):
        return None
    mapping, ref = row["mapping"], row["reference"]
    mean, target = row["mean_srgb"], ref.get("target_srgb")
    if not (mean or target):
        return None
    swatch = mean or target
    distance = _distance(slot["color"], swatch)
    angle = _hue_delta(slot["color"], swatch)
    # Keep decimal cutoffs inclusive even when subtraction leaves one extra floating-point bit.
    rough = round(abs(slot["roughness"] - ref["roughness"]), 12) if "roughness" in ref else None
    metal = round(abs(slot["metallic"] - ref["metallic"]), 12) if "metallic" in ref else None
    if distance > 12 or angle > 60 or (rough or 0) > .25 or (metal or 0) > .32:
        return None
    grain = mapping.get("grain")
    direction = next((d for word, d in DIRECTIONS.items() if word in words), None)
    shared = words & labels
    matched = sorted(shared & FINISH)
    missing = (words & (FINISH | METALS)) - labels
    same = bool(surface & kind)
    named = (bool(title) and title == slot_title and (not surface or same)
             and not missing and (not direction or direction == grain))
    mismatch = distance > 6 or (rough or 0) > .12 or (metal or 0) > .16
    if not (same or named) and mismatch:
        return None
    # Smaller is better. A remembered design swatch cannot override the measured gate.
    color = distance if not target else (.7*distance + .3*_distance(slot["color"], target))
    cost = color + (18*rough if rough is not None else 2) + (12*metal if metal is not None else 2)
    cost -= 2*same + 2*named + min(3, 1.5*len(matched))
    warnings = []
    if direction and grain != direction:
        cost += 4
        warnings.append("결 방향 확인")
    if not (same or named):
        warnings.append("재료 확인")
    if missing & FINISH:
        warnings.append("표면 처리 확인")
    if kind == {"metal"} and missing & METALS:
        warnings.append("금속 종류 확인")
    if not mean or rough is None or metal is None:
        warnings.append("비교 정보 부족")
    if angle > 30:
        warnings.append("색조 차이")
    if mismatch:
        warnings.append("색상 또는 물성 차이")
    if mapping["seams"] == "review":
        warnings.append("반복 경계 확인")
    evidence = dict(color=mean or target, color_distance=round(distance, 2),
                    roughness=ref.get("roughness"), metallic=ref.get("metallic"))
    return cost, dict(id=row["id"], category=row["category"], reference=evidence,
                      matched=(["name"] if named else []) + sorted(surface & kind) + matched, checks=warnings,
                      grain=grain, seams=mapping["seams"], redistribution=row["distribution"])


def _pick(slot, note, profiles, verified):
    name = _words(re.sub(r"^\s*\d+[\W_]+", "", slot["name"]))
    brief, excluded = _brief(note)
    if not slot["default"] or _optical(name | brief):
        return dict(status="skip", reason="투명·발광 또는 광학 용도")
    # A material brief replaces the slot. A lone qualifier overrides only that attribute.
    requested = _surface(brief)
    surface = requested or _surface(name)
    words = brief & QUALIFIERS
    if not requested:
        inherited = (name & QUALIFIERS) - excluded
        for group in (METALS, DIRECTIONS.keys(), *FINISH_GROUPS):
            if words & group:
                inherited.difference_update(group)
        words.update(inherited)
    avoid_grain = {DIRECTIONS[w] for w in excluded & DIRECTIONS.keys()}
    ranked = []
    for item in profiles:
        row, labels, kind, _ = item
        if kind & excluded or labels & QUALIFIERS & excluded or row["mapping"].get("grain") in avoid_grain:
            continue
        result = _rank(slot, name, words, surface, item)
        if result:
            cost, candidate = result
            family, number = version(candidate["id"])
            ranked.append((cost, family, -number, candidate, row))
    # Verify files only for the shortlist. Fall back to the next intact version.
    choices, seen = [], set()
    for cost, family, _, candidate, row in sorted(ranked):
        if choices and cost > best + 1.5:
            break
        if family in seen:
            continue
        channels = verified(row)
        if channels.keys() != row["maps"].keys():
            continue
        candidate["channels"] = list(channels)
        candidate["size"] = row["maps"]["base_color"]["size"]
        if not choices:
            best = cost
        choices.append(candidate)
        seen.add(family)
        if len(choices) == 2:
            break
    if not choices:
        return dict(status="new", reason="조건에 맞는 기본색 타일 없음")
    if len(choices) > 1:
        choices[0]["checks"].append("후보 간 차이 작음")
    return dict(status="review" if choices[0]["checks"] else "recommend", candidates=choices)


def suggest(slots, home=None):
    """Return recommendations only. The inventory does not establish model-specific UV identity."""
    home = home or data_home()
    if not (home / "materials").is_dir():
        return {}
    library = material_catalog.Library(home)
    if not library.items:
        return {}
    results, cache = {}, {}
    rows = catalog.search(home, home / "library", kind="material", limit=None, previews=False,
                          materials=library, cache=cache)
    rows = [r for r in rows if r["revision"]]
    if not rows:
        return {}
    profiles = []
    for row in rows:
        if row["mapping"]["kind"] == "tile" and "base_color" in row["maps"]:
            profile = _profile(row)
            if profile:
                profiles.append(profile)

    def verified(row):
        key = row["id"]
        if key not in results:
            try:
                results[key] = material_catalog.previews(library, row, full=True, cache=cache)
            except material_catalog.ERRORS as exc:
                print(f"추천 후보 제외  {key}  {exc}", file=sys.stderr)
                results[key] = {}
        return results[key]

    return {slot["name"]: _pick(slot, note, profiles, verified) for slot, note in slots}


def optional(slots):
    """An unavailable local catalog must not invalidate a successful model build."""
    try:
        return suggest(slots)
    except (*material_catalog.ERRORS, sqlite3.Error, RuntimeError, OverflowError) as exc:
        print(f"재질 추천을 건너뜁니다  {exc}", file=sys.stderr)
        return {}
