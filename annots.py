"""Comments on a document page: highlights, notes, text, shapes, stamps and signatures.

A mark is a plain dictionary in page coordinates (points, origin at the top left of the
page as it is shown). It is drawn here for the screen, and written here as a standard PDF
comment with its own appearance, so Acrobat, Edge, Foxit and the rest show the same thing.
The mark is kept inside that comment as well, which is what makes it editable again later.
"""
import base64
import datetime
import io
import json
import math
import re
import uuid

from PIL import Image, ImageChops, ImageDraw, ImageFont
from pypdf.generic import (ArrayObject, DictionaryObject, FloatObject, NumberObject, StreamObject, TextStringObject)

import pdfdoc
import pdfsave
from pdfsave import _dict, _name, _numbers, _stream

TEXT_KINDS = ('highlight', 'underline', 'strike')
BOXES = ('text', 'rect', 'ellipse', 'cloud', 'redact', 'stamp', 'image', 'sign')
TYPED = ('text', 'stamp')
NAMES = {'highlight': 'Highlight', 'underline': 'Underline', 'strike': 'Strikeout', 'note': 'Note', 'text': 'Text box',
         'pen': 'Pen', 'line': 'Line', 'arrow': 'Arrow', 'rect': 'Rectangle', 'ellipse': 'Ellipse', 'stamp': 'Stamp',
         'image': 'Picture', 'sign': 'Signature', 'polyline': 'Path', 'polygon': 'Area', 'cloud': 'Cloud', 'redact': 'To black out'}
SUBTYPE = {'highlight': 'Highlight', 'underline': 'Underline', 'strike': 'StrikeOut', 'note': 'Text', 'text': 'FreeText',
           'pen': 'Ink', 'line': 'Line', 'arrow': 'Line', 'rect': 'Square', 'ellipse': 'Circle', 'stamp': 'Stamp',
           'image': 'Stamp', 'sign': 'Stamp', 'polyline': 'PolyLine', 'polygon': 'Polygon', 'cloud': 'Polygon', 'redact': 'Redact'}
NOTE = 18                   # a note's icon, in points
LEAD = 1.2                  # line height
PAD = 3
# advance widths of Helvetica, characters 32-126, per 1000
WIDTHS = dict(zip(range(32, 127), (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556,
    556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778,
    722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222,
    500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584)))
_fonts = {}


def text_width(text, size):
    return sum(WIDTHS.get(ord(c), 556) for c in text) * size / 1000


def font(px):
    px = max(2, int(round(px)))
    if px not in _fonts:
        for name in ('arial.ttf', 'Arial.ttf', 'LiberationSans-Regular.ttf', 'segoeui.ttf', 'DejaVuSans.ttf'):
            try:
                _fonts[px] = ImageFont.truetype(name, px)
                break
            except OSError:
                continue
        else:
            _fonts[px] = ImageFont.load_default(px)
    return _fonts[px]


def new(kind, author='', **more):
    return dict({'id': uuid.uuid4().hex, 'kind': kind, 'color': '#e03131', 'width': 1.5, 'author': author, 'text': '',
                 'when': datetime.datetime.now().astimezone().isoformat(timespec='seconds')}, **more)


def rgb(color):
    color = (color or '#000000').lstrip('#')
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def wrap(text, size, width):
    """Lines of `text` no wider than `width`."""
    out = []
    for para in str(text).replace('\r\n', '\n').split('\n'):
        line = ''
        for word in re.findall(r'\s*\S+|\s+$', para) or ['']:
            if line and text_width(line + word, size) > width:
                out.append(line)
                line, word = '', word.lstrip()
            while text_width(word, size) > width and len(word) > 1:     # one word wider than the box
                n = max(1, next((i for i in range(1, len(word)) if text_width(word[:i + 1], size) > width), 1))
                out.append(word[:n])
                word = word[n:]
            line += word
        out.append(line)
    return out


