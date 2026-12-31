"""Measure a page the user likes, keep the figures, and hold a page being built to them.

    python ui_reference.py lock  <folder> --page <url>                     a page that can be opened
    python ui_reference.py lock  <folder> --image 390=<png> --image 1440=<png>   pictures only
    python ui_reference.py check <folder> --page <url> --output <folder>   the page being built

`lock` writes reference.json and a picture for each width. From pictures only a palette can be read: what is left as
"?" is filled in by looking at the picture, and `check` refuses to run while any is left. `check` writes a picture
of both pages side by side for each width and report.json, and exits with 1 when a figure is off or missing.

A difference that is meant goes into "agreed" in reference.json: {"primary.fill": {"value": "#136c70", "why": "..."}}.
Passing says the figures agree. Whether the page looks right is still judged by looking at the pictures.
"""
import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools"))

WIDTHS = {"390": dict(width=390, height=844, deviceScaleFactor=1, mobile=True),
          "1440": dict(width=1440, height=900, deviceScaleFactor=1, mobile=False)}
CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe"

MEASURE = r"""
(() => {
  const pen = Object.assign(document.createElement('canvas'), {width: 1, height: 1}).getContext('2d', {willReadFrequently: true});
  const rgba = css => { pen.clearRect(0,0,1,1); pen.fillStyle = css; pen.fillRect(0,0,1,1); return [...pen.getImageData(0,0,1,1).data]; };
  const hex = css => '#' + rgba(css).slice(0,3).map(n => n.toString(16).padStart(2,'0')).join('');
  const solid = s => rgba(s.backgroundColor)[3] > 127;
  const px = v => Math.round((parseFloat(v) || 0) * 10) / 10;
  const far = (a, b) => { const x = rgba(a), y = rgba(b); return Math.hypot(x[0]-y[0], x[1]-y[1], x[2]-y[2]); };
  // Shadows without blur read as a printed edge, blurred ones as a glow: the two never pass for each other.
  const cast = s => {
    const parts = s.boxShadow === 'none' ? [] : s.boxShadow.split(/,(?![^(]*\))/).map(t => ({
      inset: /inset/.test(t), alpha: rgba(t.match(/[a-z-]+\([^)]*\)|#\w+/)?.[0] || '#000')[3],
      n: t.replace(/[a-z-]+\([^)]*\)/g, '').match(/-?[\d.]+px/g).map(parseFloat)}));
    const seen = parts.filter(p => p.alpha > 5);
    if (seen.some(p => !p.inset && p.n[2] <= 1 && p.n[1] >= 2)) return 'hard';
    return seen.some(p => !p.inset && p.n[2] > 1) ? 'soft' : 'none';
  };
  const all = [...document.body.querySelectorAll('*')].map(e => ({e, s: getComputedStyle(e), r: e.getBoundingClientRect()}))
    .filter(({s, r}) => s.visibility === 'visible' && +s.opacity > .05 && r.width > 0 && r.height > 0
      && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth);
  const behind = e => {
    for (let at = e.parentElement; at; at = at.parentElement) if (solid(getComputedStyle(at))) return getComputedStyle(at).backgroundColor;
    return '#fff';
  };
  const look = ({e, s, r}) => ({fill: hex(s.backgroundColor), edge: px(s.borderTopWidth) ? hex(s.borderTopColor) : null, edge_width: px(s.borderTopWidth),
    radius: Math.min(px(s.borderTopLeftRadius), Math.round(r.height / 2)), cast: cast(s)});
  const most = (list, weight) => {
    const sums = new Map();
    for (const item of list) { const key = JSON.stringify(look(item)); sums.set(key, (sums.get(key) || 0) + weight(item)); }
    const best = [...sums].sort((a, b) => b[1] - a[1])[0]?.[0];
    return best && list.find(item => JSON.stringify(look(item)) === best);
  };

  const press = 'button, a, summary, [role=button], input[type=submit]', type = 'input, textarea, select';
  const cards = all.filter(({e, s, r}) => solid(s) && (px(s.borderTopWidth) || s.boxShadow !== 'none') && !e.closest('[role=alert]')
    && r.width >= Math.min(240, innerWidth * .6) && r.height >= 56 && r.width * r.height < innerWidth * innerHeight * .7
    && !e.matches(press + ',' + type + ', nav, header, footer, aside'));
  const card = most(cards, ({r}) => r.width * r.height);
  const canvas = card ? behind(card.e) : (solid(getComputedStyle(document.body)) ? getComputedStyle(document.body).backgroundColor : behind(document.body));
  const keys = all.filter(({e, s, r}) => e.matches(press) && solid(s) && !e.disabled && r.width >= 32 && r.height >= 24 && far(s.backgroundColor, canvas) > 120);
  const key = keys.sort((a, b) => far(b.s.backgroundColor, canvas) - far(a.s.backgroundColor, canvas) || b.r.width * b.r.height - a.r.width * a.r.height)[0];
  const field = all.filter(({e, r}) => e.matches('input:not([type=checkbox]):not([type=radio]), textarea, select') && r.width > 60).map(item => {
    for (let at = item.e, step = 0; at && step < 3; at = at.parentElement, step++) {
      const s = getComputedStyle(at); if (px(s.borderTopWidth)) return {e: at, s, r: at.getBoundingClientRect()};
    }
  }).find(Boolean);

  const texts = all.map(({e, s}) => ({e, s, n: [...e.childNodes].filter(c => c.nodeType === 3).map(c => c.data.trim()).join('').length})).filter(t => t.n);
  const sizes = {}; for (const t of texts) sizes[px(t.s.fontSize)] = (sizes[px(t.s.fontSize)] || 0) + t.n;
  const usual = +(Object.entries(sizes).sort((a, b) => b[1] - a[1])[0]?.[0] || 0);
  // Rows of a list are buttons too, so only what stands on a filled key is left out. The ink is the strongest colour that carries real text.
  const read = texts.filter(t => !keys.some(k => k.e.contains(t.e))), inks = {}, chars = read.reduce((n, t) => n + t.n, 0);
  for (const t of read) inks[hex(t.s.color)] = (inks[hex(t.s.color)] || 0) + t.n;
  const ink = Object.entries(inks).filter(([, n]) => n >= chars * .08).sort((a, b) => far(b[0], canvas) - far(a[0], canvas))[0]?.[0];
  const plain = read.find(t => px(t.s.fontSize) === usual);
  const title = texts.find(t => t.e.closest('h1')) || [...texts].sort((a, b) => px(b.s.fontSize) - px(a.s.fontSize))[0];
  const face = s => s.fontFamily.split(',')[0].replace(/["']/g, '');

  let artwork = 0, texture = false;
  for (const {e, r} of all) for (const part of [null, '::before', '::after']) {
    const s = getComputedStyle(e, part); if (part && (s.content === 'none' || s.display === 'none')) continue;
    const w = part ? parseFloat(s.width) || 0 : r.width, h = part ? parseFloat(s.height) || 0 : r.height;
    if (/url\(/.test(s.backgroundImage) && w >= 16 && h >= 16) artwork++;
    if (!part && e.matches('img') && w >= 16) artwork++;
  }
  for (const e of [document.documentElement, document.body, ...all.filter(({r}) => r.width * r.height > innerWidth * innerHeight * .35).map(a => a.e)])
    for (const part of [null, '::before', '::after']) {
      const s = getComputedStyle(e, part);
      if (/gradient\(|url\(/.test(s.backgroundImage) && s.backgroundSize.split(',').some(v => { const n = parseFloat(v); return /px/.test(v) && n > 0 && n <= 64; })) texture = true;
    }
  return {
    canvas: hex(canvas),
    card: card ? look(card) : null,
    primary: key ? {...look(key), ink: hex(key.s.color)} : null,
    control: field ? look(field) : null,
    heading: title ? {size: px(title.s.fontSize), weight: +title.s.fontWeight, own_face: !!plain && face(title.s) !== face(plain.s)} : null,
    text: {size: usual, smallest: Math.min(...texts.filter(t => t.n > 2).map(t => px(t.s.fontSize))), ink: ink || null},
    texture, artwork,
    overflow: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - document.documentElement.clientWidth > 1
  };
})()
"""

