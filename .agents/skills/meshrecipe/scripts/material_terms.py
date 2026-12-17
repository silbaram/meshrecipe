"""Small, deterministic search hints for public material labels and map metadata."""
from colorsys import rgb_to_hsv
import re
import unicodedata


# Expand whole label words once. A surface finish is not proof of a particular substrate.
GROUPS = tuple(frozenset(line.split()) for line in (
    "paint painted 도장 도색 페인트", "enamel 에나멜 법랑", "coat coating coated 코팅",
    "powder 분체 분체도장", "baked 소부 소부도장", "ceramic 세라믹 도자기",
    "metal 금속 메탈", "steel 강철 스틸", "nickel 니켈", "aluminium aluminum 알루미늄",
    "rubber 고무 러버", "vulcanized vulcanised 가황 가황고무", "traction 접지",
    "plastic 플라스틱", "wood wooden 목재 나무", "fabric 직물 패브릭", "leather 가죽",
    "brushed brushing hairline 브러시 브러시드 브러쉬드 헤어라인", "satin 새틴 반광",
    "matte matt 무광 매트", "gloss glossy 유광 광택", "polished 연마",
    "worn wear abraded 마모 닳은", "charcoal 차콜 숯색", "graphite 흑연 흑연색",
    "safety 안전", "silver 은색 실버", "green 녹색 초록 초록색 그린",
    "blue 파란색 파랑 청색", "red 빨간색 빨간 빨강 적색", "yellow 노랑 노란색",
    "white 흰색 하얀 화이트", "black 검정 검은 검정색 블랙",
    "gray grey 회색 그레이", "teal 청록 청록색 틸", "orange 주황 주황색 오렌지",
    "ivory 아이보리 상아색", "dark 어두운 짙은 진한", "light 밝은 연한",
))
CHANNELS = {
    "base_color": "base_color base color albedo 기본색 베이스컬러 알베도",
    "roughness": "roughness 거칠기 러프니스",
    "metallic": "metallic metalness 금속성 메탈릭",
    "normal": "normal 노멀 노말 법선 노멀맵",
}
GRAIN = {"u": "horizontal 가로 가로결 결", "v": "vertical 세로 세로결 결"}
METAL_WORDS = ("metal", "금속", "메탈")
METALLIC_WORDS = CHANNELS["metallic"].split()
HEX = re.compile(r"#[a-f0-9]{6}")
HUES = ((15, "red"), (45, "orange"), (70, "yellow"), (155, "green"), (195, "teal"),
        (255, "blue"), (292, "purple 자주색 보라색"), (345, "pink 분홍색 핑크"), (360, "red"))


def _color(value):
    """Approximate swatch names in HSV. Reserve neutral names for low saturation."""
    hue, saturation, brightness = rgb_to_hsv(*(n / 255 for n in bytes.fromhex(value[1:])))
    hue *= 360
    if brightness < .12:
        return "black"
    if saturation < .12:
        if brightness < .26:
            return "dark gray 진회색 암회색 black"
        if brightness > .92:
            return "white"
        return "gray"
    if 25 <= hue < 60 and saturation < .35 and brightness >= .7:
        return "beige 베이지 베이지색"
    if 15 <= hue < 50 and brightness < .65:
        return "brown 갈색 브라운"
    tone = "dark " if brightness < .38 else ""
    return tone + next(name for end, name in HUES if hue < end)


def expand(words):
    """Expand whole words once, for both free text search and material matching."""
    result = set(words)
    for group in GROUPS:
        if not words.isdisjoint(group):
            result.update(group)
    return result


def label_words(text):
    """Blender labels frequently join words, as in LEDLight, BrushedNickel or 무광도장."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    text = re.sub(r"(무광|유광|가황|소부|분체)(도장|고무|금속|플라스틱)", r"\1 \2", text)
    return set(re.findall(r"[^\W_]+", text.casefold()))


def search_text(row):
    """The same public fields feed SQLite and the offline material cards."""
    text = " ".join([row["id"], row["title"], row["category"], *row["tags"],
                     row["aliases"], *row["models"]])
    return unicodedata.normalize("NFC", text)


def search_ids(row):
    """A model code may omit its revision, but must retain its complete model number."""
    keys = {row["key"], row["id"]}
    for label in row["models"]:
        name = unicodedata.normalize("NFC", label.strip()).casefold()
        for code in identifiers(name):
            keys.update((code, re.sub(r"-v[0-9]+$", "", code)))
    return sorted(keys)


def identifiers(query):
    chunks = re.findall(r"[^\W_]+(?:-[^\W_]+)*", query.casefold())
    return {part for part in chunks if "-" in part and part[-1] in "0123456789"}


def match(term, words):
    # A metalness mask can be present on a dielectric. Its channel alone is not a metal label.
    if term in METAL_WORDS:
        words = (word for word in words if word not in METALLIC_WORDS)
    if not term.isascii():
        return any(term in word for word in words)
    if term.isdecimal():
        return term in words
    return any(word.startswith(term) for word in words)


def terms(doc):
    """Return only extra aliases. Descriptions can contain negated instructions and are skipped."""
    labels = " ".join([doc["title"], doc["category"], *doc["tags"]])
    words = label_words(labels)
    maps = doc["maps"]
    base = doc["images"].get(maps.get("base_color"), {})
    colors = [s.lower() for s in (base.get("mean_srgb"), doc.get("reference", {}).get("target_srgb"))
              if isinstance(s, str) and HEX.fullmatch(s.lower())]
    # Both hex codes are searchable. Prefer measured color for the broad color bucket.
    hints = set(colors)
    if colors:
        hints.update(_color(colors[0]).split())
    if "gray" in hints and "dark" not in hints and words.intersection(METAL_WORDS):
        hints.add("silver")
    if words.intersection(("분체", "분체도장", "소부", "소부도장", "enamel", "에나멜")):
        hints.update(("paint", "coat"))
    hints = expand(words | hints)
    hints.update(GRAIN.get(doc["mapping"].get("grain"), "").split())
    hints.update(("map", "맵"))
    for channel in maps:
        hints.update(CHANNELS[channel].split())
    original = set(re.findall(r"[^\W_]+", labels.casefold()))
    return " ".join(sorted(hints - original))
