"""Compare prepared orthographic masks with two fixed-frame Blender reviews.

Supply one or more front.png, left.png, right.png, back.png masks. Use opaque
white on black (binary), or cutouts with transparent background (alpha >= 128).
Leave a clear border. Only 8-bit non-interlaced gray, gray+alpha, RGB, RGBA PNGs.
Render both reviews with review.py --alpha and the same frame.json.
Optional landmarks are centers of named mesh groups in each mask's own pixels.
"""
import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import struct
import zlib


VIEWS = {"front": [0, -1, 0], "left": [1, 0, 0], "right": [-1, 0, 0], "back": [0, 1, 0]}
THRESHOLD = bytes([0] * 128 + [1] * 128)
# Reports show 0.01 percentage points. Smaller losses are pixel sampling noise.
MIN_LOSS = 1e-4


def _png_data(path, alpha_only):
    """Validate and inflate once, before deciding which channels to reconstruct."""
    if path.stat().st_size > 300 * 1024**2:
        raise ValueError(f"PNG exceeds 300 MiB: {path}")
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[8:16] != b"\0\0\0\rIHDR":
        raise ValueError(f"Missing PNG header: {path}")
    pos = 8
    compressed = bytearray()
    while pos + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + length
        if end + 4 > len(data) or zlib.crc32(data[pos+4:end]) != int.from_bytes(data[end:end+4], "big"):
            raise ValueError(f"Truncated PNG or invalid CRC: {path}")
        if kind == b"IHDR" and pos == 8:
            w, h, depth, mode, method, filtering, interlace = struct.unpack_from(">IIBBBBB", data, pos+8)
            channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(mode)
            if not (1 <= w <= 8192 and 1 <= h <= 8192 and channels and depth == 8
                    and method == filtering == interlace == 0):
                raise ValueError(f"Expected non-interlaced 8-bit gray, gray+A, RGB or RGBA, up to 8192 px: {path}")
            if alpha_only and mode != 6:
                raise ValueError(f"Re-render both reviews with review.py --alpha: {path}")
        elif kind == b"IDAT":
            compressed.extend(data[pos+8:end])
        elif kind == b"IEND" and not length and end + 4 == len(data):
            break
        elif kind in (b"tRNS", b"acTL") or kind[:1].isupper() and kind != b"PLTE":
            raise ValueError(f"Unsupported PNG chunk {kind!r}: {path}")
        pos = end + 4
    else:
        raise ValueError(f"Missing PNG end: {path}")
    del data
    stride = 1 + w * channels
    decoder = zlib.decompressobj()
    raw = decoder.decompress(compressed, stride * h + 1)
    if not decoder.eof or decoder.unused_data or len(raw) != stride * h:
        raise ValueError(f"Invalid PNG data length: {path}")
    if max(raw[::stride]) > 4:
        raise ValueError(f"Invalid PNG filter: {path}")
    return w, h, channels, raw


def _unfilter(raw, w, channels, alpha_only=False):
    # PNG filters operate independently per channel. Alpha needs no RGB decoding.
    stride = 1 + w * channels
    step = 1 if alpha_only else channels
    previous = bytearray(w * step)
    pixels = bytearray()
    for pos in range(0, len(raw), stride):
        kind = raw[pos]
        row = bytearray(raw[pos+channels:pos+stride:channels] if alpha_only else raw[pos+1:pos+stride])
        # For an all-zero Paeth residual, left equals upper-left by induction,
        # so every predictor is the byte above, exactly as for the Up filter.
        if kind in (2, 4) and row.count(0) == len(row):
            row = previous
        elif kind:
            for x, value in enumerate(row):
                a = row[x-step] if x >= step else 0
                b = previous[x]
                if kind == 1:
                    prediction = a
                elif kind == 2:
                    prediction = b
                elif kind == 3:
                    prediction = (a + b) // 2
                else:  # Paeth
                    c = previous[x-step] if x >= step else 0
                    if a == c:
                        prediction = b
                    else:
                        da, db, dc = abs(b-c), abs(a-c), abs(a+b-2*c)
                        prediction = a if da <= db and da <= dc else b if db <= dc else c
                row[x] = (value + prediction) & 255
        pixels.extend(row)
        previous = row
    return pixels


