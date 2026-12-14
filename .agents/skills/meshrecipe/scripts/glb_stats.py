"""Storage metrics for uncompressed, static Blender GLBs, without loading the BIN payload."""
import json
from pathlib import Path
import struct


def _integer(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError("GLB 정수 필드 오류")
    return value


def _position_count(doc, index, size):
    accessor = doc["accessors"][index]
    count = _integer(accessor["count"], 1)
    if accessor["type"] != "VEC3" or accessor["componentType"] != 5126 or "sparse" in accessor:
        raise ValueError("GLB POSITION 형식 오류")
    view = doc["bufferViews"][_integer(accessor["bufferView"])]
    offset = _integer(view.get("byteOffset", 0))
    length = _integer(view["byteLength"], 1)
    start = _integer(accessor.get("byteOffset", 0))
    stride = _integer(view.get("byteStride", 12), 12)
    if (_integer(view["buffer"]) != 0 or offset + length > size or offset % 4 or start % 4
            or stride > 252 or stride % 4 or start + (count - 1) * stride + 12 > length):
        raise ValueError("GLB POSITION 범위 오류")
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


def measure(path: Path) -> dict:
    """Count each referenced POSITION accessor once, independent of mesh instances."""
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
        vertices = sum(_position_count(doc, index, used) for index in positions)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("GLB 메시 또는 POSITION 참조 오류") from exc
    return dict(bytes=total, vertices=vertices, primitives=primitives)