def fit_text(mark):
    """Give a text box the height its text needs."""
    x0, y0, x1, y1 = mark['box']
    turned = mark.get('turn', 0) % 180
    across = (y1 - y0) if turned else (x1 - x0)
    need = len(wrap(mark['text'], mark['size'], across - 2 * PAD)) * mark['size'] * LEAD + 2 * PAD
    turn = mark.get('turn', 0) % 360
    if turn == 0:
        mark['box'] = [x0, y0, x1, max(y0 + need, y1 if mark.get('fixed') else 0)]
    elif turn == 180:
        mark['box'] = [x0, min(y1 - need, y0 if mark.get('fixed') else y1), x1, y1]
    elif turn == 90:
        mark['box'] = [min(x1 - need, x0 if mark.get('fixed') else x1), y0, x1, y1]
    else:
        mark['box'] = [x0, y0, max(x0 + need, x1 if mark.get('fixed') else 0), y1]


def label_of(mark):
    """The measurement written on a line, path or area, as a small text box of its own; None when there is none."""
    if not mark.get('label') or 'pts' not in mark:
        return None
    p, size = mark['pts'], 9
    if mark['kind'] == 'polygon':
        x, y = (min(q[0] for q in p) + max(q[0] for q in p)) / 2, (min(q[1] for q in p) + max(q[1] for q in p)) / 2
    else:                                   # halfway along
        legs = [math.dist(a, b) for a, b in zip(p, p[1:])]
        left, x, y = sum(legs) / 2, *p[0]
        for (a, b), leg in zip(zip(p, p[1:]), legs):
            if left <= leg and leg:
                x, y = a[0] + (b[0] - a[0]) * left / leg, a[1] + (b[1] - a[1]) * left / leg
                break
            left -= leg
    w, h = text_width(mark['label'], size) + 2 * PAD + 1, size * LEAD + 2 * PAD - 2
    a, b = (w, h) if not mark.get('turn', 0) % 180 else (h, w)
    return {'id': '', 'kind': 'text', 'text': mark['label'], 'size': size, 'color': mark['color'], 'fill': '#ffffff', 'width': 1, 'turn': mark.get('turn', 0),
            'box': [x - a / 2, y - b / 2, x + a / 2, y + b / 2]}


def cloud(box):
    """The outline of a revision cloud around a box, as points."""
    x0, y0, x1, y1 = box
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    r = max(3, min(9, min(w, h) / 4))
    out = []
    for a, b, long in (((x0, y0), (x1, y0), w), ((x1, y0), (x1, y1), h), ((x1, y1), (x0, y1), w), ((x0, y1), (x0, y0), h)):
        n = max(1, round(long / (r * 1.7)))
        ang = math.atan2(b[1] - a[1], b[0] - a[0])
        half = long / n / 2
        for i in range(n):
            cx, cy = a[0] + (b[0] - a[0]) * (i + 0.5) / n, a[1] + (b[1] - a[1]) * (i + 0.5) / n
            for k in range(7):
                t = ang + math.pi + math.pi * k / 6
                out.append((cx + half * math.cos(t), cy + half * math.sin(t)))
    return out


def tail(mark):
    """Where the pointer of a callout leaves its box."""
    x0, y0, x1, y1 = mark['box']
    tx, ty = mark['tip']
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if abs(tx - cx) * (y1 - y0) > abs(ty - cy) * (x1 - x0):
        return (x1 if tx > cx else x0), cy
    return cx, (y1 if ty > cy else y0)


def points(mark):
    """Every position that defines the mark."""
    if 'box' in mark:
        x0, y0, x1, y1 = mark['box']
        return [(x0, y0), (x1, y1)] + ([tuple(mark['tip'])] if mark.get('tip') else [])
    if 'rects' in mark:
        return [(r[i], r[j]) for r in mark['rects'] for i, j in ((0, 1), (2, 3))]
    if 'strokes' in mark:
        return [tuple(p) for s in mark['strokes'] for p in s]
    return [tuple(p) for p in mark['pts']]


def bounds(mark):
    p = points(mark)
    x0, y0, x1, y1 = min(q[0] for q in p), min(q[1] for q in p), max(q[0] for q in p), max(q[1] for q in p)
    if mark['kind'] == 'note':
        return x0, y0, x0 + NOTE, y0 + NOTE
    pad = mark.get('width', 1) * (3.5 if mark['kind'] == 'arrow' else 0.5) + (2 if mark['kind'] == 'arrow' else 0) \
        if mark['kind'] in ('pen', 'line', 'arrow', 'polyline', 'polygon') else 10 if mark['kind'] == 'cloud' else 9 if mark.get('tip') else 0
    out = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    label = label_of(mark)
    if label:
        b = label['box']
        out = min(out[0], b[0]), min(out[1], b[1]), max(out[2], b[2]), max(out[3], b[3])
    return out


