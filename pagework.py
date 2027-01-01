"""Work on whole pages: blacking out so that what was there is gone, comparing two versions of a
document, making pages from pictures, and passwords. No window code; docmore.py has the buttons.
"""
import ctypes
import difflib
import io
import math
import re

import pypdf
import pypdfium2
import pypdfium2.raw as raw
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps
from pypdf.constants import UserAccessPermissions as Allow
from pypdf.generic import NameObject, NumberObject

import annots
import pdfdoc
from pdfsave import _dict, _escape, _n, _name, _stream

BIG = 45e6                  # most pixels in the picture of one page
GONE = (0, 0, 0)


# ------------------------------------------------------------- a page that is a picture
def picture_pdf(pages):
    """A PDF from [(picture, width, height, [(word, box)])]; the words are there to search and copy, not to see."""
    writer = pypdf.PdfWriter()
    font = None
    for img, w, h, words in pages:
        page = writer.add_blank_page(w, h)
        img = img.convert('RGB')
        if img.convert('L').convert('RGB').tobytes() == img.tobytes():
            img = img.convert('L')
        sharp = _stream(writer, img.tobytes())
        jpeg = io.BytesIO()
        img.save(jpeg, 'JPEG', quality=92, subsampling=0)
        about = dict(Type=_name('XObject'), Subtype=_name('Image'), Width=NumberObject(img.width), Height=NumberObject(img.height),
                     ColorSpace=_name('DeviceGray' if img.mode == 'L' else 'DeviceRGB'), BitsPerComponent=NumberObject(8))
        pic = sharp.get_object()
        for key, value in about.items():
            pic[_name(key)] = value
        if len(jpeg.getvalue()) * 3 < len(pic._data):           # a photograph: lines and letters stay sharp otherwise
            pic._data = jpeg.getvalue()
            pic[_name('Filter')] = _name('DCTDecode')
            pic.pop('/DecodeParms', None)
        out = [b'q %s 0 0 %s 0 0 cm /P Do Q' % (_n(w).encode(), _n(h).encode())]
        res = _dict(XObject=_dict(P=sharp))
        for word, (x0, y0, x1, y1, *way) in words:
            way = way[0] if way else 0
            long, tall = (x1 - x0, y1 - y0) if way in (0, 180) else (y1 - y0, x1 - x0)
            plain = word.encode('cp1252', 'ignore').decode('cp1252').strip()
            size = max(1.0, tall * 0.9)
            wide = annots.text_width(plain, size)
            at = {0: (1, 0, 0, 1, x0, h - y1 + tall * 0.18), 90: (0, -1, 1, 0, x0 + tall * 0.18, h - y0), 180: (-1, 0, 0, -1, x1, h - y0 - tall * 0.18),
                  270: (0, 1, -1, 0, x1 - tall * 0.18, h - y1)}[way]
            if plain and wide > 0 and long > 0:
                out.append(('BT 3 Tr /F %s Tf %s Tz %s Tm (' % (_n(size), _n(long / wide * 100), ' '.join(_n(v) for v in at))).encode()
                           + _escape(plain) + b' ) Tj ET')
        if words:
            if font is None:
                font = writer._add_object(_dict(Type=_name('Font'), Subtype=_name('Type1'), BaseFont=_name('Helvetica'), Encoding=_name('WinAnsiEncoding')))
            res[_name('Font')] = _dict(F=font)
        page[NameObject('/Resources')] = res
        page[NameObject('/Contents')] = _stream(writer, b'\n'.join(out))
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def from_pictures(paths):
    """A PDF with one page for each picture file, no bigger than Letter, whichever way round suits it."""
    pages = []
    for path in paths:
        img = ImageOps.exif_transpose(Image.open(path))
        if img.mode in ('RGBA', 'LA', 'P'):
            over = img.convert('RGBA')
            img = Image.new('RGB', img.size, 'white')
            img.paste(over, mask=over.getchannel('A'))
        img = img.convert('RGB')
        most = (792, 612) if img.width > img.height else (612, 792)
        k = min(most[0] / img.width, most[1] / img.height)
        w, h = round(img.width * k, 2), round(img.height * k, 2)
        if img.width * img.height > BIG:
            img.thumbnail((6700, 6700), Image.Resampling.LANCZOS)
        pages.append((img, w, h, []))
    return picture_pdf(pages)


