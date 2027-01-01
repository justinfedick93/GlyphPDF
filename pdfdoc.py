"""One open PDF: drawing, text, georeferencing entries and carried markups.

Drawing and text come from PDFium (BSD / Apache 2.0, through pypdfium2) and the file
structure from pypdf (BSD). The whole file is read into memory, so the PDF on disk is
never locked while it is open here.

Page coordinates everywhere in the program: points, origin at the top left of the page
as displayed (crop box and rotation applied), y down.
"""
import ctypes
import io
import math

import pypdf
import pypdfium2
import pypdfium2.raw as pdfium
from PIL import Image
from pypdf.generic import (ArrayObject, BooleanObject, DictionaryObject, IndirectObject, NameObject,
                           NullObject, StreamObject)

MARK = b'%GlyphPDF'         # starts every content stream this program adds to a page


def plain(obj, depth=0):
    """A pypdf object as ordinary Python: dicts without the slashes, lists, numbers, text."""
    if depth > 40:
        raise ValueError('nested too deeply')
    if isinstance(obj, IndirectObject):
        obj = obj.get_object()
    if obj is None or isinstance(obj, NullObject):
        return None
    if isinstance(obj, StreamObject):
        return None
    if isinstance(obj, DictionaryObject):
        return {str(k)[1:]: plain(dict.__getitem__(obj, k), depth + 1) for k in obj}
    if isinstance(obj, ArrayObject):
        return [plain(list.__getitem__(obj, i), depth + 1) for i in range(len(obj))]
    if isinstance(obj, BooleanObject):
        return bool(obj.value)
    if isinstance(obj, NameObject):
        return str(obj)
    if isinstance(obj, bytes):
        return obj.decode('utf-8', 'replace')
    if isinstance(obj, int):
        return int(obj)
    if isinstance(obj, float):
        return float(obj)
    return str(obj)


def inherited(page, key):
    """A page attribute that may live further up the page tree."""
    node = page
    for _ in range(60):
        if node is None:
            return None
        if key in node:
            return node[key]
        node = node.get('/Parent')
        node = node.get_object() if node is not None else None
    return None


def page_matrix(page):
    """((a, b, c, d, e, f), width, height): PDF user space -> page coordinates."""
    media = [float(v) for v in (inherited(page, '/MediaBox') or [0, 0, 612, 792])]
    crop = [float(v) for v in (inherited(page, '/CropBox') or media)]

    def tidy(b):
        return [min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])]
    media, crop = tidy(media), tidy(crop)
    x0, y0, x1, y1 = (max(media[0], crop[0]), max(media[1], crop[1]), min(media[2], crop[2]), min(media[3], crop[3]))
    if x1 <= x0 or y1 <= y0:
        x0, y0, x1, y1 = media
    turn = int(float(inherited(page, '/Rotate') or 0)) % 360
    w, h = x1 - x0, y1 - y0
    if turn == 90:
        return (0, 1, 1, 0, -y0, -x0), h, w
    if turn == 180:
        return (-1, 0, 0, 1, x1, -y0), w, h
    if turn == 270:
        return (0, -1, -1, 0, y1, x1), h, w
    return (1, 0, 0, -1, -x0, y1), w, h