def move(mark, dx, dy):
    if 'box' in mark:
        b = mark['box']
        mark['box'] = [b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy]
    if mark.get('tip'):
        mark['tip'] = [mark['tip'][0] + dx, mark['tip'][1] + dy]
    if 'pts' in mark:
        mark['pts'] = [[x + dx, y + dy] for x, y in mark['pts']]
    if 'strokes' in mark:
        mark['strokes'] = [[[x + dx, y + dy] for x, y in s] for s in mark['strokes']]


def _near(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    d = dx * dx + dy * dy
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / d)) if d else 0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def hit(mark, x, y, slack):
    """True when (x, y) is on the mark, give or take `slack` points."""
    if mark['kind'] in TEXT_KINDS:
        return any(r[0] - 1 <= x <= r[2] + 1 and r[1] - 1 <= y <= r[3] + 1 for r in mark['rects'])
    x0, y0, x1, y1 = bounds(mark)
    if not (x0 - slack <= x <= x1 + slack and y0 - slack <= y <= y1 + slack):
        return False
    near = slack + mark.get('width', 1) / 2
    label = label_of(mark)
    if label and label['box'][0] <= x <= label['box'][2] and label['box'][1] <= y <= label['box'][3]:
        return True
    if mark['kind'] in ('line', 'arrow', 'polyline', 'polygon'):
        p = mark['pts']
        return any(_near((x, y), a, b) <= near for a, b in zip(p, p[1:] + (p[:1] if mark['kind'] == 'polygon' else [])))
    if mark['kind'] == 'cloud':
        b = mark['box']
        return min(abs(x - b[0]), abs(x - b[2]), abs(y - b[1]), abs(y - b[3])) <= near + 6
    if mark.get('tip') and not (mark['box'][0] - slack <= x <= mark['box'][2] + slack and mark['box'][1] - slack <= y <= mark['box'][3] + slack):
        return _near((x, y), tail(mark), mark['tip']) <= near
    if mark['kind'] == 'pen':
        return any(_near((x, y), a, b) <= near for s in mark['strokes'] for a, b in zip(s, s[1:] or s))
    if mark['kind'] == 'rect' and not mark.get('fill'):
        return min(abs(x - x0), abs(x - x1), abs(y - y0), abs(y - y1)) <= near
    if mark['kind'] == 'ellipse' and not mark.get('fill'):
        a, b = max(0.1, (x1 - x0) / 2), max(0.1, (y1 - y0) / 2)
        r = math.hypot((x - x0 - a) / a, (y - y0 - b) / b)
        return abs(r - 1) * min(a, b) <= near * 1.5
    return True


def arrow_head(a, b, width):
    """The two barbs of an arrow from a to b."""
    ang, size = math.atan2(b[1] - a[1], b[0] - a[0]), 5 + width * 3
    return [(b[0] + math.cos(ang + d) * size, b[1] + math.sin(ang + d) * size) for d in (math.radians(152), math.radians(-152))]


def frame(mark):
    """An upright w x h frame for things that are written: (w, h, matrix frame -> page)."""
    x0, y0, x1, y1 = mark['box']
    turn = mark.get('turn', 0) % 360
    if turn == 90:          # text runs down the page as shown unturned
        return y1 - y0, x1 - x0, (0, 1, -1, 0, x1, y0)
    if turn == 180:
        return x1 - x0, y1 - y0, (-1, 0, 0, -1, x1, y1)
    if turn == 270:
        return y1 - y0, x1 - x0, (0, -1, 1, 0, x0, y1)
    return x1 - x0, y1 - y0, (1, 0, 0, 1, x0, y0)


