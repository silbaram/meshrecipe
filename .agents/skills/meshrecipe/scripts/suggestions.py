"""Normalize search hints and rank plausible candidates for manual review."""
import json
import re
import unicodedata

FIRST, TOTAL = 3, 8

# Apply the same vocabulary to sources and requests. No catalog IDs or remote inference.
TYPES = {
    "tractor": r"농장|트랙터|농기계|농업|농사용|논밭|\b(?:farm|tractor|agricultural)\b",
    "offroad": r"험로|비포장|오프로드|사륜|흙길|\b(?:off[ -]?road|4x4|all[ -]?terrain)\b",
    "racing": r"서킷|레이싱|경주|\b(?:circuit|racing|race|track)\b",
    "sedan": r"승용차|세단|\b(?:sedan|passenger car)\b",
    "caster": r"캐스터|캐스타|손수레|대차|카트|\b(?:casters?|castors?|hand ?cart|cart|trolley)\b",
    "railway": r"(?<!전)기차|철도|철길|열차|\b(?:railway|railroad|rail|train)\b",
    "bicycle": r"자전거|\b(?:bicycle|bike|cycling)\b",
}
COLORS = {
    "silver": r"(?<![가-힣])은색|은빛|실버|\bsilver\b",
    "black": r"검은|검정|블랙|\bblack\b",
    "white": r"흰색|하얀|화이트|\bwhite\b",
    "blue": r"파란|파랑|청색|블루|\bblue\b",
    "green": r"녹색|초록|그린|\bgreen\b",
    "red": r"빨[강간]|붉은|적색|(?<!트)레드|\bred\b",
    "yellow": r"노[랑란]|(?<!주)황색|옐로|\byellow\b",
    "orange": r"주황|오렌지|\borange\b",
    "bronze": r"브론즈|청동|구리색|\bbronze\b",
}
SHAPES = {
    "disc": r"디스크|원판|통짜|막힌|막혀|\b(?:dis[ck]|solid plate)\b",
    "wire": r"철사|와이어|\bwire\b",
    "lattice": r"그물형|격자형|메시\s*휠|\b(?:lattice|mesh (?:rim|wheel))\b",
    "blade": r"날개형|블레이드|\bblades?\b",
    "spoked": r"개방형|바퀴살|\bspoked\b",
    "chevron": r"갈매기|헤링본|브이자|v자|\b(?:herringbone|chevrons?|v[ -]shaped)\b",
    "block": r"깍두기|블록|네모|사각|\b(?:blocks?|blocky|square)\b",
    "slick": r"슬릭|민무늬|민자|매끈|맨들|(?:홈|무늬)(?:이|이 하나)?\s*없|\b(?:slicks?|grooveless|smooth)\b",
    "groove": r"배수|세로홈|홈이?\s*(?:네|[0-9])|\bgrooves?\b",
    "flange": r"플랜지|가이드 턱|\bflange[ds]?\b",
    "urethane": r"우레탄|\b(?:pu|polyurethane)\b",
    "steel": r"강철|철제|쇠바퀴|\bsteel\b",
}
# Use the same nouns for category routing, indexed metadata and phrases.
# Associative hints such as spokes must not independently force a category.
PART_ALIASES = {
    "handle": ("handle", "handles", "handgrip", "knob", "knobs", "손잡이", "핸들", "노브"),
    "latch": ("latch", "latches", "clasp", "catch", "걸쇠", "잠금쇠", "래치", "빗장"),
    "hinge": ("hinge", "hinges", "경첩", "힌지", "정첩"),
    "wheel": ("wheel", "wheels", "tyre", "tire", "바퀴", "차륜", "타이어", "휠"),
    "visor": ("visor", "바이저", "눈창"),
}
PART_PATTERNS = {
    name: "|".join(rf"\b{word}\b" if word.isascii() else
                   r"(?<!스크)래치" if word == "래치" else word for word in aliases)
    for name, aliases in PART_ALIASES.items()
}
PART_BY_ALIAS = {alias: name for name, aliases in PART_ALIASES.items() for alias in aliases}
OTHER = {
    **PART_PATTERNS,
    "wheel": PART_PATTERNS["wheel"] + r"|스포크|\b(?:tyres|tires|spokes?)\b",
    "toolbox": r"공구함|정비함|\btoolbox\b",
    "crate": r"상자|컨테이너|\b(?:crate|box|container)\b",
    "robot": r"로봇|\brobot\b",
    "hub": r"허브(?!캡)|\bhubs?\b",
    "bolt": r"볼트|\bbolts?\b",
    "rim": r"(?<![가-힣])림|\brims?\b",
    "tread": r"트레드|\btreads?\b",
    "industrial": r"산업용|공장|작업차|\b(?:industrial|work (?:machine|vehicle))\b",
}
PATTERNS = {k: re.compile(v) for k, v in {**TYPES, **COLORS, **SHAPES, **OTHER}.items()}
NUMBERS = dict(zip("three four five six seven eight nine ten eleven twelve sixteen twenty-four".split(),
                   (3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 16, 24)))
NUMBERS.update(zip("세 셋 네 넷 다섯 여섯 일곱 여덟 아홉 열 열두 스물네".split(),
                   (3, 3, 4, 4, 5, 6, 7, 8, 9, 10, 12, 24)))
