"""Save a copy of a PDF with the markups in it.

* Drawn as vector artwork in the legend symbology, on PDF layers ("GlyphPDF - <group>")
  that any PDF viewer can show, print and switch off.
* The markups themselves, attributes included, travel inside the file as an attachment,
  so GlyphPDF can turn them back into editable markups on another computer.
* Georeferencing is kept: the copy is the original file with an addition at its end, and
  the map frame entries are never touched. A page placed with control points has its
  georeferencing written into the copy.
"""
import io
import json
import math
import os

import pypdf
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject,
                           NumberObject, TextStringObject)

import geo
import pdfdoc
import symbols

ATTACHMENT = 'GlyphPDF markups.json'
FORMAT = 'glyphpdf-markups'
MARK = pdfdoc.MARK + b' markups'
LAYER = 'GlyphPDF - '
K = 0.5522847498        # circle as four curves
# advance widths of Helvetica Bold, characters 32-255, per 1000 units of text size
WIDTHS = (
          278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556,
          556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778,
          722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333,
          278, 333, 584, 556, 333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
          611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584, 278, 278, 278, 278, 278,
          278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278, 278,
          278, 278, 278, 278, 278, 278, 278, 278, 278, 333, 556, 556, 556, 556, 280, 556, 333, 737, 370, 556,
          584, 333, 737, 333, 400, 584, 333, 333, 333, 611, 556, 278, 333, 333, 365, 556, 834, 834, 834, 611,
          722, 722, 722, 722, 722, 722, 1000, 722, 667, 667, 667, 667, 278, 278, 278, 278, 722, 722, 778, 778,
          778, 778, 778, 584, 778, 722, 722, 722, 722, 667, 667, 611, 556, 556, 556, 556, 556, 556, 889, 556,
          556, 556, 556, 556, 278, 278, 278, 278, 611, 611, 611, 611, 611, 611, 611, 584, 611, 611, 611, 611,
          611, 556, 611, 556,
)


def text_width(text, size):
    return sum(WIDTHS[c - 32] if c >= 32 else 0 for c in text.encode('cp1252', 'replace')) * size / 1000


def _n(v):
    return ('%.3f' % v).rstrip('0').rstrip('.') or '0'


def _escape(text):
    raw = text.encode('cp1252', 'replace')
    return b''.join(b'\\' + bytes([c]) if c in b'()\\' else bytes([c]) if 32 <= c < 127 else b'\\%03o' % c for c in raw)


class Recorder:
    """Stands in for Pillow's ImageDraw and writes PDF drawing operators instead."""

    def __init__(self):
        self.out = []

    def op(self, *parts):
        self.out.append(' '.join(p if isinstance(p, str) else _n(p) for p in parts).encode('latin-1'))

    def colour(self, color, stroke):
        self.op(color[0] / 255, color[1] / 255, color[2] / 255, 'RG' if stroke else 'rg')

    def path(self, pts, closed=True):
        for i, (x, y) in enumerate(pts):
            self.op(x, y, 'l' if i else 'm')
        if closed:
            self.op('h')

    def paint(self, fill, outline, width):
        """Fill and outline the path just drawn."""
        if fill:
            self.colour(fill, False)
        if outline and width:
            self.colour(outline, True)
            self.op(width, 'w')
        self.op('B' if fill and outline and width else 'f' if fill else 'S' if outline and width else 'n')

    def polygon(self, pts, fill=None, outline=None, width=0.4):
        self.path(pts)
        self.paint(fill, outline, width)

    def rectangle(self, box, fill=None, outline=None, width=0):
        x0, y0, x1, y1 = box
        k = width / 2 if outline else 0         # Pillow draws the outline inside the box
        self.path([(x0 + k, y0 + k), (x1 - k, y0 + k), (x1 - k, y1 - k), (x0 + k, y1 - k)])
        self.paint(fill, outline, width)

    def ellipse(self, box, fill=None, outline=None, width=0):
        x0, y0, x1, y1 = box
        k = width / 2 if outline else 0
        cx, cy, a, b = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 - k, (y1 - y0) / 2 - k
        self.op(cx + a, cy, 'm')
        self.op(cx + a, cy + b * K, cx + a * K, cy + b, cx, cy + b, 'c')
        self.op(cx - a * K, cy + b, cx - a, cy + b * K, cx - a, cy, 'c')
        self.op(cx - a, cy - b * K, cx - a * K, cy - b, cx, cy - b, 'c')
        self.op(cx + a * K, cy - b, cx + a, cy - b * K, cx + a, cy, 'c')
        self.op('h')
        self.paint(fill, outline, width)