# What is compared, how, and how far apart it may be. Colours: distance in OKLab times 100, where about 2 is just visible.
RULES = [
    ("canvas", "页面底色", "colour", 4), ("step", "卡片与底色的明暗差", "least", 0.6),
    ("card.fill", "卡片底色", "colour", 4), ("card.edge", "卡片描边", "colour", 9), ("card.edge_width", "描边粗细", "near", 1),
    ("card.radius", "卡片圆角", "near", 2), ("card.cast", "卡片投影", "same", 0),
    ("primary.fill", "主按钮", "colour", 8), ("primary.ink", "主按钮文字", "colour", 8), ("primary.radius", "按钮圆角", "near", 2),
    ("primary.cast", "按钮投影", "same", 0), ("control.radius", "输入框圆角", "near", 2),
    ("heading.size", "标题字号", "ratio", 0.3), ("heading.weight", "标题字重", "near", 100), ("heading.own_face", "标题专用字体", "same", 0),
    ("text.ink", "正文颜色", "colour", 9), ("text.size", "正文字号", "near", 2), ("text.smallest", "最小字号", "floor", 1),
    ("texture", "底纹", "same", 0), ("artwork", "图标与插画", "some", 0),
]


def oklab(colour):
    r, g, b = ((c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4) for c in (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)))
    l, m, s = ((a * r + e * g + i * b) ** (1 / 3) for a, e, i in ((.4122214708, .5363325363, .0514459929), (.2119034982, .6806995451, .1073969566), (.0883024619, .2817188376, .6299787005)))
    return (.2104542553 * l + .793617785 * m - .0040720468 * s, 1.9779984951 * l - 2.428592205 * m + .4505937099 * s, .0259040371 * l + .7827717662 * m - .808675766 * s)