def stamp_lines(mark, w, h):
    """[(text, size, baseline y, x)] for a stamp: its word, and the small line under it."""
    sub = mark.get('sub') or ''
    main = h * (0.5 if sub else 0.62)
    size = min(main, (w - 10) / max(1, text_width(mark['text'], 1) * 1.08))
    out = [(mark['text'], size, (h * 0.56 if sub else h / 2 + size * 0.36), (w - text_width(mark['text'], size)) / 2)]
    if sub:
        s = min(h * 0.2, (w - 10) / max(1, text_width(sub, 1)))
        out.append((sub, s, h * 0.84, (w - text_width(sub, s)) / 2))
    return out


def picture(mark):
    return Image.open(io.BytesIO(base64.b64decode(mark['data']))).convert('RGBA')


# ------------------------------------------------------------- on screen
def draw(img, marks, scale, corner):
    """Draw marks on a rendered piece of the page whose top left is at `corner`."""
    ox, oy = corner
    w, h = img.size
    P = lambda p: ((p[0] - ox) * scale, (p[1] - oy) * scale)
    for m in marks:
        b = bounds(m)
        lo, hi = P(b[:2]), P(b[2:])
        if hi[0] < -4 or hi[1] < -4 or lo[0] > w + 4 or lo[1] > h + 4:
            continue
        color, width = rgb(m['color']), max(1, m.get('width', 1) * scale)
        kind = m['kind']
        if kind == 'highlight':
            for r in m['rects']:
                (x0, y0), (x1, y1) = P(r[:2]), P(r[2:])
                box = (max(0, int(x0)), max(0, int(y0)), min(w, math.ceil(x1)), min(h, math.ceil(y1)))
                if box[2] > box[0] and box[3] > box[1]:
                    part = img.crop(box)
                    img.paste(ImageChops.multiply(part, Image.new('RGB', part.size, color)), box[:2])
            continue
        # everything else: drawn at double size over its own patch, for smooth edges
        pad = 3 + width
        box = (max(0, int(lo[0] - pad)), max(0, int(lo[1] - pad)), min(w, math.ceil(hi[0] + pad)), min(h, math.ceil(hi[1] + pad)))
        bw, bh = box[2] - box[0], box[3] - box[1]
        if bw <= 0 or bh <= 0:
            continue
        ss = 2 if bw * bh < 4e6 else 1
        tile = Image.new('RGBA', (bw * ss, bh * ss), color + (0,))
        d = ImageDraw.Draw(tile)
        Q = lambda p: ((P(p)[0] - box[0]) * ss, (P(p)[1] - box[1]) * ss)
        lw, solid = max(1, round(width * ss)), color + (255,)
        if kind in ('underline', 'strike'):
            for r in m['rects']:
                y = r[3] - (r[3] - r[1]) * (0.1 if kind == 'underline' else 0.42)
                d.line([Q((r[0], y)), Q((r[2], y))], fill=solid, width=max(1, round((r[3] - r[1]) * 0.07 * scale * ss)))
        elif kind == 'note':
            _note(d, Q(b[:2]), NOTE * scale * ss, solid)
        elif kind in ('polyline', 'polygon', 'cloud'):
            p = [Q(v) for v in (cloud(m['box']) if kind == 'cloud' else m['pts'])]
            _line(d, p + (p[:1] if kind != 'polyline' else []), solid, lw)
        elif kind == 'redact':
            d.rectangle(Q(m['box'][:2]) + Q(m['box'][2:]), fill=(0, 0, 0, 90), outline=(224, 49, 49, 255), width=max(1, round(1.2 * scale * ss)))
        elif kind in ('line', 'arrow'):
            _line(d, [Q(p) for p in m['pts']], solid, lw)
            if kind == 'arrow':
                t = Q(m['pts'][1])
                _line(d, [Q(arrow_head(*m['pts'], m['width'])[0]), t, Q(arrow_head(*m['pts'], m['width'])[1])], solid, lw)
        elif kind == 'pen':
            for s in m['strokes']:
                _line(d, [Q(p) for p in s], solid, lw)
        elif kind in ('rect', 'ellipse'):
            x0, y0, x1, y1 = m['box']
            shape = Q((x0, y0)) + Q((max(x0 + 0.1, x1), max(y0 + 0.1, y1)))
            (d.rectangle if kind == 'rect' else d.ellipse)(
                shape, fill=rgb(m['fill']) + (255,) if m.get('fill') else None, outline=solid, width=lw)
        else:
            if m.get('tip'):
                _line(d, [Q(tail(m)), Q(m['tip'])], solid, max(1, round(scale * ss)))
                barbs = arrow_head(tail(m), m['tip'], 1)
                _line(d, [Q(barbs[0]), Q(m['tip']), Q(barbs[1])], solid, max(1, round(scale * ss)))
            _written(tile, m, scale * ss, Q((m['box'][0], m['box'][1])))
        label = label_of(m)
        if label:
            _written(tile, label, scale * ss, Q(label['box'][:2]))
        if ss > 1:
            tile = tile.resize((bw, bh), Image.Resampling.BOX)
        img.paste(tile, box[:2], tile)


