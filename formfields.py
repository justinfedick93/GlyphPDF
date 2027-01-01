"""Form fields: making them, reading them from a file, writing them as standard PDF fields, and
finding the blanks on a page that look as if they want one.

A field being designed is a plain dictionary in page coordinates, like a comment:
  kind   text, check, radio, choice or sign
  name   what the entry is called in the form's data; radio buttons of one question share it
"""
import math
import re
import uuid

from pypdf.generic import (ArrayObject, BooleanObject, DictionaryObject, FloatObject, NameObject, NullObject, NumberObject, TextStringObject)

import annots
import pagedit
import pdfdoc
import pdfsave
from pdfsave import _dict, _name, _numbers, _stream

KINDS = {'text': 'Text', 'check': 'Tick box', 'radio': 'Option', 'choice': 'Drop-down', 'sign': 'Signature'}
SIZES = {'text': (180, 20), 'check': (13, 13), 'radio': (13, 13), 'choice': (150, 20), 'sign': (200, 42)}
FORMATS = {'': 'Anything', 'date': 'Date (2026-12-31)', 'number': 'Number'}
SCRIPTS = {'date': ('AFDate_KeystrokeEx("yyyy-mm-dd");', 'AFDate_FormatEx("yyyy-mm-dd");'),
           'number': ('AFNumber_Keystroke(4, 1, 0, 0, "", false);', None)}
KEYS = {'id': '', 'kind': 'text', 'name': '', 'tip': '', 'rect': [0, 0, 1, 1], 'value': '', 'options': [], 'on': 'Yes', 'lines': False,
        'limit': 0, 'size': 0, 'align': 0, 'required': False, 'locked': False, 'free': False, 'secret': False, 'format': '', 'turn': 0, 'border': True}


def new(kind, rect, name, **more):
    return dict(KEYS, **dict({'id': uuid.uuid4().hex, 'kind': kind, 'name': name, 'rect': [round(v, 2) for v in rect]}, **more))


def valid(f):
    """Checks a field from a recovery file."""
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    try:
        return set(KEYS) <= set(f) and f['kind'] in KINDS and bool(str(f['name'])) and len(f['rect']) == 4 and all(num(v) for v in f['rect']) \
            and all(len(o) == 2 for o in f['options']) and f['turn'] in (0, 90, 180, 270) and num(f['size']) and isinstance(f['value'], str)
    except (TypeError, KeyError):
        return False


def clean_name(text):
    """A name as PDF allows it: no dots at the ends, nothing empty between them."""
    return '.'.join(p for p in (re.sub(r'\s+', ' ', p).strip() for p in str(text).split('.')) if p)[:120]


def check(f, text):
    """Why an entry will not do, or None."""
    text = text.strip()
    if not text:
        return None
    if f.get('format') == 'date':
        import datetime
        try:
            datetime.date.fromisoformat(text)
        except ValueError:
            return 'Type the date as year-month-day, for example 2026-12-31.'
    elif f.get('format') == 'number':
        try:
            float(text.replace(',', ''))
        except ValueError:
            return 'This field takes a number.'
    return None


def widget(f):
    """A designed field as the rest of the program sees the fields of a file."""
    on = '/' + pdf_word(f['on']) if f['kind'] in ('check', 'radio') else None
    return dict(f, on=on, options=[tuple(o) for o in f['options']], design=f['id'])


def from_widget(w):
    """A field read from a file, as one that can be changed."""
    f = {k: w[k] for k in KEYS if k in w and k != 'id'}
    f['options'] = [list(o) for o in w['options']]
    f['on'] = (w['on'] or '/Yes')[1:]
    return new(f.pop('kind'), f.pop('rect'), f.pop('name') or 'Field', **f)


def pdf_word(text):
    """A short name for a tick box's "on" state."""
    return re.sub(r'[^A-Za-z0-9_.-]', '_', str(text or '')).strip('_') or 'Yes'


def text_size(f):
    """Letter size used for a field's entry."""
    h = (f['rect'][3] - f['rect'][1]) if not f.get('turn', 0) % 180 else (f['rect'][2] - f['rect'][0])
    return f['size'] or (10 if f['lines'] else max(5, min(12, h * 0.66)))


