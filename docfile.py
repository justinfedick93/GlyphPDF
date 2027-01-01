"""A document being worked on: its pages, comments and form entries, with undo and saving.

The files it is made of are read once and never changed in memory. Everything the person
does lives in `state`, a small structure that can be copied for undo and applied to those
untouched originals at every save. Pages that stay where they were are saved by adding to
the end of the file, so nothing already in it (map georeferencing, links, signatures) is rewritten.
"""
import base64
import collections
import copy
import io
import json
import os
import re

import pypdf
import pypdfium2
import pypdfium2.raw as raw
from pypdf.generic import (ArrayObject, BooleanObject, DictionaryObject, NameObject, NumberObject, TextStringObject)

import annots
import formfields
import pagedit
import pdfdoc
import pdfsave


PICTURES = ('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tif', '.tiff')


class Page:
    """One page as it currently stands: where it comes from, how it has been turned, and edits to its content (pagedit ops)."""

    def __init__(self, uid, src, index, turn=0, ops=()):
        self.uid, self.src, self.index, self.turn, self.ops = uid, src, index, turn, tuple(ops)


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


def blank_pdf(size):
    """An empty one-page PDF."""
    writer = pypdf.PdfWriter()
    writer.add_blank_page(*size)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class Document:
    def __init__(self, path, password=None, blank=None):
        self.path = path
        self.untitled = blank is not None               # made here and not saved anywhere yet
        self.emptied = False                            # something has been blacked out since it was opened
        self.sources = [pdfdoc.Doc(path, password, forms=True, data=blank if isinstance(blank, bytes) else blank_pdf(blank) if blank else None)]
        self.origins = [path]                           # what each source was read from; ['blank', w, h] for an empty page
        self.can_print, self.can_copy, _ = self.sources[0].permissions()
        self.locked = self.sources[0].encrypted         # an encrypted file is shown, not changed
        self.next = 0
        self.stamp = self.opened = None if blank else self._stamp(path)        # the file as it is now, and as it was opened
        self.pages = [self._page(0, i) for i in range(self.sources[0].page_count)]
        self.marks = {}                 # page uid -> [mark]
        self.gone = set()               # (source, page index, number) of comments and form fields taken off the page
        self.fields = {}                # form field name -> new value
        self.forms = {}                 # page uid -> [form field made or changed here]
        self.undo_stack, self.redo_stack = [], []
        self.saved = self._snapshot()
        self._notes, self._widgets, self._hidden = {}, {}, {}
        self._edited, self._joined = collections.OrderedDict(), {}

    @staticmethod
    def _stamp(path):
        try:
            s = os.stat(path)
            return s.st_mtime_ns, s.st_size
        except OSError:
            return None

    def start_from(self, data):
        """Recovery: count changes from this version of the file instead of the one on disk."""
        self.sources[0] = pdfdoc.Doc(self.path, self.sources[0].password, forms=True, data=data)
        self.opened = None
        self._notes, self._widgets, self._hidden = {}, {}, {}
        self._edited.clear()
        self._joined.clear()

    def _page(self, src, index):
        self.next += 1
        return Page(self.next, src, index)

    def doc(self, page):
        """The open PDF that shows this page as it is now."""
        return self.edited(page) if page.ops else self.sources[page.src]

    def edited(self, page):
        """A copy of the page's file with this page's edits made. The originals are never touched."""
        key = page.src, page.index, json.dumps(page.ops, sort_keys=True)
        if key not in self._edited:
            doc = self._fresh(page)
            pagedit.Editor(doc, page.index).apply(page.ops)
            self._edited[key] = doc
            while len(self._edited) > 10:
                self._edited.popitem(last=False)[1].close()
        self._edited.move_to_end(key)
        return self._edited[key]

    def _fresh(self, page):
        """The page's file, opened again for editing. Content that comes in pieces is joined first: a piece cannot be rebuilt alone."""
        key = page.src, page.index
        source = self.sources[page.src]
        if key not in self._joined:
            self._joined[key] = None
            contents = source.reader.pages[page.index].get('/Contents')
            if isinstance(contents, list) and len(contents) != 1:
                writer = pdfdoc.adding_writer(source.data)
                pg = writer.pages[page.index]
                pg[NameObject('/Contents')] = pdfsave._stream(writer, b'\n'.join(c.get_object().get_data() for c in contents))
                out = io.BytesIO()
                writer.write(out)
                self._joined[key] = out.getvalue()
                while sum(v is not None for v in self._joined.values()) > 4:
                    del self._joined[next(k for k, v in self._joined.items() if v is not None)]
        return pdfdoc.Doc(source.path, forms=True, data=self._joined.get(key) or source.data)

    def edit(self, page, *ops):
        """Change what is on a page. Returns the name of a stand-in font when one was needed.

        Raises pagedit.Refused, leaving the page as it was, when the result would differ anywhere else on the page.
        """
        before, after = self.doc(page), self._fresh(page)
        try:
            editor = pagedit.Editor(after, page.index)
            editor.apply(page.ops)
            editor.apply(ops)
            self.sync_hidden(page)
            after.hide_only(page.index, before.hidden.get(page.index, set()))
            if not all(editor.says(op['text']) for op in ops if op['op'] in ('line', 'text')):
                raise pagedit.Refused('The fonts on this page cannot show that text correctly, so it was left alone.')
            boxes = pagedit.touched(before, after, page.index)
            if not pagedit.undisturbed(before, after, page.index, boxes):
                raise pagedit.Refused('This page is built in a way that cannot be changed without disturbing other parts of it, so it was left alone.')
        except pagedit.Refused:
            after.close()
            raise
        except Exception as exc:
            after.close()
            raise pagedit.Refused('This part of the page cannot be changed (%s).' % exc)
        page.ops = page.ops + tuple(ops)
        self._edited[page.src, page.index, json.dumps(page.ops, sort_keys=True)] = after
        return editor.fallback

    def base_size(self, page):
        """Page size before this session's turning."""
        return self.sources[page.src].size(page.index)

    def size(self, page):
        w, h = self.base_size(page)
        return (h, w) if page.turn % 180 else (w, h)

    # ------------------------------------------------------------ undo
    def _snapshot(self):
        return ([(p.uid, p.src, p.index, p.turn, p.ops) for p in self.pages], copy.deepcopy(self.marks), set(self.gone), dict(self.fields),
                copy.deepcopy(self.forms))

    def _restore(self, snap):
        self.pages = [Page(*p) for p in snap[0]]
        self.marks, self.gone, self.fields, self.forms = copy.deepcopy(snap[1]), set(snap[2]), dict(snap[3]), copy.deepcopy(snap[4])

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
        return self.untitled or (now[0], clean(now[1]), now[2], now[3], clean(now[4])) != (then[0], clean(then[1]), then[2], then[3], clean(then[4]))

    # ------------------------------------------------------------ comments
    def notes(self, page):
        """Comments already in the file on this page. Ones this program wrote are handed over as live marks."""
        key = page.src, page.index
        if key not in self._notes:
            self._notes[key] = []
            try:
                self._notes[key] = annots.read(self.sources[page.src].reader.pages[page.index])
            except Exception:
                pass
            ours = [n for n in self._notes[key] if n['mark']]
            if ours and not self.locked:
                for snap in [None, self.saved] + self.undo_stack + self.redo_stack:     # they were there all along: no undo step
                    marks = self.marks if snap is None else snap[1]
                    marks.setdefault(page.uid, [])[:0] = [copy.deepcopy(n['mark']) for n in ours]
                self._notes[key] = [n for n in self._notes[key] if not n['mark']]
                self._hidden[key] = {n['number'] for n in ours}
        return [n for n in self._notes[key] if key + (n['number'],) not in self.gone]

    def on_page(self, page):
        self.notes(page)
        return self.marks.setdefault(page.uid, [])

    def off(self, page):
        """Numbers of the annotations of a page that are not shown as the file has them: live here, or deleted."""
        key = page.src, page.index
        return self._hidden.get(key, set()) | {n for s, i, n in self.gone if (s, i) == key}

    def sync_hidden(self, page):
        """Keep the picture of the page in step with that."""
        self.notes(page)
        self.doc(page).hide_only(page.index, self.off(page))

    def note_at(self, page, x, y):
        return next((n for n in reversed(self.notes(page)) if n['rect'][0] - 1 <= x <= n['rect'][2] + 1
                     and n['rect'][1] - 1 <= y <= n['rect'][3] + 1), None)

    # ------------------------------------------------------------ form fields
    def file_widgets(self, page):
        """The fields the file has on this page, less those taken off or changed here."""
        key = page.src, page.index
        if key not in self._widgets:
            self._widgets[key] = out = []
            if page.src == 0:
                try:
                    pg = self.sources[0].reader.pages[page.index]
                    m, _, _ = pdfdoc.page_matrix(pg)
                    for n, a in enumerate(pg.get('/Annots') or []):
                        a = a.get_object()
                        w = self._widget(a, m) if a.get('/Subtype') == '/Widget' else None
                        if w:
                            out.append(dict(w, n=n))
                except Exception:
                    pass
        return [w for w in self._widgets[key] if key + (w['n'],) not in self.gone]

    def widgets(self, page):
        """Every form field on a page, from the file or made here."""
        return self.file_widgets(page) + [formfields.widget(f) for f in self.forms.get(page.uid, [])]

    def design(self, page, widget):
        """The changeable version of a field; one from the file is taken over the first time."""
        if 'design' in widget:
            return next(f for f in self.forms[page.uid] if f['id'] == widget['design'])
        f = formfields.from_widget(widget)
        if f['name'] in self.fields and f['kind'] not in ('check', 'radio'):
            f['value'] = self.fields.pop(f['name'])
        self.gone.add((page.src, page.index, widget['n']))
        self.forms.setdefault(page.uid, []).append(f)
        return f

    def field_names(self):
        """{name: kind} of every field in the document."""
        return {w['name']: w['kind'] for p in self.pages for w in self.widgets(p)}

    @staticmethod
    def _widget(a, m):
        kind, flags = _up(a, '/FT'), int(_up(a, '/Ff') or 0)
        if kind not in ('/Tx', '/Btn', '/Ch', '/Sig') or int(a.get('/F', 0) or 0) & 2:
            return None
        if kind == '/Btn' and flags & 0x10000:          # push button
            return None
        if kind == '/Sig' and _up(a, '/V') is not None:       # signed already: not ours to touch
            return None
        r = [float(v) for v in a['/Rect']]
        (ax, ay), (bx, by) = pdfdoc.apply(m, r[0], r[1]), pdfdoc.apply(m, r[2], r[3])
        value = _up(a, '/V')
        options = []
        for o in _up(a, '/Opt') or []:
            o = o.get_object() if hasattr(o, 'get_object') else o
            options.append((str(o[0]), str(o[1])) if isinstance(o, list) and len(o) > 1 else (str(o), str(o)))
        da = re.search(r'([\d.]+)\s+Tf', str(_up(a, '/DA') or ''))
        out = {'name': field_name(a), 'rect': [min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)],
                'kind': {'/Tx': 'text', '/Ch': 'choice', '/Sig': 'sign'}.get(kind, 'radio' if flags & 0x8000 else 'check'), 'value': '' if value is None else str(value),
                'on': _on_state(a) if kind == '/Btn' else None, 'options': options, 'lines': bool(flags & 0x1000), 'free': bool(flags & 0x40000),
                'secret': bool(flags & 0x2000), 'limit': int(_up(a, '/MaxLen') or 0), 'size': float(da.group(1)) if da else 0.0,
                'required': bool(flags & 2), 'locked': bool(flags & 1)}
        out.update(formfields.more_about(a, _up))
        return out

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
        self.origins.append(path)
        fresh = [self._page(len(self.sources) - 1, i) for i in range(src.page_count)]
        self.pages[at:at] = fresh
        return [p.uid for p in fresh]

    def insert_data(self, at, data):
        """Pages made here, as a small PDF of their own."""
        self.sources.append(pdfdoc.Doc('', forms=True, data=data))
        self.origins.append(['data', base64.b64encode(data).decode('ascii')])
        fresh = [self._page(len(self.sources) - 1, i) for i in range(self.sources[-1].page_count)]
        self.pages[at:at] = fresh
        return [p.uid for p in fresh]

    def insert_blank(self, at, size):
        """An empty page. It is a small file of its own, so everything that works on a page works on it too."""
        self.sources.append(pdfdoc.Doc('', forms=True, data=blank_pdf(size)))
        self.origins.append(['blank', float(size[0]), float(size[1])])
        page = self._page(len(self.sources) - 1, 0)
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
            writer = pdfdoc.adding_writer(self.sources[0].data)
            at = list(writer.pages)
        else:
            writer, at = self._assemble(pages)
        fonts = {}
        listings = [page.get('/Annots') for page in at]
        listings = [v.get_object() if v is not None else ArrayObject() for v in listings]
        for p, page in zip(pages, at):
            self._dress(writer, p, page, fonts)
        self._fill(writer, pages, at)
        self._put_fields(writer, pages, at, listings)
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()

    def _assemble(self, pages):
        """A new file with these pages in this order. What was taken out is really gone from it."""
        main = pages[0].src if all(p.src == pages[0].src for p in pages) else 0
        writer = pypdf.PdfWriter(clone_from=pdfdoc.reader_for(self.sources[main].data))
        refs = {(main, i): p.indirect_reference for i, p in enumerate(writer.pages)}
        for src in sorted({p.src for p in pages} - {main}):
            first = len(writer.pages)
            want = sorted({p.index for p in pages if p.src == src})
            reader = pdfdoc.reader_for(self.sources[src].data)
            writer.append(reader, pages=want, import_outline=False)
            for i, p in zip(want, list(writer.pages)[first:]):
                refs[src, i] = p.indirect_reference
        root = writer._root_object['/Pages']
        root_ref = dict.__getitem__(writer._root_object, '/Pages')
        kids = ArrayObject()
        for p in pages:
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
                item = list.__getitem__(listing, i)
                node = item.get_object()
                if id(node) in alive:
                    if '/Kids' in node:
                        node[NameObject('/Kids')] = keep(node['/Kids'])
                    out.append(item)
            return out
        if '/Fields' in form:
            form[NameObject('/Fields')] = keep(form['/Fields'])

    def _dress(self, writer, p, page, fonts):
        """Content edits, turning and comments of one page."""
        if p.ops:
            pagedit.transplant(self.edited(p), p.index, writer, page)
        if p.turn:
            now = int(float(pdfdoc.inherited(page, '/Rotate') or 0))
        drop = self.off(p)
        marks = self.marks.get(p.uid) or []
        if drop or marks:
            old = page.get('/Annots')
            old = old.get_object() if old is not None else ArrayObject()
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
            for w in self.file_widgets(p):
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

    def _put_fields(self, writer, pages, at, listings):
        """Fields taken off leave the form, and those made here join it."""
        lost = [list.__getitem__(old, n) for p, old in zip(pages, listings) for n in sorted(self.off(p))
                if n < len(old) and old[n].get_object().get('/Subtype') == '/Widget']
        designs = [(p, page, f) for p, page in zip(pages, at) for f in self.forms.get(p.uid, [])]
        if not lost and not designs:
            return
        form = formfields.Writer(writer)
        for ref in lost:
            form.remove(ref)
        names = collections.Counter(f['name'] for _, _, f in designs)
        for p, page, f in designs:
            if p.turn:                                  # fields are placed on the page as it was before this session's turning
                now = int(float(pdfdoc.inherited(page, '/Rotate') or 0))
                page[NameObject('/Rotate')] = NumberObject((now - p.turn) % 360)
            box = form.add(page, f, self.fields.get(f['name'], f['value']), names[f['name']] > 1)
            if p.turn:
                page[NameObject('/Rotate')] = NumberObject(now)
            old = page.get('/Annots')
            listing = ArrayObject(list.__iter__(old.get_object())) if old is not None else ArrayObject()
            listing.append(box)
            page[NameObject('/Annots')] = listing
            page[NameObject('/Tabs')] = NameObject('/R')        # Tab goes along the rows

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
            self.path, self.stamp, self.untitled = target, self._stamp(target), False
            self.saved = self._snapshot()
            if self.emptied:
                self._forget_originals(data)
        return len(data)

    def _forget_originals(self, data):
        """After saving a document with places blacked out: nothing in memory can bring them back."""
        keep = [p.uid for p in self.pages]
        for s in self.sources + list(self._edited.values()):
            s.close()
        self._edited.clear()
        self.sources, self.origins, self.emptied, self.opened = [pdfdoc.Doc(self.path, forms=True, data=data)], [self.path], False, self.stamp
        self._notes, self._widgets, self._hidden, self._joined = {}, {}, {}, {}
        self.pages = [Page(uid, 0, i) for i, uid in enumerate(keep)]
        self.marks, self.gone, self.fields, self.forms, self.undo_stack, self.redo_stack = {}, set(), {}, {}, [], []
        self.saved = self._snapshot()

    def flat(self):
        """The finished PDF with comments and form entries made part of the pages, so they can only be looked at."""
        doc = pypdfium2.PdfDocument(self.build())
        try:
            doc.init_forms()
            for i in range(len(doc)):
                page = doc[i]
                if raw.FPDFPage_Flatten(page, raw.FLAT_PRINT) == raw.FLATTEN_FAIL:
                    raise ValueError('Page %d could not be flattened.' % (i + 1))
                page.close()
            buf = io.BytesIO()
            doc.save(buf)
        finally:
            doc.close()
        writer = pypdf.PdfWriter(clone_from=pdfdoc.reader_for(buf.getvalue()))
        writer._root_object.pop('/AcroForm', None)
        if '/Names' in writer._root_object:
            pdfsave._drop_attachment(writer)
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()

    def close(self):
        for s in self.sources + list(self._edited.values()):
            s.close()
        self._edited.clear()


def write_checked(target, data, count, password=None):
    tmp = target + '.saving'
    try:
        with open(tmp, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        check = pdfdoc.Doc(tmp, password)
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
    """Join whole PDFs and pictures into one, keeping each file's bookmarks under its name."""
    writer = pypdf.PdfWriter()
    count = 0
    for path in paths:
        if path.lower().endswith(PICTURES):
            import pagework
            reader = pdfdoc.reader_for(pagework.from_pictures([path]))
        else:
            with open(path, 'rb') as handle:
                reader = pdfdoc.reader_for(handle.read())
        if reader.is_encrypted:
            raise ValueError('%s is protected by its author, so it cannot be combined.' % os.path.basename(path))
        count += len(reader.pages)
        writer.append(reader, outline_item=os.path.splitext(os.path.basename(path))[0])
    out = io.BytesIO()
    writer.write(out)
    write_checked(target, out.getvalue(), count)
    return count
