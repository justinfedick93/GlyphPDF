"""Toolbar icons for GlyphPDF, drawn in code so the program needs no image files.

Each icon is sketched on a 100 x 100 grid in a dark line colour with one blue
accent, rendered large and scaled down so the edges are smooth at any size.
"""
import math

from PIL import Image, ImageDraw, ImageFont

INK = (59, 66, 74, 255)
BLUE = (11, 107, 203, 255)
RED = (196, 43, 28, 255)
SS = 6          # drawing scale: the grid is rendered 6x and scaled down


class Pen:
    def __init__(self):
        self.img = Image.new('RGBA', (100 * SS, 100 * SS), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)

    def line(self, pts, color=INK, w=7, closed=False):
        p = [(x * SS, y * SS) for x, y in pts]
        if closed:
            p += [p[0], p[1]]
        self.d.line(p, fill=color, width=int(w * SS), joint='curve')
        r = w * SS / 2
        if not closed:
            for x, y in (p[0], p[-1]):
                self.d.ellipse((x - r, y - r, x + r, y + r), fill=color)

    def poly(self, pts, fill=None, outline=INK, w=7):
        p = [(x * SS, y * SS) for x, y in pts]
        if fill:
            self.d.polygon(p, fill=fill)
        if outline:
            self.line(pts, outline, w, closed=True)

    def rect(self, x0, y0, x1, y1, fill=None, outline=INK, w=7, r=0):
        box = (x0 * SS, y0 * SS, x1 * SS, y1 * SS)
        self.d.rounded_rectangle(box, radius=r * SS, fill=fill, outline=outline, width=int(w * SS) if outline else 0)

    def circle(self, cx, cy, r, fill=None, outline=INK, w=7):
        box = ((cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS)
        self.d.ellipse(box, fill=fill, outline=outline, width=int(w * SS) if outline else 0)

    def arc(self, cx, cy, r, a0, a1, color=INK, w=7):
        box = ((cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS)
        self.d.arc(box, a0, a1, fill=color, width=int(w * SS))

    def head(self, tip, angle, size=16, color=INK, w=7):
        """Open arrowhead at `tip`, pointing along `angle` degrees (0 = right, 90 = down)."""
        for da in (150, -150):
            a = math.radians(angle + da)
            self.line([(tip[0] + math.cos(a) * size, tip[1] + math.sin(a) * size), tip], color, w)

    def arrow(self, a, b, color=INK, w=7, size=16):
        self.line([a, b], color, w)
        self.head(b, math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])), size, color, w)

    def text(self, cx, cy, s, size, color=INK):
        f = None
        for name in ('segoeuib.ttf', 'arialbd.ttf', 'DejaVuSans-Bold.ttf', 'LiberationSans-Bold.ttf'):
            try:
                f = ImageFont.truetype(name, int(size * SS))
                break
            except OSError:
                continue
        if f is None:
            return False
        self.d.text((cx * SS, cy * SS), s, font=f, fill=color, anchor='mm')
        return True

    def out(self, px):
        return self.img.resize((px, px), Image.Resampling.LANCZOS)


def _open(p):
    p.poly([(10, 26), (38, 26), (47, 36), (86, 36), (86, 80), (10, 80)])
    p.line([(10, 48), (86, 48)], BLUE)


def _import(p):
    p.line([(14, 60), (14, 84), (86, 84), (86, 60)])
    p.arrow((50, 12), (50, 62), BLUE)


def _explore(p):
    for a, b in (((50, 50), (50, 12)), ((50, 50), (50, 88)), ((50, 50), (12, 50)), ((50, 50), (88, 50))):
        p.arrow(a, b, INK, 7, 13)
    p.circle(50, 50, 7, fill=BLUE, outline=None)


def _zoom(p, plus):
    p.circle(42, 42, 28)
    p.line([(63, 63), (88, 88)], INK, 10)
    p.line([(29, 42), (55, 42)], BLUE)
    if plus:
        p.line([(42, 29), (42, 55)], BLUE)


def _full(p):
    p.rect(30, 22, 70, 78, w=6)
    for cx, cy, dx, dy in ((12, 12, 1, 1), (88, 12, -1, 1), (12, 88, 1, -1), (88, 88, -1, -1)):
        p.line([(cx + dx * 16, cy), (cx, cy), (cx, cy + dy * 16)], BLUE)


