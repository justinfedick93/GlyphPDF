"""Changing what is already on a page: its text, pictures and lines.

An edit is a small instruction ("op") that can be stored, undone and replayed on the untouched
original. Applying one never trusts the result: the page is drawn before and after, and an edit
that disturbed anything outside its own spot is refused.

Ops refer to things by their number on the page at that moment, and positions are in PDF user space:
  {'op': 'line', 'n': [runs of one line], 'text': new text}
  {'op': 'style', 'n': [...], 'color': '#rrggbb' or None, 'scale': factor or 1}
  {'op': 'move', 'n': [...], 'm': [a b c d e f]}
  {'op': 'remove', 'n': [...]}
  {'op': 'text', 'text': ..., 'm': matrix, 'size': pt, 'color': '#rrggbb', 'font': 'Helvetica', 'alpha': 0-255, 'back': bool}
  {'op': 'image', 'data': base64 PNG or JPEG, 'm': matrix}
"""
import base64
import ctypes
import io
import math
import os
import re
import struct

import pypdfium2
import pypdfium2.raw as raw
from PIL import Image, ImageChops, ImageDraw
from pypdf.generic import DictionaryObject, NameObject

import pdfdoc

TEXT, PATH, IMAGE, SHADING, FORM = 1, 2, 3, 4, 5
NAMES = {TEXT: 'Text', PATH: 'Line or shape', IMAGE: 'Picture', SHADING: 'Shading', FORM: 'Group'}
SYSTEM_FONTS = ('arial.ttf', 'segoeui.ttf', 'DejaVuSans.ttf', 'LiberationSans-Regular.ttf')


class Refused(ValueError):
    """The edit cannot be made safely; the message says why."""


def _text(tp, obj):
    n = raw.FPDFTextObj_GetText(obj, tp, None, 0)
    if n <= 2:
        return ''
    buf = ctypes.create_string_buffer(n)
    raw.FPDFTextObj_GetText(obj, tp, ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort)), n)
    return buf.raw[:n - 2].decode('utf-16-le', 'replace')


def _matrix(obj):
    m = raw.FS_MATRIX()
    raw.FPDFPageObj_GetMatrix(obj, m)
    return m.a, m.b, m.c, m.d, m.e, m.f


def _set_matrix(obj, m):
    raw.FPDFPageObj_SetMatrix(obj, raw.FS_MATRIX(*m))


def _bounds(obj):
    v = [ctypes.c_float() for _ in range(4)]
    if not raw.FPDFPageObj_GetBounds(obj, *v):
        return None
    return tuple(x.value for x in v)


def _color(obj):
    v = [ctypes.c_uint() for _ in range(4)]
    if not raw.FPDFPageObj_GetFillColor(obj, *v):
        return 0, 0, 0, 255
    return tuple(x.value for x in v)


def _size(obj):
    v = ctypes.c_float()
    raw.FPDFTextObj_GetFontSize(obj, v)
    return v.value


def _font_name(font):
    n = raw.FPDFFont_GetBaseFontName(font, None, 0)
    buf = ctypes.create_string_buffer(max(1, n))
    raw.FPDFFont_GetBaseFontName(font, buf, n)
    return buf.value.decode('utf-8', 'replace')


def _rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def standard_font(name, flags=0, weight=400):
    """The closest built-in PDF font: (its name)."""
    low = re.sub(r'^[a-z]{6}\+', '', name.lower())
    bold = 'bold' in low or 'black' in low or 'heavy' in low or 'demi' in low or low.startswith('cmbx') or weight >= 600
    slant = 'italic' in low or 'oblique' in low or low.startswith('cmti') or bool(flags & 64)
    if 'courier' in low or 'mono' in low or 'consol' in low or flags & 1:
        return 'Courier' + {(0, 0): '', (1, 0): '-Bold', (0, 1): '-Oblique', (1, 1): '-BoldOblique'}[bold, slant]
    sans = any(w in low for w in ('arial', 'helv', 'sans', 'calibri', 'segoe', 'verdana', 'tahoma', 'aptos'))
    serif = any(w in low for w in ('times', 'serif', 'roman', 'georgia', 'garamond', 'cambria', 'palatino', 'minion', 'book', 'termes', 'cmr', 'cmbx', 'cmti', 'sfr')) and 'sans' not in low
    if serif or (flags & 2 and not sans):
        return 'Times' + {(0, 0): '-Roman', (1, 0): '-Bold', (0, 1): '-Italic', (1, 1): '-BoldItalic'}[bold, slant]
    return 'Helvetica' + {(0, 0): '', (1, 0): '-Bold', (0, 1): '-Oblique', (1, 1): '-BoldOblique'}[bold, slant]