def words_on(doc, index):
    """[(word, [x0, y0, x1, y1, way it runs: 0, 90 down, 180, 270 up])] of a page, in page coordinates."""
    tp, m = doc.textpage(index), doc.affine(index)
    n, text = tp.count_chars(), []
    out, box, first, r = [], None, None, None

    def done():
        if text and box:
            dx, dy = r[0] + r[2] - first[0] - first[2], r[1] + r[3] - first[1] - first[3]
            out.append((''.join(text), box + [(0 if dx >= 0 else 180) if abs(dx) >= abs(dy) else 90 if dy > 0 else 270]))
    a, b, c, d = (ctypes.c_double() for _ in range(4))
    for i in range(n + 1):
        ch = chr(raw.FPDFText_GetUnicode(tp, i)) if i < n else ' '
        if ch.isspace() or ch in '\0\ufffe\uffff':
            done()
            text, box = [], None
            continue
        if not raw.FPDFText_GetCharBox(tp, i, a, b, c, d):
            continue
        p, q = pdfdoc.apply(m, a.value, c.value), pdfdoc.apply(m, b.value, d.value)
        new = [min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])]
        if box and max(new[0] - r[2], r[0] - new[2], new[1] - r[3], r[1] - new[3]) > 1.2 * max(new[2] - new[0], new[3] - new[1], r[2] - r[0], r[3] - r[1], 2):
            done()                      # a jump without a space
            text, box = [], None
        r = new
        first = r if box is None else first
        text.append(ch)
        box = r if box is None else [min(box[0], r[0]), min(box[1], r[1]), max(box[2], r[2]), max(box[3], r[3])]
    return out


def meets(a, b, by=0.0):
    return min(a[2], b[2]) - max(a[0], b[0]) > by and min(a[3], b[3]) - max(a[1], b[1]) > by


# ------------------------------------------------------------- blacking out
def black_out(doc, page, filled=()):
    """Replace a page by a picture of itself with the blacked-out places painted over.

    Nothing of the old page is carried along except the picture and the words that are clear of every
    box, so there is nothing under the black to find. `filled` are form entries to draw first.
    Returns the words taken out. The page keeps its place, size and turn.
    """
    source = doc.doc(page)
    doc.sync_hidden(page)
    w, h = doc.base_size(page)
    marks = doc.on_page(page)
    boxes = [m['box'] for m in marks if m['kind'] == 'redact']
    s = min(220 / 72, math.sqrt(BIG / (w * h)))
    img = source.render(page.index, s, (0, 0, w, h))
    annots.draw(img, list(filled) + [m for m in marks if m['kind'] != 'redact'], s, (0, 0))
    d = ImageDraw.Draw(img)
    for b in boxes:
        d.rectangle((math.floor(b[0] * s) - 1, math.floor(b[1] * s) - 1, math.ceil(b[2] * s) + 1, math.ceil(b[3] * s) + 1), fill=GONE)
    keep, out = [], []
    for word, box in words_on(source, page.index):
        (out if any(meets(box, b) for b in boxes) else keep).append((word, box))
    data = picture_pdf([(img, w, h, keep)])
    at = doc.place(page.uid)
    new = doc.insert_data(at, data)[0]
    doc.pages[at].turn = page.turn
    doc.pages = [p for p in doc.pages if p.uid != page.uid]
    doc.marks.pop(page.uid, None)
    doc.forms.pop(page.uid, None)
    doc.emptied = True
    return new, out


def phrases(words):
    """Blacked-out words put back together as they were read: runs on one line."""
    out, last = [], None
    for word, b in words:
        if last and abs(b[1] - last[1]) < 4 and 0 <= b[0] - last[2] < 14:
            out[-1] += ' ' + word
        else:
            out.append(word)
        last = b
    return [p.strip(' .,;:()') for p in out if len(p.strip(' .,;:()')) >= 4]


def left_behind(doc, texts):
    """Where blacked-out words can still be read in the rest of the document: [(text, place)]."""
    texts = list(dict.fromkeys(t for t in texts if t))[:200]
    found = []
    flat = lambda s: ' '.join(str(s or '').lower().split())

    def look(where, text):
        text = flat(text)
        for t in texts:
            if flat(t) in text:
                found.append((t, where))
    for i, p in enumerate(doc.pages):
        look('page %d' % (i + 1), doc.doc(p).textpage(p.index).get_text_range())
        look('a comment on page %d' % (i + 1), ' '.join(str(m.get('text') or '') + ' ' + str(m.get('quote') or '') for m in doc.on_page(p))
             + ' '.join(n['text'] for n in doc.notes(p)))
        look('a form field on page %d' % (i + 1), ' '.join(doc.value(w) for w in doc.widgets(p)))
    main = doc.sources[0]
    if any(p.src == 0 for p in doc.pages):              # otherwise nothing of the old file's own is kept
        try:
            look('the document details', ' '.join(str(v) for v in (main.reader.metadata or {}).values()))
            look('a bookmark', ' | '.join(b.get_title() for b in main.pdf.get_toc()))
            look('an attached file', ' '.join(main.reader.attachments))
        except Exception:
            pass
    return list(dict.fromkeys(found))