# ------------------------------------------------------------- reading what the file says
def more_about(a, up):
    """Extra facts about a field in a file, for changing it: {...}."""
    out = {'tip': str(up(a, '/TU') or ''), 'align': int(up(a, '/Q') or 0) if str(up(a, '/Q') or 0) in '012' else 0, 'format': '', 'turn': 0}
    mk = a.get('/MK')
    mk = mk.get_object() if mk is not None else {}
    out['border'] = bool(mk.get('/BC'))
    try:
        script = up(a, '/AA').get_object()['/K'].get_object()['/JS']
        script = script.get_object() if hasattr(script, 'get_object') else script
        script = script.get_data().decode('latin-1') if hasattr(script, 'get_data') else str(script)
        out['format'] = 'date' if re.search(r'AFDate_KeystrokeEx\(["\']yyyy-mm-dd', script) else 'number' if 'AFNumber' in script else ''
    except Exception:
        pass
    return out


# ------------------------------------------------------------- into the PDF
class Writer:
    """Adds designed fields to a pypdf writer."""

    def __init__(self, writer):
        self.writer = writer
        root = writer._root_object
        if '/AcroForm' not in root:
            root[_name('AcroForm')] = writer._add_object(_dict(Fields=ArrayObject()))
        self.form = root['/AcroForm']
        if '/Fields' not in self.form:
            self.form[_name('Fields')] = ArrayObject()
        self.form.pop('/XFA', None)                 # the older way of describing the same form would now disagree
        dr = self.form.setdefault(_name('DR'), DictionaryObject()).get_object()
        fonts = dr.setdefault(_name('Font'), DictionaryObject()).get_object()
        if '/Helv' not in fonts:
            fonts[_name('Helv')] = writer._add_object(_dict(Type=_name('Font'), Subtype=_name('Type1'), BaseFont=_name('Helvetica'),
                                                            Encoding=_name('WinAnsiEncoding')))
        self.helv = fonts.raw_get('/Helv')
        if '/DA' not in self.form:
            self.form[_name('DA')] = TextStringObject('/Helv 0 Tf 0 g')
        self.made = {}                              # field name -> (reference, its fields listing)

    def remove(self, ref):
        """Take a widget of the file out of the form's tree."""
        node = ref.get_object()
        parent = node.get('/Parent')
        listing = self.form['/Fields'] if parent is None else parent.get_object().get('/Kids', ArrayObject())
        for i in range(len(listing) - 1, -1, -1):
            if list.__getitem__(listing, i).get_object() is node:
                del listing[i]
        if parent is not None and not listing:
            self.remove(node.raw_get('/Parent'))

    def _branch(self, name):
        """(listing, parent reference or None, last word) for a dotted name, making the branches it needs."""
        *above, last = name.split('.')
        listing, parent = self.form['/Fields'], None
        for word in above:
            ref = next((list.__getitem__(listing, i) for i in range(len(listing))
                        if str(listing[i].get_object().get('/T', '')) == word and '/Kids' in listing[i].get_object()), None)
            if ref is None:
                node = _dict(T=TextStringObject(word), Kids=ArrayObject())
                if parent is not None:
                    node[_name('Parent')] = parent
                ref = self.writer._add_object(node)
                listing.append(ref)
            listing, parent = ref.get_object()['/Kids'], ref
        return listing, parent, last

    def add(self, page, f, value, shared):
        """Write one field on a pypdf page. `shared`: other boxes carry the same name."""
        m, _, _ = pdfdoc.page_matrix(page)
        back = pdfdoc.invert(m)
        x0, y0, x1, y1 = f['rect']
        (ax, ay), (bx, by) = pdfdoc.apply(back, x0, y0), pdfdoc.apply(back, x1, y1)
        w, h, frame = annots.frame({'box': f['rect'], 'turn': f['turn']})
        flags = (1 if f['locked'] else 0) | (2 if f['required'] else 0)
        size = pdfsave._n(f['size'])
        own, field = _dict(Type=_name('Annot'), Subtype=_name('Widget'), F=NumberObject(4), P=page.indirect_reference or NullObject(),
                           Rect=_numbers((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))), DictionaryObject()
        look = DictionaryObject()
        if f['border']:
            look[_name('BC')] = ArrayObject(FloatObject(v) for v in (0.45, 0.45, 0.45))
            own[_name('BS')] = _dict(W=FloatObject(0.75), S=_name('S'))
        shown = (int(float(pdfdoc.inherited(page, '/Rotate') or 0)) - f['turn']) % 360
        if shown:
            look[_name('R')] = NumberObject(shown)
        kind = f['kind']
        ap = lambda data, **res: _stream(self.writer, data, Type=_name('XObject'), Subtype=_name('Form'), FormType=NumberObject(1), BBox=_numbers((x0, y0, x1, y1)),
                                         Matrix=_numbers(back), Resources=DictionaryObject(
                                             {_name('Font'): _dict(Helv=self.helv)} if res.get('font') else {}))
        if kind in ('check', 'radio'):
            on = '/' + pdf_word(f['on'])
            field[_name('FT')] = _name('Btn')
            flags |= 0x8000 | 0x4000 if kind == 'radio' else 0
            own[_name('AP')] = _dict(N=DictionaryObject({NameObject(on): ap(self._tick(f, w, h, frame, True)), _name('Off'): ap(self._tick(f, w, h, frame, False))}))
            own[_name('AS')] = NameObject(on if value == on else '/Off')
            own[_name('DA')] = TextStringObject('/ZaDb 0 Tf 0 g')
            look[_name('CA')] = TextStringObject('l' if kind == 'radio' else '4')
            state = NameObject(value if value == on else '/Off')
        elif kind == 'sign':
            field[_name('FT')] = _name('Sig')
            own[_name('AP')] = _dict(N=ap(self._box(f, w, h, frame)))
            state = None
        else:
            field[_name('FT')] = _name('Tx' if kind == 'text' else 'Ch')
            if kind == 'choice':
                flags |= 0x20000 | (0x40000 if f['free'] else 0)
                field[_name('Opt')] = ArrayObject(ArrayObject([TextStringObject(a), TextStringObject(b)]) if a != b else TextStringObject(a) for a, b in f['options'])
            else:
                flags |= (0x1000 if f['lines'] else 0) | (0x2000 if f['secret'] else 0)
                if f['limit']:
                    field[_name('MaxLen')] = NumberObject(f['limit'])
            field[_name('DA')] = TextStringObject('/Helv %s Tf 0 g' % size)
            own[_name('DA')] = TextStringObject('/Helv %s Tf 0 g' % size)
            if f['align']:
                field[_name('Q')] = NumberObject(f['align'])
            if f['format'] in SCRIPTS:
                keys, done = SCRIPTS[f['format']]
                js = lambda code: _dict(S=_name('JavaScript'), JS=TextStringObject(code))
                field[_name('AA')] = _dict(K=js(keys), **({'F': js(done)} if done else {}))
            shown_text = '*' * len(value) if f['secret'] else dict(map(tuple, f['options'])).get(value, value)
            own[_name('AP')] = _dict(N=ap(self._box(f, w, h, frame, shown_text), font=True))
            if any(ord(c) > 255 for c in shown_text):
                self.form[_name('NeedAppearances')] = BooleanObject(True)       # letters the built-in font lacks: the reader draws them
            state = TextStringObject(value)
        if look:
            own[_name('MK')] = look
        field[_name('Ff')] = NumberObject(flags)
        if f['tip']:
            field[_name('TU')] = TextStringObject(f['tip'])
        # one box: field and box are one object. Several with one name: a field with a box for each
        name = clean_name(f['name']) or 'Field'
        if kind == 'radio' or shared:
            if name not in self.made:
                listing, parent, last = self._branch(name)
                field.update({_name('T'): TextStringObject(last), _name('Kids'): ArrayObject(), _name('V'): NameObject('/Off') if kind in ('check', 'radio') else state})
                if state is None:
                    field.pop('/V')
                if parent is not None:
                    field[_name('Parent')] = parent
                self.made[name] = self.writer._add_object(field)
                listing.append(self.made[name])
            ref = self.made[name]
            if kind in ('check', 'radio') and state != '/Off':
                ref.get_object()[_name('V')] = state
            own[_name('Parent')] = ref
            box = self.writer._add_object(own)
            ref.get_object()['/Kids'].append(box)
        else:
            listing, parent, last = self._branch(name)
            own.update(field)
            own[_name('T')] = TextStringObject(last)
            if state is not None:
                own[_name('V')] = state
            if parent is not None:
                own[_name('Parent')] = parent
            box = self.writer._add_object(own)
            listing.append(box)
        return box

    @staticmethod
    def _tick(f, w, h, frame, on):
        r = pdfsave.Recorder()
        r.op('q', *frame, 'cm 1 J 1 j')
        grey, ink = (115, 115, 115, 255), (20, 20, 20, 255)
        if f['kind'] == 'radio':
            if f['border']:
                r.ellipse((0.5, 0.5, w - 0.5, h - 0.5), outline=grey, width=0.75)
            if on:
                r.ellipse((w * 0.28, h * 0.28, w * 0.72, h * 0.72), fill=ink)
        else:
            if f['border']:
                r.rectangle((0.4, 0.4, w - 0.4, h - 0.4), outline=grey, width=0.75)
            if on:
                r.colour(ink, True)
                r.op(max(0.8, min(w, h) * 0.13), 'w')
                r.path([(w * 0.22, h * 0.52), (w * 0.42, h * 0.74), (w * 0.78, h * 0.26)], closed=False)
                r.op('S')
        r.op('Q')
        return b'\n'.join(r.out)

    @staticmethod
    def _box(f, w, h, frame, text=None):
        r = pdfsave.Recorder()
        r.op('q', *frame, 'cm')
        if f['border']:
            r.rectangle((0.4, 0.4, w - 0.4, h - 0.4), outline=(115, 115, 115, 255), width=0.75)
        if text is not None:
            r.op('/Tx BMC')
            if text:
                size = text_size(f)
                lines = annots.wrap(text, size, w - 4) if f['lines'] else [text.replace('\n', ' ')]
                r.op('q 1 1', w - 2, h - 2, 're W n')
                r.colour((20, 20, 20, 255), False)
                top = 2 + size * 0.95 if f['lines'] else (h - size) / 2 + size * 0.85
                for i, t in enumerate(lines):
                    left = [2, (w - annots.text_width(t, size)) / 2, w - 2 - annots.text_width(t, size)][f['align']]
                    r.op('BT /Helv', size, 'Tf 1 0 0 -1', left, top + i * size * annots.LEAD, 'Tm')
                    r.out.append(b'(' + pdfsave._escape(t) + b') Tj ET')
                r.op('Q')
            r.op('EMC')
        r.op('Q')
        return b'\n'.join(r.out)


