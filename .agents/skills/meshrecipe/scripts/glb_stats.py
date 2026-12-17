"""GLB container I/O and storage metrics for uncompressed, static Blender meshes."""
import json
from pathlib import Path
import struct


def _integer(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError("GLB 정수 필드 오류")
    return value


def float_attribute_count(doc, index, size, attribute):
    """Validate the dense float layouts exported by the static Blender pipeline."""
    kind, width = {"POSITION": ("VEC3", 12), "TEXCOORD_0": ("VEC2", 8)}[attribute]
    accessor = doc["accessors"][_integer(index)]
    count = _integer(accessor["count"], 1)
    if (accessor["type"] != kind or _integer(accessor["componentType"]) != 5126
            or "sparse" in accessor or accessor.get("normalized", False) is not False):
        raise ValueError(f"GLB {attribute} 형식 오류")
    view = doc["bufferViews"][_integer(accessor["bufferView"])]
    offset = _integer(view.get("byteOffset", 0))
    length = _integer(view["byteLength"], 1)
    start = _integer(accessor.get("byteOffset", 0))
    stride = _integer(view.get("byteStride", width), width)
    if (_integer(view["buffer"]) != 0 or offset + length > size or offset % 4 or start % 4
            or stride > 252 or stride % 4 or start + (count - 1) * stride + width > length):
        raise ValueError(f"GLB {attribute} 범위 오류")
    return count


def document(path: Path):
    """Read the JSON chunk and lengths, without loading the binary payload."""
    with path.open("rb") as stream:
        total = stream.seek(0, 2)
        stream.seek(0)
        if total < 28:
            raise ValueError("GLB 헤더 누락")
        magic, version, size, length, kind = struct.unpack("<4sIII4s", stream.read(20))
        if ((magic, version, size, kind) != (b"glTF", 2, total, b"JSON")
                or length % 4 or length > total - 28):
            raise ValueError("GLB 헤더 또는 JSON 길이 오류")
        try:
            doc = json.loads(stream.read(length).decode("utf-8"))
        except RecursionError as exc:
            raise ValueError("GLB JSON 중첩 오류") from exc
        binary, kind = struct.unpack("<I4s", stream.read(8))
        if kind != b"BIN\0" or binary % 4 or stream.tell() + binary != total:
            raise ValueError("GLB BIN 길이 오류")

    return doc, binary, total


def encoded_chunks(doc, parts):
    """Prepare a GLB for writelines, keeping the original binary buffers by reference."""
    meta = json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    meta += b" " * (-len(meta) % 4)
    # The declared buffer length may exclude the final BIN alignment bytes.
    size = doc["buffers"][0]["byteLength"]
    size += -size % 4
    chunks = [struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + size, len(meta), b"JSON"),
              meta, struct.pack("<I4s", size, b"BIN\0")]
    for data in parts:
        chunks.append(data)
        if len(data) % 4:
            chunks.append(bytes(-len(data) % 4))
    return chunks


def measured_document(path: Path):
    """Read the metadata once and validate the mesh layout without loading the BIN payload."""
    doc, binary, total = document(path)
    try:
        if doc["asset"]["version"] != "2.0" or not all(
                isinstance(doc[key], list) and doc[key]
                for key in ("meshes", "accessors", "bufferViews", "buffers")):
            raise ValueError("GLB 메시 정보 오류")
        buffer, = doc["buffers"]
        used = _integer(buffer["byteLength"], 1)
        if "uri" in buffer or not 0 <= binary - used <= 3:
            raise ValueError("GLB 내장 버퍼 오류")
        positions = set()
        primitives = 0
        for mesh in doc["meshes"]:
            rows = mesh["primitives"]
            if not isinstance(rows, list) or not rows:
                raise ValueError("GLB 프리미티브 누락")
            for row in rows:
                positions.add(_integer(row["attributes"]["POSITION"]))
            primitives += len(rows)
        vertices = sum(float_attribute_count(doc, index, used, "POSITION") for index in positions)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("GLB 메시 또는 POSITION 참조 오류") from exc
    return doc, binary, total, dict(bytes=total, vertices=vertices, primitives=primitives)


def measure(path: Path) -> dict:
    """Count each referenced POSITION accessor once, independent of mesh instances."""
    return measured_document(path)[-1]