class Editor:
    """One page of an open PDFium document, for looking at and changing its content."""

    def __init__(self, doc, index):
        self.doc, self.index = doc, index
        self.page = doc.page(index)
        self.fallback = None            # set to a font's name when the original could not hold what was typed
        self._fonts, self._loaded = {}, {}

    # ---------------------------------------------------------- looking
    def objects(self):
        return [raw.FPDFPage_GetObject(self.page, i) for i in range(raw.FPDFPage_CountObjects(self.page))]

    def items(self):
        """What can be picked on the page: lines of text, pictures, shapes. Each: {kind, n, box (user space), text, ...}."""
        tp = self.doc.textpage(self.index)
        out, runs = [], []
        for n, obj in enumerate(self.objects()):
            kind = raw.FPDFPageObj_GetType(obj)
            box = _bounds(obj)
            if box is None or not all(map(math.isfinite, box)):
                continue
            if kind == TEXT:
                text = _text(tp, obj)
                m, size = _matrix(obj), _size(obj)
                tall = math.hypot(m[2], m[3]) * size
                if not text.strip() and not text or raw.FPDFTextObj_GetTextRenderMode(obj) == 3 or tall <= 0:
                    continue
                runs.append({'n': n, 'text': text, 'm': m, 'size': size, 'tall': tall, 'box': box, 'color': _color(obj),
                             'angle': math.atan2(m[1], m[0]),
                             'wide': self._width(raw.FPDFTextObj_GetFont(obj), size, text) * math.hypot(m[0], m[1])})
            else:
                out.append({'kind': kind, 'n': [n], 'box': box, 'text': ''})
        return out + self._lines(runs)

    @staticmethod
    def _lines(runs):
        """Runs that read as one line, put together."""
        lines = []
        for r in runs:
            ux, uy = math.cos(r['angle']), math.sin(r['angle'])
            r['along'], r['across'] = r['m'][4] * ux + r['m'][5] * uy, -r['m'][4] * uy + r['m'][5] * ux
            cs = [(x * ux + y * uy) for x in (r['box'][0], r['box'][2]) for y in (r['box'][1], r['box'][3])]
            r['start'], r['end'] = min(cs), max(cs)
            r['pen'] = max(r['end'], r['along'] + r['wide'])       # where the next letter would go: a narrow "1" is no gap
        runs.sort(key=lambda r: (round(r['angle'], 2), -r['across'], r['along']))
        rows = []
        for r in runs:
            row = next((w for w in reversed(rows[-6:]) if abs(w[0]['angle'] - r['angle']) < 0.02 and
                        abs(w[0]['across'] - r['across']) < 0.35 * min(w[0]['tall'], r['tall'])), None)
            if row is None:
                rows.append([r])
            else:
                row.append(r)
        for row in rows:
            row.sort(key=lambda r: r['along'])
            part = []
            for r in row:
                if part and r['start'] - part[-1]['end'] > 1.1 * max(r['tall'], part[-1]['tall']):     # the next column
                    lines.append(part)
                    part = []
                part.append(r)
            lines.append(part)
        out = []
        for part in lines:
            text, spans = '', []
            for i, r in enumerate(part):
                if i and not text.endswith(' ') and not r['text'].startswith(' ') and min(r['along'], r['start']) - part[i - 1]['pen'] > 0.14 * r['tall']:
                    text += ' '
                spans.append((len(text), len(text) + len(r['text'])))
                text += r['text']
            if not text.strip():
                continue
            b = [r['box'] for r in part]
            out.append({'kind': TEXT, 'n': [r['n'] for r in part], 'text': text, 'spans': spans, 'size': part[0]['tall'],
                        'color': '#%02x%02x%02x' % part[0]['color'][:3], 'angle': part[0]['angle'],
                        'box': (min(x[0] for x in b), min(x[1] for x in b), max(x[2] for x in b), max(x[3] for x in b))})
        return out

    def _embedded(self):
        """Names of the fonts the page brings along itself."""
        fonts = [raw.FPDFTextObj_GetFont(o) for o in self.objects() if raw.FPDFPageObj_GetType(o) == TEXT]
        return {_font_name(f) for f in fonts if raw.FPDFFont_GetIsEmbedded(f)}

    def says(self, text):
        """True when the page has this text somewhere, whatever the spacing."""
        bare = lambda s: re.sub(r'\s', '', s)
        return not bare(text) or bare(text) in bare(''.join(i['text'] for i in self.items() if i['kind'] == TEXT)) \
            or any(bare(text) in bare(i['text']) for i in self.items())

    def _letters(self, font_name):
        """Letters this page already shows in a font: the ones an embedded, cut-down font is sure to have."""
        if font_name not in self._fonts:
            tp, found = self.doc.textpage(self.index), set()
            for obj in self.objects():
                if raw.FPDFPageObj_GetType(obj) == TEXT and _font_name(raw.FPDFTextObj_GetFont(obj)) == font_name:
                    found |= set(_text(tp, obj))
                    if self._width(raw.FPDFTextObj_GetFont(obj), 10, ' ') <= 0:
                        found.discard(' ')          # words set apart by position: the font has no space to type
            self._fonts[font_name] = found
        return self._fonts[font_name]

    # ---------------------------------------------------------- changing
    def apply(self, ops):
        for op in ops:
            getattr(self, '_op_' + op['op'])(op)
        if ops and not raw.FPDFPage_GenerateContent(self.page):
            raise Refused('The page could not be rebuilt.')
        self.doc.drop_page()
        self.page = self.doc.page(self.index)

    def _pick(self, op):
        objs = self.objects()
        if not op['n'] or max(op['n']) >= len(objs) or min(op['n']) < 0:
            raise Refused('That part of the page is not there any more.')
        return [objs[n] for n in op['n']]

    def _drop(self, obj):
        if not raw.FPDFPage_RemoveObject(self.page, obj):
            raise Refused('That part of the page cannot be removed.')
        raw.FPDFPageObj_Destroy(obj)

    def _op_remove(self, op):
        for obj in self._pick(op):
            self._drop(obj)

    def _op_move(self, op):
        for obj in self._pick(op):
            raw.FPDFPageObj_Transform(obj, *op['m'])

    def _op_style(self, op):
        objs = self._pick(op)
        k = op.get('scale') or 1
        x, y = _matrix(objs[0])[4:]
        for obj in objs:
            if op.get('color'):
                raw.FPDFPageObj_SetFillColor(obj, *_rgb(op['color']), _color(obj)[3])
            if k != 1:
                raw.FPDFPageObj_Transform(obj, k, 0, 0, k, x - k * x, y - k * y)

    def _op_line(self, op):
        """Rewrite one line, touching only the runs whose letters changed; what follows on the line closes up."""
        objs = self._pick(op)
        line = next((i for i in self.items() if i['n'] == op['n']), None)
        if line is None:
            raise Refused('That line of text is not there any more.')
        old, new, spans = line['text'], ' '.join(op['text'].split('\n')), line['spans']
        if old == new:
            return
        a = len(os.path.commonprefix([old, new]))
        b = len(os.path.commonprefix([old[a:][::-1], new[a:][::-1]]))
        end = len(old) - b
        first = max((i for i, s in enumerate(spans) if s[0] <= max(0, a - (1 if a == end else 0))), default=0)
        last = max(first, max((i for i, s in enumerate(spans) if s[0] < end), default=first))
        text = new[spans[first][0]:len(new) - (len(old) - spans[last][1])]
        ux, uy = math.cos(line['angle']), math.sin(line['angle'])

        def reach(obj):
            box = _bounds(obj)
            return max(x * ux + y * uy for x in (box[0], box[2]) for y in (box[1], box[3]))
        was = max(reach(o) for o in objs[first:last + 1])
        begin = _matrix(objs[first])
        made = self._write(objs[first], text) if text.strip() else []
        now = max((reach(o) for o in made), default=begin[4] * ux + begin[5] * uy)
        shift = now - was
        for obj in objs[last + 1:]:
            raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, shift * ux, shift * uy)
        for obj in objs[first:last + 1]:
            self._drop(obj)

    def _write(self, like, text):
        """New text objects in the style of `like`, in its own font if that font has the letters."""
        font, m, size, color = raw.FPDFTextObj_GetFont(like), _matrix(like), _size(like), _color(like)
        name = _font_name(font)
        have = self._letters(name)
        whole = not raw.FPDFFont_GetIsEmbedded(font) and all(ord(c) < 256 for c in text)
        at = self.objects_index(like)
        if whole or set(text) - {' '} <= have:
            parts = [text] if whole or ' ' in have else text.split(' ')
            made, x, gap = [], 0.0, 0.27 * size
            for part in parts:
                if part:
                    obj = raw.FPDFPageObj_CreateTextObj(self.doc.pdf, font, size)
                    made.append((obj, part, x))
                    x += self._width(font, size, part)
                x += gap
            good = [self._set(obj, part, (m[0], m[1], m[2], m[3], m[4] + m[0] * dx, m[5] + m[1] * dx), color) for obj, part, dx in made]
            if all(good):
                for obj, _, _ in made:
                    self._put(obj, at)
                return [o for o, _, _ in made]
            for obj, _, _ in made:
                raw.FPDFPageObj_Destroy(obj)
        # only the words with a missing letter change font, so the rest of the line keeps its look
        groups = []
        for word in re.findall(r'\S+\s*|\s+', text):
            mine = whole or set(word.rstrip()) <= have
            if groups and groups[-1][0] == mine:
                groups[-1][1] += word
            else:
                groups.append([mine, word])
        made, x = [], 0.0
        for mine, part in groups:
            use, title = (font, None) if mine else self._other_font(name, raw.FPDFFont_GetFlags(font), raw.FPDFFont_GetWeight(font), part)
            self.fallback = title or self.fallback
            words = [part] if not mine or ' ' in have else re.findall(r'\S+|\s+', part)
            for word in words:
                if word.strip():
                    obj = raw.FPDFPageObj_CreateTextObj(self.doc.pdf, use, size)
                    if not self._set(obj, word.rstrip() if mine and ' ' not in have else word, (m[0], m[1], m[2], m[3], m[4] + m[0] * x, m[5] + m[1] * x), color):
                        for o in made + [obj]:
                            raw.FPDFPageObj_Destroy(o)
                        raise Refused('No font here has all of those letters.')
                    made.append(obj)
                    x += self._width(use, size, word.rstrip())
                x += 0.27 * size * (len(word) - len(word.rstrip()))
        for obj in made:
            self._put(obj, at)
        return made

    def objects_index(self, obj):
        key = ctypes.cast(obj, ctypes.c_void_p).value
        return next((i for i, o in enumerate(self.objects()) if ctypes.cast(o, ctypes.c_void_p).value == key), None)

    def _put(self, obj, at=None):
        if at is None or not raw.FPDFPage_InsertObjectAtIndex(self.page, obj, at):
            raw.FPDFPage_InsertObject(self.page, obj)

    @staticmethod
    def _width(font, size, text):
        total, v = 0.0, ctypes.c_float()
        for c in text:
            raw.FPDFFont_GetGlyphWidth(font, ord(c), size, v)
            total += v.value
        return total

    @staticmethod
    def _set(obj, text, m, color):
        data = (text + '\0').encode('utf-16-le')
        buf = ctypes.create_string_buffer(data, len(data))
        if not raw.FPDFText_SetText(obj, ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort))):
            return False
        _set_matrix(obj, m)
        raw.FPDFPageObj_SetFillColor(obj, *color)
        box = _bounds(obj)
        return bool(box) and (box[2] - box[0] > 0 or not text.strip())

    def _other_font(self, name, flags, weight, text):
        """(font, its name) for letters the original font lacks: the same font off this computer, or the nearest built-in one."""
        path = installed_font(name)
        if path:
            try:
                if path not in self._loaded:
                    with open(path, 'rb') as handle:
                        data = own_name(handle.read())
                    buf = (ctypes.c_uint8 * len(data)).from_buffer_copy(data)
                    self._loaded[path] = raw.FPDFText_LoadFont(self.doc.pdf, buf, len(data), raw.FPDF_FONT_TRUETYPE, True)
                font, v = self._loaded[path], ctypes.c_float()
                if font and all(raw.FPDFFont_GetGlyphWidth(font, ord(c), 10, v) and v.value > 0 for c in set(text.strip())):
                    return font, re.sub(r'^[A-Z]{6}\+', '', name)
            except OSError:
                pass
        std = standard_font(name, flags, weight)
        try:
            text.encode('cp1252')
            if std in self._embedded():
                raise UnicodeError
            return raw.FPDFText_LoadStandardFont(self.doc.pdf, std.encode()), std
        except UnicodeError:
            data, title = system_font()
            if data is None:
                raise Refused('No font here has all of those letters.')
            if title not in self._loaded:
                buf = (ctypes.c_uint8 * len(data)).from_buffer_copy(data)
                self._loaded[title] = raw.FPDFText_LoadFont(self.doc.pdf, buf, len(data), raw.FPDF_FONT_TRUETYPE, True)
            return self._loaded[title], title

    def _op_text(self, op):
        font, _ = self._other_font(op.get('font') or 'Helvetica', 0, 400, op['text'])
        obj = raw.FPDFPageObj_CreateTextObj(self.doc.pdf, font, op['size'])
        if not self._set(obj, op['text'], op['m'], _rgb(op['color']) + (op.get('alpha', 255),)):
            raw.FPDFPageObj_Destroy(obj)
            raise Refused('That text could not be written.')
        self._put(obj, 0 if op.get('back') else None)

    def _op_image(self, op):
        img = Image.open(io.BytesIO(base64.b64decode(op['data'])))
        img = img.convert('RGBA' if img.mode in ('RGBA', 'LA', 'P') else 'RGB')
        obj = raw.FPDFPageObj_NewImageObj(self.doc.pdf)
        bitmap = pypdfium2.PdfBitmap.from_pil(img)
        ok = raw.FPDFImageObj_SetBitmap(None, 0, obj, bitmap)
        bitmap.close()
        if not ok:
            raise Refused('That picture could not be placed.')
        _set_matrix(obj, op['m'])
        self._put(obj, op.get('at'))

    def image(self, n):
        """A picture on the page as an image file's worth of pixels."""
        bitmap = raw.FPDFImageObj_GetBitmap(self.objects()[n])
        return pypdfium2.PdfBitmap.from_raw(bitmap).to_pil() if bitmap else None