def png(path, alpha_only=False):
    """Decode the supported PNG subset, including the five row filters."""
    w, h, channels, raw = _png_data(path, alpha_only)
    return w, h, 1 if alpha_only else channels, _unfilter(raw, w, channels, alpha_only)


@dataclass
class Mask:
    w: int
    h: int
    pixels: bytearray
    box: tuple[int, int, int, int]  # left, top, exclusive right, exclusive bottom


def legacy_mask(pixels, w, path):
    """Only for the original Workbench AgX studio background with light dither."""
    border = pixels[:3*w] + pixels[-3*w:]
    for i in range(3*w, len(pixels)-3*w, 3*w):
        border.extend(pixels[i:i+3])
        border.extend(pixels[i+3*w-3:i+3*w])
    # Combine channel-wise comparisons, one bit per byte. No color segmentation
    # is reliable when the material matches the background.
    def outside(data, tolerance):
        bits = 0
        for i, bg in enumerate((67, 76, 85)):
            lookup = bytes(int(abs(c - bg) > tolerance) for c in range(256))
            bits |= int.from_bytes(data[i::3].translate(lookup), "big")
        return bits
    if outside(border, 3):
        raise ValueError(f"Unexpected RGB background or clipped model, re-render with --alpha: {path}")
    foreground = outside(pixels, 6)
    uncertain = outside(pixels, 3).bit_count() - foreground.bit_count()
    if uncertain > foreground.bit_count() * 0.05:
        raise ValueError(f"Ambiguous RGB segmentation, re-render with --alpha: {path}")
    return bytearray(foreground.to_bytes(len(pixels)//3, "big"))


def load_mask(path, mode="reference"):
    w, h, n, raw = _png_data(path, mode == "alpha")
    if mode == "legacy" and n != 3:
        raise ValueError(f"--legacy-rgb expects RGB review images: {path}")
    bits = None
    if n in (2, 4):
        alpha = _unfilter(raw, w, n, alpha_only=True)
        if mode == "alpha" or alpha.count(255) < len(alpha):
            bits = alpha.translate(THRESHOLD)
        del alpha
    if mode == "legacy":
        bits = legacy_mask(_unfilter(raw, w, n), w, path)
    elif bits is None:
        # Fully opaque references still have to be strictly black and white.
        pixels = _unfilter(raw, w, n)
        gray = pixels[::n]
        if gray.strip(b"\0\xff") or (n >= 3 and not gray == pixels[1::n] == pixels[2::n]):
            raise ValueError(f"Use white (255) on black (0), or a transparent cutout: {path}")
        bits = gray.translate(THRESHOLD)
    if 1 not in bits:
        raise ValueError(f"Empty silhouette: {path}")
    left, top, right, bottom = w, bits.index(1)//w, 0, bits.rindex(1)//w + 1
    for y in range(top, bottom):
        row = bits[y*w:(y+1)*w]
        if 1 in row:
            left, right = min(left, row.index(1)), max(right, row.rindex(1) + 1)
    if not left or not top or right == w or bottom == h:
        raise ValueError(f"Silhouette touches image edge. Provide a clear border: {path}")
    return Mask(w, h, bits, (left, top, right, bottom))


def align(reference, base):
    """Place reference pixel centers on the base grid, preserving aspect ratio."""
    x, y, r, b = reference.box
    X, Y, R, B = base.box
    scale = max(R-X, B-Y) / max(r-x, b-y)
    dx, dy = (X+R - (x+r)*scale)/2, (Y+B - (y+b)*scale)/2
    alignment = dict(scale=scale, offset_px=[dx, dy], reference_box=reference.box, base_box=base.box)
    if scale == 1 and dx == dy == 0 and (reference.w, reference.h) == (base.w, base.h):
        return reference.pixels.copy(), alignment
    if min(x*scale+dx, y*scale+dy, base.w-r*scale-dx, base.h-b*scale-dy) < -1e-7:
        raise ValueError("Aligned mask would be clipped. Re-render both models with more padding.")
    xs = [math.floor((i+0.5-dx)/scale) for i in range(base.w)]
    xs = [i if x <= i < r else 0 for i in xs]  # column zero is always background
    target = bytearray()
    for j in range(base.h):
        src_y = math.floor((j+0.5-dy)/scale)
        if y <= src_y < b:
            row = reference.pixels[src_y*reference.w:(src_y+1)*reference.w]
            target.extend(map(row.__getitem__, xs))
        else:
            target.extend(bytes(base.w))
    if 1 not in target:
        raise ValueError("Mask vanished at review resolution. Increase review size.")
    return target, alignment


def iou(target, model):
    intersection = (int.from_bytes(target, "big") & int.from_bytes(model.pixels, "big")).bit_count()
    union = target.count(1) + model.pixels.count(1) - intersection
    return intersection / union


def scores(a, b):
    return dict(base_iou=a, refined_iou=b, delta=b-a)


def _vector(value, size):
    return (isinstance(value, list) and len(value) == size
            and all(type(x) in (int, float) and math.isfinite(x) for x in value))


def load_landmarks(path, views):
    """Validate only the explicitly supplied annotations. Each view has its own names."""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate key in landmarks JSON")
        return obj

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(data, dict) or not data or not data.keys() <= set(views):
        raise ValueError("Expected landmarks for one or more views with reference masks")
    for view, items in data.items():
        if not isinstance(items, list) or not items:
            raise ValueError(f"{view}: expected a nonempty list of landmarks")
        names = set()
        for item in items:
            if not isinstance(item, dict) or item.keys() != {"name", "nodes", "point"}:
                raise ValueError(f"{view}: each landmark needs name, nodes and point")
            name, nodes = item["name"], item["nodes"]
            if not isinstance(name, str) or not name.strip() or name in names:
                raise ValueError(f"{view}: empty or duplicate landmark name")
            names.add(name)
            if not (isinstance(nodes, list) and nodes and all(isinstance(n, str) and n.strip() for n in nodes)
                    and len(set(nodes)) == len(nodes) and _vector(item["point"], 2)):
                raise ValueError(f"{view}: {name}: expected unique mesh names and a finite [x, y] point")
    return data


def _mesh_bounds(folder, frame):
    audit = json.loads((folder / "audit.json").read_text(encoding="utf-8-sig"))
    try:
        meshes = audit["source"]["meshes"]
        if audit["frame"] != frame or not isinstance(meshes, list):
            raise ValueError(f"Expected a matching review audit in {folder}")
        boxes = {}
        for mesh in meshes:
            name, box = mesh["name"], mesh["bounds"]
            if (not isinstance(name, str) or name in boxes or not _vector(box["min"], 3)
                    or not _vector(box["max"], 3) or any(a > b for a, b in zip(box["min"], box["max"]))):
                raise ValueError(f"Invalid or ambiguous mesh bounds in {folder}")
            boxes[name] = box
        return boxes
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Invalid mesh audit in {folder}") from exc


def _project(boxes, nodes, view, frame, alignment):
    missing = set(nodes) - boxes.keys()
    if missing:
        raise ValueError(f"{view}: missing landmark meshes {sorted(missing)}")
    # World-space center of the union of the boxes, relative to the fixed camera.
    x, y, z = [(min(boxes[n]["min"][i] for n in nodes) + max(boxes[n]["max"][i] for n in nodes))
               * 0.5 - frame["center"][i] for i in range(3)]
    vx, vy, _ = VIEWS[view]
    # Invert the same mask-to-render transform for both models. Image Y points down.
    projected = [(frame["size"] * (0.5 + d / frame["ortho_scale"]) - offset) / alignment["scale"]
                 for d, offset in zip((vx * y - vy * x, -z), alignment["offset_px"])]
    if not _vector(projected, 2):
        raise ValueError(f"{view}: nonfinite landmark projection")
    return projected


def _landmark_report(data, frame, rows, sizes, base, refined):
    models = [_mesh_bounds(folder, frame) for folder in (base, refined)]
    points = []
    for view, items in data.items():
        for item in items:
            point = item["point"]
            if any(not 0 <= p < n for p, n in zip(point, sizes[view])):
                raise ValueError(f"{view}: {item['name']}: point outside the mask")
            a, b = [_project(boxes, item["nodes"], view, frame, rows[view]["alignment"]) for boxes in models]
            start, end = math.dist(a, point), math.dist(b, point)
            points.append(dict(view=view, name=item["name"], point=point, base_px=a, refined_px=b,
                               base_error_px=start, refined_error_px=end, delta_px=end-start))
    report = dict(count=len(points), points=points)
    for stage in ("base", "refined"):
        errors = [p[f"{stage}_error_px"] for p in points]
        report[f"{stage}_mean_px"] = sum(errors) / len(errors)
        report[f"{stage}_max_px"] = max(errors)
    return report


def compare(masks, base, refined, legacy_rgb=False, landmarks=None):
    views = [v for v in VIEWS if (masks / f"{v}.png").is_file()]
    if not views:
        raise ValueError("Supply at least one prepared front.png, left.png, right.png or back.png")
    frames = [json.loads((d / "frame.json").read_text(encoding="utf-8-sig")) for d in (base, refined)]
    frame = frames[0]
    if frame != frames[1]:
        raise ValueError("Different frame.json files. Render refined with the base --frame.")
    if not (isinstance(frame, dict) and isinstance(frame.get("size"), int)
            and isinstance(frame.get("center"), list) and len(frame["center"]) == 3
            and all(isinstance(x, (float, int)) and math.isfinite(x)
                    for x in [*frame["center"], frame.get("ortho_scale")])
            and frame["ortho_scale"] > 0 and isinstance(frame.get("views"), dict)
            and all(frame["views"].get(v) == VIEWS[v] for v in views)):
        raise ValueError("Expected review.py orthographic frame.json")
    mode = "legacy" if legacy_rgb else "alpha"
    annotations = load_landmarks(landmarks, views) if landmarks is not None else None
    rows, warnings, sizes = {}, [], {}
    if legacy_rgb:
        warnings.append("Approximate RGB segmentation. Background-colored parts may be lost. Prefer --alpha.")
    if len(views) < len(VIEWS):
        warnings.append("Unscored views: " + ", ".join(v for v in VIEWS if v not in views))
    for view in views:
        ref = load_mask(masks / f"{view}.png")
        sizes[view] = ref.w, ref.h
        a, b = [load_mask(d / f"{view}.png", mode) for d in (base, refined)]
        if not a.w == a.h == b.w == b.h == frame["size"]:
            raise ValueError(f"{view}: render dimensions do not match frame.json")
        target, alignment = align(ref, a)
        row = scores(iou(target, a), iou(target, b))
        rows[view] = dict(**row, alignment=alignment, refined_box=b.box)
        if row["delta"] <= -MIN_LOSS:
            warnings.append(f"{view}: silhouette IoU decreased ({row['delta']:+.8f})")
    a, b = [sum(row[k] for row in rows.values()) / len(rows) for k in ("base_iou", "refined_iou")]
    report = dict(**scores(a, b), views=rows, warnings=warnings, render_mode=mode,
                inputs={k: str(d.resolve()) for k, d in (("masks", masks), ("base", base), ("refined", refined))},
                method="Per view, center reference on base bounds and match longest side uniformly. "
                       "Nearest pixel centers. Reuse this mask on refined. Equal mean of scored views.",
                limitations=["Requires manually verified orthographic masks and matching pose and direction.",
                             "Per-view fitting removes absolute scale and position of the base.",
                             "Silhouette IoU does not measure depth, internal features or part contact. "
                             "Pixel sampling can cause small changes."])
    if annotations:
        report["landmarks"] = _landmark_report(annotations, frame, rows, sizes, base, refined)
        report["inputs"]["landmarks"] = str(landmarks.resolve())
        report["limitations"].append("Landmarks use mesh-group bounds centers in each mask's pixels. "
                                     "They ignore occlusion and depend on manual annotation.")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("masks", "base", "refined", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--legacy-rgb", action="store_true", help="Estimate original Workbench RGB masks")
    parser.add_argument("--landmarks", type=Path, help="Optional per-view reference centers in mask pixels")
    args = parser.parse_args()
    try:
        if args.out.suffix.lower() != ".json" or args.out.exists():
            raise ValueError("--out must name a new .json file")
        report = compare(args.masks, args.base, args.refined, args.legacy_rgb, args.landmarks)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
    except (ValueError, OSError, zlib.error) as exc:
        parser.error(str(exc))
    print(args.out.resolve())


if __name__ == "__main__":
    main()