# ------------------------------------------------------------- finding blanks
def find(doc, index, taken):
    """Places on a page that look like blanks to fill in: underlines, rows of underscores, empty boxes and little squares.

    `taken` are boxes (page coordinates) already used. Returns fields, named after the words beside them.
    """
    at, items, words, tp, text = _words(doc, index)
    pw, ph = doc.size(index)
    found = []
    clash = lambda r, rows, k=0.25: any(min(r[2], t[2]) - max(r[0], t[0]) > 1 and min(r[3], t[3]) - max(r[1], t[1]) > k * (r[3] - r[1]) for t in rows)
    text_boxes = [w[0] for w in words]
    shapes = [at(i['box']) for i in items if i['kind'] == pagedit.PATH]
    lines, boxes = [], []
    for b in shapes:
        w, h = b[2] - b[0], b[3] - b[1]
        if h < 2.5 and 36 < w < pw * 0.95:
            lines.append(b)
        elif 6 <= w <= 22 and 6 <= h <= 22 and abs(w - h) < 2.5:
            boxes.append(('check', b))
        elif w > 40 and 11 <= h <= 200 and w < pw * 0.97:
            boxes.append(('text', b))
    # underscores typed as text
    for run in re.finditer(r'_{4,}', text):
        for n in range(tp.count_rects(run.start(), run.end() - run.start())):
            left, bottom, right, top = tp.get_rect(n)
            b = at((left, bottom, right, top))
            lines.append([b[0], b[3] - 0.5, b[2], b[3]])
    lines = [b for n, b in enumerate(lines) if not any(abs(b[1] - c[1]) < 2 and b[0] >= c[0] - 2 and b[2] <= c[2] + 2 for c in lines[:n])]
    for kind, b in sorted(boxes, key=lambda x: (x[1][2] - x[1][0]) * (x[1][3] - x[1][1])):      # small boxes first: a frame around them is no blank
        if clash(b, text_boxes, 0.1) or clash(b, [f[1] for f in found], 0) or clash(b, taken, 0):
            continue
        edge = [s for s in shapes if s is not b and s[2] - s[0] > 3 and s[3] - s[1] > 3 and s[0] > b[0] + 2 and s[1] > b[1] + 2 and s[2] < b[2] - 2 and s[3] < b[3] - 2]
        if not edge:
            found.append((kind, list(b) if kind == 'check' else [b[0] + 1, b[1] + 1, b[2] - 1, b[3] - 1], b[3] - b[1] > 40))
    sides = [f[1] for f in found]
    for b in lines:
        above = max([t[3] for t in text_boxes if min(b[2], t[2]) - max(b[0], t[0]) > 2 and t[3] <= b[1] + 1 and t[1] < b[1] - 1] + [0])
        high = min(18.0, b[1] - above - 1)
        r = [b[0], b[1] - high, b[2], b[1] - 0.5]
        # a rule under a heading, or the edge of a table or box, has words or more edges right at it
        corner = any(s[3] - s[1] > 8 and s[2] - s[0] < 2.5 and (abs(s[0] - b[0]) < 2 or abs(s[0] - b[2]) < 2) and s[1] <= b[1] + 1 and s[3] >= b[1] - 1 for s in shapes)
        if high >= 9 and not corner and not clash(r, text_boxes, 0.3) and not clash(r, sides, 0) and not clash(r, taken, 0):
            found.append(('text', r, False))
            sides.append(r)
    out, used = [], {}
    for kind, r, tall in sorted(found, key=lambda f: (round(f[1][3] / 6), f[1][0])):
        name = _beside(r, words, kind)
        fields = {}
        if kind == 'text' and re.search(r'\bdate\b', name, re.I):
            fields['format'] = 'date'
        if re.search(r'\bsign(ature|ed)\b', name, re.I) and kind == 'text':
            kind = 'sign'
        out.append(new(kind, r, unique(name or KINDS[kind], used), lines=tall and kind == 'text', border=False, tip=name, **fields))
    return out