_installed = None


def _plain(name):
    """A font's name without the differences between programs: TimesNewRomanPS-BoldMT and Times New Roman Bold are one."""
    name = re.sub(r'^[A-Z]{6}\+', '', name)
    name = re.sub(r'(?<=[a-z])(PS|MT)(?![a-z])|PSMT|MT$', '', name)
    return re.sub(r'regular|oblique|[^a-z0-9]', lambda m: 'italic' if m.group() == 'oblique' else '', name.lower())


def _font_facts(path):
    """(PostScript name, may be embedded) of a TrueType file, or None."""
    with open(path, 'rb') as handle:
        head = handle.read(12)
        if head[:4] not in (b'\0\1\0\0', b'true'):
            return None
        tables = {}
        for _ in range(struct.unpack('>H', head[4:6])[0]):
            tag, _, off, size = struct.unpack('>4sIII', handle.read(16))
            tables[tag] = off, size
        handle.seek(tables[b'name'][0])
        data = handle.read(tables[b'name'][1])
        name = None
        count, strings = struct.unpack('>HH', data[2:6])
        for i in range(count):
            plat, _, _, what, size, off = struct.unpack('>6H', data[6 + 12 * i:18 + 12 * i])
            if what == 6:
                got = data[strings + off:strings + off + size]
                name = got.decode('utf-16-be' if plat == 3 else 'latin-1', 'ignore')
        free = True
        if b'OS/2' in tables:
            handle.seek(tables[b'OS/2'][0] + 8)
            free = struct.unpack('>H', handle.read(2))[0] & 0x0302 == 0      # its maker forbids embedding it, or allows only pictures or subsets
        return (name, free) if name else None