class PdfPainter(symbols.Painter):
    """The screen painter with its output redirected to PDF operators. Units are PDF points."""

    def __init__(self):
        self.ss, self.scale, self.origin = 1, 1.0, (0.0, 0.0)
        self.d = Recorder()

    def px(self, points, minimum=0.0):
        return points               # the on-screen minimums are for small zooms only

    def stroke(self, pts, color, width, closed=False):
        if len(pts) > 1:
            self.d.colour(color, True)
            self.d.op(max(0.15, width), 'w')
            self.d.path(pts, closed)
            self.d.op('S')

    def write(self, cx, cy, s, size, angle, fill, halo, halo_width, centred=True):
        """Bold text, vertically centred on (cx, cy); `angle` is counter-clockwise on the page."""
        width = text_width(s, size)
        a = math.radians(angle)
        c, n = math.cos(a), math.sin(a)
        dx, dy = (-width / 2 if centred else 0), 0.36 * size        # start of the baseline, before turning
        x, y = cx + dx * c + dy * n, cy - dx * n + dy * c
        place = (c, -n, -n, -c, x, y, 'Tm')     # the page is drawn y-down, so letters are flipped back
        for mode, color in ((1, halo), (0, fill)):
            if color:
                self.d.op('BT /GlyB', size, 'Tf', mode, 'Tr', *place)
                self.d.colour(color, mode == 1)
                if mode == 1:
                    self.d.op(halo_width * 2, 'w')
                self.d.out.append(b'(' + _escape(s) + b') Tj ET')

    def text(self, x, y, s, size, fill=(0, 0, 0, 255), halo=None, anchor='mm'):
        self.write(x, y, s, size, 0, fill, halo, size * 0.14, anchor[0] == 'm')

    def rotated_text(self, cx, cy, s, size, angle, fill, halo):
        self.write(cx, cy, s, size, angle, fill, halo, size * 0.16)

    def polygon(self, pts, lyr, selected=False):
        if len(pts) < 3:
            return
        st, d = symbols.style_of(lyr), self.d
        kind = st['kind']
        if kind in ('fill', 'hatch_fill'):
            d.op('q /GlyA gs')
            d.path(pts)
            d.paint(symbols.rgb(st['color2']), None, 0)
            d.op('Q')
        if kind in ('hatch', 'hatch_fill', 'dots'):
            x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
            y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
            d.op('q')
            d.path(pts)
            d.op('W n')
            d.colour(symbols.rgb(st['color3']), True)
            if kind == 'dots':              # rows of zero-length round dashes: dots, however large the area
                gap = 4.5
                d.op(0.9, 'w 1 J [0', gap, '] 0 d')
                y = math.ceil(y0 / gap) * gap
                while y <= y1:
                    d.op(math.floor(x0 / gap) * gap, y, 'm', x1, y, 'l')
                    y += gap
            else:
                gap = 5.0
                d.op(max(0.5, lyr['width'] * (1.1 if kind == 'hatch_fill' else 0.7)), 'w')
                c = math.ceil((x0 + y0) / gap) * gap
                while c <= x1 + y1:
                    d.op(c - y1, y1, 'm', c - y0, y0, 'l')
                    c += gap
            d.op('S Q')
        self.stroke(pts, symbols.rgb(lyr['color']), lyr['width'], closed=True)


# --------------------------------------------------------------------------
# Reading back
# --------------------------------------------------------------------------
def embedded(doc):
    """What an earlier save put in this PDF: {'fp', 'name', 'record', 'library'}, or None."""
    try:
        data = json.loads((doc.attachment(ATTACHMENT) or b'').decode('utf-8'))
    except ValueError:
        return None
    if isinstance(data, dict) and data.get('format') == FORMAT and isinstance(data.get('library'), str) and data.get('fp'):
        return data
    return None