def _words(doc, index):
    """(user space box -> page box, pagedit items, [(box, words)], text page, its text) of a page."""
    m = doc.affine(index)
    at = lambda b: (lambda p, q: [min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])])(pdfdoc.apply(m, b[0], b[1]), pdfdoc.apply(m, b[2], b[3]))
    items = pagedit.Editor(doc, index).items()
    words = []
    for i in items:
        if i['kind'] == pagedit.TEXT and not re.fullmatch(r'[\s_.…]*', i['text']) and '___' not in i['text']:
            words.append((at(i['box']), i['text']))
    tp = doc.textpage(index)
    text = tp.get_text_range()
    for row in re.finditer(r'[^\r\n]*___[^\r\n]*', text):       # words and blanks typed on one line: take the words apart
        for part in re.finditer(r'[^_]+', row.group()):
            if re.search(r'\w', part.group()):
                for n in range(tp.count_rects(row.start() + part.start(), len(part.group()))):
                    words.append((at(tp.get_rect(n)), part.group().strip()))
    return at, items, words, tp, text


def label_beside(doc, index, rect, kind):
    """A name for a field placed by hand, from the words next to it."""
    return _beside(rect, _words(doc, index)[2], 'check' if kind == 'radio' else kind)


def _beside(r, words, kind):
    """The words that go with a blank: to the right of a tick box, otherwise to its left, or failing that just above."""
    mid = (r[1] + r[3]) / 2
    row = [(b, t) for b, t in words if b[1] - 3 <= (mid if kind == 'check' else r[3] - 4) <= b[3] + 3]
    right = min(((b[0] - r[2], t) for b, t in row if b[0] >= r[2] - 2), default=None)
    left = min(((r[0] - b[2], t) for b, t in row if b[2] <= r[0] + 3), default=None)
    above = min(((r[1] - b[3], t) for b, t in words if b[3] <= r[1] + 2 and min(r[2], b[2]) - max(r[0], b[0]) > 2), default=None)
    near = lambda f, far: f[1] if f and f[0] < far else ''
    text = (near(right, 40) or near(left, 60)) if kind == 'check' else (near(left, 90) or near(above, 16))
    return clean_name(re.sub(r'[_:.…]+\s*$', '', re.sub(r'^.*?_{2,}', '', text)).replace('.', ' ').strip())[:48]


def unique(name, used):
    """`name`, or `name 2` and so on. `used` is a set or dict that is added to."""
    base, n, out = name, 2, name
    low = {u.lower() for u in used}
    while out.lower() in low:
        out = '%s %d' % (base, n)
        n += 1
    if isinstance(used, dict):
        used[out] = True
    else:
        used.add(out)
    return out
