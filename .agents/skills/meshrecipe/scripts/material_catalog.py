"""Read-only material projection for the disposable catalog. No prompts or recipe parameters."""
from collections import defaultdict
import sys

from material_format import image_spec, validate_image, version
from material_library import Library, check_links
from material_terms import terms

PREFIX = "material/"
ERRORS = (OSError, KeyError, TypeError, ValueError, AttributeError)


def _summary(doc, pin, usage):
    maps, images = doc["maps"], doc["images"]
    ref = doc.get("reference", {})
    color = images.get(maps.get("base_color"), {}).get("mean_srgb")
    key = PREFIX + doc["id"]
    return dict(id=doc["id"], key=key, kind="material", title=doc["title"], category=doc["category"],
                source="local", revision=pin, status="registered", tags=doc["tags"], parts=[],
                description="", aliases=terms(doc), models=sorted(usage), mapping=doc["mapping"],
                mean_srgb=color, reference=ref, distribution=doc["rights"]["redistribution"],
                maps={channel:{k:images[name][k] for k in ("size","bytes")} for channel,name in maps.items()})


def _manifest(library, name, cache):
    manifests = cache.setdefault("manifests", {})
    if name not in manifests:
        _, doc = library._material(name)
        manifests[name] = library.items[name][1], doc
    return manifests[name]


def _usage(library, cache):
    """Only verified bindings establish usage. Cache these checks for this request."""
    if "usage" in cache:
        return cache["usage"]
    usage = defaultdict(set)
    for key in library.bindings:
        try:
            _, binding = library._binding(key)
            names = {slot["id"] for slot in binding["slots"].values()}
            check_links(binding, {name: _manifest(library, name, cache) for name in names})
            for name in names:
                usage[name].add(binding["model"])
        except ERRORS as exc:
            print(f"재질 연결 제외  {key}  {exc}", file=sys.stderr)
    cache["usage"] = {name: sorted(labels) for name, labels in usage.items()}
    return cache["usage"]


def _registered(library, row):
    name = row["id"]
    return (row["key"] == PREFIX + name and row["source"] == "local" and name in library.items
            and library.items[name][1] == row["revision"])


def checked_row(library, key, hint, cache):
    """SQLite selects keys. Public fields, including rights, must come from the pinned manifest."""
    if not key.startswith(PREFIX):
        raise ValueError("재질 색인 키 형식 오류")
    name = key[len(PREFIX):]
    pin, doc = _manifest(library, name, cache)
    if hint["key"] != key or not _registered(library, hint):
        # Keep a discoverable name, but withhold previews, recommendations and bindings.
        return _summary(doc, None, [])
    return _summary(doc, pin, _usage(library, cache).get(name, []))


def rows(home):
    try:
        library = Library(home)
    except ERRORS as exc:
        print(f"재질 색인 제외  {exc}", file=sys.stderr)
        return
    cache = {}
    usage = _usage(library, cache)
    for name in library.items:
        try:
            pin, doc = _manifest(library, name, cache)
            yield _summary(doc, pin, usage.get(name, []))
        except ERRORS as exc:
            print(f"재질 색인 제외  {name}  {exc}", file=sys.stderr)


def sort_key(row):
    if row["kind"] != "material":
        return row["key"], 0
    family, number = version(row["id"])
    return PREFIX + family, -number


def _image(library, info, cache):
    path = library._blob(info).resolve()
    key = (path, info["sha256"], image_spec(info))
    if key not in cache:
        try:
            validate_image(path, info)
            cache[key] = None
        except ERRORS as exc:
            cache[key] = str(exc)
    if cache[key] is not None:
        raise ValueError(cache[key])
    return str(path)


def previews(library, row, *, full=False, cache=None):
    """Use a fresh cache per query. Full checks require all restore inputs, including raw images."""
    if cache is None:
        cache = {}
    name = row["id"]
    if not _registered(library, row):
        raise ValueError("재질 색인과 보관 버전이 다릅니다.")
    pin, doc = _manifest(library, name, cache)
    expected = _summary(doc, pin, _usage(library, cache).get(name, []))
    if any(row.get(k) != v for k, v in expected.items()):
        raise ValueError("재질 색인과 보관 명세가 다릅니다.")
    paths = {}
    for channel, image in doc["maps"].items():
        try:
            paths[channel] = _image(library, doc["images"][image], cache)
        except ERRORS as exc:
            if full:
                raise ValueError(f"{name}  {channel}  {exc}") from exc
            print(f"재질 미리보기 제외  {name}  {channel}  {exc}", file=sys.stderr)
    if full:
        mapped = set(doc["maps"].values())
        for image, info in doc["images"].items():
            if image not in mapped:
                _image(library, info, cache)
    return paths