def apart(one, other):
    return 100 * sum((a - b) ** 2 for a, b in zip(oklab(one), oklab(other))) ** .5


def figure(measured, name):
    if name == "step":
        card, canvas = (measured.get("card") or {}).get("fill"), measured.get("canvas")
        return "?" if "?" in (card, canvas) else round(apart(card, canvas), 1) if card and canvas else None
    for part in name.split("."):
        measured = measured.get(part) if isinstance(measured, dict) else None
    return measured


def compare(reference, built, agreed=()):
    """A row for each rule: its name, what is wanted, what is there, and whether it holds (None: nothing to compare)."""
    rows = []
    for name, label, how, room in RULES:
        wanted, there = figure(reference, name), figure(built, name)
        if name in agreed:
            wanted = agreed[name]["value"]
        if wanted is None:
            holds = None
        elif there is None:
            holds = None if name.startswith("control.") else False      # a page need not have a field; the rest it must
        elif how == "colour":
            holds = apart(wanted, there) <= room
        elif how == "near":
            holds = abs(wanted - there) <= room
        elif how == "ratio":
            holds = abs(there / wanted - 1) <= room
        elif how == "floor":
            holds = there >= wanted - room
        elif how == "least":
            holds = there >= wanted * room
        elif how == "some":
            holds = there > 0 or not wanted
        else:
            holds = wanted == there
        rows.append({"rule": name, "label": label, "wanted": wanted, "there": there, "holds": holds, "agreed": name in agreed})
    rows.append({"rule": "overflow", "label": "横向溢出", "wanted": False, "there": built["overflow"], "holds": not built["overflow"], "agreed": False})
    return rows


def unfilled(value, path=""):
    if value == "?":
        return [path]
    return [found for key, item in value.items() for found in unfilled(item, f"{path}.{key}".strip("."))] if isinstance(value, dict) else []


def beside(reference, built, target):
    from PIL import Image
    pictures = [Image.open(p).convert("RGB") for p in (reference, built)]
    sheet = Image.new("RGB", (sum(p.width for p in pictures) + 16, max(p.height for p in pictures)), "#808080")
    sheet.paste(pictures[0], (0, 0))
    sheet.paste(pictures[1], (pictures[0].width + 16, 0))
    sheet.save(target)


