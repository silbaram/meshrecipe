"""Part category routing and conservative variant grouping for review only."""
from hashlib import sha256
import json
import re
import unicodedata

import suggestions

# Names are deliberately narrower than associative search terms. For example, a
# bolt, a drawer and a door can occur in several different component categories.
NAMES = {
    "handle": ("handle", "handles", "handgrip", "knob", "knobs", "손잡이", "핸들", "노브"),
    "latch": ("latch", "latches", "clasp", "catch", "걸쇠", "잠금쇠", "래치", "빗장"),
    "hinge": ("hinge", "hinges", "경첩", "힌지", "정첩"),
    "wheel": ("wheel", "wheels", "tyre", "tire", "바퀴", "차륜", "타이어", "휠"),
    "visor": ("visor", "바이저", "눈창"),
}
ALIASES = {alias: name for name, values in NAMES.items() for alias in values}
NOUN = re.compile("|".join(rf"\b{word}\b" if word.isascii() else
                           r"(?<!스크)래치" if word == "래치" else word for word in ALIASES))
DIMENSION = re.compile(r"(?<![\w.])([0-9]{1,9}(?:\.[0-9]{1,6})?)\s*mm(?![a-z0-9])")
MEASURES = {"length_mm", "width_mm", "height_mm", "diameter_mm", "depth_mm"}
COLOR = re.compile("(?:" + "|".join(suggestions.COLORS.values()) + ")색?")


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def category(text):
    value = normalized(text)
    if not value:
        raise ValueError("부품 분류를 입력하세요.")
    return ALIASES.get(value, value)


def infer(text):
    """Only one unambiguous part name can narrow a request automatically."""
    text = normalized(text)
    matches = list(NOUN.finditer(text))
    found = {ALIASES[m[0]] for m in matches}
    if len(found) != 1:
        return None
    # A mentioned component need not be the request's head noun. Do not force
    # a category for analogies, negations or incidental parts of a mechanism.
    for m in matches:
        before, after = text[:m.start()], text[m.end():].strip(" .?!,")
        if m[0].isascii():
            if re.search(r"\b(?:without|like|with|whose|using|no|not)\b", before):
                continue
            if re.match(r"(?:that|which)\s+(?:drives?|actuates?|operates?|controls?)\b", after):
                continue
        elif after and not re.match(
                r"^(?:(?:을|를|이|가|로|으로|은|는)?\s*(?:$|찾|추천|원해|원하|필요|보여|골라|부탁|있나|주세요))", after):
            # A short keyword list is also useful, unless a particle or
            # negative expression turns this word into a modifier.
            if (text[m.end():m.end()+1] != " " or len(text.split()) > 5
                    or re.match(r"없|없는|말고|제외|달린|아닌", after)):
                continue
        return ALIASES[m[0]]
    return None


def design(item):
    """Return a source-local key, or None when the evidence is inconclusive."""
    if item["kind"] != "part":
        return None
    scope = (item["source"], category(item["category"]))
    if item.get("design_id"):
        return _digest((*scope, "declared", item["design_id"]))

    # Legacy items need an explicitly labelled finish or a measured title matching
    # a fixed parameter. Never remove arbitrary numbers, e.g. teeth or spoke counts.
    params = dict(item.get("parameters", {}))
    fixed = {rule["min"]: name for name, rule in params.items()
             if name in MEASURES and rule.get("min") is not None and rule["min"] == rule.get("max")}
    title = normalized(item["title"])
    measured = {float(m[1]) for m in DIMENSION.finditer(title)} & fixed.keys()
    for value in measured:
        params[fixed[value]] = {"unit": "mm"}

    def strip_size(text):
        return DIMENSION.sub(lambda m: "#mm" if float(m[1]) in measured else m[0], text)

    fields = re.split(r"\s*[·|/]\s*", strip_size(title))
    base = [v for v in fields if not COLOR.fullmatch(v)]
    if (not measured and len(fields) == len(base)) or not any(v.strip() not in ("", "#mm") for v in base):
        return None
    tags = sorted(t for t in map(normalized, item["tags"]) if not COLOR.fullmatch(t))
    signature = [*scope, "inferred", item["id"].rsplit("-v", 1)[-1], base, tags,
                 strip_size(normalized(item["description"])), item["parts"], item.get("components"),
                 item.get("mount"), item.get("checks"), params]
    return _digest(signature)


def _digest(fields):
    return sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def select(ranked, query, *, variants=False):
    """Keep ranked order. Break a tie within a design by a matching literal size."""
    requested = {float(m[1]) for m in DIMENSION.finditer(normalized(query))}
    def preference(item):
        return bool(requested and any(float(m[1]) in requested
                    for m in DIMENSION.finditer(normalized(item["title"]))))

    seen = set()
    groups = {}
    for group, item in ranked:
        mirror = suggestions.identity(item)
        if mirror in seen:
            continue
        seen.add(mirror)
        key = item["key"] if variants or not group else group
        current = groups.get(key)
        if current is None:
            if len(groups) == suggestions.TOTAL:
                if not requested:
                    break
                continue
            groups[key] = item
        elif item["score"] == current["score"] and preference(item) and not preference(current):
            groups[key] = item
    return list(groups.values())
