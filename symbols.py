"""Map symbology for GlyphPDF.

Draws features with Pillow so they look like the logging plan legend: hatched
polygons, dashed and double-line roads, direction arrows, lettered landings and
so on. Sizes are in PDF points and scale with the map, so a symbol drawn here
sits at about the size it prints at.
"""
import math

from PIL import Image, ImageChops, ImageDraw, ImageFont

# (id, label shown in the feature list editor)
KINDS = {
    'point': [('circle', 'Circle'), ('square', 'Square'), ('letter_square', 'Square with a letter'),
              ('letter_circle', 'Circle with a letter'), ('culvert', 'Culvert (circle with bars)'),
              ('asterisk', 'Asterisk'), ('burst', 'Burst (wildlife tree)'),
              ('star_circle', 'Star in a circle (blowdown)'), ('hash', 'Hash (rock)'),
              ('house', 'House (cabin)'), ('warning', 'Warning triangle (slide)'),
              ('cross', 'Heavy X (skid bridge)'), ('spoke_circle', 'Spoked circle (tail tree)'),
              ('den', 'Den'), ('reach', 'Reach break'), ('swamp', 'Swamp')],
    'slope': [('slope', 'Slope arrow with label')],
    'line': [('solid', 'Solid line'), ('dashed', 'Dashed line'), ('long_dash', 'Widely spaced dashes'),
             ('double_dashed', 'Double dashed (road)'),
             ('double_dashed_band', 'Double dashed on a band (road upgrade)'),
             ('double_dashed_x', 'Double dashed with X marks (temporary road)'),
             ('arrow', 'Line with arrowhead (direction)'), ('ticks', 'Line with ticks (embankment)'),
             ('gully', 'Gully marks'), ('ridge', 'Ridge chevrons')],
    'polygon': [('outline', 'Outline only'), ('fill', 'Solid fill'), ('hatch', 'Diagonal hatch'),
                ('hatch_fill', 'Fill with diagonal hatch'), ('dots', 'Dotted')],
}
DEFAULT_KIND = {'point': 'circle', 'slope': 'slope', 'line': 'solid', 'polygon': 'outline'}
LETTER_KINDS = ('letter_square', 'letter_circle')
FILL_ALPHA = 88       # polygon fills stay see-through so the map shows underneath
SELECT = (100, 215, 244, 255)

_fonts = {}


class OwnLabel(str):
    """A label given to one markup, drawn even on types that normally show none."""


def font(px):
    px = max(6, int(round(px)))
    if px not in _fonts:
        f = None
        for name in ('arialbd.ttf', 'Arial Bold.ttf', 'segoeuib.ttf', 'DejaVuSans-Bold.ttf',
                     'LiberationSans-Bold.ttf'):
            try:
                f = ImageFont.truetype(name, px)
                break
            except OSError:
                continue
        if f is None:
            try:
                f = ImageFont.load_default(px)
            except TypeError:
                f = ImageFont.load_default()
        _fonts[px] = f
    return _fonts[px]


def rgb(color, alpha=255):
    color = (color or '#000000').lstrip('#')
    try:
        return (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16), alpha)
    except (ValueError, IndexError):
        return (0, 0, 0, alpha)


def style_of(lyr):
    st = dict(lyr.get('style') or {})
    geom = lyr['geometry']
    if st.get('kind') not in [k for k, _ in KINDS[geom]]:
        st['kind'] = 'arrow' if geom == 'line' and lyr.get('arrow') else DEFAULT_KIND[geom]
    st.setdefault('color2', '#ffffff')
    st.setdefault('color3', lyr['color'])
    st.setdefault('text', '')
    st.setdefault('size', 9.0)
    return st


