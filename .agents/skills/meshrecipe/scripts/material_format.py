"""Version 1 material and binding checks for offline, dependency-free installs."""
from graphlib import TopologicalSorter
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import zlib

from sources import DEVICE, HASH, ID


ENCODINGS = {"base_color": "srgb", "roughness": "scalar_r", "metallic": "scalar_r", "normal": "normal_gl"}
KEY = re.compile(r"[a-z][a-z0-9_-]{0,63}")
COLOR = re.compile(r"#[a-fA-F0-9]{6}")
URL = re.compile(r"https?://\S+")
IMAGE = re.compile(r"(?:[A-Za-z0-9가-힣_-]+/)*[A-Za-z0-9가-힣_-][A-Za-z0-9가-힣_.-]*\.(?:png|jpe?g)")
JPEG_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
MAX_IMAGE_BYTES = 300 * 1024**2
MAX_PIXELS = 8192**2


def _check(ok, field):
    if not ok:
        raise ValueError(f"재질 등록 정보 오류  {field}")


def _fields(row, required, optional=""):
    keys = set(required.split())
    _check(isinstance(row, dict) and keys <= row.keys() <= keys.union(optional.split()), required)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _match(value, regex):
    return isinstance(value, str) and regex.fullmatch(value)


def version(name):
    _check(_match(name, ID), "재질 ID")
    family, suffix = name.rsplit("-v", 1)
    number = int(suffix)
    _check(number > 0 and suffix == f"{number:03d}", "재질 버전 " + name)
    return family, number


def _unique(values, valid):
    return isinstance(values, list) and all(valid(v) for v in values) and len(values) == len(set(values))


def _size(values):
    return isinstance(values, list) and len(values) == 2 and all(type(n) is int and n > 0 for n in values)