# ------------------------------------------------------------- comparing
def pair_up(old, new):
    """[(old page or None, new page or None)] by what the pages say. `old` and `new` are lists of sets of words."""
    def like(a, b):
        return 0.55 if not a and not b else 2 * len(a & b) / (len(a) + len(b))
    n, m = len(old), len(new)
    if n * m > 250000:
        return [(i if i < n else None, i if i < m else None) for i in range(max(n, m))]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            s = like(old[i], new[j])
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + (s if s > 0.3 else -1) + (0.01 if i == j else 0))
    out, i, j = [], 0, 0
    while i < n and j < m:
        s = like(old[i], new[j])
        if abs(best[i][j] - (best[i + 1][j + 1] + (s if s > 0.3 else -1) + (0.01 if i == j else 0))) < 1e-9:
            out.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            out.append((i, None))
            i += 1
        else:
            out.append((None, j))
            j += 1
    out += [(k, None) for k in range(i, n)] + [(None, k) for k in range(j, m)]
    # one page out and one in, side by side, is a page that was rewritten
    tidy = []
    for a, b in out:
        if tidy and a is None and tidy[-1][1] is None:
            tidy[-1] = (tidy[-1][0], b)
        elif tidy and b is None and tidy[-1][0] is None:
            tidy[-1] = (a, tidy[-1][1])
        else:
            tidy.append((a, b))
    return tidy


def differences(a, b):
    """Two pictures of a page -> (picture with what went in red and what came in blue, [boxes in pixels])."""
    size = max(a.width, b.width), max(a.height, b.height)

    def grey(img):
        full = Image.new('L', size, 255)
        full.paste(img.convert('L'))
        return full
    a, b = grey(a), grey(b)
    strong = lambda v: 0 if v < 45 else 255
    # a line a pixel aside is the same line: each is compared with the darkest pixel around it in the other
    went = ImageChops.subtract(b.filter(ImageFilter.MinFilter(3)), a).point(strong)
    came = ImageChops.subtract(a.filter(ImageFilter.MinFilter(3)), b).point(strong)
    pale = ImageChops.lighter(a, b).point(lambda v: 130 + v * 125 // 255).convert('RGB')
    red, blue = Image.new('RGB', size, (224, 30, 30)), Image.new('RGB', size, (20, 90, 220))
    pale.paste(red, mask=went)
    pale.paste(blue, mask=came)
    cell = 10
    grid = ImageChops.lighter(went, came)
    grid = grid.resize((math.ceil(size[0] / cell), math.ceil(size[1] / cell)), Image.Resampling.BOX).point(lambda v: 255 if v > 5 else 0)
    near = grid.filter(ImageFilter.MaxFilter(3))
    gw, gh = grid.size
    pix, boxes = near.load(), []
    for y in range(gh):
        for x in range(gw):
            if pix[x, y]:
                pix[x, y], todo, box = 0, [(x, y)], [x, y, x, y]
                while todo:
                    u, v = todo.pop()
                    box = [min(box[0], u), min(box[1], v), max(box[2], u), max(box[3], v)]
                    for p, q in ((u + 1, v), (u - 1, v), (u, v + 1), (u, v - 1)):
                        if 0 <= p < gw and 0 <= q < gh and pix[p, q]:
                            pix[p, q] = 0
                            todo.append((p, q))
                boxes.append([box[0] * cell, box[1] * cell, min(size[0], (box[2] + 1) * cell), min(size[1], (box[3] + 1) * cell)])
    return pale, boxes


def said(old, new):
    """A change in words: 'was "January", now "February"'."""
    a, b = old.split(), new.split()
    went, came = [], []
    for op, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != 'equal':
            went += a[i:j]
            came += b[k:l]
    short = lambda w: ' '.join(w)[:160]
    if went and came:
        return 'Was "%s", now "%s"' % (short(went), short(came))
    return 'Taken out: "%s"' % short(went) if went else 'Added: "%s"' % short(came) if came else 'The drawing changed here'


def compare(old, new, progress=lambda n, of: None):
    """Compare two open documents (docfile.Document), older first.

    Returns (PDF data, {page: [(box, words about it)]}, number of changes). Each page of the result shows
    the two versions over each other.
    """
    text = lambda d: [set(d.doc(p).textpage(p.index).get_text_range().split()) for p in d.pages]
    pairs = pair_up(text(old), text(new))

    def look(d, n, s):
        p = d.pages[n]
        d.sync_hidden(p)
        w, h = d.base_size(p)
        img = d.doc(p).render(p.index, s, (0, 0, w, h))
        annots.draw(img, [m for m in d.on_page(p)], s, (0, 0))
        words = words_on(d.doc(p), p.index)
        turn = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}.get(p.turn)
        if turn:
            at = {90: lambda x, y: (h - y, x), 180: lambda x, y: (w - x, h - y), 270: lambda x, y: (y, w - x)}[p.turn]
            words = [(t, [min(u[0], v[0]), min(u[1], v[1]), max(u[0], v[0]), max(u[1], v[1])]) for t, (x0, y0, x1, y1, *_) in words
                     for u, v in [(at(x0, y0), at(x1, y1))]]
            img = img.transpose(turn)
        return img, words
    pages, notes, total = [], {}, 0
    for n, (i, j) in enumerate(pairs):
        progress(n + 1, len(pairs))
        sizes = [d.size(d.pages[k]) for d, k in ((old, i), (new, j)) if k is not None]
        w, h = max(z[0] for z in sizes), max(z[1] for z in sizes)
        s = min(150 / 72, math.sqrt(BIG / 4 / (w * h)))
        blank = Image.new('RGB', (round(w * s), round(h * s)), 'white')
        a, wa = look(old, i, s) if i is not None else (blank, [])
        b, wb = look(new, j, s) if j is not None else (blank, [])
        img, boxes = differences(a, b)
        found = []
        if i is None or j is None:
            found = [([12, 12, w - 12, h - 12], 'This page was added' if i is None else 'This page was taken out')]
        else:
            for box in boxes[:400]:
                box = [v / s for v in box]
                near = [box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1]
                inside = lambda words: ' '.join(t for t, r in words if meets(near, r))
                found.append((box, said(inside(wa), inside(wb))))
        total += len(found)
        if found:
            notes[n] = found
        pages.append((img, w, h, wb or wa))
    return picture_pdf(pages), notes, total