def _width(p):
    p.line([(12, 16), (12, 84)])
    p.line([(88, 16), (88, 84)])
    p.arrow((50, 50), (26, 50), BLUE, 7, 13)
    p.arrow((50, 50), (74, 50), BLUE, 7, 13)


def _text(p):
    p.line([(14, 20), (62, 20)], INK, 9)
    p.line([(38, 20), (38, 82)], INK, 9)
    p.line([(78, 34), (78, 86)], BLUE, 6)
    p.line([(70, 34), (86, 34)], BLUE, 6)
    p.line([(70, 86), (86, 86)], BLUE, 6)


def _gear(p):
    for k in range(8):
        a = math.radians(k * 45)
        p.line([(50 + math.cos(a) * 26, 50 + math.sin(a) * 26), (50 + math.cos(a) * 40, 50 + math.sin(a) * 40)], INK, 11)
    p.circle(50, 50, 28, w=8)
    p.circle(50, 50, 9, fill=BLUE, outline=None)


def _select(p):
    p.poly([(24, 10), (24, 76), (41, 60), (53, 88), (65, 83), (53, 56), (76, 56)], fill=(255, 255, 255, 255), w=6)


def _clear(p):
    for a, b in (((14, 14), (32, 14)), ((46, 14), (64, 14)), ((14, 14), (14, 32)), ((14, 46), (14, 64)),
                 ((78, 14), (86, 14)), ((86, 14), (86, 30)), ((14, 78), (14, 86)), ((14, 86), (30, 86))):
        p.line([a, b], INK, 6)
    p.line([(52, 52), (88, 88)], RED, 8)
    p.line([(88, 52), (52, 88)], RED, 8)


def _create(p):
    p.poly([(16, 84), (22, 62), (64, 20), (80, 36), (38, 78)], w=6)
    p.line([(56, 28), (72, 44)], INK, 6)
    p.line([(72, 78), (94, 78)], BLUE, 8)
    p.line([(83, 67), (83, 89)], BLUE, 8)


def _modify(p):
    pts = [(18, 70), (34, 22), (78, 30), (84, 78)]
    p.poly(pts, w=6)
    for x, y in pts:
        p.rect(x - 9, y - 9, x + 9, y + 9, fill=(255, 255, 255, 255), outline=BLUE, w=5)


def _table(p):
    p.rect(12, 16, 88, 84, w=6, r=4)
    p.rect(12, 16, 88, 36, fill=BLUE, outline=BLUE, w=6, r=4)
    p.line([(12, 52), (88, 52)], INK, 5)
    p.line([(12, 68), (88, 68)], INK, 5)
    p.line([(40, 36), (40, 84)], INK, 5)


def _trash(p):
    p.line([(14, 26), (86, 26)], RED, 8)
    p.line([(38, 26), (38, 14), (62, 14), (62, 26)], RED, 7)
    p.line([(22, 26), (28, 88), (72, 88), (78, 26)], INK, 7)
    p.line([(42, 42), (43, 74)], INK, 5)
    p.line([(58, 42), (57, 74)], INK, 5)


def _undo(p, flip=False):
    q = Pen()
    q.arc(54, 56, 30, 200, 70, INK, 8)
    q.head((26, 45), 115, 20, BLUE, 8)
    q.line([(26, 45), (27, 46)], BLUE, 8)
    img = q.img.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if flip else q.img
    p.img.alpha_composite(img)


def _snap(p):
    p.line([(50, 8), (50, 34)])
    p.line([(50, 66), (50, 92)])
    p.line([(8, 50), (34, 50)])
    p.line([(66, 50), (92, 50)])
    p.rect(36, 36, 64, 64, fill=(255, 255, 255, 255), outline=BLUE, w=7)


def _pin(p):
    pts = []
    for k in range(0, 181, 12):
        a = math.radians(180 + k)
        pts.append((50 + math.cos(a) * 28, 40 + math.sin(a) * 28))
    pts += [(50, 92)]
    p.poly(pts, w=7)
    p.circle(50, 40, 10, fill=BLUE, outline=None)


def _share(p):
    p.line([(14, 52), (14, 86), (86, 86), (86, 52)])
    p.arrow((50, 66), (50, 14), BLUE)