NUM = r"(?:[0-9]{1,3}|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + r")"
MODIFIER = r"(?:(?:red|blue|black|white|bronze|silver|yellow|wire|open|thin|wide|narrow|thick|broad|straight|curved|split)[ -]+){0,2}"
SPOKES = re.compile(
    rf"(?<![a-z0-9])({NUM})\s*[- ]?\s*(?:개(?:의)?\s*)?{MODIFIER}(?:스포크|갈래|(?:바퀴)?살|spokes?\b)"
    rf"|(?:스포크|바퀴살|(?<![가-힣])살|spokes?\b)(?:이|은|는|가)?\s*"
    rf"(?:(?:꼭|총|딱|정확히|exactly)\s*)?({NUM})(?=개|[ \-.,]|$)")
GENERIC = {"wheel", "rim", "tread", "hub", "bolt", "industrial"}
PART_NAMES = PART_ALIASES.keys()
# A synonym should not count once in its canonical form and again as a raw token.
ALIASES = re.compile("|".join(f"(?:{rx.pattern})" for rx in PATTERNS.values()))
STOP = set("""a an the i am it with in at to of for me find need want looking please show that this from
    like and on or is part model job test build make new design wheels wheel tire tires tyre rim hub tread bolt spoke spokes
    바퀴 휠 림 허브 타이어 스포크 패턴 트레드 볼트 휠로 부품 모델 용 부탁해 골라 보여줘 찾아줘 좀
    있는 달린 달아줘 필요해 주세요 만들기 만들어 하나 개 추천 맞는 모양 구조 테스트 방향 타이어와 트레드와 작업 제작 바퀴를""".split())
SUFFIX = re.compile(r"(?<=[가-힣]{2})(?:에서|처럼|으로|으로는|이다|이나|하고|은|는|이|가|을|를|에|의|로|도|만)$")
WORD = re.compile(r"[^\W_]+")


def features(text, counts=None):
    """Keep ordinary keywords alongside bilingual features. Bolt counts are not spoke counts."""
    text = unicodedata.normalize("NFKC", text).casefold()
    tags = {name for name, rx in PATTERNS.items() if rx.search(text)}
    for m in SPOKES.finditer(text):
        n = m[1] or m[2]
        tags.add("spokes" + str(NUMBERS.get(n, n)))
    count = counts.get("Spoke_") if isinstance(counts, dict) else None
    if type(count) is int:
        # A declared fixed count overrides conflicting numbers in descriptive text.
        tags = {w for w in tags if not w.startswith("spokes")}
        tags.add(f"spokes{count}")
    if any(w.startswith("spokes") and w != "spokes0" for w in tags):
        tags.add("spoked")
    # Preserve complete nouns such as 손잡이 before stripping Korean particles.
    words = (SUFFIX.sub("", s) for s in WORD.findall(text) if s not in PART_BY_ALIAS)
    terms = dict.fromkeys(w for w in words if len(w) > 1 and w not in STOP
                          and not w.isdecimal() and not ALIASES.fullmatch(w))
    return tags, set(list(terms)[:48]) - tags


def index_terms(text, item):
    checks = item.get("checks")
    tags, words = features(text, checks.get("counts") if isinstance(checks, dict) else None)
    return " ".join(sorted(tags | words))


def score(plan, available):
    tags, words = plan
    common = tags & available
    lexical = words & available
    spokes = {w for w in tags if w.startswith("spokes")}
    declared = {w for w in available if w.startswith("spokes") and w[6:].isdigit()}
    if spokes and declared and not spokes & declared:
        return None
    if "spoked" in tags and ("disc" in available or "spokes0" in available):
        return None
    if "wheel" in tags and (tags & {"lattice", "blade", "wire"}) - available:
        return None
    if "disc" in tags and declared - {"spokes0"}:
        return None
    if tags & TYPES.keys() and not common & TYPES.keys() and "wheel" in tags:
        return None
    if tags & COLORS.keys() and available & COLORS.keys() and not common & COLORS.keys():
        return None
    if tags & PART_NAMES and not common & PART_NAMES:
        return None
    # A general browse query can stand on its own. An unsupported description cannot.
    if not common and not lexical:
        return None
    evidence = common - GENERIC
    if (tags - GENERIC or words) and not (evidence or lexical):
        return None
    # An unsupported noun plus only a shared finish is insufficient. Long wheel
    # descriptions also need more evidence than one incidental matching word.
    structure = evidence - COLORS.keys() - {"steel", "urethane", "spoked"}
    if words and not structure:
        required = 2 if "wheel" in tags and len(words) >= 4 else 1
        if len(lexical) < required:
            return None
    # Function and structure outrank color and incidental words.
    strong = common & (TYPES.keys() | (OTHER.keys() - GENERIC) | spokes)
    points = 10 * len(strong) + 6 * len(common & SHAPES.keys()) + 3 * len(common & COLORS.keys())
    return points + 2 * min(4, len(lexical)) + len(common & GENERIC), sorted(common | lexical)


def identity(item):
    """Merge mirrors only if the version, code and build contract agree."""
    if item["kind"] != "part" or not item.get("files", {}).get("part.py"):
        return item["key"]
    contract = {k: item.get(k) for k in ("id", "mount", "parameters", "checks")}
    return item["files"]["part.py"], json.dumps(contract, sort_keys=True, ensure_ascii=False)