# ------------------------------------------------------------- passwords
def protect(data, to_open, to_change, printing=True, copying=True, changing=False):
    """The PDF encrypted (AES-256). Either password may be empty, not both."""
    import secrets
    allow = Allow.PRINT | Allow.PRINT_TO_REPRESENTATION if printing else Allow(0)
    if copying:
        allow |= Allow.EXTRACT
    allow |= Allow.EXTRACT_TEXT_AND_GRAPHICS             # reading aloud for those who need it
    if changing:
        allow |= Allow.MODIFY | Allow.ADD_OR_MODIFY | Allow.FILL_FORM_FIELDS | Allow.ASSEMBLE_DOC
    writer = pypdf.PdfWriter(clone_from=pdfdoc.reader_for(data))
    writer.encrypt(user_password=to_open, owner_password=to_change or secrets.token_urlsafe(24), permissions_flag=allow, algorithm='AES-256')
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def may_unlock(doc):
    """True when the password given opens the file with every right: then it may also be saved without one."""
    return doc.encrypted and raw.FPDF_GetDocPermissions(doc.pdf) & 0xFFFFFFFC == 0xFFFFFFFC


def unprotected(doc):
    """The same PDF without its password."""
    if not may_unlock(doc):
        raise ValueError('Only the password for changing the file can take the protection off.')
    pdf = pypdfium2.PdfDocument(doc.data, password=doc.password)
    try:
        buf = io.BytesIO()
        pdf.save(buf, flags=raw.FPDF_REMOVE_SECURITY)
        return buf.getvalue()
    finally:
        pdf.close()


SCALE = re.compile(r'(?<![\d:/.])1\s*:\s*(\d{1,3}(?:[ ,]\d{3})+|\d{2,7})(?![\d:])')


def printed_scale(text):
    """The n of a scale like 1:20,000 written on a page, or None."""
    found = [int(re.sub(r'\D', '', m.group(1))) for m in SCALE.finditer(text)]
    found = [n for n in found if 10 <= n <= 5000000]
    return found[0] if found and len(set(found)) == 1 else None