def _pick(p):
    for a, b in (((12, 14), (30, 14)), ((44, 14), (62, 14)), ((76, 14), (76, 30)), ((12, 28), (12, 46)),
                 ((12, 60), (12, 76)), ((12, 76), (30, 76))):
        p.line([a, b])
    p.circle(38, 42, 9, fill=BLUE, outline=None)
    p.arrow((68, 92), (68, 46), BLUE)


def _pdf(p):
    p.line([(24, 10), (58, 10), (78, 30), (78, 90), (24, 90)], closed=True)
    p.line([(58, 10), (58, 30), (78, 30)], INK, 5)
    p.line([(34, 74), (46, 54), (56, 64), (68, 44)], BLUE)


def _check(p):
    p.line([(14, 26), (52, 26)])
    p.line([(14, 50), (40, 50)])
    p.line([(14, 74), (34, 74)])
    p.line([(48, 64), (62, 80), (90, 36)], BLUE, 10)


def _thismap(p):
    p.line([(10, 24), (36, 12), (64, 24), (90, 12), (90, 76), (64, 88), (36, 76), (10, 88)], closed=True)
    p.circle(50, 46, 14, None, BLUE)
    p.line([(50, 60), (50, 76)], BLUE)


def _globe(p):
    p.circle(50, 50, 38)
    p.line([(12, 50), (88, 50)], INK, 5)
    p.d.ellipse(((50 - 17) * SS, 12 * SS, (50 + 17) * SS, 88 * SS), outline=BLUE, width=5 * SS)


def _list(p):
    for y in (24, 50, 76):
        p.circle(18, y, 6, fill=BLUE, outline=None)
        p.line([(36, y), (88, y)], INK, 7)


def _restore(p):
    p.arc(52, 52, 36, 150, 100, INK, 8)
    p.head((18, 62), 100, 18, INK, 8)
    p.line([(52, 30), (52, 54), (68, 64)], BLUE, 7)


def _library(p):
    p.rect(12, 18, 32, 86, w=6)
    p.rect(36, 18, 56, 86, w=6)
    p.poly([(63, 28), (80, 22), (94, 80), (77, 86)], outline=BLUE, w=6)


def _layers(p):
    p.poly([(50, 44), (90, 62), (50, 80), (10, 62)], w=6)
    p.poly([(50, 20), (90, 38), (50, 56), (10, 38)], fill=(255, 255, 255, 255), outline=BLUE, w=6)


def _update(p):
    p.arc(50, 50, 36, 300, 200, INK, 8)
    p.head((68, 19), 20, 18, INK, 8)
    p.arrow((50, 30), (50, 66), BLUE, 8, 14)


def _help(p):
    p.circle(50, 50, 38)
    if not p.text(50, 52, '?', 50, BLUE):
        p.line([(40, 38), (50, 30), (60, 38), (50, 54)], BLUE)
        p.circle(50, 68, 4, fill=BLUE, outline=None)


def _back(p):
    p.arrow((78, 50), (22, 50), INK, 9, 22)


def _fwd(p):
    p.arrow((22, 50), (78, 50), INK, 9, 22)


def _sheet(p, x0=24, y0=10, x1=76, y1=90):
    p.poly([(x0, y0), (x1 - 18, y0), (x1, y0 + 18), (x1, y1), (x0, y1)], fill=(255, 255, 255, 255))


def _save(p, more=False):
    p.poly([(14, 14), (72, 14), (86, 28), (86, 86), (14, 86)], fill=(255, 255, 255, 255))
    p.rect(32, 14, 66, 36)
    p.rect(28, 54, 72, 86, fill=BLUE, outline=None)
    if more:
        p.line([(80, 62), (80, 94)], BLUE, 9)
        p.line([(64, 78), (96, 78)], BLUE, 9)


def _print(p):
    p.rect(28, 10, 72, 36, fill=(255, 255, 255, 255))
    p.rect(12, 36, 88, 70, fill=(255, 255, 255, 255), r=6)
    p.rect(28, 58, 72, 90, fill=(255, 255, 255, 255), outline=BLUE)
    p.line([(38, 74), (62, 74)], BLUE, 5)


def _find(p):
    p.circle(42, 42, 27)
    p.line([(62, 62), (86, 86)], BLUE, 11)


def _actual(p):
    _sheet(p)
    p.text(50, 56, '1:1', 30, BLUE)


