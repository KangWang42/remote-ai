"""Generate the pixel cat launcher, tray icons and embedded page icons from two sprite grids."""
import argparse
import io
import math
import struct
from itertools import groupby
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
COLORS = {
    '.': '#FFEDBF', '#': '#351731', 'o': '#FF894B', 'w': '#FFFAED',
    'p': '#FF9B8D', 't': '#47BBA9', 's': '#073F48', 'y': '#FFC531',
}
CAT = """
................................
................................
................................
........###..........###........
.......#ooo#........#ooo#.......
......#ooooo#......#ooooo#......
......#ooooow######wooooo#......
......#ooowwwwwwwwwwwwooo#......
......#oowwwwwwwwwwwwwwoo#......
......#wwwwwwwwwwwwwwwwww#......
.....#wwwww##wwwwww##wwwww#.....
....###wwww##wwwwww##wwww###....
.....#wwppw##w#ww#w##wppww#.....
....###wppwwwww##wwwwwppw###....
.....#wwwwwwwwwwwwwwwwwwww####..
......##w###wwwwwwww###w##ttt#..
.......##www########www##ttt#...
.......#wwwww#tttt#wwwww#t##....
......##wwwww######wwwww##......
.....#tt#www#tttttt#www#tt#.....
.....#ttt###tttttttt###ttt#.....
.....#ttsssssssssssssssstt#.....
.....#tssssyysssssssssssst#.....
.....#tsssssyyssssssssssst#.....
.....#tssssssyysssssssssst#.....
.....#tsssssyyssssssssssst#.....
.....#tssssyyssswwwwwsssst#.....
.....#ttsssssssssssssssstt#.....
......##tttttttttttttttt##......
........################........
................................
................................
""".split()

# Tray and browser tab sizes need wider strokes and fewer details.
SMALL = """
................
...##......##...
..#oo######oo#..
..#owwwwwwwwo#..
..#ww#wwww#ww#..
.##ww#w##w#ww##.
..#wpwwwwwwpw#..
...##########...
..#twttttttwt#..
.#tsssssssssst#.
.#tssyysssssst#.
.#tsssyyssssst#.
.#tssyysswwsst#.
.#tttttttttttt#.
..############..
................
""".split()


def render_icon(size, tile=True):
    grid = SMALL if size <= 24 else CAT
    n = len(grid)
    image = Image.new('RGBA', (n, n))
    draw = ImageDraw.Draw(image)
    for y, row in enumerate(grid):
        assert len(row) == n, (y, row)
        for x, key in enumerate(row):
            # Cut the Windows tile corners in whole pixels. Apple applies its own mask.
            if tile and min(x, n-1-x) + min(y, n-1-y) < n // 8:
                continue
            draw.point((x, y), fill=COLORS[key])
    return image.resize((size, size), Image.Resampling.NEAREST)


def paths(grid):
    runs = {}
    for y, row in enumerate(grid):
        x = 0
        for key, group in groupby(row):
            width = len(list(group))
            if key != '.':
                runs.setdefault(key, []).append(f'M{x},{y}h{width}v1h-{width}z')
            x += width
    return {key: ''.join(parts) for key, parts in runs.items()}


def build_web_favicon(path):
    lines = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" shape-rendering="crispEdges">',
             '  <title>Remote AI pixel cat and terminal prompt</title>',
             f'  <path fill="{COLORS["."]}" d="M2 0h12v1h1v1h1v12h-1v1h-1v1H2v-1H1v-1H0V2h1V1h1Z"/>']
    for key, data in paths(SMALL).items():
        lines.append(f'  <path fill="{COLORS[key]}" d="{data}"/>')
    path.write_text('\n'.join(lines + ['</svg>', '']), encoding='utf-8', newline='\n')


# The adaptive launcher crops the central 72dp of a 108dp canvas.
SCALE = 2
INSET = (108 - len(CAT) * SCALE) // 2


def build_android_drawables(res):
    def write(layer, shapes):
        lines = ['<?xml version="1.0" encoding="utf-8"?>',
                 '<vector xmlns:android="http://schemas.android.com/apk/res/android"',
                 '    android:width="108dp" android:height="108dp" android:viewportWidth="108" android:viewportHeight="108">']
        if layer != 'background':
            lines.append(f'  <group android:scaleX="{SCALE}" android:scaleY="{SCALE}" android:translateX="{INSET}" android:translateY="{INSET}">')
        for color, data in shapes:
            lines.append(f'    <path android:fillColor="#FF{color[1:]}" android:pathData="{data}"/>')
        if layer != 'background':
            lines.append('  </group>')
        path = res / 'drawable' / f'ic_launcher_{layer}.xml'
        path.write_text('\n'.join(lines + ['</vector>', '']), encoding='utf-8', newline='\n')

    art = paths(CAT)
    write('background', [(COLORS['.'], 'M0,0h108v108h-108z')])
    write('foreground', [(COLORS[key], data) for key, data in art.items()])
    # Leave the prompt transparent so Android's tinted screen has legible cutouts.
    write('monochrome', [('#FFFFFF', art['#'] + art['s'])])