def _line(d, p, color, w):
    if len(p) == 1:
        p = p * 2
    d.line(p, fill=color, width=w, joint='curve')
    r = w / 2
    for x, y in (p[0], p[-1]) if w > 2 else ():
        d.ellipse((x - r, y - r, x + r, y + r), fill=color)


def _note(d, at, s, color):
    x, y = at
    d.rounded_rectangle((x, y, x + s * 0.94, y + s * 0.74), radius=s * 0.12, fill=color, outline=(60, 60, 60, 255), width=max(1, round(s * 0.05)))
    d.polygon([(x + s * 0.2, y + s * 0.72), (x + s * 0.2, y + s), (x + s * 0.48, y + s * 0.72)], fill=(60, 60, 60, 255))
    for i in (0.24, 0.42, 0.58 - 0.02):
        d.line([(x + s * 0.18, y + s * i), (x + s * 0.76, y + s * i)], fill=(60, 60, 60, 255), width=max(1, round(s * 0.05)))


def _written(tile, m, k, at):
    """Text, stamps, signatures and pictures: drawn upright, then turned to match the page."""
    w, h, _ = frame(m)
    size = max(1, round(w * k)), max(1, round(h * k))
    color = rgb(m['color']) + (255,)
    if m['kind'] == 'image':
        up = picture(m).resize(size, Image.Resampling.LANCZOS)
    else:
        up = Image.new('RGBA', size, rgb(m['fill']) + (255,) if m.get('fill') else color[:3] + (0,))
        d = ImageDraw.Draw(up)
        if m['kind'] == 'text':
            if m.get('border'):
                d.rectangle((0, 0, size[0] - 1, size[1] - 1), outline=color, width=max(1, round(k)))
            f = font(m['size'] * k)
            for i, line in enumerate(wrap(m['text'], m['size'], w - 2 * PAD)):
                d.text((PAD * k, (PAD + m['size'] * (0.95 + i * LEAD)) * k), line, font=f, fill=color, anchor='ls')
        elif m['kind'] == 'stamp':
            d.rounded_rectangle((k * 0.75, k * 0.75, size[0] - k * 0.75, size[1] - k * 0.75), radius=h * k * 0.14, outline=color,
                                width=max(1, round(1.8 * k)))
            for text, s, y, x in stamp_lines(m, w, h):
                d.text((x * k, y * k), text, font=font(s * k), fill=color, anchor='ls', stroke_width=max(0, round(s * k * 0.03)))
        elif m['kind'] == 'sign':
            for s in m['ink']:
                _line(d, [(x * size[0], y * size[1]) for x, y in s], color, max(1, round(h * k * 0.035)))
    turn = m.get('turn', 0) % 360
    if turn:
        up = up.transpose({90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}[turn])
    spot = round(at[0]), round(at[1])
    x0, y0 = max(0, -spot[0]), max(0, -spot[1])
    if x0 < up.size[0] and y0 < up.size[1] and spot[0] < tile.size[0] and spot[1] < tile.size[1]:
        tile.alpha_composite(up, (spot[0] + x0, spot[1] + y0), (x0, y0))


