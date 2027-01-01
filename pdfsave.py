"""Save a copy of a PDF with the markups in it.

* Drawn as vector artwork in the legend symbology, on PDF layers ("GlyphPDF - <group>")
  that any PDF viewer can show, print and switch off.
* The markups themselves, attributes included, travel inside the file as an attachment,
  so GlyphPDF can turn them back into editable markups on another computer.
* Georeferencing is kept: the copy is the original file with an addition at its end, and
  the map frame entries are never touched. A page placed with control points has its
  georeferencing written into the copy.
"""
import json
import math
import os
import shutil

try:
    import pymupdf as fitz
except ImportError:
    import fitz

import geo
import symbols

ATTACHMENT = 'GlyphPDF markups.json'
FORMAT = 'glyphpdf-markups'
MARK = b'%GlyphPDF markups'
LAYER = 'GlyphPDF - '
K = 0.5522847498        # circle as four curves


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
        width = fitz.get_text_length(s, 'hebo', size)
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
        if ATTACHMENT not in doc.embfile_names():
            return None
        data = json.loads(doc.embfile_get(ATTACHMENT).decode('utf-8'))
    except Exception:
        return None
    if isinstance(data, dict) and data.get('format') == FORMAT and isinstance(data.get('library'), str) and data.get('fp'):
        return data
    return None


def remove_drawn(doc):
    """Take the drawn markups off the pages (they stay as data). Returns how many pages had some."""
    n = 0
    for page in doc:
        keep, drop = [], 0
        for xref in page.get_contents():
            if doc.xref_stream(xref).lstrip().startswith(MARK):
                drop += 1
            else:
                keep.append(xref)
        if drop:
            doc.xref_set_key(page.xref, 'Contents', '[%s]' % ' '.join('%d 0 R' % x for x in keep))
            n += 1
    return n


# --------------------------------------------------------------------------
# Saving
# --------------------------------------------------------------------------
def _resource(doc, page, kind, name, xref):
    """Add one entry to the page's resources, wherever this PDF keeps them."""
    holder, path = page.xref, 'Resources'
    what, value = doc.xref_get_key(holder, path)
    if what == 'null':                          # inherited from the page tree: give the page its own copy
        up = page.xref
        for _ in range(50):
            t, v = doc.xref_get_key(up, 'Parent')
            if t != 'xref':
                break
            up = int(v.split()[0])
            what, value = doc.xref_get_key(up, 'Resources')
            if what != 'null':
                break
        value = value if what in ('xref', 'dict') else '<<>>'
        doc.xref_set_key(page.xref, 'Resources', value)
        what = what if what in ('xref', 'dict') else 'dict'
    if what == 'xref':
        holder, path = int(value.split()[0]), ''
    path = (path + '/' if path else '') + kind
    what, value = doc.xref_get_key(holder, path)
    if what == 'xref':
        holder, path = int(value.split()[0]), ''
    elif what == 'null':
        doc.xref_set_key(holder, path, '<<>>')
    doc.xref_set_key(holder, (path + '/' if path else '') + name, '%d 0 R' % xref)


def _stream(doc, obj, data):
    xref = doc.get_new_xref()
    doc.update_object(xref, obj)
    doc.update_stream(xref, data)
    return xref


def _pdf_text(text):
    return '<FEFF%s>' % text.encode('utf-16-be').hex().upper()


def _write_georeference(doc, page, ref, zone):
    """Give a page that was placed with control points a real GeoPDF map frame."""
    r = page.rect
    inv = ~page.transformation_matrix
    box = fitz.Rect(page.cropbox)
    corners = []
    user = [fitz.Point(p) * inv for p in (r.bl, r.tl, r.tr, r.br)]
    x0, x1 = min(p.x for p in user), max(p.x for p in user)
    y0, y1 = min(p.y for p in user), max(p.y for p in user)
    frame = ((0, 0), (0, 1), (1, 1), (1, 0))
    for u, v in frame:
        p = fitz.Point(x0 + u * (x1 - x0), y0 + v * (y1 - y0)) * page.transformation_matrix
        lon, lat = ref.to_lonlat(p.x, p.y)
        corners += ['%.10f' % lat, '%.10f' % lon]
    wkt = geo.utm_prj_wkt(zone).replace('(', '\\(').replace(')', '\\)')
    doc.xref_set_key(page.xref, 'VP', (
        '[<</Type/Viewport/Name(GlyphPDF)/BBox[%s %s %s %s]/Measure<</Type/Measure/Subtype/GEO'
        '/Bounds[0 0 0 1 1 1 1 0]/LPTS[0 0 0 1 1 1 1 0]/GPTS[%s]/GCS<</Type/PROJCS/EPSG %d/WKT(%s)>>>>>>]') % (
            _n(x0), _n(y0), _n(x1), _n(y1), ' '.join(corners), geo.utm_epsg(zone), wkt))