def _render_android_full_108(size):
    image = Image.new('RGBA', (size, size), COLORS['.'])
    unit = size // 108
    image.paste(render_icon(len(CAT) * SCALE * unit, tile=False), (INSET * unit, INSET * unit))
    return image


def _encode_ico_dib(img):
    """Encode an RGBA Pillow image as a 32-bit BGRA ICO DIB (BITMAPINFOHEADER + XOR + AND mask)."""
    img = img.convert("RGBA")
    w, h = img.size
    header = struct.pack(
        "<IiiHHIIiiII",
        40,
        w,
        h * 2,
        1,
        32,
        0,
        w * h * 4,
        0, 0, 0, 0,
    )
    px = img.load()
    xor_rows = bytearray()
    and_stride = ((w + 31) // 32) * 4
    and_rows = bytearray()
    for y in range(h - 1, -1, -1):
        row_and = bytearray(and_stride)
        for x in range(w):
            r, g, b, a = px[x, y]
            xor_rows.extend((b, g, r, a))
            if a == 0:
                row_and[x // 8] |= 1 << (7 - (x % 8))
        and_rows.extend(row_and)
    return header + bytes(xor_rows) + bytes(and_rows)


def _encode_png(img):
    buf = io.BytesIO()
    img.convert("RGBA").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def build_ico(path):
    """Build multi-size Windows ICO: 32-bit DIB for <=64px (.NET/Win32 safe) + PNG for 128/256px."""
    entries = []
    for size in ICO_SIZES:
        img = render_icon(size)
        data = _encode_png(img) if size >= 128 else _encode_ico_dib(img)
        entries.append((size, data))

    count = len(entries)
    out = bytearray(struct.pack("<HHH", 0, 1, count))
    offset = 6 + count * 16
    for size, data in entries:
        dim = 0 if size >= 256 else size
        out.extend(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    for _, data in entries:
        out.extend(data)
    path.write_bytes(bytes(out))


def _extract_ico_frames(ico_path):
    """Read back the actual frames stored inside the ICO file."""
    raw = ico_path.read_bytes()
    _, _, count = struct.unpack_from("<HHH", raw)
    frames = {}
    for i in range(count):
        w, h, _, _, _, bpp, sz, off = struct.unpack_from("<BBBBHHII", raw, 6 + i * 16)
        size = w or 256
        chunk = raw[off:off + sz]
        if chunk[:4] == b"\x89PNG":
            frames[size] = Image.open(io.BytesIO(chunk)).convert("RGBA")
        else:
            header_sz, bw, bh, _, bit_cnt = struct.unpack_from("<IiiHH", chunk)
            assert bit_cnt == 32 and bw == size and bh == size * 2
            img = Image.new("RGBA", (size, size))
            px = img.load()
            pos = header_sz
            for y in range(size - 1, -1, -1):
                for x in range(size):
                    b, g, r, a = chunk[pos:pos + 4]
                    px[x, y] = (r, g, b, a)
                    pos += 4
            frames[size] = img
    return frames


def _shape_mask(size, kind):
    ss = 4
    w = size * ss
    mask = Image.new("L", (w, w), 0)
    draw = ImageDraw.Draw(mask)
    if kind == "circle":
        draw.ellipse([0, 0, w - 1, w - 1], fill=255)
    elif kind == "rounded":
        draw.rounded_rectangle([0, 0, w - 1, w - 1], radius=w * 0.225, fill=255)
    elif kind == "squircle":
        pts = []
        half = w / 2.0
        for i in range(180):
            ang = 2 * math.pi * i / 180
            ca, sa = math.cos(ang), math.sin(ang)
            x = half + (half - 1) * math.copysign(abs(ca) ** 0.55, ca)
            y = half + (half - 1) * math.copysign(abs(sa) ** 0.55, sa)
            pts.append((x, y))
        draw.polygon(pts, fill=255)
    elif kind == "teardrop":
        # Standard Android teardrop: circle with bottom-right quadrant extended to a rounded corner
        draw.ellipse([0, 0, w - 1, w - 1], fill=255)
        draw.pieslice([0, 0, w - 1, w - 1], 0, 90, fill=255)
        draw.rectangle([w // 2, w // 2, w - 1, w - 1], fill=255)
        # Round only the outer bottom-right corner cleanly
        cr = int(round(w * 0.16))
        corner = Image.new("L", (w, w), 255)
        cdraw = ImageDraw.Draw(corner)
        cdraw.rectangle([w - cr, w - cr, w - 1, w - 1], fill=0)
        cdraw.pieslice([w - 2 * cr, w - 2 * cr, w - 1, w - 1], 0, 90, fill=255)
        mask = ImageChops.darker(mask, corner)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def build_previews(out_dir, ico_path):
    """Generate Android crop preview sheet and Windows 16/32px pixel preview sheet."""
    out_dir.mkdir(parents=True, exist_ok=True)

    full = _render_android_full_108(432)
    visible = full.crop((72, 72, 360, 360))

    sheet = Image.new("RGBA", (1120, 620), (244, 246, 250, 255))
    draw = ImageDraw.Draw(sheet)
    draw.rectangle([0, 330, 1120, 620], fill=(22, 25, 34, 255))

    keyline = full.resize((216, 216), Image.Resampling.LANCZOS)
    kdraw = ImageDraw.Draw(keyline)
    kdraw.rectangle([36, 36, 180, 180], outline=(147, 197, 253, 210), width=2)
    kdraw.ellipse([42, 42, 174, 174], outline=(52, 211, 153, 230), width=2)
    sheet.alpha_composite(keyline, (36, 56))
    draw.text((36, 24), "108dp Adaptive Canvas (Blue=72dp, Green=66dp Safe)", fill=(30, 41, 59, 255))

    shapes = [("Circle", "circle"), ("Squircle", "squircle"), ("Rounded", "rounded"), ("Teardrop", "teardrop")]
    for idx, (label, kind) in enumerate(shapes):
        x = 300 + idx * 196
        icon160 = visible.resize((160, 160), Image.Resampling.LANCZOS)
        mask160 = _shape_mask(160, kind)
        cropped = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
        cropped.paste(icon160, (0, 0), mask160)
        sheet.alpha_composite(cropped, (x, 76))
        draw.text((x + 48, 46), label, fill=(30, 41, 59, 255))
        sheet.alpha_composite(cropped, (x, 388))
        draw.text((x + 48, 358), label, fill=(226, 232, 240, 255))

    draw.text((36, 358), "Home Screen 60px Preview", fill=(226, 232, 240, 255))
    for idx, (_, kind) in enumerate(shapes):
        small60 = visible.resize((60, 60), Image.Resampling.LANCZOS)
        m60 = _shape_mask(60, kind)
        c60 = Image.new("RGBA", (60, 60), (0, 0, 0, 0))
        c60.paste(small60, (0, 0), m60)
        sheet.alpha_composite(c60, (36 + (idx % 2) * 86, 404 + (idx // 2) * 86))

    android_preview = out_dir / "android-crop-preview.png"
    sheet.save(android_preview)

    frames = _extract_ico_frames(ico_path)
    win = Image.new("RGBA", (1120, 560), (243, 245, 249, 255))
    wdraw = ImageDraw.Draw(win)
    wdraw.rectangle([0, 290, 1120, 560], fill=(24, 27, 34, 255))
    wdraw.text((32, 20), "Windows ICO Actual Extracted Frames (Light & Dark Surfaces)", fill=(30, 41, 59, 255))

    sizes_1x = (16, 20, 24, 32, 48, 64)
    cx = 36
    for s in sizes_1x:
        im = frames[s]
        win.alpha_composite(im, (cx, 120 - s // 2))
        wdraw.text((cx, 168), f"{s}px", fill=(51, 65, 85, 255))
        win.alpha_composite(im, (cx, 410 - s // 2))
        wdraw.text((cx, 458), f"{s}px", fill=(203, 213, 225, 255))
        cx += max(s, 36) + 26

    z16 = frames[16].resize((160, 160), Image.Resampling.NEAREST)
    z32 = frames[32].resize((160, 160), Image.Resampling.NEAREST)
    z256 = frames[256].resize((160, 160), Image.Resampling.LANCZOS)

    for bx, label, img in ((520, "16x16 (10x Nearest)", z16), (720, "32x32 (5x Nearest)", z32), (920, "256x256 Master", z256)):
        wdraw.text((bx, 48), label, fill=(30, 41, 59, 255))
        win.alpha_composite(img, (bx, 76))
        wdraw.text((bx, 318), label, fill=(226, 232, 240, 255))
        win.alpha_composite(img, (bx, 346))

    frames[16].save(out_dir / "windows-16px.png")
    frames[32].save(out_dir / "windows-32px.png")
    windows_preview = out_dir / "windows-16-32-preview.png"
    win.save(windows_preview)
    return android_preview, windows_preview


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", type=Path, default=None, help="Write Android crop and Windows 16/32px preview PNGs to this folder")
    args = parser.parse_args()

    ico_path = ROOT / "agent-windows" / "remote-ai.ico"
    build_ico(ico_path)
    build_web_favicon(ROOT / "web" / "favicon.svg")
    build_android_drawables(ROOT / "android" / "res")
    ios = ROOT / "ios/Resources/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png"
    render_icon(1024, tile=False).convert("RGB").save(ios)
    render_icon(180, tile=False).convert("RGB").save(ROOT / "web/apple-touch-icon.png")
    print("Generated Windows, Android, iOS and embedded page icons.")

    if args.preview:
        a_prev, w_prev = build_previews(args.preview, ico_path)
        print(f"Previews saved: {a_prev}, {w_prev}")


if __name__ == "__main__":
    main()