# ------------------------------------------------------------- into the PDF
def _appearance(writer, m, fonts):
    """(drawing operators in page coordinates, resources)."""
    r = pdfsave.Recorder()
    color, res = rgb(m['color']) + (255,), DictionaryObject()
    kind = m['kind']
    r.op('1 J 1 j')

    def path(p):
        r.path(p, closed=False)
        r.op('S')
    if kind == 'highlight':
        res[_name('ExtGState')] = _dict(G=_dict(Type=_name('ExtGState'), BM=_name('Multiply')))
        r.op('/G gs')
        for b in m['rects']:
            r.polygon([(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])], fill=color)
    elif kind in ('underline', 'strike'):
        r.colour(color, True)
        for b in m['rects']:
            y = b[3] - (b[3] - b[1]) * (0.1 if kind == 'underline' else 0.42)
            r.op((b[3] - b[1]) * 0.07, 'w')
            path([(b[0], y), (b[2], y)])
    elif kind == 'note':
        x, y = m['pts'][0]
        s, ink = NOTE, (60, 60, 60, 255)
        r.polygon([(x + s * 0.2, y + s * 0.72), (x + s * 0.2, y + s), (x + s * 0.48, y + s * 0.72)], fill=ink)
        r.rectangle((x + 0.5, y + 0.5, x + s * 0.94, y + s * 0.74), fill=color, outline=ink, width=0.9)
        r.colour(ink, True)
        r.op(0.9, 'w')
        for i in (0.24, 0.42, 0.56):
            path([(x + s * 0.18, y + s * i), (x + s * 0.76, y + s * i)])
    elif kind in ('line', 'arrow', 'pen'):
        r.colour(color, True)
        r.op(m['width'], 'w')
        for s in m['strokes'] if kind == 'pen' else [m['pts']]:
            path(s if len(s) > 1 else s * 2)
        if kind == 'arrow':
            a, b = arrow_head(*m['pts'], m['width'])
            path([a, m['pts'][1], b])
    elif kind in ('polyline', 'polygon', 'cloud'):
        r.colour(color, True)
        r.op(m['width'], 'w')
        p = [tuple(v) for v in (cloud(m['box']) if kind == 'cloud' else m['pts'])]
        path(p + (p[:1] if kind != 'polyline' else []))
    elif kind == 'redact':
        r.rectangle(m['box'], outline=(224, 49, 49, 255), width=1.2)
    elif kind in ('rect', 'ellipse'):
        (r.rectangle if kind == 'rect' else r.ellipse)(m['box'], fill=rgb(m['fill']) + (255,) if m.get('fill') else None,
                                                       outline=color, width=m['width'])
    else:
        if m.get('tip'):
            r.colour(color, True)
            r.op(1, 'w')
            path([tail(m), tuple(m['tip'])])
            barbs = arrow_head(tail(m), m['tip'], 1)
            path([barbs[0], tuple(m['tip']), barbs[1]])
        w, h, matrix = frame(m)
        r.op('q', *matrix, 'cm')
        lines = []
        if kind == 'text':
            if m.get('fill') or m.get('border'):
                r.rectangle((0, 0, w, h), fill=rgb(m['fill']) + (255,) if m.get('fill') else None,
                            outline=color if m.get('border') else None, width=1 if m.get('border') else 0)
            lines = [(t, m['size'], PAD + m['size'] * (0.95 + i * LEAD), PAD) for i, t in enumerate(wrap(m['text'], m['size'], w - 2 * PAD))]
        elif kind == 'stamp':
            r.rectangle((0.5, 0.5, w - 0.5, h - 0.5), outline=color, width=1.8)
            lines = stamp_lines(m, w, h)
        elif kind == 'sign':
            r.colour(color, True)
            r.op(h * 0.035, 'w')
            for s in m['ink']:
                p = [(x * w, y * h) for x, y in s]
                path(p if len(p) > 1 else p * 2)
        if kind == 'image' or any(t.encode('cp1252', 'ignore').decode('cp1252') != t for t, *_ in lines):
            # a picture, or letters the built-in PDF font lacks: placed as an image
            if kind == 'image':
                pic = picture(m)
            else:
                k = 4
                pic = Image.new('RGBA', (max(1, round(w * k)), max(1, round(h * k))), color[:3] + (0,))
                d = ImageDraw.Draw(pic)
                for t, s, y, x in lines:
                    d.text((x * k, y * k), t, font=font(s * k), fill=color, anchor='ls')
            alpha = _stream(writer, pic.getchannel('A').tobytes(), Type=_name('XObject'), Subtype=_name('Image'), Width=NumberObject(pic.width),
                            Height=NumberObject(pic.height), ColorSpace=_name('DeviceGray'), BitsPerComponent=NumberObject(8))
            ref = _stream(writer, pic.convert('RGB').tobytes(), Type=_name('XObject'), Subtype=_name('Image'), Width=NumberObject(pic.width),
                          Height=NumberObject(pic.height), ColorSpace=_name('DeviceRGB'), BitsPerComponent=NumberObject(8), SMask=alpha)
            res[_name('XObject')] = _dict(I=ref)
            r.op('q', w, 0, 0, -h, 0, h, 'cm /I Do Q')
        elif lines:
            if 'F' not in fonts:
                fonts['F'] = writer._add_object(_dict(Type=_name('Font'), Subtype=_name('Type1'), BaseFont=_name('Helvetica'),
                                                      Encoding=_name('WinAnsiEncoding')))
            res[_name('Font')] = _dict(Helv=fonts['F'])
            r.colour(color, False)
            for t, s, y, x in lines:
                if t:
                    r.op('BT /Helv', s, 'Tf 1 0 0 -1', x, y, 'Tm')
                    r.out.append(b'(' + pdfsave._escape(t) + b') Tj ET')
        r.op('Q')
    label = label_of(m)
    if label:
        more, extra = _appearance(writer, label, fonts)
        r.out.append(more)
        res.update(extra)
    return b'\n'.join(r.out), res