def _letters(p, how):
    if how == 'highlight':
        p.rect(10, 26, 90, 78, fill=(255, 224, 70, 255), outline=None)
    p.text(50, 50, 'Ab', 54)
    if how == 'underline':
        p.line([(14, 84), (86, 84)], BLUE, 8)
    elif how == 'strike':
        p.line([(10, 54), (90, 54)], RED, 7)


def _note(p):
    p.poly([(12, 16), (88, 16), (88, 66), (48, 66), (30, 86), (30, 66), (12, 66)], fill=(255, 236, 130, 255))
    p.line([(28, 33), (72, 33)], w=5)
    p.line([(28, 49), (60, 49)], w=5)


def _textbox(p):
    p.rect(12, 20, 88, 80, fill=(255, 255, 255, 255), outline=BLUE)
    p.text(50, 50, 'T', 50)


def _stamp(p):
    p.circle(50, 24, 14, fill=(255, 255, 255, 255))
    p.line([(50, 38), (50, 58)], w=12)
    p.rect(20, 56, 80, 72, fill=(255, 255, 255, 255))
    p.line([(20, 88), (80, 88)], BLUE, 8)


def _sign(p):
    p.line([(10, 62), (24, 34), (32, 30), (30, 48), (22, 66), (30, 66), (44, 46), (44, 64), (56, 48), (58, 64), (72, 56), (90, 54)], BLUE, 6)
    p.line([(10, 84), (90, 84)], w=5)


def _picture(p):
    p.rect(10, 18, 90, 82, fill=(255, 255, 255, 255))
    p.circle(32, 38, 8, fill=(255, 190, 60, 255), outline=None)
    p.poly([(18, 75), (42, 48), (56, 62), (68, 50), (83, 75)], fill=BLUE, outline=None)


def _turn(p, right):
    f = (lambda x: x) if right else (lambda x: 100 - x)
    p.poly([(f(30), 44), (f(74), 44), (f(74), 90), (f(30), 90)], fill=(255, 255, 255, 255))
    p.arc(50, 46, 32, *((190, 300) if right else (240, 350)), color=BLUE, w=8)
    p.head((f(70), 20), 50 if right else 130, 18, BLUE, 8)


def _pages(p, how):
    if how == 'combine':
        _sheet(p, 8, 10, 44, 56)
        _sheet(p, 56, 10, 92, 56)
        p.arrow((50, 60), (50, 92), BLUE, 9, 18)
    elif how == 'split':
        _sheet(p, 30, 8, 70, 50)
        p.arrow((40, 58), (20, 88), BLUE, 8, 17)
        p.arrow((60, 58), (80, 88), BLUE, 8, 17)
    else:
        _sheet(p, 14, 10, 62, 90)
        if how == 'extract':
            p.arrow((40, 50), (94, 50), BLUE, 9, 20)
        elif how == 'insert':
            p.arrow((94, 50), (40, 50), BLUE, 9, 20)
        else:
            p.line([(78, 34), (78, 66)], BLUE, 9)
            p.line([(62, 50), (94, 50)], BLUE, 9)


def _paper(p):
    p.rect(18, 10, 82, 90, fill=(255, 255, 255, 255), outline=(138, 146, 155, 255), w=5)


def _editpage(p):
    _paper(p)
    for y in (28, 42):
        p.line([(30, y), (70, y)], (138, 146, 155, 255), 6)
    p.line([(40, 82), (88, 34)], BLUE, 13)
    p.line([(32, 90), (40, 82)], BLUE, 7)


def _field(p, what):
    """Form fields: a box with something in it."""
    if what in ('check', 'radio'):
        p.d.ellipse([v * SS for v in (18, 18, 82, 82)], outline=BLUE, width=7 * SS)
        p.d.ellipse([v * SS for v in (36, 36, 64, 64)], fill=BLUE)
        return
    p.rect(8, 30, 92, 70, fill=(255, 255, 255, 255), outline=BLUE, w=6)
    if what == 'text':
        p.line([(22, 40), (22, 60)], (70, 78, 86, 255), 6)
    elif what == 'choice':
        p.line([(62, 45), (72, 56), (82, 45)], BLUE, 7)
        p.line([(20, 50), (48, 50)], (138, 146, 155, 255), 6)
    elif what == 'find':
        p.line([(20, 58), (54, 58)], (138, 146, 155, 255), 5)
        p.d.ellipse([v * SS for v in (48, 34, 80, 66)], outline=(224, 122, 0, 255), width=7 * SS)
        p.line([(76, 62), (94, 82)], (224, 122, 0, 255), 9)
    elif what == 'next':
        p.arrow((20, 50), (80, 50), BLUE, 7, 20)