def _v1(doc, kind):
    _check(type(doc["schema"]) is int and doc["schema"] == 1 and doc["kind"] == kind, "schema / kind")
    # Parameters are free-form JSON, but cannot contain NaN, infinities or invalid Unicode.
    try:
        json.dumps(doc, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        raise ValueError("재질 정보에 올바른 UTF-8 JSON 값을 사용하세요.") from None


def _mapping(row):
    if isinstance(row, dict) and row.get("kind") == "tile":
        _fields(row, "kind seams", "grain width_mm note")
        _check(row["seams"] in ("untested", "review", "verified"), "seams")
        _check(row.get("grain", "unknown") in ("none", "u", "v", "unknown"), "grain")
        width = row.get("width_mm", 1)
        _check(type(width) in (int, float) and width > 0 and _text(row.get("note", "-")), "width_mm / note")
    else:
        _fields(row, "kind source_sha256 uv_name")
        _check(row["kind"] == "model_uv" and _match(row["source_sha256"], HASH)
               and _text(row["uv_name"]), "model_uv")


def _step(row, images):
    _fields(row, "method inputs", "tool tool_version tool_sha256 source_url requested_size requested_prompt parameters")
    for name in ("method", "tool", "requested_prompt"):
        _check(name not in row or _text(row[name]), name)
    _check(row.get("tool_version") is None or _text(row["tool_version"]), "tool_version")
    _check("tool_sha256" not in row or _match(row["tool_sha256"], HASH), "tool_sha256")
    _check("source_url" not in row or _match(row["source_url"], URL), "source_url")
    _check("requested_size" not in row or _size(row["requested_size"]), "requested_size")
    _check(isinstance(row.get("parameters", {}), dict), "parameters")
    _check(_unique(row["inputs"], lambda k: _text(k) and k in images), "inputs")


def _image_row(row):
    _fields(row, "path sha256 bytes size encoding step", "mean_srgb")
    path = row["path"]
    _check(_match(path, IMAGE) and not any(DEVICE.fullmatch(n.split(".")[0]) for n in path.split("/")), "path")
    _check(_match(row["sha256"], HASH) and type(row["bytes"]) is int
           and 0 < row["bytes"] <= MAX_IMAGE_BYTES, "sha256 / bytes")
    _check(_size(row["size"]) and _match(row["step"], KEY), "size / step")
    _check(row["size"][0] * row["size"][1] <= MAX_PIXELS, "이미지 픽셀 수")
    _check(row["encoding"] in ENCODINGS.values() or row["encoding"] == "raw", "encoding")
    _check("mean_srgb" not in row or _match(row["mean_srgb"], COLOR), "mean_srgb")


def image_spec(row):
    """File properties that must agree when channels or versions share one SHA-256."""
    return row["bytes"], tuple(row["size"]), row["path"].endswith(".png")


def validate_manifest(doc):
    """Check material.schema.json plus paths, provenance graph and channel semantics."""
    _fields(doc, "schema kind id title category tags mapping rights steps images maps", "description reference")
    _v1(doc, "material")
    version(doc["id"])
    for name in ("title", "category", "description"):
        _check(name not in doc or _text(doc[name]), name)
    _check(_unique(doc["tags"], _text), "tags")
    _mapping(doc["mapping"])
    rights = doc["rights"]
    _fields(rights, "license redistribution", "attribution")
    _check(rights["redistribution"] in ("unknown", "prohibited", "permitted"), "redistribution")
    if rights["redistribution"] == "permitted" or rights["license"] is not None:
        _check(_text(rights["license"]), "license")
    _check("attribution" not in rights or _text(rights["attribution"]), "attribution")
    if "reference" in doc:
        ref = doc["reference"]
        _fields(ref, "", "target_srgb metallic roughness")
        _check(ref and ("target_srgb" not in ref or _match(ref["target_srgb"], COLOR)), "reference")
        for key in ref.keys() - {"target_srgb"}:
            _check(type(ref[key]) in (int, float) and 0 <= ref[key] <= 1, key)

    steps, images, maps = doc["steps"], doc["images"], doc["maps"]
    for name, rows in (("steps", steps), ("images", images), ("maps", maps)):
        _check(isinstance(rows, dict) and rows and all(_match(k, KEY) for k in rows), name)
    for step in steps.values():
        _step(step, images)
    paths = set()
    blobs = {}
    for k, image in images.items():
        _image_row(image)
        path = image["path"].casefold()
        _check(path not in paths, "중복 경로 " + path)
        paths.add(path)
        _check(image["step"] in steps, "step " + k)
        identity = image_spec(image)
        _check(blobs.setdefault(image["sha256"], identity) == identity, "같은 이미지의 형식 또는 크기 " + k)
    # Each output of a step has the same dependencies. Avoid multiplying every
    # input by every output when a processing step produces many maps.
    dependencies = {key: {images[k]["step"] for k in step["inputs"]} for key, step in steps.items()}
    TopologicalSorter(dependencies).prepare()  # CycleError is a ValueError.
    for channel, k in maps.items():
        _check(_match(k, KEY) and k in images and ENCODINGS.get(channel) == images[k]["encoding"], channel)
    if {"roughness", "metallic"} <= maps.keys():
        _check(images[maps["roughness"]]["size"] == images[maps["metallic"]]["size"], "roughness / metallic 크기")


def validate_binding(doc):
    """Check binding.schema.json. Resolving pinned revisions requires the library."""
    _fields(doc, "schema kind model source_sha256 status slots", "plan_sha256")
    _v1(doc, "material-binding")
    _check(_text(doc["model"]) and doc["status"] in ("comparison", "adopted"), "model / status")
    for name in ("source_sha256", "plan_sha256"):
        _check(name not in doc or _match(doc[name], HASH), name)
    _check(isinstance(doc["slots"], dict) and doc["slots"], "slots")
    for slot, row in doc["slots"].items():
        _fields(row, "id manifest_sha256 channels")
        version(row["id"])
        _check(_text(slot) and _match(row["manifest_sha256"], HASH), "slot")
        _check(row["channels"] and _unique(row["channels"], lambda c: _text(c) and c in ENCODINGS), slot)


def _png_pixels(content, width, height, depth, mode, interlace, palette):
    # Adam7 passes have independent packed rows, each with its own filter byte.
    steps = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
             (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)) if interlace else ((0, 0, 1, 1),)
    bits = depth * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[mode]
    passes = []
    for x, y, dx, dy in steps:
        if width > x and height > y:
            w, h = (width - x + dx - 1) // dx, (height - y + dy - 1) // dy
            passes.append((w, h, 1 + (w * bits + 7) // 8))
    expected = sum(h * stride for _, h, stride in passes)
    decoder = zlib.decompressobj()
    try:
        raw = decoder.decompress(content, expected + 1)
    except zlib.error as exc:
        raise ValueError("PNG IDAT 압축 오류") from exc
    _check(decoder.eof and not decoder.unused_data and len(raw) == expected, "PNG IDAT 길이")
    start = 0
    for w, h, stride in passes:
        end = start + h * stride
        _check(max(raw[start:end:stride]) <= 4, "PNG 필터")
        # Every residual decodes to a valid sample except out-of-range palette indices.
        if mode == 3 and palette < 1 << depth:
            from silhouette import _unfilter
            pixels = _unfilter(memoryview(raw)[start:end], stride - 1, 1)
            mask = (1 << depth) - 1
            for y in range(0, len(pixels), stride - 1):
                row = pixels[y:y + stride - 1]
                values = row if depth == 8 else (
                    (row[i // 8] >> (8 - depth - i % 8)) & mask for i in range(0, w * depth, depth))
                _check(max(values) < palette, "PNG 팔레트 인덱스")
        start = end


def _png_size(data, expected):
    """Verify chunks and the full image stream, including high depth and Adam7."""
    _check(data[:16] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" and len(data) >= 33, "PNG IHDR")
    width, height, depth, mode, compression, filtering, interlace = struct.unpack_from(">IIBBBBB", data, 16)
    _check(0 < width * height <= MAX_PIXELS, "PNG 픽셀 수")
    _check(expected == [width, height], "PNG 크기")
    valid = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
    _check(depth in valid.get(mode, ()) and compression == filtering == 0 and interlace <= 1, "PNG IHDR")
    pos, palette, last_idat = 8, 0, None
    transparency = False
    content = bytearray()
    while pos + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        _check(kind.isalpha(), "PNG 청크 이름")
        end = pos + 8 + length
        _check(end + 4 <= len(data) and zlib.crc32(memoryview(data)[pos+4:end])
               == int.from_bytes(data[end:end+4], "big"), "PNG CRC")
        if kind == b"IHDR":
            _check(pos == 8, "PNG IHDR")
        elif kind == b"PLTE":
            _check(not palette and not transparency and last_idat is None and mode in (2, 3, 6)
                   and 0 < length <= 768 and length % 3 == 0, "PNG PLTE")
            palette = length // 3
        elif kind == b"tRNS":
            _check(not transparency and last_idat is None, "PNG tRNS 순서")
            if mode == 3:
                _check(0 < length <= palette, "PNG tRNS 팔레트")
            else:
                _check(length == {0: 2, 2: 6}.get(mode)
                       and all(value < 1 << depth for value, in struct.iter_unpack(">H", data[pos+8:end])),
                       "PNG tRNS")
            transparency = True
        elif kind == b"IDAT":
            _check(last_idat in (None, pos), "PNG IDAT 순서")
            _check(mode != 3 or 0 < palette <= 1 << depth, "PNG PLTE")
            content.extend(memoryview(data)[pos+8:end])
            last_idat = end + 4
        elif kind == b"IEND":
            _check(content and not length and end + 4 == len(data), "PNG IEND")
            _png_pixels(content, width, height, depth, mode, interlace, palette)
            return [width, height]
        else:
            _check(kind[:1].islower(), "PNG 필수 청크")
        pos = end + 4
    raise ValueError("PNG IEND 누락")


def _upright_exif(payload, *, png=False):
    """Inspect only the primary TIFF directory. A thumbnail can have its own orientation."""
    # PNG eXIf starts at the TIFF header. JPEG APP1 wraps it with an Exif identifier.
    if not png and not payload.startswith(b"Exif\0\0"):
        return False
    tiff = payload if png else payload[6:]
    order = {b"II*\0": "<", b"MM\0*": ">"}.get(tiff[:4])
    if not order or len(tiff) < 8:
        return False
    offset, = struct.unpack_from(order + "I", tiff, 4)
    if not 8 <= offset <= len(tiff) - 2:
        return False
    count, = struct.unpack_from(order + "H", tiff, offset)
    start = offset + 2
    if start + count * 12 + 4 > len(tiff):
        return False
    for pos in range(start, start + count * 12, 12):
        tag, kind, length, value = struct.unpack_from(order + "HHIH", tiff, pos)
        if tag == 0x0112 and (kind, length, value) != (3, 1, 1):
            return False
    return True


def _png_upright(data):
    """Walk PNG capture chunks without decoding pixels. The caller already checked IHDR."""
    pos, seen = 8, False
    view = memoryview(data)
    while pos + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + length
        if end + 4 > len(data):
            return False
        if kind == b"eXIf":
            if (seen or zlib.crc32(view[pos+4:end]) != int.from_bytes(data[end:end+4], "big")
                    or not _upright_exif(view[pos+8:end], png=True)):
                return False
            seen = True
        elif kind == b"IEND":
            return length == 0 and end + 4 == len(data)
        pos = end + 4
    return False


def _jpeg_size(data, *, require_upright=False):
    """Walk a single JPEG through EOI, skipping length-prefixed metadata and stuffed bytes."""
    _check(data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"), "JPEG SOI / EOI")
    pos, size, scanned = 2, None, False
    while pos < len(data):
        _check(data[pos] == 255, "JPEG marker")
        while pos < len(data) and data[pos] == 255:
            pos += 1
        kind = data[pos]
        pos += 1
        if kind == 0xD9:
            _check(scanned and pos == len(data), "JPEG EOI")
            return size
        _check(not 0xD0 <= kind <= 0xD8 and pos + 2 <= len(data), "JPEG marker")
        length = int.from_bytes(data[pos:pos+2], "big")
        _check(length >= 2 and pos + length <= len(data) - 2, "JPEG segment")
        if require_upright and kind == 0xE1 and data.startswith(b"Exif", pos+2, pos+length):
            _check(_upright_exif(data[pos+2:pos+length]), "JPEG EXIF orientation")
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            _check(length >= 11 and length == 8 + 3 * data[pos+7] and size is None, "JPEG SOF")
            height, width = struct.unpack_from(">HH", data, pos+3)
            _check(0 < width * height <= MAX_PIXELS, "JPEG 픽셀 수")
            size = [width, height]
        if kind == 0xDA:
            _check(size and length >= 8 and length == 6 + 2 * data[pos+2] and pos + length < len(data) - 2,
                   "JPEG SOS")
            start = pos + length
            _check(data[start] != 255 or data[start+1] == 0, "JPEG scan")
            # FF00 denotes one data byte. Restart markers stay inside this scan.
            marker = JPEG_MARKER.search(data, start)
            _check(marker, "JPEG scan")
            pos, scanned = marker.start(), True
            continue
        pos += length
    raise ValueError("JPEG 영상 정보 누락")


_WIC_CHECKED = set()


def _jpeg_windows(data, size, digest):
    # Stock Windows Python can use WIC. OnLoad decodes the whole frame. Only
    # bytes go to stdin, never a user-supplied script, path or metadata field.
    if digest in _WIC_CHECKED:
        return
    unavailable = "JPEG 확인에 사용할 수 있는 디코더가 없습니다. Pillow를 설치하세요."
    _check(os.name == "nt" and os.environ.get("SystemRoot"), unavailable)
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore
$stream = [IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($stream)
$stream.Position = 0
$frame = [Windows.Media.Imaging.JpegBitmapDecoder]::new($stream, 'PreservePixelFormat', 'OnLoad').Frames[0]
[Console]::Write("$($frame.PixelWidth) $($frame.PixelHeight)")
"""
    try:
        result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", command],
                                input=data, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(unavailable) from exc
    _check(not result.returncode and not result.stderr and result.stdout == f"{size[0]} {size[1]}".encode(),
           "JPEG 픽셀 오류")
    # A registration or search may reference the same verified bytes many times.
    if len(_WIC_CHECKED) >= 256:
        _WIC_CHECKED.clear()
    _WIC_CHECKED.add(digest)


def _jpeg_pixels(data, size, digest):
    try:
        from PIL import Image
    except ImportError:
        return _jpeg_windows(data, size, digest)
    try:
        with Image.open(BytesIO(data), formats=["JPEG"]) as image:
            _check(list(image.size) == size, "JPEG 크기")
            image.load()
    except (OSError, SyntaxError, struct.error, Image.DecompressionBombError) as exc:
        raise ValueError("JPEG 픽셀 오류") from exc


def validate_image(path, row):
    """Return the original bytes after verifying their hash, dimensions and pixels."""
    _image_row(row)
    try:
        _check(path.is_file() and path.stat().st_size == row["bytes"], row["path"])
        with path.open("rb") as stream:
            data = stream.read(row["bytes"] + 1)
    except OSError as exc:
        raise ValueError(f"재질 이미지를 읽을 수 없습니다  {row['path']}") from exc
    _check(len(data) == row["bytes"] and sha256(data).hexdigest() == row["sha256"], row["path"] + " SHA-256")
    png = row["path"].endswith(".png")
    size = _png_size(data, row["size"]) if png else _jpeg_size(data)
    _check(size == row["size"], row["path"] + " 크기")
    if not png:
        _jpeg_pixels(data, size, row["sha256"])
    return data
