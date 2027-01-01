"""A document being worked on: its pages, comments and form entries, with undo and saving.

The files it is made of are read once and never changed in memory. Everything the person
does lives in `state`, a small structure that can be copied for undo and applied to those
untouched originals at every save. Pages that stay where they were are saved by adding to
the end of the file, so nothing already in it (map georeferencing, links, signatures) is rewritten.
"""
import copy
import io
import os
import re

import pypdf
from pypdf.generic import (ArrayObject, BooleanObject, DictionaryObject, NameObject, NumberObject, TextStringObject)

import annots
import pdfdoc
import pdfsave


class Page:
    """One page as it currently stands: where it comes from and how it has been turned."""

    def __init__(self, uid, src, index, turn=0, size=None):
        self.uid, self.src, self.index, self.turn, self.size = uid, src, index, turn, size


def field_name(widget):
    names, node = [], widget
    for _ in range(30):
        if node is None:
            break
        if '/T' in node:
            names.append(str(node['/T']))
        node = node.get('/Parent')
        node = node.get_object() if node is not None else None
    return '.'.join(reversed(names))


def _up(widget, key):
    node = widget
    for _ in range(30):
        if node is None:
            return None
        if key in node:
            return node[key]
        node = node.get('/Parent')
        node = node.get_object() if node is not None else None
    return None


def _on_state(widget):
    """The name a check box or radio button takes when it is on."""
    try:
        return next((k for k in widget['/AP']['/N'] if k != '/Off'), '/Yes')
    except Exception:
        return '/Yes'