def save_copy(source, target, pages, package, placed=None):
    """Write `target`: the PDF `source` with markups.

    pages    {page index: [(layer definition, page points, label), ...]}
    package  the dict that embedded() gives back later
    placed   {page index: (Georef, UTM zone)} for pages placed with control points
    Returns {'drawn': markups drawn, 'failed': markups that could not be drawn}.
    """
    if os.path.exists(target) and os.path.samefile(source, target):
        raise ValueError('Save to a new file. The original PDF is left as it is.')
    tmp = target + '.saving'
    drawn = failed = 0
    try:
        shutil.copyfile(source, tmp)
        doc = fitz.open(tmp)
        try:
            incremental = doc.can_save_incrementally()
            remove_drawn(doc)
            groups = {v['name']: k for k, v in (doc.get_ocgs() or {}).items()}
            for index, items in sorted(pages.items()):
                page = doc[index]
                by_group = {}
                order = {'polygon': 0, 'line': 1, 'slope': 2, 'point': 3}
                for lyr, pts, label in sorted(items, key=lambda i: order[i[0]['geometry']]):
                    group = lyr.get('group') or 'Other'
                    painter = by_group.setdefault(group, PdfPainter())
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
                # user space comes from the rotated, y-down page coordinates used on screen
                m = page.derotation_matrix * ~page.transformation_matrix if page.rotation else ~page.transformation_matrix
                box = page.rect
                font = doc.get_new_xref()
                doc.update_object(font, '<</Type/Font/Subtype/Type1/BaseFont/Helvetica-Bold/Encoding/WinAnsiEncoding>>')
                see_through = '<</Type/ExtGState/ca %s>>' % _n(symbols.FILL_ALPHA / 255)
                page.wrap_contents()
                calls = []
                for k, (group, painter) in enumerate(by_group.items()):
                    name = LAYER + group
                    if name not in groups:
                        groups[name] = doc.add_ocg(name, on=True)
                    pad = 40
                    form = _stream(doc, (
                        '<</Type/XObject/Subtype/Form/FormType 1/BBox[%s %s %s %s]/Matrix[%s]/OC %d 0 R'
                        '/Resources<</Font<</GlyB %d 0 R>>/ExtGState<</GlyA %s>>>>>>') % (
                            _n(box.x0 - pad), _n(box.y0 - pad), _n(box.x1 + pad), _n(box.y1 + pad),
                            ' '.join('%.6f' % v for v in m), groups[name], font, see_through), b'\n'.join(painter.d.out))
                    ref = 'GlyphPDF%d' % form
                    _resource(doc, page, 'XObject', ref, form)
                    calls.append('q /%s Do Q' % ref)
                content = _stream(doc, '<<>>', MARK + b'\n' + '\n'.join(calls).encode() + b'\n')
                doc.xref_set_key(page.xref, 'Contents', '[%s]' % ' '.join(
                    '%d 0 R' % x for x in list(page.get_contents()) + [content]))
            for index, (ref, zone) in (placed or {}).items():
                _write_georeference(doc, doc[index], ref, zone)
            if ATTACHMENT in doc.embfile_names():
                doc.embfile_del(ATTACHMENT)
            doc.embfile_add(ATTACHMENT, json.dumps(package, ensure_ascii=False).encode('utf-8'), filename=ATTACHMENT,
                            desc='Markups with their attributes, for GlyphPDF')
            if incremental:
                doc.saveIncr()
                ready = tmp
            else:
                ready = tmp + '2'
                doc.save(ready, garbage=1, deflate=True)
        finally:
            doc.close()
        check = fitz.open(ready)                # prove the copy opens and carries the data before keeping it
        try:
            if embedded(check) is None or check.page_count == 0:
                raise ValueError('the copy could not be verified')
        finally:
            check.close()
        os.replace(ready, target)
    finally:
        for leftover in (tmp, tmp + '2'):
            if os.path.exists(leftover):
                os.remove(leftover)
    return {'drawn': drawn, 'failed': failed}
