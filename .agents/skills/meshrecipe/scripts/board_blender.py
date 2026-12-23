# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Join a reference and aligned renders on a light background. Runs in background Blender for numpy."""
from pathlib import Path
import struct
import sys
import zlib

import numpy as np

BACKDROP = (206, 210, 216)
GAP = 10
# Workbench reviews are dark. This lift is for looking only and never changes the saved renders.
LIFT = 0.62
MISSING, EXTRA, SHARED = (224, 32, 32), (32, 80, 224), (150, 150, 150)


def load(path):
    import bpy
    image = bpy.data.images.load(str(path), check_existing=False)
    image.colorspace_settings.name = "Non-Color"
    w, h = image.size
    pixels = np.empty(w * h * 4, np.float32)
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    return pixels.reshape(h, w, 4)[::-1]


def flatten(pixels, lift=False):
    color = pixels[..., :3]
    if lift:
        # Scale all channels together, so orange stays orange.
        peak = np.maximum(color.max(axis=2, keepdims=True), 1e-4)
        color = color * peak ** (LIFT - 1)
    alpha = pixels[..., 3:]
    return color * alpha + np.array(BACKDROP, np.float32) / 255 * (1 - alpha)


def solid(pixels, mask=False):
    """A mask is a transparent cutout, or white on black when it has no transparency."""
    if mask and pixels[..., 3].min() > .999:
        return pixels[..., 0] >= .5
    return pixels[..., 3] >= .5


def box(bits):
    ys, xs = np.flatnonzero(bits.any(axis=1)), np.flatnonzero(bits.any(axis=0))
    if not len(xs):
        raise ValueError("빈 외곽입니다.")
    return xs[0], ys[0], xs[-1] + 1, ys[-1] + 1


def align(reference, model):
    """The same uniform fit as silhouette.align, returned as model = reference * scale + offset."""
    (x, y, r, b), (X, Y, R, B) = reference, model
    scale = max(R - X, B - Y) / max(r - x, b - y)
    return scale, (X + R - (x + r) * scale) / 2, (Y + B - (y + b) * scale) / 2


def sample(source, xs, ys):
    """Bilinear lookup at pixel centers. Points outside repeat the nearest edge."""
    h, w = source.shape[:2]
    x, y = np.clip(xs - .5, 0, w - 1), np.clip(ys - .5, 0, h - 1)
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    x1, y1 = np.minimum(x0 + 1, w - 1), np.minimum(y0 + 1, h - 1)
    fx, fy = (x - x0)[None, :, None], (y - y0)[:, None, None]
    top = source[y0][:, x0] * (1 - fx) + source[y0][:, x1] * fx
    return top * (1 - fy) + (source[y1][:, x0] * (1 - fx) + source[y1][:, x1] * fx) * fy


def panels(board, height, width):
    renders = [load(p) for p in board["renders"]]
    transparent = all(r[..., 3].min() < .5 for r in renders)
    reference = load(board["reference"]) if board.get("reference") else None
    mask = load(board["mask"]) if board.get("mask") and transparent else None
    if mask is not None and reference is not None and mask.shape != reference.shape:
        reference = None
    if mask is not None:
        bits = solid(mask, mask=True)
        region = box(bits)
        scale, dx, dy = align(region, box(solid(renders[0])))
    elif transparent and board.get("crop", True):
        boxes = [box(solid(r)) for r in renders]
        region = [f(b[i] for b in boxes) for i, f in enumerate((min, min, max, max))]
        scale, dx, dy = 1, 0, 0
    else:
        region, scale, dx, dy = (0, 0, *renders[0].shape[1::-1]), 1, 0, 0
    if mask is not None or board.get("crop", True) and transparent:
        margin = .03 * max(region[2] - region[0], region[3] - region[1])
        region = [region[0] - margin, region[1] - margin, region[2] + margin, region[3] + margin]
    left, top, right, bottom = region
    count = len(renders) + (reference is not None and mask is not None) + (mask is not None)
    zoom = min(height / (bottom - top), (width / count - GAP) / (right - left))
    w, h = round((right - left) * zoom), round((bottom - top) * zoom)
    xs, ys = left + (np.arange(w) + .5) / zoom, top + (np.arange(h) + .5) / zoom
    result = []
    if mask is not None and reference is not None:
        result.append(sample(flatten(reference), xs, ys))
    result.extend(sample(flatten(r, lift=True), xs * scale + dx, ys * scale + dy) for r in renders)
    if mask is not None:
        inside = ((xs >= 0) & (xs < bits.shape[1]))[None, :] & ((ys >= 0) & (ys < bits.shape[0]))[:, None]
        want = (sample(bits[..., None].astype(np.float32), xs, ys)[..., 0] >= .5) & inside
        have = sample(renders[-1][..., 3:], xs * scale + dx, ys * scale + dy)[..., 0] >= .5
        image = np.full((h, w, 3), 255, np.float32)
        for color, bits_ in ((SHARED, want & have), (MISSING, want & ~have), (EXTRA, have & ~want)):
            image[bits_] = color
        result.append(image / 255)
    return result


def write_png(path, image):
    h, w = image.shape[:2]
    data = np.rint(np.clip(image, 0, 1) * 255).astype(np.uint8)
    rows = np.concatenate([np.zeros((h, 1), np.uint8), data.reshape(h, w * 3)], axis=1).tobytes()

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    with path.open("xb") as stream:
        stream.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
                     chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def worker():
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from records import read
    plan = read(Path(sys.argv[sys.argv.index("--") + 1]))
    for board in plan["boards"]:
        images = panels(board, plan["height"], plan["width"])
        strip = np.ones((images[0].shape[0], GAP, 3), np.float32)
        joined = [part for image in images for part in (image, strip)][:-1]
        write_png(Path(board["out"]), np.concatenate(joined, axis=1))


if __name__ == "__main__":
    worker()