def judge(folder, built, pictures, output, agreed=None):
    """Hold measured pages ({width: figures}, {width: picture}) to a kept reference. Returns the rows that do not hold.
    `agreed` adds what is meant to differ on this page alone."""
    folder, output = Path(folder), Path(output)
    kept = json.loads((folder / "reference.json").read_text(encoding="utf-8"))
    left = unfilled(kept["widths"])
    assert not left, "参考还没有填完，对照截图补上：" + "、".join(left)
    agreed = {**kept.get("agreed", {}), **(agreed or {})}
    for name, item in agreed.items():
        assert name in {rule[0] for rule in RULES} and item.get("why"), f"agreed 里的 {name} 要对应一条规则并写明 why"
    report, off = {}, []
    for width, measured in built.items():
        assert width in kept["widths"], f"参考没有 {width} 宽度"
        report[width] = compare(kept["widths"][width], measured, agreed)
        off += [(width, row) for row in report[width] if row["holds"] is False]
        if (folder / f"{width}.png").exists():
            beside(folder / f"{width}.png", pictures[width], output / f"beside-{width}.png")
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for width, row in off:
        print(f"  {width}  {row['label']}（{row['rule']}）：参考 {row['wanted']}，现在 {row['there']}")
    rows = [row for each in report.values() for row in each]
    print(f"{len(rows)} 项，{len(off)} 项不符，{sum(row['holds'] is None for row in rows)} 项无可比，{sum(row['agreed'] for row in rows)} 项按约定")
    return off


def read_picture(path):
    """The colours in a picture, by how much of it they cover. What each is for has to be looked at."""
    from PIL import Image
    picture = Image.open(path).convert("RGB")
    counted = sorted(picture.getcolors(picture.width * picture.height), reverse=True)
    total, colours = picture.width * picture.height, []
    for count, colour in counted[:400]:
        name = "#%02x%02x%02x" % colour
        if all(apart(name, other["colour"]) > 3 for other in colours):
            colours.append({"colour": name, "share": round(count / total, 3)})
    asked = {}
    for name, *_ in RULES:
        if name == "step":
            continue
        group, _, part = name.partition(".")
        if part:
            asked.setdefault(group, {})[part] = "?"
        else:
            asked[group] = "?"
    return dict(asked, overflow=False, palette=colours[:10])


def visit(browser, url, folder, ready, setup=None, prefix="", widths=WIDTHS):
    if setup:
        browser.ask("Page.addScriptToEvaluateOnNewDocument", source=Path(setup).read_text(encoding="utf-8"))
    figures, pictures = {}, {}
    for width in widths:
        browser.open(url, ready, f"页面没有就绪：{ready}", **WIDTHS[width])
        browser.value("document.fonts.ready.then(() => true)")
        figures[width], pictures[width] = browser.value(MEASURE), Path(folder) / f"{prefix}{width}.png"
        browser.picture(pictures[width])
    return figures, pictures


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("lock", "check"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--page")
    parser.add_argument("--image", action="append", default=[], metavar="WIDTH=PNG")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--ready", default="document.readyState === 'complete'", help="JavaScript that is true once the page shows its content")
    parser.add_argument("--setup", type=Path, help="a script to run before the page's own, such as made-up data")
    parser.add_argument("--chrome", default=CHROME)
    given = parser.parse_args()
    kept = given.folder / "reference.json"
    if given.what == "lock":
        if kept.exists():
            parser.error(f"{kept} 已存在。参考定下后不随实现改动，换参考请用新文件夹")
        if bool(given.page) == bool(given.image):
            parser.error("--page 和 --image 选一种")
    elif not (given.page and given.output and kept.exists()):
        parser.error("check 需要 --page、--output 和已有的 reference.json")
    folder = given.folder if given.what == "lock" else given.output
    folder.mkdir(parents=True, exist_ok=True)
    if given.image:
        figures = {}
        for item in given.image:
            width, _, path = item.partition("=")
            if width not in WIDTHS or not re.search(r"\.(png|jpe?g|webp)$", path, re.I):
                parser.error("--image 写成 390=<图片> 或 1440=<图片>")
            from PIL import Image
            Image.open(path).convert("RGB").save(folder / f"{width}.png")
            figures[width] = read_picture(folder / f"{width}.png")
    else:
        from readme_pictures import Browser
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            browser = Browser(given.chrome, temporary)
            try:
                figures, pictures = visit(browser, given.page, folder, given.ready, given.setup, "" if given.what == "lock" else "built-",
                                          WIDTHS if given.what == "lock" else json.loads(kept.read_text(encoding="utf-8"))["widths"])
            finally:
                browser.close()
    if given.what == "check":
        return 1 if judge(given.folder, figures, pictures, folder) else 0
    kept.write_text(json.dumps({"source": given.page or given.image, "agreed": {}, "widths": figures}, ensure_ascii=False, indent=1), encoding="utf-8")
    left = unfilled(figures)
    print(f"已写入 {kept}" + (f"，还有 {len(left)} 项要看图补上" if left else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