def _date(iso):
    try:
        d = datetime.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        d = datetime.datetime.now().astimezone()
    z = d.strftime('%z')
    return 'D:' + d.strftime('%Y%m%d%H%M%S') + (z[:3] + "'" + z[3:5] + "'" if z else '')


def write(writer, page, mark, fonts):
    """Add the mark to a pypdf page as a standard comment. Returns its reference."""
    m, _, _ = pdfdoc.page_matrix(page)
    back = pdfdoc.invert(m)
    U = lambda x, y: pdfdoc.apply(back, x, y)
    x0, y0, x1, y1 = bounds(mark)
    (ax, ay), (bx, by) = U(x0, y0), U(x1, y1)
    data, res = _appearance(writer, mark, fonts)
    form = _stream(writer, data, Type=_name('XObject'), Subtype=_name('Form'), FormType=NumberObject(1), BBox=_numbers((x0, y0, x1, y1)),
                   Matrix=_numbers(back), Resources=res)
    color = ArrayObject(FloatObject('%.4f' % (c / 255)) for c in rgb(mark['color']))
    text = mark.get('text') or ''
    a = _dict(Type=_name('Annot'), Subtype=_name(SUBTYPE[mark['kind']]), Rect=_numbers((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))),
              F=NumberObject(28 if mark['kind'] == 'note' else 4), NM=TextStringObject('GlyphPDF-' + mark['id']), T=TextStringObject(mark.get('author') or ''),
              Contents=TextStringObject(text), M=TextStringObject(_date(mark.get('when'))), C=color, AP=_dict(N=form), GlyphPDF=TextStringObject(
                  json.dumps(mark, ensure_ascii=True)))
    kind = mark['kind']
    if kind in TEXT_KINDS:
        quads = []
        for r in mark['rects']:
            for p in ((r[0], r[1]), (r[2], r[1]), (r[0], r[3]), (r[2], r[3])):
                quads += U(*p)
        a[_name('QuadPoints')] = _numbers(quads)
    elif kind == 'pen':
        a[_name('InkList')] = ArrayObject(_numbers([v for p in s for v in U(*p)]) for s in mark['strokes'])
        a[_name('BS')] = _dict(W=FloatObject(mark['width']))
    elif kind in ('line', 'arrow'):
        a[_name('L')] = _numbers(U(*mark['pts'][0]) + U(*mark['pts'][1]))
        a[_name('BS')] = _dict(W=FloatObject(mark['width']))
        if kind == 'arrow':
            a[_name('LE')] = ArrayObject([_name('None'), _name('OpenArrow')])
    elif kind in ('polyline', 'polygon', 'cloud'):
        b = mark.get('box')
        corners = [(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])] if b else mark['pts']
        a[_name('Vertices')] = _numbers([v for p in corners for v in U(*p)])
        a[_name('BS')] = _dict(W=FloatObject(mark['width']))
        if kind == 'cloud':
            a[_name('BE')] = _dict(S=_name('C'), I=NumberObject(1))
    elif kind in ('rect', 'ellipse'):
        a[_name('BS')] = _dict(W=FloatObject(mark['width']))
        if mark.get('fill'):
            a[_name('IC')] = ArrayObject(FloatObject('%.4f' % (c / 255)) for c in rgb(mark['fill']))
    elif kind == 'text':
        a[_name('DA')] = TextStringObject('/Helv %s Tf %s rg' % (pdfsave._n(mark['size']), ' '.join(pdfsave._n(c / 255) for c in rgb(mark['color']))))
    elif kind == 'note':
        a[_name('Name')] = _name('Comment')
    return writer._add_object(a)