class Document:
    def __init__(self, path, password=None):
        self.path = path
        self.sources = [pdfdoc.Doc(path, password, forms=True)]
        self.can_print, self.can_copy, change = self.sources[0].permissions()
        self.locked = self.sources[0].encrypted         # an encrypted file is shown, not changed
        self.next = 0
        self.stamp = self._stamp(path)
        self.pages = [self._page(0, i) for i in range(self.sources[0].page_count)]
        self.marks = {}                 # page uid -> [mark]
        self.gone = set()               # (source, page index, comment number) deleted by the person
        self.fields = {}                # form field name -> new value
        self.undo_stack, self.redo_stack = [], []
        self.saved = self._snapshot()
        self._notes, self._widgets, self._hidden = {}, {}, {}

    @staticmethod
    def _stamp(path):
        try:
            s = os.stat(path)
            return s.st_mtime_ns, s.st_size
        except OSError:
            return None

    def _page(self, src, index, size=None):
        self.next += 1
        return Page(self.next, src, index, 0, size)

    def doc(self, page):
        return self.sources[page.src]

    def base_size(self, page):
        """Page size before this session's turning."""
        return page.size or self.doc(page).size(page.index)

    def size(self, page):
        w, h = self.base_size(page)
        return (h, w) if page.turn % 180 else (w, h)

    # ------------------------------------------------------------ undo
    def _snapshot(self):
        return ([(p.uid, p.src, p.index, p.turn, p.size) for p in self.pages], copy.deepcopy(self.marks), set(self.gone), dict(self.fields))

    def _restore(self, snap):
        self.pages = [Page(*p) for p in snap[0]]
        self.marks, self.gone, self.fields = copy.deepcopy(snap[1]), set(snap[2]), dict(snap[3])

    def checkpoint(self):
        self.undo_stack.append(self._snapshot())
        del self.undo_stack[:-60]
        self.redo_stack = []

    def undo(self, back=True):
        a, b = (self.undo_stack, self.redo_stack) if back else (self.redo_stack, self.undo_stack)
        if not a:
            return False
        b.append(self._snapshot())
        self._restore(a.pop())
        return True

    @property
    def dirty(self):
        now, then = self._snapshot(), self.saved
        clean = lambda marks: {k: v for k, v in marks.items() if v}
        return (now[0], clean(now[1]), now[2:]) != (then[0], clean(then[1]), then[2:])

    # ------------------------------------------------------------ comments
    def notes(self, page):
        """Comments already in the file on this page. Ones this program wrote are handed over as live marks."""
        key = page.src, page.index
        if key not in self._notes:
            self._notes[key] = []
            if page.size is None:
                try:
                    self._notes[key] = annots.read(self.doc(page).reader.pages[page.index])
                except Exception:
                    pass
            ours = [n for n in self._notes[key] if n['mark']]
            if ours and not self.locked:
                for snap in [None, self.saved] + self.undo_stack + self.redo_stack:     # they were there all along: no undo step
                    marks = self.marks if snap is None else snap[1]
                    marks.setdefault(page.uid, [])[:0] = [copy.deepcopy(n['mark']) for n in ours]
                self._notes[key] = [n for n in self._notes[key] if not n['mark']]
                self._hidden[key] = {n['number'] for n in ours}
                for n in ours:
                    self.doc(page).hide_annotation(page.index, n['number'])
        return [n for n in self._notes[key] if key + (n['number'],) not in self.gone]

    def on_page(self, page):
        self.notes(page)
        return self.marks.setdefault(page.uid, [])

    def sync_hidden(self, page):
        """Keep the picture of the page in step with which of its own comments have been deleted."""
        key = page.src, page.index
        self.notes(page)
        want = {n['number'] for n in self._notes[key] if key + (n['number'],) in self.gone}
        have = self._hidden.setdefault(('gone',) + key, set())
        for n in want ^ have:
            self.doc(page).hide_annotation(page.index, n, n in want)
        self._hidden[('gone',) + key] = want

    def note_at(self, page, x, y):
        return next((n for n in reversed(self.notes(page)) if n['rect'][0] - 1 <= x <= n['rect'][2] + 1
                     and n['rect'][1] - 1 <= y <= n['rect'][3] + 1), None)

    # ------------------------------------------------------------ form fields
    def widgets(self, page):
        key = page.src, page.index
        if key not in self._widgets:
            self._widgets[key] = out = []
            if page.size is None and page.src == 0 and self.sources[0].forms:
                try:
                    pg = self.doc(page).reader.pages[page.index]
                    m, _, _ = pdfdoc.page_matrix(pg)
                    for a in pg.get('/Annots') or []:
                        a = a.get_object()
                        if a.get('/Subtype') == '/Widget':
                            w = self._widget(a, m)
                            if w:
                                out.append(w)
                except Exception:
                    pass
        return self._widgets[key]

    @staticmethod
    def _widget(a, m):
        kind, flags = _up(a, '/FT'), int(_up(a, '/Ff') or 0)
        if kind not in ('/Tx', '/Btn', '/Ch') or flags & 1 or int(a.get('/F', 0) or 0) & 2:
            return None
        if kind == '/Btn' and flags & 0x10000:          # push button
            return None
        r = [float(v) for v in a['/Rect']]
        (ax, ay), (bx, by) = pdfdoc.apply(m, r[0], r[1]), pdfdoc.apply(m, r[2], r[3])
        value = _up(a, '/V')
        options = []
        for o in _up(a, '/Opt') or []:
            o = o.get_object() if hasattr(o, 'get_object') else o
            options.append((str(o[0]), str(o[1])) if isinstance(o, list) and len(o) > 1 else (str(o), str(o)))
        da = re.search(r'([\d.]+)\s+Tf', str(_up(a, '/DA') or ''))
        return {'name': field_name(a), 'rect': [min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)],
                'kind': {'/Tx': 'text', '/Ch': 'choice'}.get(kind, 'radio' if flags & 0x8000 else 'check'), 'value': '' if value is None else str(value),
                'on': _on_state(a) if kind == '/Btn' else None, 'options': options, 'lines': bool(flags & 0x1000), 'free': bool(flags & 0x40000),
                'secret': bool(flags & 0x2000), 'limit': int(_up(a, '/MaxLen') or 0), 'size': float(da.group(1)) if da else 0.0,
                'required': bool(flags & 2)}

    def value(self, widget):
        return self.fields.get(widget['name'], widget['value'])

    # ------------------------------------------------------------ pages
    def place(self, uid):
        return next((i for i, p in enumerate(self.pages) if p.uid == uid), None)

    def turn(self, uids, by):
        for p in self.pages:
            if p.uid in uids:
                p.turn = (p.turn + by) % 360

    def remove(self, uids):
        self.pages = [p for p in self.pages if p.uid not in uids]

    def reorder(self, uids, before):
        """Move pages so they sit together in front of position `before`."""
        moving = [p for p in self.pages if p.uid in uids]
        head = [p for p in self.pages[:before] if p.uid not in uids]
        tail = [p for p in self.pages[before:] if p.uid not in uids]
        self.pages = head + moving + tail

    def insert_file(self, path, at, password=None):
        src = pdfdoc.Doc(path, password, forms=True)
        if src.encrypted:
            src.close()
            raise ValueError('%s is protected by its author, so its pages cannot be taken out.' % os.path.basename(path))
        self.sources.append(src)
        fresh = [self._page(len(self.sources) - 1, i) for i in range(src.page_count)]
        self.pages[at:at] = fresh
        return [p.uid for p in fresh]

    def insert_blank(self, at, size):
        page = self._page(0, -1, tuple(size))
        self.pages.insert(at, page)
        return page.uid

    # ------------------------------------------------------------ saving
    def _in_order(self, pages):
        return [(p.src, p.index) for p in pages] == [(0, i) for i in range(self.sources[0].page_count)]

    def build(self, pages=None):
        """The finished PDF as bytes: everything, or just `pages`."""
        whole = pages is None
        pages = self.pages if whole else pages
        if not pages:
            raise ValueError('There are no pages to save.')
        for p in pages:
            self.notes(p)               # marks saved earlier are picked up before they are written again
        if whole and self._in_order(pages):
            writer = pypdf.PdfWriter(io.BytesIO(self.sources[0].data), incremental=True)
            at = list(writer.pages)
        else:
            writer, at = self._assemble(pages)
        fonts = {}
        for p, page in zip(pages, at):
            self._dress(writer, p, page, fonts)
        self._fill(writer, pages, at)
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()

    def _assemble(self, pages):
        """A new file with these pages in this order. What was taken out is really gone from it."""
        main = pages[0].src if all(p.src == pages[0].src for p in pages) else 0
        writer = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(self.sources[main].data), strict=False))
        refs = {(main, i): p.indirect_reference for i, p in enumerate(writer.pages)}
        for src in sorted({p.src for p in pages if p.size is None} - {main}):
            first = len(writer.pages)
            want = sorted({p.index for p in pages if p.src == src})
            reader = pypdf.PdfReader(io.BytesIO(self.sources[src].data), strict=False)
            writer.append(reader, pages=want, import_outline=False)
            for i, p in zip(want, list(writer.pages)[first:]):
                refs[src, i] = p.indirect_reference
        root = writer._root_object['/Pages']
        root_ref = dict.__getitem__(writer._root_object, '/Pages')
        kids = ArrayObject()
        for p in pages:
            if p.size:
                ref = writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Page'), NameObject('/Resources'): DictionaryObject(),
                                                           NameObject('/MediaBox'): pdfsave._numbers((0, 0) + tuple(p.size))}))
            else:
                ref = refs.pop((p.src, p.index))
                page = ref.get_object()
                for key in ('/Resources', '/MediaBox', '/CropBox', '/Rotate'):      # may have been set further up the old tree
                    found = pdfdoc.inherited(page, key)
                    if key not in page and found is not None:
                        page[NameObject(key)] = found
            kids.append(ref)
        for ref in refs.values():                   # bookmarks and links must not keep a removed page alive
            self._clear(writer, ref)
        for ref in kids:
            ref.get_object()[NameObject('/Parent')] = root_ref
        root[NameObject('/Kids')] = kids
        root[NameObject('/Count')] = NumberObject(len(kids))
        for key in ('/Rotate', '/MediaBox', '/CropBox', '/Resources'):
            root.pop(key, None)
        writer._flatten_pages = None
        for key in ('/PageLabels', '/StructTreeRoot', '/OpenAction', '/Threads'):    # tied to the old page order
            writer._root_object.pop(NameObject(key), None)
        self._tidy_fields(writer, kids)
        if '/Names' in writer._root_object:
            pdfsave._drop_attachment(writer)
        writer.compress_identical_objects(remove_duplicates=False, remove_unreferenced=True)
        return writer, [ref.get_object() for ref in kids]

    @staticmethod
    def _clear(writer, ref):
        page = ref.get_object()
        if isinstance(page, DictionaryObject):
            page.clear()
            page[NameObject('/Removed')] = BooleanObject(True)

    @staticmethod
    def _tidy_fields(writer, kids):
        """Form fields that only lived on removed pages go with them."""
        form = writer._root_object.get('/AcroForm')
        if form is None:
            return
        form = form.get_object()
        alive = set()
        for ref in kids:
            for a in ref.get_object().get('/Annots') or []:
                a = a.get_object()
                node = a if a.get('/Subtype') == '/Widget' else None
                for _ in range(30):
                    if node is None:
                        break
                    alive.add(id(node))
                    node = node.get('/Parent')
                    node = node.get_object() if node is not None else None

        def keep(listing):
            out = ArrayObject()
            for i in range(len(listing)):
                raw = list.__getitem__(listing, i)
                node = raw.get_object()
                if id(node) in alive:
                    if '/Kids' in node:
                        node[NameObject('/Kids')] = keep(node['/Kids'])
                    out.append(raw)
            return out
        if '/Fields' in form:
            form[NameObject('/Fields')] = keep(form['/Fields'])

    def _dress(self, writer, p, page, fonts):
        """Turning and comments of one page."""
        if p.turn:
            now = int(float(pdfdoc.inherited(page, '/Rotate') or 0))
        key = p.src, p.index
        drop = self._hidden.get(key, set()) | {n for s, i, n in self.gone if (s, i) == key}
        marks = self.marks.get(p.uid) or []
        if drop or marks:
            raw = page.get('/Annots')
            old = raw.get_object() if raw is not None else ArrayObject()
            listing = ArrayObject()
            for n in range(len(old)):
                item = list.__getitem__(old, n)
                if n in drop:
                    continue
                listing.append(item)
            for m in marks:                         # written before /Rotate changes: marks are in the unturned page
                listing.append(annots.write(writer, page, m, fonts))
            page[NameObject('/Annots')] = listing
        if p.turn:
            page[NameObject('/Rotate')] = NumberObject((now + p.turn) % 360)

    def _fill(self, writer, pages, at):
        if not self.fields:
            return
        form = writer._root_object.get('/AcroForm')
        if form is None:
            return
        for p, page in zip(pages, at):
            texts = {}
            for w in self.widgets(p):
                if w['name'] not in self.fields:
                    continue
                value = self.fields[w['name']]
                if w['kind'] in ('text', 'choice'):
                    texts[w['name']] = value
            for a in (page.get('/Annots') or []) if p.src == 0 else []:
                a = a.get_object()
                if a.get('/Subtype') != '/Widget' or _up(a, '/FT') != '/Btn':
                    continue
                name = field_name(a)
                if name in self.fields:
                    value = NameObject(self.fields[name] or '/Off')
                    a[NameObject('/AS')] = value if _on_state(a) == value else NameObject('/Off')
                    holder = a
                    while '/T' not in holder and '/Parent' in holder:
                        holder = holder['/Parent'].get_object()
                    holder[NameObject('/V')] = value
            if texts:
                writer.update_page_form_field_values(page, texts, auto_regenerate=False)
                self._keep_text(page, texts)

    @staticmethod
    def _keep_text(page, texts):
        """The stored value is exactly what was typed, whatever the appearance could show."""
        for a in page.get('/Annots') or []:
            a = a.get_object()
            if a.get('/Subtype') == '/Widget' and field_name(a) in texts:
                holder = a
                while '/T' not in holder and '/Parent' in holder:
                    holder = holder['/Parent'].get_object()
                holder[NameObject('/V')] = TextStringObject(texts[field_name(a)])

    def signed(self):
        """True when the file carries somebody's digital signature."""
        import pypdfium2.raw as raw
        try:
            return raw.FPDF_GetSignatureCount(self.sources[0].pdf) > 0
        except Exception:
            return False

    def changed_outside(self):
        return self._stamp(self.path) not in (None, self.stamp)

    def save(self, path=None, pages=None):
        """Write the document (or some of its pages) to `path`, proving the result before it replaces anything."""
        if self.locked:
            raise ValueError('This PDF is protected by its author, so it cannot be changed.')
        target = path or self.path
        data = self.build(pages)
        count = len(self.pages if pages is None else pages)
        write_checked(target, data, count)
        if pages is None:
            self.path, self.stamp = target, self._stamp(target)
            self.saved = self._snapshot()
        return len(data)

    def close(self):
        for s in self.sources:
            s.close()


def write_checked(target, data, count):
    tmp = target + '.saving'
    try:
        with open(tmp, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        check = pdfdoc.Doc(tmp)
        try:
            if check.page_count != count:
                raise ValueError('The saved copy did not come out right, so nothing was replaced.')
            check.render(0, 0.2, check.rect(0))
        finally:
            check.close()
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def combine(paths, target):
    """Join whole PDFs into one, keeping each file's bookmarks under its name."""
    writer = pypdf.PdfWriter()
    count = 0
    for path in paths:
        with open(path, 'rb') as handle:
            reader = pypdf.PdfReader(io.BytesIO(handle.read()), strict=False)
        if reader.is_encrypted:
            raise ValueError('%s is protected by its author, so it cannot be combined.' % os.path.basename(path))
        count += len(reader.pages)
        writer.append(reader, outline_item=os.path.splitext(os.path.basename(path))[0])
    out = io.BytesIO()
    writer.write(out)
    write_checked(target, out.getvalue(), count)
    return count