def apply(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def invert(m):
    a, b, c, d, e, f = m
    det = a * d - b * c
    return d / det, -b / det, -c / det, a / det, (c * f - d * e) / det, (b * e - a * f) / det


def content_streams(page):
    """The page's content streams as they are listed (references where possible)."""
    raw = dict.get(page, '/Contents')
    if raw is None:
        return []
    body = raw.get_object()
    if isinstance(body, ArrayObject):
        return [list.__getitem__(body, i) for i in range(len(body))]
    return [raw]


def is_ours(ref):
    try:
        return ref.get_object().get_data().lstrip().startswith(MARK)
    except Exception:
        return False


def reader_for(data, password=None):
    """A pypdf reader that reads files saved more than once correctly.

    Every save can end in a cross-reference stream, and the next save may reuse its number for
    something else. pypdf keeps the old stream under that number; forgetting it makes pypdf look
    the number up properly, as other readers do.
    """
    reader = pypdf.PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted:
        reader.decrypt(password or '')
    for key, obj in list(reader.resolved_objects.items()):
        if isinstance(obj, DictionaryObject) and obj.get('/Type') == '/XRef':
            del reader.resolved_objects[key]
    return reader


def adding_writer(data):
    """A pypdf writer whose changes are added to the end of the file."""
    writer = pypdf.PdfWriter(reader_for(data), incremental=True)
    writer._add_object(NullObject())        # the number the last save's index may have used
    return writer


class NeedPassword(ValueError):
    pass


class Doc:
    def __init__(self, path, password=None, forms=False, data=None):
        self.path = path
        self.data = data
        if data is None:
            with open(path, 'rb') as handle:
                self.data = handle.read()
        if b'%PDF-' not in self.data[:2048]:
            raise ValueError('This file is not a PDF.')
        try:
            self.pdf = pypdfium2.PdfDocument(self.data, password=password)
        except pypdfium2.PdfiumError as exc:
            if 'assword' in str(exc):
                raise NeedPassword('This PDF is protected with a password.')
            raise ValueError('This PDF is damaged and cannot be opened (%s).' % exc)
        self._reader, self._page, self._affine, self._text = None, (None, None), {}, (None, None)
        self.password = password
        self.hidden = {}                # page -> numbers of the annotations not being drawn
        self.forms = False
        if forms:
            try:
                self.pdf.init_forms()               # has to come before any page is loaded
                self.forms = self.pdf.formenv is not None
                if self.forms:
                    pdfium.FPDF_SetFormFieldHighlightAlpha(self.pdf.formenv, 0)
            except Exception:                       # a form that cannot be started is shown as the page it is on
                self.forms = False
        self.page_count = len(self.pdf)
        if not self.page_count:
            self.pdf.close()
            raise ValueError('The PDF contains no pages.')

    @property
    def reader(self):
        if self._reader is None:
            self._reader = reader_for(self.data, self.password)
        return self._reader

    def page(self, index):
        """The PDFium page; the last one stays loaded, which makes panning quick."""
        if self._page[0] != index:
            self.drop_page()
            self._page = (index, self.pdf[index])
        return self._page[1]

    def drop_page(self):
        if self._text[1] is not None:
            self._text[1].close()
        if self._page[1] is not None:
            self._page[1].close()
        self._page, self._text = (None, None), (None, None)

    def textpage(self, index):
        page = self.page(index)
        if self._text[0] != index:
            self._text = (index, page.get_textpage())
        return self._text[1]

    def size(self, index):
        return self.pdf.get_page_size(index)

    def affine(self, index):
        """PDF user space -> page coordinates, as PDFium itself places things."""
        if index not in self._affine:
            page, (w, h) = self.page(index), self.size(index)
            k = 1000 if max(w, h) < 1e6 else 1
            x, y = ctypes.c_int(), ctypes.c_int()

            def at(px, py):
                pdfium.FPDF_PageToDevice(page, 0, 0, round(w * k), round(h * k), 0, px, py, x, y)
                return x.value / k, y.value / k
            o, r, u = at(0, 0), at(1000, 0), at(0, 1000)
            self._affine[index] = tuple(round(v, 3) for v in ((r[0] - o[0]) / 1000, (r[1] - o[1]) / 1000,
                                                              (u[0] - o[0]) / 1000, (u[1] - o[1]) / 1000)) + o
        return self._affine[index]

    def permissions(self):
        """(may print, may copy text, may change) as the author set it."""
        bits = pdfium.FPDF_GetDocPermissions(self.pdf)
        return bool(bits & 4), bool(bits & 16), bool(bits & 8)

    @property
    def encrypted(self):
        return pdfium.FPDF_GetSecurityHandlerRevision(self.pdf) >= 0

    def hide_only(self, index, numbers):
        """Draw every annotation of a page except these. Only in memory."""
        have, page = self.hidden.get(index, set()), self.page(index)
        for n in numbers ^ have:
            annot = pdfium.FPDFPage_GetAnnot(page, n)
            if annot:
                flags = pdfium.FPDFAnnot_GetFlags(annot)
                pdfium.FPDFAnnot_SetFlags(annot, flags | 2 if n in numbers else flags & ~2)
                pdfium.FPDFPage_CloseAnnot(annot)
        if numbers != have:
            self.hidden[index] = set(numbers)
            self.drop_page()            # form fields are only looked at when a page is loaded

    def rect(self, index):
        w, h = self.size(index)
        return 0.0, 0.0, w, h

    def render(self, index, scale, box):
        """Draw `box` = (x0, y0, x1, y1) in page coordinates at `scale` pixels per point."""
        x0, y0, x1, y1 = box
        w, h = max(1, math.ceil((x1 - x0) * scale)), max(1, math.ceil((y1 - y0) * scale))
        if scale < 1.6 and w * h < 6e6:     # PDFium never draws a line under a pixel: halve that when zoomed out
            return self._draw(index, scale * 2, (x0, y0), w * 2, h * 2).resize((w, h), Image.Resampling.BOX)
        return self._draw(index, scale, (x0, y0), w, h)

    def _draw(self, index, scale, corner, w, h):
        x0, y0 = corner
        bitmap = pypdfium2.PdfBitmap.new_native(w, h, pdfium.FPDFBitmap_BGRx)
        try:
            bitmap.fill_rect((255, 255, 255, 255), 0, 0, w, h)
            matrix = pdfium.FS_MATRIX(scale, 0, 0, scale, -x0 * scale, -y0 * scale)
            clip = pdfium.FS_RECTF(0, 0, w, h)
            pdfium.FPDF_RenderPageBitmapWithMatrix(bitmap, self.page(index), matrix, clip, pdfium.FPDF_ANNOT)
            if self.forms:
                pw, ph = self.size(index)
                pdfium.FPDF_FFLDraw(self.pdf.formenv, bitmap, self.page(index), round(-x0 * scale), round(-y0 * scale),
                                    round(pw * scale), round(ph * scale), 0, pdfium.FPDF_ANNOT)
            return Image.frombuffer('RGB', (w, h), bytes(bitmap.buffer), 'raw', 'BGRX', bitmap.stride, 1).copy()
        finally:
            bitmap.close()

    def text_in(self, index, box):
        """Text whose letters are centred inside the box, in reading order."""
        page = self.page(index)
        text = page.get_textpage()
        try:
            w, h = self.size(index)
            x = [ctypes.c_double() for _ in range(2)]
            corners = []
            for dx, dy in ((box[0], box[1]), (box[2], box[3])):
                pdfium.FPDF_DeviceToPage(page, 0, 0, int(w * 100), int(h * 100), 0, int(dx * 100), int(dy * 100), *x)
                corners.append((x[0].value, x[1].value))
            left, right = sorted(c[0] for c in corners)
            bottom, top = sorted(c[1] for c in corners)
            return text.get_text_bounded(left, bottom, right, top).replace('\r\n', '\n')
        finally:
            text.close()

    def matrix(self, index):
        return page_matrix(self.reader.pages[index])[0]

    def viewports(self, index):
        """The page's map frames (its /VP entry) as ordinary Python lists and dicts."""
        out = plain(dict.get(self.reader.pages[index], '/VP'))
        return [out] if isinstance(out, dict) else out or []

    def attachment(self, name):
        try:
            found = self.reader.attachments.get(name)
            return found[0] if found else None
        except Exception:
            return None

    def without_ours(self):
        """Show the page without the artwork an earlier save drew on it. The file is not changed."""
        writer = adding_writer(self.data)
        if not remove_ours(writer):
            return False
        out = io.BytesIO()
        writer.write(out)
        self.close()
        self.data = out.getvalue()
        self.pdf = pypdfium2.PdfDocument(self.data)
        self._reader, self._page, self._affine, self._text = None, (None, None), {}, (None, None)
        return True

    def close(self):
        self.drop_page()
        self.pdf.close()


def remove_ours(writer):
    """Take this program's content streams off every page. Returns how many pages had some."""
    n = 0
    for page in writer.pages:
        streams = content_streams(page)
        keep = [s for s in streams if not is_ours(s)]
        if len(keep) != len(streams):
            page[NameObject('/Contents')] = ArrayObject(keep)
            n += 1
    return n