def _date(p):
    p.rect(14, 20, 86, 86, fill=(255, 255, 255, 255), outline=BLUE, w=6)
    p.line([(14, 38), (86, 38)], BLUE, 9)
    for x in (32, 68):
        p.line([(x, 10), (x, 26)], BLUE, 7)
    for y in (54, 70):
        for x in (32, 50, 68):
            p.line([(x - 2, y), (x + 2, y)], (70, 78, 86, 255), 7)


def _band(p, what):
    _paper(p)
    if what == 'header':
        for y in (22, 79):
            p.line([(30, y), (70, y)], BLUE, 8)
    elif what == 'watermark':
        p.line([(30, 76), (70, 24)], (28, 111, 190, 110), 16)
    else:                                       # flat: a page that is finished
        p.line([(32, 52), (46, 66), (70, 36)], BLUE, 9)


def _grow(p, more):
    p.line([(14, 84), (40, 16), (66, 84)], (70, 78, 86, 255), 8)
    p.line([(24, 60), (56, 60)], (70, 78, 86, 255), 7)
    p.line([(72, 30), (96, 30)], BLUE, 8)
    if more:
        p.line([(84, 18), (84, 42)], BLUE, 8)


def _color(p):
    p.line([(28, 62), (50, 10), (72, 62)], (70, 78, 86, 255), 8)
    p.line([(36, 44), (64, 44)], (70, 78, 86, 255), 7)
    p.rect(16, 76, 84, 92, fill=(224, 49, 49, 255), outline=(224, 49, 49, 255), w=1)


def _swap(p):
    p.arrow((12, 34), (86, 34), BLUE, 8, 22)
    p.arrow((88, 66), (14, 66), BLUE, 8, 22)


def _copy(p):
    p.rect(12, 10, 62, 70, fill=(255, 255, 255, 255), outline=(138, 146, 155, 255), w=6)
    p.rect(36, 30, 88, 90, fill=(255, 255, 255, 255), outline=BLUE, w=6)


def _eye(p):
    p.d.ellipse([v * SS for v in (6, 26, 94, 74)], outline=BLUE, width=7 * SS)
    p.d.ellipse([v * SS for v in (36, 36, 64, 64)], fill=BLUE)


def _ruler(p):
    p.rect(6, 34, 94, 66, fill=(255, 255, 255, 255), outline=BLUE, w=6)
    for n, x in enumerate(range(20, 90, 12)):
        p.line([(x, 38), (x, 54 if n % 2 else 48)], (70, 78, 86, 255), 4)


def _area(p):
    p.line([(18, 30), (62, 14), (88, 56), (50, 88), (14, 70), (18, 30)], BLUE, 7)
    p.line([(40, 50), (62, 50)], (224, 122, 0, 255), 7)


def _scale(p):
    p.line([(10, 62), (90, 62)], BLUE, 8)
    for x in (10, 50, 90):
        p.line([(x, 46), (x, 76)], BLUE, 7)


def _compare(p):
    p.rect(8, 12, 56, 76, fill=(255, 255, 255, 255), outline=(224, 49, 49, 255), w=6)
    p.rect(42, 26, 92, 90, fill=(255, 255, 255, 255), outline=BLUE, w=6)


def _folder(p):
    p.line([(10, 78), (10, 22), (38, 22), (46, 34), (82, 34), (82, 50)], (224, 156, 20, 255), 7)
    p.line([(10, 78), (46, 78)], (224, 156, 20, 255), 7)
    p.d.ellipse([v * SS for v in (48, 46, 78, 76)], outline=BLUE, width=7 * SS)
    p.line([(74, 72), (92, 90)], BLUE, 9)


def _redact(p):
    _paper(p)
    p.line([(30, 28), (70, 28)], (138, 146, 155, 255), 6)
    p.rect(28, 40, 72, 58, fill=(20, 20, 20, 255), outline=(20, 20, 20, 255), w=1)
    p.line([(30, 72), (60, 72)], (138, 146, 155, 255), 6)


def _lock(p, closed):
    p.line([(32, 50), (32, 30), (40, 18), (60, 18), (68, 30), (68, 50 if closed else 34)], (70, 78, 86, 255), 8)
    p.rect(20, 48, 80, 90, fill=BLUE, outline=BLUE, w=2)