# --------------------------------------------------------------------------
# Saving
# --------------------------------------------------------------------------
def _name(text):
    return NameObject('/' + text)


def _numbers(values):
    return ArrayObject(FloatObject('%.6f' % v) for v in values)


def _dict(**items):
    return DictionaryObject({_name(k): v for k, v in items.items()})


def _stream(writer, data, **items):
    out = DecodedStreamObject()
    out.set_data(data)
    for k, v in items.items():
        out[_name(k)] = v
    return writer._add_object(out.flate_encode() if len(data) > 200 else out)


def _own_dict(holder, key):
    """holder[key] as a dictionary that can be added to, created when it is missing."""
    if _name(key) not in holder:
        holder[_name(key)] = DictionaryObject()
    return holder[_name(key)]


def _resources(page):
    if '/Resources' not in page:            # inherited from the page tree: give the page its own copy
        found = pdfdoc.inherited(page, '/Resources')
        page[_name('Resources')] = DictionaryObject(dict.items(found)) if found is not None else DictionaryObject()
    return page['/Resources']


def _layers(writer):
    """{name: reference} of the PDF layers already in the file."""
    props = writer._root_object.get('/OCProperties')
    if props is None:
        return {}
    groups = props.get_object().get('/OCGs') or ArrayObject()
    out = {}
    for i in range(len(groups)):
        ref = list.__getitem__(groups, i)
        out.setdefault(str(ref.get_object().get('/Name', '')), ref)
    return out


def _add_layer(writer, name):
    props = _own_dict(writer._root_object, 'OCProperties')
    ref = writer._add_object(_dict(Type=_name('OCG'), Name=TextStringObject(name)))
    default = _own_dict(props, 'D')
    for holder, key in ((props, 'OCGs'), (default, 'Order'), (default, 'ON')):
        if _name(key) not in holder:
            holder[_name(key)] = ArrayObject()
        holder[_name(key)].append(ref)
    return ref


def _drop_attachment(writer):
    """Remove the data of an earlier save from the list of attached files."""
    def clean(node, depth=0):
        node = node.get_object()
        names = node.get('/Names')
        if isinstance(names, ArrayObject):
            keep = ArrayObject()
            for i in range(0, len(names) - 1, 2):
                spec = names[i + 1]
                title = str(spec.get('/UF') or spec.get('/F') or '') if isinstance(spec, DictionaryObject) else ''
                if ATTACHMENT not in (str(names[i]), title):
                    keep += [list.__getitem__(names, i), list.__getitem__(names, i + 1)]
            if len(keep) != len(names):
                node[_name('Names')] = keep
        for kid in (node.get('/Kids') or []) if depth < 20 else []:
            clean(kid, depth + 1)
    try:
        clean(writer._root_object['/Names']['/EmbeddedFiles'])
    except KeyError:
        pass


def _georeference(page, ref, zone):
    """Give a page that was placed with control points a real GeoPDF map frame."""
    m, w, h = pdfdoc.page_matrix(page)
    back = pdfdoc.invert(m)
    user = [pdfdoc.apply(back, x, y) for x, y in ((0, 0), (w, 0), (w, h), (0, h))]
    x0, x1 = min(p[0] for p in user), max(p[0] for p in user)
    y0, y1 = min(p[1] for p in user), max(p[1] for p in user)
    ground = ArrayObject()
    for u, v in ((0, 0), (0, 1), (1, 1), (1, 0)):
        lon, lat = ref.to_lonlat(*pdfdoc.apply(m, x0 + u * (x1 - x0), y0 + v * (y1 - y0)))
        ground += [FloatObject('%.10f' % lat), FloatObject('%.10f' % lon)]
    unit = [0, 0, 0, 1, 1, 1, 1, 0]
    page[_name('VP')] = ArrayObject([_dict(
        Type=_name('Viewport'), Name=TextStringObject('GlyphPDF'), BBox=_numbers((x0, y0, x1, y1)),
        Measure=_dict(Type=_name('Measure'), Subtype=_name('GEO'), Bounds=ArrayObject(NumberObject(n) for n in unit),
                      LPTS=ArrayObject(NumberObject(n) for n in unit), GPTS=ground,
                      GCS=_dict(Type=_name('PROJCS'), EPSG=NumberObject(geo.utm_epsg(zone)),
                                WKT=TextStringObject(geo.utm_prj_wkt(zone)))))])