# ------------------------------------------------------------------ geometry
def _length(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def _offset(pts, d):
    """Parallel copy of a polyline, shifted d to the left of the direction of travel."""
    if len(pts) < 2 or d == 0:
        return list(pts)
    normals = []
    for a, b in zip(pts, pts[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        ln = math.hypot(dx, dy) or 1.0
        normals.append((dy / ln, -dx / ln))
    out = []
    for i, p in enumerate(pts):
        if i == 0:
            nx, ny = normals[0]
        elif i == len(pts) - 1:
            nx, ny = normals[-1]
        else:
            nx, ny = normals[i - 1][0] + normals[i][0], normals[i - 1][1] + normals[i][1]
            ln = math.hypot(nx, ny)
            if ln < 1e-6:
                nx, ny = normals[i]
            else:
                nx, ny = nx / ln, ny / ln
                dot = normals[i][0] * nx + normals[i][1] * ny
                k = min(3.0, 1.0 / dot) if dot > 1e-6 else 3.0   # mitre, capped at sharp corners
                nx, ny = nx * k, ny * k
        out.append((p[0] + nx * d, p[1] + ny * d))
    return out


def _dashes(pts, on, off, start=0.0):
    """Split a polyline into dash pieces (each a short polyline)."""
    out, cur = [], []
    period = on + off
    pos = start % period
    drawing = pos < on
    remain = (on - pos) if drawing else (period - pos)
    for a, b in zip(pts, pts[1:]):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if seg == 0:
            continue
        ux, uy = (b[0] - a[0]) / seg, (b[1] - a[1]) / seg
        t = 0.0
        if drawing and not cur:
            cur = [a]
        while seg - t > remain:
            t += remain
            p = (a[0] + ux * t, a[1] + uy * t)
            if drawing:
                cur.append(p)
                out.append(cur)
                cur = []
            else:
                cur = [p]
            drawing = not drawing
            remain = on if drawing else off
        remain -= seg - t
        if drawing:
            cur.append(b)
    if drawing and len(cur) > 1:
        out.append(cur)
    return out


def _stations(pts, first, step):
    """Points along a polyline every `step`, starting at `first`: (x, y, ux, uy)."""
    out = []
    target = first
    run = 0.0
    for a, b in zip(pts, pts[1:]):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if seg == 0:
            continue
        ux, uy = (b[0] - a[0]) / seg, (b[1] - a[1]) / seg
        while target <= run + seg:
            t = target - run
            out.append((a[0] + ux * t, a[1] + uy * t, ux, uy))
            target += step
        run += seg
    return out


# ------------------------------------------------------------------- painter
class Painter:
    def __init__(self, size, scale, ss=2, origin=(0.0, 0.0)):
        self.ss = ss
        self.scale = scale          # screen pixels per PDF point
        self.origin = origin        # screen position of the page origin, for stable hatching
        self.w, self.h = max(1, int(size[0])), max(1, int(size[1]))
        self.img = Image.new('RGBA', (self.w * ss, self.h * ss), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)

    def px(self, points, minimum=0.0):
        """PDF points -> drawing pixels, with a floor in screen pixels."""
        return max(points * self.scale, minimum) * self.ss

    def xy(self, pts):
        return [(x * self.ss, y * self.ss) for x, y in pts]

    def result(self):
        if self.ss == 1:
            return self.img
        return self.img.resize((self.w, self.h), Image.Resampling.BOX)

    # ----- primitives
    def stroke(self, pts, color, width, closed=False):
        if len(pts) < 2:
            return
        w = max(1, int(round(width)))
        p = list(pts) + ([pts[0], pts[1]] if closed else [])
        self.d.line(p, fill=color, width=w, joint='curve')
        if w >= 4 and not closed:
            r = w / 2
            for x, y in (pts[0], pts[-1]):
                self.d.ellipse((x - r, y - r, x + r, y + r), fill=color)

    def text(self, x, y, s, size, fill=(0, 0, 0, 255), halo=None, anchor='mm'):
        f = font(size)
        kw = {}
        if halo:
            kw = dict(stroke_width=max(1, int(round(size * 0.14))), stroke_fill=halo)
        try:
            self.d.text((x, y), s, font=f, fill=fill, anchor=anchor, **kw)
        except (ValueError, TypeError):
            self.d.text((x, y), s, font=f, fill=fill)

    def arrowhead(self, tip, ux, uy, size, color, width):
        for ang in (2.55, -2.55):
            c, s = math.cos(ang), math.sin(ang)
            vx, vy = ux * c - uy * s, ux * s + uy * c
            self.stroke([(tip[0] + vx * size, tip[1] + vy * size), tip], color, width)

    # ----- polygons
    def polygon(self, pts, lyr, selected=False):
        st = style_of(lyr)
        kind = st['kind']
        p = self.xy(pts)
        if len(p) < 3:
            return
        W, H = self.img.size
        x0 = max(0, int(min(x for x, _ in p)) - 2)
        y0 = max(0, int(min(y for _, y in p)) - 2)
        x1 = min(W, int(max(x for x, _ in p)) + 3)
        y1 = min(H, int(max(y for _, y in p)) + 3)
        if x1 > x0 and y1 > y0 and kind != 'outline':
            w, h = x1 - x0, y1 - y0
            local = [(x - x0, y - y0) for x, y in p]
            mask = Image.new('L', (w, h), 0)
            ImageDraw.Draw(mask).polygon(local, fill=255)
            tile = Image.new('RGBA', (w, h), (0, 0, 0, 0))
            if kind in ('fill', 'hatch_fill'):
                tile = Image.new('RGBA', (w, h), rgb(st['color2']))
                tile.putalpha(mask.point(lambda v: v * FILL_ALPHA // 255))
            if kind in ('hatch', 'hatch_fill', 'dots'):
                pat = Image.new('L', (w, h), 0)
                pd = ImageDraw.Draw(pat)
                # anchor the pattern to the page so it does not swim while panning
                ax = x0 - self.origin[0] * self.ss
                ay = y0 - self.origin[1] * self.ss
                if kind == 'dots':
                    gap = max(4, int(round(self.px(4.5, 6))))
                    r = max(1.0, self.px(0.45, 0.9))
                    sx = -int(ax) % gap
                    sy = -int(ay) % gap
                    for yy in range(sy - gap, h + gap, gap):
                        for xx in range(sx - gap, w + gap, gap):
                            pd.ellipse((xx - r, yy - r, xx + r, yy + r), fill=255)
                else:
                    gap = max(5, int(round(self.px(5.0, 8))))
                    lw = max(1, int(round(self.px(max(0.5, lyr['width'] * (1.1 if kind == 'hatch_fill' else 0.7)), 1.0))))
                    start = -int(ax + ay) % gap
                    for c in range(start - gap, w + h + gap, gap):
                        pd.line([(c - h, h), (c, 0)], fill=255, width=lw)
                hmask = ImageChops.multiply(mask, pat)
                hat = Image.new('RGBA', (w, h), rgb(st['color3']))
                hat.putalpha(hmask)
                tile = Image.alpha_composite(tile, hat)
            self.img.alpha_composite(tile, (x0, y0))
        ow = self.px(lyr['width'], 1.4)
        if selected:
            self.stroke(p, SELECT, ow + 5 * self.ss, closed=True)
        self.stroke(p, rgb(lyr['color']), ow, closed=True)

    # ----- lines
    def line(self, pts, lyr, selected=False):
        st = style_of(lyr)
        kind = st['kind']
        p = self.xy(pts)
        if len(p) < 2:
            return
        col = rgb(lyr['color'])
        w = self.px(lyr['width'], 1.4)
        if selected:
            self.stroke(p, SELECT, w + self.px(3, 6))
        if kind == 'solid':
            self.stroke(p, col, w)
        elif kind in ('dashed', 'long_dash'):
            on = self.px(4.5, 7)
            off = self.px(3.5, 5) if kind == 'dashed' else self.px(9, 12)
            for piece in _dashes(p, on, off):
                self.stroke(piece, col, w)
        elif kind.startswith('double_dashed'):
            gap = self.px(1.6, 2.4)
            thin = max(self.ss, self.px(lyr['width'] * 0.45, 1.0))
            if kind == 'double_dashed_band':
                self.stroke(p, rgb(st['color2']), gap * 2 + thin)
            on, off = self.px(5.5, 8), self.px(2.5, 4)
            for side in (gap, -gap):
                for piece in _dashes(_offset(p, side), on, off):
                    self.stroke(piece, col, thin)
            if kind == 'double_dashed_x':
                r = self.px(4.0, 6)
                step = self.px(34, 60)
                for x, y, ux, uy in _stations(p, step / 2, step):
                    for a in (0.785, -0.785):
                        c, s = math.cos(a), math.sin(a)
                        vx, vy = ux * c - uy * s, ux * s + uy * c
                        self.stroke([(x - vx * r, y - vy * r), (x + vx * r, y + vy * r)], col, thin * 1.4)
        elif kind == 'arrow':
            self.stroke(p, col, w)
            a, b = p[-2], p[-1]
            ln = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
            self.arrowhead(b, (b[0] - a[0]) / ln, (b[1] - a[1]) / ln, self.px(6.5, 10), col, w)
        elif kind == 'ticks':
            self.stroke(p, col, w)
            step = self.px(7, 10)
            tick = self.px(5, 7)
            for x, y, ux, uy in _stations(p, step / 2, step):
                self.stroke([(x, y), (x - uy * tick, y + ux * tick)], col, w)
        elif kind in ('gully', 'ridge'):
            step = self.px(9, 13)
            size = self.px(4.5, 7)
            thick = self.px(max(1.0, lyr['width'] * 0.8), 1.6)
            got = _stations(p, step / 2, step) or [(p[0][0], p[0][1], 1.0, 0.0)]
            for x, y, ux, uy in got:
                if kind == 'ridge':     # chevron pointing along the line
                    tip = (x + ux * size * 0.5, y + uy * size * 0.5)
                    self.arrowhead(tip, ux, uy, size, col, thick)
                else:                   # a ")" bracket across the line
                    arc = []
                    for k in range(-4, 5):
                        t = k / 4.0
                        bow = (1 - t * t) * size * 0.35
                        arc.append((x + ux * bow - uy * t * size * 0.8, y + uy * bow + ux * t * size * 0.8))
                    self.stroke(arc, col, thick)

    # ----- slope arrows
    def rotated_text(self, cx, cy, s, size, angle, fill, halo):
        """Text centred on (cx, cy), turned to `angle` degrees (counter-clockwise on screen)."""
        f = font(size)
        sw = max(1, int(round(size * 0.16)))
        probe = ImageDraw.Draw(Image.new('L', (1, 1)))
        try:
            x0, y0, x1, y1 = probe.textbbox((0, 0), s, font=f, stroke_width=sw)
        except (ValueError, TypeError):
            x0, y0, x1, y1 = 0, 0, int(size * 0.7 * len(s)), int(size * 1.2)
        tile = Image.new('RGBA', (x1 - x0 + 4, y1 - y0 + 4), (255, 255, 255, 0))
        ImageDraw.Draw(tile).text((2 - x0, 2 - y0), s, font=f, fill=fill, stroke_width=sw, stroke_fill=halo)
        if abs(angle) > 0.5:
            tile = tile.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
        px, py = int(round(cx - tile.size[0] / 2)), int(round(cy - tile.size[1] / 2))
        # blend only the piece that is on the picture: whole-picture blending is far too slow for thousands of labels
        x0, y0 = max(0, -px), max(0, -py)
        x1, y1 = min(tile.size[0], self.img.size[0] - px), min(tile.size[1], self.img.size[1] - py)
        if x1 > x0 and y1 > y0:
            self.img.alpha_composite(tile, (px + x0, py + y0), (x0, y0, x1, y1))

    def slope(self, pts, lyr, label='', selected=False):
        """A slope arrow as printed on the plan: thin shaft, open head, bold label lying along it.

        Everything is sized in PDF points with no on-screen minimum, so it grows and
        shrinks with the map exactly like the arrows already in the PDF.
        """
        p = self.xy(pts[:2])
        col = rgb(lyr['color'])
        w = max(1.0, self.px(lyr['width'] * 0.5))
        if len(p) < 2:
            return
        ln = math.hypot(p[1][0] - p[0][0], p[1][1] - p[0][1])
        if ln < 0.5:
            return
        ux, uy = (p[1][0] - p[0][0]) / ln, (p[1][1] - p[0][1]) / ln
        if selected:
            self.stroke(p, SELECT, w + self.px(2.5, 5))
        self.stroke(p, col, w)
        self.arrowhead(p[1], ux, uy, ln * 0.43, col, w)
        if label:
            size = self.px(7.9)
            if size >= 4 * self.ss:     # unreadable below this, as the PDF's own labels are
                # lie along the arrow, kept the right way up, on the side away from the page bottom
                angle = -math.degrees(math.atan2(uy, ux))
                if angle > 90:
                    angle -= 180
                elif angle < -90:
                    angle += 180
                nx, ny = -uy, ux
                if ny > 0 or (ny == 0 and nx > 0):
                    nx, ny = -nx, -ny
                off = self.px(6.2)
                mx, my = (p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2
                self.rotated_text(mx + nx * off, my + ny * off, label, size, angle, col, (255, 255, 255, 255))

    # ----- points
    def point(self, pt, lyr, label='', selected=False):
        st = style_of(lyr)
        kind = st['kind']
        x, y = pt[0] * self.ss, pt[1] * self.ss
        s = self.px(float(st['size']), 9)       # overall symbol size
        r = s / 2
        fill = rgb(lyr['color'])
        c2 = rgb(st['color2'])
        black = (0, 0, 0, 255)
        ow = max(self.ss, int(round(s * 0.09)))
        d = self.d
        if selected:
            g = r + 4 * self.ss
            d.ellipse((x - g, y - g, x + g, y + g), fill=(100, 215, 244, 150), outline=SELECT, width=self.ss * 2)
        if kind == 'circle':
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill, outline=c2, width=ow)
        elif kind == 'square':
            d.rectangle((x - r, y - r, x + r, y + r), fill=fill, outline=c2, width=ow)
        elif kind in LETTER_KINDS:
            box = (x - r, y - r, x + r, y + r)
            if kind == 'letter_square':
                d.rectangle(box, fill=fill, outline=c2, width=ow)
            else:
                d.ellipse(box, fill=fill, outline=c2, width=ow)
            if st['text']:
                self.text(x, y, st['text'][:2], s * (0.78 if kind == 'letter_square' else 0.62), black)
        elif kind == 'culvert':
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill, outline=black, width=max(self.ss, int(s * 0.11)))
            bw, bh = r * 0.62, max(1.0, s * 0.075)
            for off in (-s * 0.14, s * 0.14):
                d.rectangle((x - bw, y + off - bh, x + bw, y + off + bh), fill=c2)
        elif kind == 'asterisk':
            for color, wd in ((black, s * 0.30), (fill, s * 0.16)):
                for k in range(4):
                    a = k * math.pi / 4
                    vx, vy = math.cos(a) * r, math.sin(a) * r
                    self.stroke([(x - vx, y - vy), (x + vx, y + vy)], color, wd)
        elif kind == 'burst':
            star = []
            for k in range(24):
                rr = r if k % 2 == 0 else r * 0.68
                a = k * math.pi / 12 - math.pi / 2
                star.append((x + math.cos(a) * rr, y + math.sin(a) * rr))
            d.polygon(star, fill=fill, outline=c2)
        elif kind == 'star_circle':
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill)
            star = []
            for k in range(16):
                rr = r * 0.82 if k % 2 == 0 else r * 0.24
                a = k * math.pi / 8 - math.pi / 2
                star.append((x + math.cos(a) * rr, y + math.sin(a) * rr))
            d.polygon(star, fill=black)
        elif kind == 'hash':
            wd = s * 0.17
            for off in (-r * 0.32, r * 0.32):
                self.stroke([(x + off - r * 0.22, y + r), (x + off + r * 0.22, y - r)], fill, wd)
                self.stroke([(x - r * 0.85, y + off), (x + r * 0.85, y + off)], fill, wd)
        elif kind == 'house':
            d.polygon([(x - r, y - r * 0.1), (x, y - r), (x + r, y - r * 0.1), (x + r * 0.72, y - r * 0.1),
                       (x + r * 0.72, y + r), (x - r * 0.72, y + r), (x - r * 0.72, y - r * 0.1)], fill=fill)
            d.rectangle((x + r * 0.35, y - r, x + r * 0.62, y - r * 0.3), fill=fill)
        elif kind == 'warning':
            tri = [(x - r, y - r * 0.85), (x + r, y - r * 0.85), (x, y + r)]
            d.polygon(tri, fill=fill)
            self.stroke(tri, black, max(self.ss, s * 0.09), closed=True)
            self.text(x, y - r * 0.22, '!', s * 0.72, black)
        elif kind == 'cross':
            wd = s * 0.26
            self.stroke([(x - r * 1.15, y - r * 0.55), (x + r * 1.15, y + r * 0.55)], fill, wd)
            self.stroke([(x - r * 1.15, y + r * 0.55), (x + r * 1.15, y - r * 0.55)], fill, wd)
        elif kind == 'spoke_circle':
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill, outline=black, width=max(self.ss, int(s * 0.1)))
            for k in range(4):
                a = k * math.pi / 4
                vx, vy = math.cos(a) * r * 0.9, math.sin(a) * r * 0.9
                self.stroke([(x - vx, y - vy), (x + vx, y + vy)], black, max(self.ss, s * 0.06))
        elif kind == 'den':
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill, outline=black, width=max(self.ss, int(s * 0.07)))
            d.ellipse((x - r * 0.62, y - r * 0.3, x + r * 0.42, y + r * 0.28), fill=black)   # body
            d.ellipse((x + r * 0.2, y - r * 0.38, x + r * 0.72, y + r * 0.08), fill=black)   # head
            for lx in (-0.5, -0.2, 0.12, 0.34):                                               # legs
                d.rectangle((x + r * lx, y + r * 0.1, x + r * (lx + 0.16), y + r * 0.5), fill=black)
        elif kind == 'reach':
            curve = []
            for k in range(13):
                t = k / 12.0
                curve.append((x + math.sin(t * 2 * math.pi) * r * 0.32, y - r + t * 2 * r))
            self.stroke(curve, fill, s * 0.17)
        elif kind == 'swamp':
            wd = max(self.ss, s * 0.09)
            self.stroke([(x - r, y + r * 0.8), (x + r, y + r * 0.8)], fill, wd)
            for dx, top in ((-0.55, -0.1), (-0.12, -1.0), (0.35, -0.55), (0.7, 0.0)):
                self.stroke([(x, y + r * 0.8), (x + r * dx, y + r * top)], fill, wd * 0.8)
        if label and (kind not in LETTER_KINDS or isinstance(label, OwnLabel)):
            size = self.px(5.5, 10)
            self.text(x + r + size * 0.35, y, label, size, black, halo=(255, 255, 255, 255), anchor='lm')

    def caption(self, pts, label, area):
        """A label on a line (lying along its middle) or in an area."""
        size = self.px(7.9)
        if not label or size < 4 * self.ss:
            return
        p = self.xy(pts)
        if area:
            x, y = inside_point(p)
            angle = 0
        else:
            left = _length(p) / 2
            for a, b in zip(p, p[1:]):
                d = math.hypot(b[0] - a[0], b[1] - a[1])
                if d and left <= d:
                    break
                left -= d
            ux, uy = (b[0] - a[0]) / (d or 1), (b[1] - a[1]) / (d or 1)
            angle = -math.degrees(math.atan2(uy, ux))
            angle = angle - 180 if angle > 90 else angle + 180 if angle < -90 else angle
            nx, ny = (-uy, ux) if ux < 0 or (ux == 0 and uy > 0) else (uy, -ux)
            off = self.px(6.2)
            x, y = a[0] + ux * left + nx * off, a[1] + uy * left + ny * off
        self.rotated_text(x, y, label, size, angle, (0, 0, 0, 255), (255, 255, 255, 255))

    def feature(self, lyr, pts, label='', selected=False):
        geom = lyr['geometry']
        try:
            if geom == 'point':
                self.point(pts[0], lyr, label, selected)
            elif geom == 'slope':
                self.slope(pts, lyr, label, selected)
            elif geom == 'line':
                self.line(pts, lyr, selected)
                self.caption(pts, label, False)
            else:
                self.polygon(pts, lyr, selected)
                self.caption(pts, label, True)
        except Exception:
            pass    # one odd feature must never blank the whole map


def inside_point(p):
    """A spot well inside an outline: its centre, or the widest gap on the middle line when that falls outside."""
    area = cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(p, p[1:] + p[:1]):
        k = x0 * y1 - x1 * y0
        area, cx, cy = area + k, cx + (x0 + x1) * k, cy + (y0 + y1) * k
    if abs(area) < 1e-9:
        return sum(q[0] for q in p) / len(p), sum(q[1] for q in p) / len(p)
    cx, cy = cx / (3 * area), cy / (3 * area)
    hits = sorted(x0 + (cy - y0) * (x1 - x0) / (y1 - y0) for (x0, y0), (x1, y1) in zip(p, p[1:] + p[:1]) if (y0 > cy) != (y1 > cy))
    gaps = list(zip(hits[::2], hits[1::2]))
    if not gaps or any(a <= cx <= b for a, b in gaps):
        return cx, cy
    a, b = max(gaps, key=lambda g: g[1] - g[0])
    return (a + b) / 2, cy


def swatch(lyr, w=30, h=20, bg=None):
    """Small legend patch for the feature list."""
    geom = lyr['geometry']
    p = Painter((w, h), 1.0, ss=3)
    if bg:
        p.img.paste(rgb(bg), (0, 0, p.img.size[0], p.img.size[1]))
    if geom == 'point':
        st = style_of(lyr)
        scale = min(1.6, (min(w, h) - 3) / max(6.0, float(st['size'])))
        q = Painter((w, h), scale, ss=3)
        q.img = p.img
        q.d = ImageDraw.Draw(q.img)
        q.point((w / 2, h / 2), lyr)
        return q.result()
    if geom == 'slope':
        p.slope([(4, h / 2), (w - 5, h / 2)], lyr)
    elif geom == 'line':
        p.line([(2, h / 2), (w - 3, h / 2)], lyr)
    else:
        p.polygon([(2.5, 2.5), (w - 2.5, 2.5), (w - 2.5, h - 2.5), (2.5, h - 2.5)], lyr)
    return p.result()