def _moon(p):
    p.d.ellipse([v * SS for v in (16, 14, 84, 82)], fill=BLUE)
    p.d.ellipse([v * SS for v in (38, 4, 98, 64)], fill=(0, 0, 0, 0))


def _cloud(p):
    import annots
    p.line([(x, y) for x, y in annots.cloud((18, 28, 82, 72))] + [annots.cloud((18, 28, 82, 72))[0]], BLUE, 6)


DRAW = {
    'ruler': _ruler, 'area': _area, 'scale': _scale, 'compare': _compare, 'folder': _folder, 'redact': _redact, 'lock': lambda p: _lock(p, True),
    'unlock': lambda p: _lock(p, False), 'moon': _moon, 'cloud': _cloud,
    'editpage': _editpage, 'field': lambda p: _field(p, 'text'), 'choice': lambda p: _field(p, 'choice'), 'radio': lambda p: _field(p, 'radio'),
    'findfields': lambda p: _field(p, 'find'), 'next': lambda p: _field(p, 'next'), 'date': _date, 'header': lambda p: _band(p, 'header'),
    'watermark': lambda p: _band(p, 'watermark'), 'flat': lambda p: _band(p, 'flat'), 'bigger': lambda p: _grow(p, True), 'smaller': lambda p: _grow(p, False),
    'color': _color, 'swap': _swap, 'copy': _copy, 'eye': _eye, 'settings': _gear,
    'save': _save, 'saveas': lambda p: _save(p, True), 'print': _print, 'find': _find, 'actual': _actual,
    'highlight': lambda p: _letters(p, 'highlight'), 'underline': lambda p: _letters(p, 'underline'), 'strike': lambda p: _letters(p, 'strike'),
    'note': _note, 'textbox': _textbox, 'line': lambda p: p.line([(16, 84), (84, 16)], BLUE, 8),
    'arrow': lambda p: p.arrow((16, 84), (82, 18), BLUE, 8, 28), 'rect': lambda p: p.rect(12, 24, 88, 76, outline=BLUE),
    'ellipse': lambda p: p.d.ellipse([v * SS for v in (10, 24, 90, 76)], outline=BLUE, width=7 * SS), 'stamp': _stamp, 'sign': _sign,
    'picture': _picture, 'rot_left': lambda p: _turn(p, False), 'rot_right': lambda p: _turn(p, True),
    'extract': lambda p: _pages(p, 'extract'), 'insert': lambda p: _pages(p, 'insert'), 'blank': lambda p: _pages(p, 'blank'),
    'combine': lambda p: _pages(p, 'combine'), 'split': lambda p: _pages(p, 'split'),
    'open': _open, 'import': _import, 'explore': _explore, 'zoom_in': lambda p: _zoom(p, True),
    'zoom_out': lambda p: _zoom(p, False), 'full': _full, 'width': _width, 'text': _text, 'gear': _gear,
    'select': _select, 'clear': _clear, 'create': _create, 'modify': _modify, 'table': _table,
    'trash': _trash, 'undo': _undo, 'redo': lambda p: _undo(p, True), 'snap': _snap, 'pin': _pin,
    'share': _share, 'globe': _globe, 'pdf': _pdf, 'pick': _pick, 'check': _check, 'thismap': _thismap, 'list': _list, 'restore': _restore, 'library': _library,
    'layers': _layers, 'update': _update, 'help': _help, 'back': _back, 'fwd': _fwd,
}
_cache = {}


def icon(name, px=28):
    """PIL image of a named icon."""
    key = (name, px)
    if key not in _cache:
        pen = Pen()
        DRAW[name](pen)
        _cache[key] = pen.out(px)
    return _cache[key]


def checkbox(on, px=16, partial=False):
    key = ('check', on, partial, px)
    if key not in _cache:
        p = Pen()
        if on or partial:
            p.rect(8, 8, 92, 92, fill=BLUE, outline=BLUE, w=6, r=14)
            if partial:
                p.line([(28, 50), (72, 50)], (255, 255, 255, 255), 12)
            else:
                p.line([(26, 52), (43, 68), (74, 32)], (255, 255, 255, 255), 12)
        else:
            p.rect(8, 8, 92, 92, fill=(255, 255, 255, 255), outline=(138, 146, 155, 255), w=7, r=14)
        _cache[key] = p.out(px)
    return _cache[key]