def own_name(data):
    """The font under a name of its own (its names start with a small letter).

    PDFium files the fonts of a page by name when it rebuilds the page, so a font with the name
    of one already there, perhaps cut down to other letters, would be taken for it.
    """
    data = bytearray(data)
    for i in range(struct.unpack('>H', data[4:6])[0]):
        tag, _, start, _ = struct.unpack('>4sIII', data[12 + 16 * i:28 + 16 * i])
        if tag == b'name':
            count, strings = struct.unpack('>HH', data[start + 2:start + 6])
            for k in range(count):
                at = start + 6 + 12 * k
                plat, _, _, what, size, off = struct.unpack('>6H', data[at:at + 12])
                first = start + strings + off + (1 if plat in (0, 3) else 0)
                if what in (1, 4, 6, 16) and size > 1 and 65 <= data[first] <= 90:
                    data[first] += 32
    return bytes(data)


def installed_font(name):
    """The file on this computer of the font a PDF names, if it may be embedded."""
    global _installed
    if _installed is None:
        _installed = {}
        folders = [os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'),
                   os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Microsoft', 'Windows', 'Fonts')] if os.name == 'nt' else ['/usr/share/fonts/truetype']
        for folder in folders:
            for root, _, files in os.walk(folder):
                for f in files:
                    if f.lower().endswith('.ttf'):
                        try:
                            facts = _font_facts(os.path.join(root, f))
                        except (OSError, KeyError, struct.error, IndexError):
                            continue
                        if facts and facts[1]:
                            _installed.setdefault(_plain(facts[0]), os.path.join(root, f))
    return _installed.get(_plain(name)) if name else None


def system_font():
    """(data, name) of a font on this computer with more than the western letters."""
    for folder in (os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'), '/usr/share/fonts/truetype/dejavu', '/usr/share/fonts/truetype/liberation'):
        for name in SYSTEM_FONTS:
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                with open(path, 'rb') as handle:
                    return own_name(handle.read()), os.path.splitext(name)[0]
    return None, None


def measure(text, size, font='Helvetica'):
    """Width of a line in a built-in font."""
    import annots
    return annots.text_width(text, size) if font.startswith('Helvetica') else len(text) * size * 0.6 if font.startswith('Courier') else \
        annots.text_width(text, size) * 0.9


# ------------------------------------------------------------- keeping it honest
def undisturbed(before, after, index, boxes):
    """True when the two versions of a page look the same everywhere except in `boxes` (user space)."""
    w, h = after.size(index)
    s = min(1.5, math.sqrt(3e6 / max(1, w * h)))
    a, b = (d.render(index, s, (0, 0, w, h)).convert('L') for d in (before, after))
    if a.size != b.size:
        return False
    diff = ImageChops.difference(a, b)
    d, m = ImageDraw.Draw(diff), after.affine(index)
    for box in boxes:
        p, q = pdfdoc.apply(m, box[0], box[1]), pdfdoc.apply(m, box[2], box[3])
        d.rectangle((min(p[0], q[0]) * s - 4, min(p[1], q[1]) * s - 4, max(p[0], q[0]) * s + 4, max(p[1], q[1]) * s + 4), fill=0)
    wrong = sum(diff.histogram()[48:])
    return wrong <= max(3, a.width * a.height * 0.00002)


def touched(before, after, index):
    """Boxes of everything that is on only one of the two versions of a page."""
    def boxes(doc):
        out = {}
        e = Editor(doc, index)
        tp = doc.textpage(index)
        for obj in e.objects():
            kind, box = raw.FPDFPageObj_GetType(obj), _bounds(obj)
            if box:
                key = (kind, tuple(round(v, 1) for v in box), _text(tp, obj) if kind == TEXT else '', _color(obj) if kind == TEXT else '')
                out[key] = out.get(key, 0) + 1
        return out
    a, b = boxes(before), boxes(after)
    return [k[1] for k in set(a) | set(b) if a.get(k) != b.get(k)]


def transplant(doc, index, writer, page):
    """Give a pypdf page the content of an edited PDFium page, leaving everything else about it alone."""
    out = pypdfium2.PdfDocument.new()
    try:
        out.import_pages(doc.pdf, [index])
        buf = io.BytesIO()
        out.save(buf)
    finally:
        out.close()
    src = pdfdoc.reader_for(buf.getvalue()).pages[0]
    page[NameObject('/Contents')] = writer._add_object(src['/Contents'].clone(writer)) if not isinstance(src['/Contents'], list) else \
        _joined(src, writer)
    had = pdfdoc.inherited(page, '/Resources')
    had = had.get_object() if had is not None else DictionaryObject()
    new = DictionaryObject()
    for key, value in had.items():
        new[NameObject(key)] = DictionaryObject(value.get_object()) if isinstance(value.get_object(), DictionaryObject) else value
    for key, value in src['/Resources'].get_object().items():
        value = value.get_object()
        if not isinstance(value, DictionaryObject):
            continue
        mine = new.setdefault(NameObject(key), DictionaryObject())
        for name in value:                          # names already there keep their own object: layers stay linked to the file's layer list
            if name not in mine:
                item = value[name]
                mine[NameObject(name)] = writer._add_object(item.clone(writer)) if hasattr(item, 'clone') else item
    page[NameObject('/Resources')] = new


def _joined(src, writer):
    import pdfsave
    return pdfsave._stream(writer, b'\n'.join(c.get_object().get_data() for c in src['/Contents']))
