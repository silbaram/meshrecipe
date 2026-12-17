"""Read retained PNGs and compare optimization modes; standard library only."""
import json
import pathlib
import struct
import sys
import zlib

def scanlines(path, size=(1920, 1080)):
    """Verify the native runner's non-interlaced RGB/RGBA PNG before using it."""
    data = path.read_bytes()
    def check(ok):
        if not ok:
            raise ValueError(f"Invalid or incomplete PNG ({size[0]}x{size[1]}): {path}")
    check(data[:8] == b'\x89PNG\r\n\x1a\n')
    offset = 8
    compressed = bytearray()
    channels = 0
    while True:
        check(offset + 12 <= len(data))
        length, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + length
        check(end + 4 <= len(data))
        check(zlib.crc32(data[offset+4:end]) == struct.unpack_from(">I", data, end)[0])
        payload = data[offset+8:end]
        if kind == b'IHDR':
            check(offset == 8 and length == 13)
            width, height, depth, color, codec, filters, interlace = struct.unpack(">IIBBBBB", payload)
            check((width, height) == size and depth == 8 and color in (2, 6)
                  and not (codec or filters or interlace))
            channels = 4 if color == 6 else 3
        elif kind == b'IDAT':
            check(channels)
            compressed.extend(payload)
        elif kind == b'IEND':
            check(not length and end + 4 == len(data) and compressed)
            break
        else:
            check(channels)
        offset = end + 4
    row_size = width * channels + 1
    expected = row_size * height
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(compressed, expected + 1)
    except zlib.error as exc:
        raise ValueError(f"Corrupt PNG data: {path}") from exc
    check(len(raw) == expected and stream.eof and not stream.unused_data and max(raw[::row_size]) <= 4)
    return width, height, channels, raw


def png(path):
    width, height, channels, raw = scanlines(path)
    stride = width * channels
    pixels = bytearray()
    previous = bytearray(stride)
    offset = 0
    for y in range(height):
        mode=raw[offset];row=bytearray(raw[offset+1:offset+1+stride]);offset+=stride+1
        if mode==1:
            for i in range(channels,stride):row[i]=(row[i]+row[i-channels])&255
        elif mode==2:row=bytearray((a+b)&255 for a,b in zip(row,previous))
        elif mode in (3,4):
            for i in range(stride):
                left=row[i-channels] if i>=channels else 0;up=previous[i];corner=previous[i-channels] if i>=channels else 0
                if mode==3:value=(left+up)//2
                else:
                    p=left+up-corner;pa,pb,pc=abs(p-left),abs(p-up),abs(p-corner);value=left if pa<=pb and pa<=pc else up if pb<=pc else corner
                row[i]=(row[i]+value)&255
        elif mode!=0:raise ValueError('Unknown PNG filter')
        pixels.extend(row);previous=row
    return width,height,channels,pixels

def rgb(path, allow_flat=False):
    _, _, channels, pixels = png(path)
    colors = tuple(pixels[i::channels] for i in range(3))
    if not allow_flat and not any(max(channel) > min(channel) for channel in colors):
        raise ValueError(f"Flat capture: {path}")
    return colors


def changed(a, b):
    if a == b:
        return 0
    return sum(1 for r,g,b1,x,y,b2 in zip(*a,*b)
               if abs(r-x)>20 or abs(g-y)>20 or abs(b1-b2)>20)


def check_poses(folder, has_pivots):
    background = rgb(folder/"physics_background.png", allow_flat=True)
    count = 1920*1080
    rest = None
    motion = 0
    for stage in range(3):
        path = folder/f"physics_pose_{stage}.png"
        colors = rgb(path)
        if changed(colors, background) <= count//1000:
            raise ValueError(f"Missing object in {path}")
        if stage == 0:
            rest = colors
        elif stage == 1:
            motion = changed(colors, rest)
            if has_pivots and motion <= count//10000:
                raise ValueError(f"Missing pivot movement in {path}")
        else:
            delta = changed(colors, rest)
            if delta > count//100 or (has_pivots and delta*4 >= motion):
                raise ValueError(f"Pose did not return to rest in {path}")


def compare(a, b):
    first = rgb(a)
    second = first if a.read_bytes() == b.read_bytes() else rgb(b)
    total = changed_count = max_delta = 0
    if first != second:
        for r,g,b1,x,y,b2 in zip(*first,*second):
            dr, dg, db = abs(r-x), abs(g-y), abs(b1-b2)
            total += dr+dg+db
            delta = max(dr,dg,db)
            max_delta = max(max_delta,delta)
            if delta > 12:
                changed_count += 1
    count = 1920*1080
    mae = total/(count*765)
    fraction = changed_count/count
    return dict(resolution=[1920,1080], rgb_mae=mae, changed_fraction_gt12=fraction,
                max_channel_delta=max_delta, passed=mae<=.005 and fraction<=.01)


def pairs(directory, engine):
    results = []
    for copies in (1,100):
        for base,optimized in [('base','instanced'),('lod','combined')]:
            a,b = directory/f'{base}_{copies}.png',directory/f'{optimized}_{copies}.png'
            row = dict(copies=copies, reference=a.name, optimized=b.name, **compare(a,b))
            results.append(row)
            print(json.dumps({'engine':engine,**row}),flush=True)
    return dict(passed=all(r['passed'] for r in results),
                method='Same-camera same-LOD optimization pairs; full-frame normalized RGB MAE <= .005 '
                       'and <= 1% of pixels differ by >12/255 on any color channel. Screenshots are outside timed samples.',
                results=results)


def main():
    if len(sys.argv)<2:
        raise SystemExit('Pass one or more run directories, each containing results.json')
    for arg in sys.argv[1:]:
        directory = pathlib.Path(arg).resolve()
        engine = json.loads((directory/'results.json').read_text(encoding='utf-8-sig')).get('engine','Godot')
        report = pairs(directory,engine)
        (directory/'optimization-quality.json').write_text(json.dumps(report,indent=2),encoding='utf-8')

if __name__=='__main__':main()