def valid(m):
    """Only what this program itself would have written is taken back as editable."""
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) < 1e7
    flat = lambda v, n: isinstance(v, list) and len(v) == n and all(num(x) for x in v)
    many = lambda v, n: isinstance(v, list) and v and all(flat(x, n) for x in v)
    try:
        kind = m['kind']
        if kind not in NAMES or not isinstance(m['id'], str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', m['color']) or not num(m['width']):
            return False
        if not isinstance(m.get('text', ''), str) or (m.get('fill') and not re.fullmatch(r'#[0-9a-fA-F]{6}', m['fill'])):
            return False
        if not isinstance(m.get('label', ''), str) or (m.get('tip') and not flat(m['tip'], 2)):
            return False
        if kind in ('polyline', 'polygon'):
            return many(m['pts'], 2) and len(m['pts']) >= (2 if kind == 'polyline' else 3)
        if kind in TEXT_KINDS:
            return many(m['rects'], 4)
        if kind == 'pen':
            return isinstance(m['strokes'], list) and bool(m['strokes']) and all(many(s, 2) for s in m['strokes'])
        if kind in ('line', 'arrow', 'note'):
            return many(m['pts'], 2) and len(m['pts']) == (1 if kind == 'note' else 2)
        if not flat(m['box'], 4) or m.get('turn', 0) not in (0, 90, 180, 270):
            return False
        if kind == 'text':
            return num(m['size']) and 1 <= m['size'] <= 400
        if kind == 'sign':
            return isinstance(m['ink'], list) and bool(m['ink']) and all(many(s, 2) for s in m['ink'])
        if kind == 'image':
            return picture(m).width > 0
        return True
    except Exception:
        return False


def read(page):
    """The page's comments: [{number, kind, rect (page coordinates), text, author, mark or None}]."""
    found = pdfdoc.inherited(page, '/Annots') if '/Annots' in page else None
    found = found.get_object() if found is not None else None
    out = []
    if not isinstance(found, ArrayObject):
        return out
    m, _, _ = pdfdoc.page_matrix(page)
    for n in range(len(found)):
        try:
            a = found[n].get_object()
            sub = str(a.get('/Subtype', ''))[1:]
            if sub in ('Link', 'Widget', 'Popup', '') or int(a.get('/F', 0) or 0) & 2:
                continue
            r = [float(v) for v in a['/Rect']]
            (ax, ay), (bx, by) = pdfdoc.apply(m, r[0], r[1]), pdfdoc.apply(m, r[2], r[3])
            rect = [min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)]
            mark = None
            if '/GlyphPDF' in a and not isinstance(a['/GlyphPDF'], StreamObject):
                mark = json.loads(str(a['/GlyphPDF']))
                # moved or retyped in another program since: then that version is the right one
                if not valid(mark) or max(abs(p - q) for p, q in zip(bounds(mark), rect)) > 1 \
                        or str(a.get('/Contents', '') or '') != (mark.get('text') or ''):
                    mark = None
            out.append({'number': n, 'kind': sub, 'rect': rect, 'text': str(a.get('/Contents', '') or ''),
                        'author': str(a.get('/T', '') or ''), 'mark': mark})
        except Exception:           # one broken comment must not hide the others
            continue
    return out