def save_copy(source, target, pages, package, placed=None):
    """Write `target`: the PDF `source` with markups.

    pages    {page index: [(layer definition, page points, label), ...]}
    package  the dict that embedded() gives back later
    placed   {page index: (Georef, UTM zone)} for pages placed with control points
    Returns {'drawn': markups drawn, 'failed': markups that could not be drawn}.
    """
    with open(source, 'rb') as handle:
        original = handle.read()
    if pypdf.PdfReader(io.BytesIO(original), strict=False).is_encrypted:
        raise ValueError('This PDF is protected by its author, so nothing can be added to it.')
    writer = pypdf.PdfWriter(io.BytesIO(original), incremental=True)
    drawn = failed = 0
    pdfdoc.remove_ours(writer)
    layers, font = _layers(writer), None
    for index, items in sorted(pages.items()):
        page = writer.pages[index]
        by_group = {}
        order = {'polygon': 0, 'line': 1, 'slope': 2, 'point': 3}
        for lyr, pts, label in sorted(items, key=lambda i: order[i[0]['geometry']]):
            painter = by_group.setdefault(lyr.get('group') or 'Other', PdfPainter())
            before = len(painter.d.out)
            painter.d.op('q 1 j 1 J')
            painter.feature(lyr, [tuple(p) for p in pts], label)
            painter.d.op('Q')
            if len(painter.d.out) > before + 2:
                drawn += 1
            else:
                failed += 1
        if not by_group:
            continue
        if font is None:
            font = writer._add_object(_dict(Type=_name('Font'), Subtype=_name('Type1'), BaseFont=_name('Helvetica-Bold'),
                                            Encoding=_name('WinAnsiEncoding')))
        m, w, h = pdfdoc.page_matrix(page)
        to_user = pdfdoc.invert(m)
        forms = _own_dict(_resources(page), 'XObject')
        calls = []
        for group, painter in by_group.items():
            name = LAYER + group
            if name not in layers:
                layers[name] = _add_layer(writer, name)
            form = _stream(
                writer, b'\n'.join(painter.d.out), Type=_name('XObject'), Subtype=_name('Form'), FormType=NumberObject(1),
                BBox=_numbers((-40, -40, w + 40, h + 40)), Matrix=_numbers(to_user), OC=layers[name],
                Resources=_dict(Font=_dict(GlyB=font), ExtGState=_dict(GlyA=_dict(
                    Type=_name('ExtGState'), ca=FloatObject('%.4f' % (symbols.FILL_ALPHA / 255))))))
            forms[_name('GlyphPDF%d' % form.idnum)] = form
            calls.append('q /GlyphPDF%d Do Q' % form.idnum)
        # the page's own drawing is fenced off, so nothing it leaves behind can shift the markups
        page[_name('Contents')] = ArrayObject(
            [_stream(writer, MARK + b' start\nq\n')] + pdfdoc.content_streams(page)
            + [_stream(writer, MARK + b'\nQ\n' + '\n'.join(calls).encode() + b'\n')])
    for index, (ref, zone) in (placed or {}).items():
        _georeference(writer.pages[index], ref, zone)
    _drop_attachment(writer)
    writer.add_attachment(ATTACHMENT, json.dumps(package, ensure_ascii=False).encode('utf-8'))
    tmp = target + '.saving'
    try:
        with open(tmp, 'wb') as handle:
            writer.write(handle)
            handle.flush()
            os.fsync(handle.fileno())
        check = pdfdoc.Doc(tmp)             # prove the copy opens and carries the data before keeping it
        try:
            if embedded(check) != json.loads(json.dumps(package)) or not check.data.startswith(original):
                raise ValueError('the copy could not be verified')
            check.render(min(pages or [0]), 0.2, check.rect(min(pages or [0])))
        finally:
            check.close()
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return {'drawn': drawn, 'failed': failed}
