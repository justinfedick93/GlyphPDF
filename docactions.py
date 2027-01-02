"""What can be done with documents besides reading them: tabs, the side panel, search, stamps and
signatures, page tools, saving, recovery and printing. Mixed into DocView (docview.py).
"""
import base64
import hashlib
import io
import json
import math
import os
import re
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageOps, ImageTk

import annots
import docfile
import formfields
import pdfdoc
import printing

THUMB = 132
PICTURES = [('Pictures', '*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff')]
PDFS = [('PDF files', '*.pdf')]
MIXED = [('PDF files and pictures', '*.pdf *.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff')]
STAMPS = (('APPROVED', '#2f9e44'), ('REVIEWED', '#1971c2'), ('DRAFT', '#868e96'), ('FINAL', '#2f9e44'), ('FOR REVIEW', '#f08c00'),
          ('REVISED', '#7048e8'), ('CONFIDENTIAL', '#e03131'), ('VOID', '#e03131'))


def parse_pages(text, count):
    """'1-3, 7' -> [0, 1, 2, 6]. Raises ValueError with a readable reason."""
    out = []
    for part in text.replace(';', ',').split(','):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r'(\d+)(?:\s*-\s*(\d*))?', part)
        if not m:
            raise ValueError('"%s" is not a page or a range like 2-5.' % part)
        a = int(m.group(1))
        b = a if m.group(2) is None else int(m.group(2) or count)
        if not 1 <= a <= b <= count:
            raise ValueError('The pages here are 1 to %d.' % count)
        out += [p for p in range(a - 1, b) if p not in out]
    if not out:
        raise ValueError('Type the pages, for example 1-3, 7.')
    return out


def many(n, word):
    return '%d %s%s' % (n, word, '' if n == 1 else 's')


def same_file(a, b):
    return os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b)


class Actions:
    def start_actions(self):
        self.pane = 'Pages'
        self.thumb_from = self.thumb_to = self.thumb_job = self.thumb_for = self.thumb_here = None
        self.thumb_tops, self.thumb_pics, self.thumb_total = [], {}, 0
        self.find_job, self.found_text = None, []
        self.toc_for, self.toc_to, self.note_to = None, {}, {}
        self.strip_dirty = None

    # ------------------------------------------------------------ files and tabs
    def open(self, path):
        """Open a file in its own tab, or come back to it. Returns True when it is showing."""
        full = os.path.normcase(os.path.abspath(path))
        same = next((t for t in self.tabs if not t.d.untitled and os.path.normcase(os.path.abspath(t.d.path)) == full), None)
        if same:
            self.show(same)
            return True
        password = None
        while True:
            try:
                document = docfile.Document(path, password)
                break
            except pdfdoc.NeedPassword:
                password = simpledialog.askstring(self.k.APP, ('That password did not work.\n\n' if password else '') +
                                                  '%s needs a password to open.' % os.path.basename(path), show='•', parent=self.root)
                if password is None:
                    return False
            except Exception as exc:
                messagebox.showerror(self.k.APP, '%s could not be opened.\n\n%s' % (os.path.basename(path), exc), parent=self.root)
                return False
        tab = self.new_tab(document, password)
        self.offer_recovery(tab)
        self.tabs.append(tab)
        self.show(tab)
        where = (self.app.settings.get('doc_places') or {}).get(os.path.abspath(path))
        if isinstance(where, int) and 0 < where < len(document.pages):
            self.go_page(where)
        self.remember(path)
        return True

    def new_tab(self, document, password):
        import docview
        return docview.Tab(document, password)

    def remember(self, path):
        path = os.path.abspath(path)
        self.app.settings['recent'] = [path] + [p for p in self.app.settings.get('recent') or [] if p != path][:14]
        self.app.settings['last_dir'] = os.path.dirname(path)
        self.app.write_settings()

    def open_pictures(self, paths):
        """Pictures as the pages of a new document."""
        import pagework
        got = []
        if self.attempt(lambda: got.append(pagework.from_pictures(paths))):
            self.app.set_view('doc')
            tab = self.new_tab(docfile.Document(self.unused_name(os.path.splitext(os.path.basename(paths[0]))[0]), blank=got[0]), None)
            self.tabs.append(tab)
            self.show(tab)
            self.status('A new document with %s. Save it to keep it.' % many(len(paths), 'picture'))

    def show(self, tab):
        self.stop_editor()
        self.tab, self.ready, self.layout = tab, {}, []
        self.press = self.draft = self.pending = None
        if self.find_job:
            self.root.after_cancel(self.find_job)
            self.find_job = None
        self.find_text.set(tab.find if tab else '')
        self.fill_results()
        self.draw_strip()
        self.app.show_start()
        self.root.update_idletasks()
        self.refit()
        self.refresh()
        self.show_pane(self.pane)
        if tab and self.mode != self.last_tool():
            self.set_mode(self.last_tool(), passing=True)
        self.app.update_title()
        self.status()
        self.show_style()

    def draw_strip(self):
        k = self.k
        for w in self.strip.winfo_children():
            w.destroy()
        for t in self.tabs:
            on = t is self.tab
            bg = k.PANEL2 if on else k.PANEL
            f = tk.Frame(self.strip, bg=bg)
            f.pack(side='left', padx=(0, 1))
            name = t.name if len(t.name) < 32 else t.name[:29] + '…'
            lab = tk.Label(f, text=('● ' if t.d.dirty else '') + name, bg=bg, fg=k.ACCENT if on else k.TEXT, font=k.semi(9) if on else (k.FONT, 9),
                           padx=12, pady=6, cursor='hand2')
            lab.pack(side='left')
            lab.bind('<Button-1>', lambda e, v=t: self.tab is not v and self.show(v))
            lab.bind('<Button-2>', lambda e, v=t: self.close_tab(v))
            lab.bind('<Button-3>', lambda e, v=t: v.d.untitled or self.app.tab_menu(e, v.d.path, lambda: self.close_tab(v)))
            x = tk.Label(f, text='✕', bg=bg, fg=k.MUTED, font=(k.FONT, 8), padx=8, cursor='hand2')
            x.pack(side='left')
            x.bind('<Button-1>', lambda e, v=t: self.close_tab(v))
        self.strip_dirty = [t.d.dirty for t in self.tabs]

    def show_dirty(self):
        if [t.d.dirty for t in self.tabs] != self.strip_dirty:
            self.draw_strip()
            self.app.update_title()

    def next_tab(self, step=1):
        if len(self.tabs) > 1:
            self.show(self.tabs[(self.tabs.index(self.tab) + step) % len(self.tabs)])

    def may_close(self, tab):
        """Settle unsaved changes. False means stay open."""
        if not tab.d.dirty:
            return True
        self.app.set_view('doc')
        if self.tab is not tab:
            self.show(tab)
        answer = messagebox.askyesnocancel(self.k.APP, 'Save the changes to %s?' % tab.name, parent=self.root)
        return False if answer is None else self.save() if answer else True

    def close_tab(self, tab=None):
        tab = tab or self.tab
        self.stop_editor()
        if not tab or not self.may_close(tab):
            return False
        self.leave(tab)
        i = self.tabs.index(tab)
        self.tabs.remove(tab)
        if self.tab is tab:
            self.show(self.tabs[min(i, len(self.tabs) - 1)] if self.tabs else None)
        else:
            self.draw_strip()
        tab.d.close()
        return True

    def leave(self, tab):
        """Nothing left to recover, and the page to come back to next time."""
        self.forget_recovery(tab)
        if tab.d.untitled:
            return
        places = dict(self.app.settings.get('doc_places') or {})
        path = os.path.abspath(tab.d.path)
        places.pop(path, None)
        places[path] = self.current(tab)
        self.app.settings['doc_places'] = dict(list(places.items())[-200:])

    def close_all(self):
        """Before the window closes: every document is saved or given up. False means somebody said cancel."""
        self.stop_editor()
        if not all(self.may_close(tab) for tab in list(self.tabs)):
            return False
        for tab in self.tabs:
            self.leave(tab)
            tab.d.close()
        self.tabs, self.tab, self.closed = [], None, True
        return True

    # ---- unsaved work survives a crash or a forced restart
    def recovery_path(self, tab):
        name = hashlib.sha1(os.path.normcase(os.path.abspath(tab.d.path)).encode('utf-8')).hexdigest()[:20]
        return os.path.join(os.path.dirname(self.app.settings_path), 'recovery', name + '.json')

    def keep_recovery(self):
        if self.closed:
            return
        for tab in self.tabs:
            d = tab.d
            step = len(d.undo_stack), len(d.redo_stack), id(d.undo_stack[-1]) if d.undo_stack else 0, id(d.saved)
            if tab.kept == step:
                continue
            tab.kept = step
            if d.untitled:
                continue
            if not d.dirty:
                self.forget_recovery(tab)
                continue
            try:
                path = self.recovery_path(tab)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                base = d.stamp != d.opened          # saved since: what is done here still counts from the file as it was opened
                if base and not os.path.exists(path + '.base'):
                    with open(path + '.new', 'wb') as handle:
                        handle.write(d.sources[0].data)
                    os.replace(path + '.new', path + '.base')
                with open(path + '.new', 'w', encoding='utf-8') as handle:
                    json.dump({'stamp': d.stamp, 'base': base, 'sources': d.origins, 'next': d.next,
                               'pages': [[p.uid, p.src, p.index, p.turn, p.ops] for p in d.pages],
                               'marks': {str(u): m for u, m in d.marks.items()}, 'gone': sorted(d.gone), 'fields': d.fields,
                               'forms': {str(u): f for u, f in d.forms.items()}}, handle)
                os.replace(path + '.new', path)
            except OSError:
                pass
        self.show_dirty()
        self.root.after(4000, self.keep_recovery)

    @staticmethod
    def drop_recovery(path):
        for p in (path, path + '.base'):
            try:
                os.remove(p)
            except OSError:
                pass

    def forget_recovery(self, tab):
        self.drop_recovery(self.recovery_path(tab))

    def offer_recovery(self, tab):
        d = tab.d
        try:
            with open(self.recovery_path(tab), encoding='utf-8') as handle:
                data = json.load(handle)
            if d.locked or tuple(data['stamp']) != tuple(d.stamp):
                raise ValueError('the file has changed since')
            marks = {int(u): [m for m in ms if annots.valid(m)] for u, ms in data['marks'].items()}
            pages = [docfile.Page(int(u), int(s), int(i), int(t) % 360, ops or ()) for u, s, i, t, ops in data['pages']]
            if not all(isinstance(op, dict) for p in pages for op in p.ops):
                raise ValueError('not a list of edits')
            base = None
            if data.get('base'):
                with open(self.recovery_path(tab) + '.base', 'rb') as handle:
                    base = handle.read()
            forms = {int(u): [f for f in fs if formfields.valid(f)] for u, fs in data['forms'].items()}
            gone = {tuple(int(v) for v in g) for g in data['gone']}
            fields, extra, after = {str(a): str(b) for a, b in data['fields'].items()}, list(data['sources'][1:]), int(data['next'])
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.forget_recovery(tab)
            return
        if not pages or not messagebox.askyesno(
                self.k.APP, 'GlyphPDF closed before the last changes to %s were saved.\n\nBring them back?' % tab.name, parent=self.root):
            self.forget_recovery(tab)
            return
        before, first = d._snapshot(), d.sources[0]
        try:
            if base:
                d.start_from(base)
            for origin in extra:
                if not isinstance(origin, list):
                    d.insert_file(origin, 0)
                elif origin[0] == 'data':
                    d.insert_data(0, base64.b64decode(origin[1]))
                else:
                    d.insert_blank(0, origin[1:3])
            for p in pages:
                if not 0 <= p.index < d.sources[p.src].page_count:
                    raise ValueError('a file whose pages were inserted has changed')
                d.doc(p)                            # replays the edits of its content
                d.notes(p)                          # comments already in the file are part of the recovered set
            d.pages, d.marks, d.gone, d.fields, d.forms, d.next = pages, marks, gone, fields, forms, after
        except Exception as exc:
            d.start_from(first.data)
            d._restore(before)
            messagebox.showwarning(self.k.APP, 'The changes could not be brought back: %s.' % exc, parent=self.root)

    # ------------------------------------------------------------ side panel
    def build_side(self):
        k = self.k
        self.side = side = tk.Frame(self.body, bg=k.PANEL2, width=250)
        side.pack(side='left', fill='y', padx=(0, 1))
        side.pack_propagate(False)
        heads = tk.Frame(side, bg=k.PANEL2)
        heads.pack(fill='x')
        tk.Frame(side, bg=k.LINE, height=1).pack(fill='x')
        self.panes, self.pane_heads = {}, {}
        for name in ('Pages', 'Bookmarks', 'Comments', 'Find'):
            lab = tk.Label(heads, text=name, bg=k.PANEL2, fg=k.TEXT, font=(k.FONT, 9), pady=8, cursor='hand2')
            lab.pack(side='left', expand=True)
            lab.bind('<Button-1>', lambda e, n=name: self.show_pane(n))
            self.pane_heads[name] = lab
            self.panes[name] = tk.Frame(side, bg=k.PANEL2)

        self.thumb = c = tk.Canvas(self.panes['Pages'], bg=k.PANEL2, highlightthickness=0, width=200)
        bar = ttk.Scrollbar(self.panes['Pages'], orient='vertical', command=self.thumb_scroll)
        c.config(yscrollcommand=bar.set)
        bar.pack(side='right', fill='y')
        c.pack(side='left', fill='both', expand=True)
        c.bind('<Configure>', lambda e: self.draw_thumbs())
        c.bind('<MouseWheel>', lambda e: self.thumb_wheel(-1 if e.delta > 0 else 1))
        c.bind('<Button-4>', lambda e: self.thumb_wheel(-1))
        c.bind('<Button-5>', lambda e: self.thumb_wheel(1))
        c.bind('<ButtonPress-1>', self.thumb_press)
        c.bind('<B1-Motion>', self.thumb_drag)
        c.bind('<ButtonRelease-1>', self.thumb_release)
        c.bind('<ButtonPress-3>', self.thumb_menu)

        def tree(pane, on_pick):
            t = ttk.Treeview(self.panes[pane], show='tree', selectmode='browse', style='Contents.Treeview')
            sb = ttk.Scrollbar(self.panes[pane], orient='vertical', command=t.yview)
            t.config(yscrollcommand=sb.set)
            sb.pack(side='right', fill='y')
            t.pack(side='left', fill='both', expand=True)
            t.bind('<<TreeviewSelect>>', lambda e: on_pick())
            return t
        self.toc = tree('Bookmarks', self.pick_bookmark)
        self.notes = tree('Comments', self.pick_comment)
        top = tk.Frame(self.panes['Find'], bg=k.PANEL2)
        top.pack(fill='x', padx=10, pady=10)
        self.find_text = tk.StringVar()
        self.find_box = tk.Entry(top, textvariable=self.find_text, font=(k.FONT, 10), relief='solid', bd=1)
        self.find_box.pack(fill='x', ipady=4)
        self.find_box.bind('<Return>', lambda e: (self.find_next(-1 if e.state & 1 else 1), 'break')[1])
        self.find_box.bind('<KeyRelease>', lambda e: self.find_soon())
        self.find_box.bind('<Escape>', lambda e: (self.clear_find(), 'break')[1])
        row = tk.Frame(top, bg=k.PANEL2)
        row.pack(fill='x', pady=(6, 0))
        self.find_note = tk.Label(row, bg=k.PANEL2, fg=k.MUTED, font=(k.FONT, 9), anchor='w')
        self.find_note.pack(side='left', fill='x', expand=True)
        for text, step in (('▲', -1), ('▼', 1)):
            k.make_button(row, text, lambda s=step: self.find_next(s), padx=8, pady=2).pack(side='left', padx=(4, 0))
        self.results = tree('Find', self.pick_result)

    def show_pane(self, name):
        k = self.k
        for n, f in self.panes.items():
            f.pack_forget()
            self.pane_heads[n].config(fg=k.TEXT, font=(k.FONT, 9))
        self.panes[name].pack(fill='both', expand=True)
        self.pane_heads[name].config(fg=k.ACCENT, font=k.semi(9))
        self.pane = name
        if name == 'Pages':
            self.root.after_idle(self.draw_thumbs)
        elif name == 'Bookmarks':
            self.fill_toc()
        elif name == 'Comments':
            self.fill_comments()

    def toggle_side(self):
        if self.side.winfo_ismapped():
            self.side.pack_forget()
        else:
            self.side.pack(side='left', fill='y', padx=(0, 1), before=self.vbar)

    def reading(self, here):
        """The page being read has changed: keep the thumbnails on it."""
        if here != self.thumb_here or self.thumb_for is None:
            self.thumb_here = here
            if self.pane == 'Pages':
                self.measure_thumbs()
                y, _, h = self.thumb_tops[here]
                c = self.thumb
                if not c.canvasy(0) <= y <= c.canvasy(c.winfo_height()) - h:
                    c.yview_moveto(max(0, (y - 20) / max(1, self.thumb_total)))
                self.draw_thumbs()

    def fill_toc(self):
        t = self.tab
        if t and self.toc_for is t:
            return
        self.toc_for, self.toc_to = t, {}
        self.toc.delete(*self.toc.get_children())
        if not t:
            return
        if t.toc is None:
            t.toc = []
            try:
                for b in t.d.sources[0].pdf.get_toc():
                    dest = b.get_dest()
                    t.toc.append((b.level, b.get_title(), dest.get_index() if dest else None))
                    if len(t.toc) > 5000:
                        break
            except Exception:               # a broken outline is simply shorter
                pass
        stack = []
        for level, title, index in t.toc:
            del stack[level:]
            node = self.toc.insert(stack[-1] if stack else '', 'end', text=title or '(no name)', open=level < 1)
            stack.append(node)
            self.toc_to[node] = index
        if not t.toc:
            self.toc.insert('', 'end', text='No bookmarks in this file')

    def pick_bookmark(self):
        pick = self.toc.selection()
        index = self.toc_to.get(pick[0]) if pick else None
        at = None if index is None else next((n for n, p in enumerate(self.tab.d.pages) if (p.src, p.index) == (0, index)), None)
        if at is not None:
            self.go_page(at)

    def fill_comments(self):
        t = self.tab
        self.notes.delete(*self.notes.get_children())
        self.note_to = {}
        if not t:
            return
        for i, p in enumerate(t.d.pages[:2000]):
            items = [(m['id'], m['kind'], m.get('text') or m.get('quote') or '') for m in t.d.on_page(p)] + [(n, n['kind'], n['text']) for n in t.d.notes(p)]
            head = self.notes.insert('', 'end', text='Page %d' % (i + 1), open=True) if items else None
            for what, kind, text in items:
                label = annots.NAMES.get(kind, kind) + (': ' + ' '.join(text.split())[:80] if text else '')
                self.note_to[self.notes.insert(head, 'end', text=label)] = (p.uid, what)
        if not self.note_to:
            self.notes.insert('', 'end', text='No comments yet')

    def pick_comment(self):
        pick = self.notes.selection()
        to = self.note_to.get(pick[0]) if pick else None
        if to:
            if self.mode != 'select':
                self.set_mode('select', passing=True)
            self.tab.selected = to
            m, i = self.mark()
            if m:
                b = m['rect'] if 'rect' in m else annots.bounds(m)
                self.go_page(i, b[0], b[1])
                self.show_style()

    # ---- find
    def focus_find(self):
        if not self.side.winfo_ismapped():
            self.toggle_side()
        self.show_pane('Find')
        self.find_box.focus_set()
        self.find_box.select_range(0, 'end')

    def find_soon(self):
        if self.find_job and self.tab and self.find_text.get() == self.tab.find:
            return                          # an arrow key, say: the search under way is still the right one
        if self.find_job:
            self.root.after_cancel(self.find_job)
        self.find_job = self.root.after(350, self.find_all)

    def clear_find(self):
        self.find_text.set('')
        self.find_all()
        self.canvas.focus_set()

    def find_all(self):
        """Look through every page, a few at a time, so typing stays smooth in a long file."""
        self.find_job = None
        t = self.tab
        if not t or self.find_text.get() == t.find:
            return
        t.find, t.hits, t.at = self.find_text.get(), [], -1
        self.fill_results()
        self.overlay()
        if t.find.strip():
            self.find_note.config(text='Looking…')
            self.find_job = self.root.after(1, lambda: self.find_more(t, t.find, 0))

    def find_more(self, t, what, i):
        self.find_job = None
        if t is not self.tab or t.find != what:
            return
        end, had = time.time() + 0.03, len(t.hits)
        while i < len(t.d.pages) and time.time() < end and len(t.hits) < 2000:
            self.find_on(t, i, what)
            i += 1
        for n in range(had, len(t.hits)):
            self.results.insert('', 'end', iid=str(n), text=self.found_text[n])
        if t.at < 0:
            at = next((n for n, (uid, _) in enumerate(t.hits) if t.d.place(uid) >= self.current()), None)
            if at is not None:
                t.at = at
                self.show_hit()
        if i < len(t.d.pages) and len(t.hits) < 2000:
            self.find_job = self.root.after(1, lambda: self.find_more(t, what, i))
            self.find_note.config(text='Page %d of %d' % (i, len(t.d.pages)))
            return
        if t.hits and t.at < 0:
            t.at = 0
            self.show_hit()
        self.count_hits()
        self.overlay()

    def find_on(self, t, i, what):
        tp, _ = self._tp(i)
        if tp is None or not tp.count_chars():
            return
        search, text = tp.search(what, match_case=False, match_whole_word=False), None
        try:
            while len(t.hits) < 2000:
                got = search.get_next()
                if not got:
                    break
                text = tp.get_text_range() if text is None else text
                a, n = got
                t.hits.append((t.d.pages[i].uid, self.rects(i, a, n)))
                self.found_text.append('p. %d   %s' % (i + 1, ' '.join(text[max(0, a - 18):a + n + 40].split())))
        finally:
            search.close()

    def fill_results(self):
        self.results.delete(*self.results.get_children())
        t = self.tab
        self.found_text = ['p. %d' % ((t.d.place(uid) or 0) + 1) for uid, _ in t.hits] if t else []
        for n, text in enumerate(self.found_text):
            self.results.insert('', 'end', iid=str(n), text=text)
        self.count_hits()

    def count_hits(self):
        t = self.tab
        self.find_note.config(text='' if not t or not t.find.strip() else 'Nothing found' if not t.hits else
                              '%d of %d%s' % (t.at + 1, len(t.hits), '+' if len(t.hits) >= 2000 else ''))

    def find_next(self, way=1):
        t = self.tab
        if not t:
            return
        if self.find_text.get() != t.find:
            self.find_all()
        elif t.hits:
            t.at = (t.at + way) % len(t.hits)
            self.show_hit()
        elif t.find.strip() and not self.find_job:      # pages were changed since: look again
            t.find = ''
            self.find_all()

    def show_hit(self):
        t = self.tab
        uid, rects = t.hits[t.at]
        i = t.d.place(uid)
        if i is not None and rects:
            self.go_page(i, rects[0][0], rects[0][1])
        self.count_hits()
        if self.results.exists(str(t.at)):
            self.results.selection_set(str(t.at))
            self.results.see(str(t.at))

    def pick_result(self):
        pick = self.results.selection()
        if pick and self.tab and int(pick[0]) != self.tab.at:
            self.tab.at = int(pick[0])
            self.show_hit()

    # ---- page thumbnails
    def measure_thumbs(self):
        t = self.tab
        want = t, [(p.uid, p.turn) for p in t.d.pages]
        if self.thumb_for != want:
            self.thumb_for, self.thumb_tops, y = want, [], 10
            for p in t.d.pages:
                w, h = t.d.size(p)
                k = THUMB / max(w, h)
                self.thumb_tops.append((y, max(8, round(w * k)), max(8, round(h * k))))
                y += max(8, round(h * k)) + 30
            self.thumb_total = y
            self.thumb.config(scrollregion=(0, 0, 10, max(y, self.thumb.winfo_height())))

    def draw_thumbs(self):
        c, t = self.thumb, self.tab
        c.delete('all')
        self.thumb_pics = {}
        if not t or self.closed or self.pane != 'Pages':
            return
        self.measure_thumbs()
        top, end, wide, here, due = c.canvasy(0), c.canvasy(c.winfo_height()), c.winfo_width(), self.current(), []
        for i, p in enumerate(t.d.pages):
            y, w, h = self.thumb_tops[i]
            if y + h + 30 < top:
                continue
            if y > end:
                break
            x = (wide - w) // 2
            if p.uid in t.picked:
                c.create_rectangle(x - 14, y - 7, x + w + 14, y + h + 22, fill=self.k.BTN_ON, outline='')
            c.create_rectangle(x - 1, y - 1, x + w, y + h, fill='white', outline=self.k.ACCENT if i == here else '#b9bfc6', width=2 if i == here else 1)
            key = p.uid, p.turn
            if key in t.thumbs:
                self.thumb_pics[i] = ImageTk.PhotoImage(t.thumbs[key])
                c.create_image(x, y, image=self.thumb_pics[i], anchor='nw')
            else:
                due.append(p)
            c.create_text(wide / 2, y + h + 11, text=str(i + 1), fill=self.k.TEXT, font=(self.k.FONT, 9))
        if self.thumb_to is not None:
            y = (self.thumb_tops[self.thumb_to][0] if self.thumb_to < len(self.thumb_tops) else self.thumb_total) - 9
            c.create_line(16, y, wide - 16, y, fill=self.k.ACCENT, width=3)
        if due and not self.thumb_job:
            self.thumb_job = self.root.after(15, lambda: self.make_thumbs(t, due))

    def make_thumbs(self, t, due):
        self.thumb_job = None
        if self.closed:
            return
        end = time.time() + 0.04
        for p in due if t is self.tab else ():
            i = t.d.place(p.uid)
            if i is not None and time.time() < end:
                page = t.d.pages[i]
                w, h = t.d.size(page)
                s = THUMB / max(w, h)
                try:
                    t.thumbs[p.uid, page.turn] = self.dressed(i, self.render(t, page, s, (0, 0, w, h)), (0, 0, w, h), s)
                except Exception:
                    t.thumbs[p.uid, page.turn] = Image.new('RGB', (10, 10), '#f3f4f6')
                while len(t.thumbs) > 300:
                    t.thumbs.popitem(last=False)
        self.draw_thumbs()

    def thumb_scroll(self, *a):
        self.thumb.yview(*a)
        self.draw_thumbs()

    def thumb_wheel(self, way):
        self.thumb.yview_scroll(way * 3, 'units')
        self.draw_thumbs()
        return 'break'

    def thumb_at(self, e):
        y = self.thumb.canvasy(e.y)
        return next((i for i, (top, _, h) in enumerate(self.thumb_tops) if top - 8 <= y <= top + h + 22), None) if self.tab else None

    def thumb_press(self, e):
        i = self.thumb_at(e)
        self.thumb.focus_set()
        self.stop_editor()
        if i is None:
            return
        t, uid = self.tab, self.tab.d.pages[i].uid
        plain = not e.state & 5
        if e.state & 4:
            t.picked ^= {uid}
        elif e.state & 1 and t.picked:
            last = t.d.place(t.picked_last) or 0
            t.picked = {p.uid for p in t.d.pages[min(i, last):max(i, last) + 1]}
        else:
            if uid not in t.picked:
                t.picked = {uid}
            self.go_page(i)
        if not e.state & 1:
            t.picked_last = uid
        self.thumb_from = (e.y, uid, plain)
        self.draw_thumbs()

    def thumb_drag(self, e):
        if not self.thumb_from or abs(e.y - self.thumb_from[0]) < 8 or self.tab.d.locked:
            return
        if not 20 <= e.y <= self.thumb.winfo_height() - 20:
            self.thumb.yview_scroll(-1 if e.y < 20 else 1, 'units')
        y = self.thumb.canvasy(e.y)
        self.thumb_to = next((i for i, (top, _, h) in enumerate(self.thumb_tops) if y < top + h / 2), len(self.thumb_tops))
        self.draw_thumbs()

    def thumb_release(self, e):
        to, self.thumb_to, start, self.thumb_from = self.thumb_to, None, self.thumb_from, None
        t = self.tab
        if to is not None and start:
            before = [p.uid for p in t.d.pages]
            t.d.checkpoint()
            t.d.reorder(t.picked or {start[1]}, to)
            if [p.uid for p in t.d.pages] == before:
                t.d.undo_stack.pop()
            self.changed(pages=True)
        elif start and start[2]:
            t.picked = {start[1]}
            self.draw_thumbs()

    def thumb_menu(self, e):
        i = self.thumb_at(e)
        if i is None:
            return
        uid = self.tab.d.pages[i].uid
        if uid not in self.tab.picked:
            self.tab.picked = {uid}
            self.draw_thumbs()
        m = tk.Menu(self.root, tearoff=0)
        for label, action in (('Rotate right', lambda: self.turn(90)), ('Rotate left', lambda: self.turn(-90)), ('Delete', self.delete_pages),
                              ('Extract…', self.extract), ('Insert file after…', self.insert_file), ('Insert blank page after', self.insert_blank)):
            m.add_command(label=label, command=action)
        m.tk_popup(e.x_root, e.y_root)

    # ------------------------------------------------------------ stamps, signatures, pictures
    def drop_menu(self, label, items):
        m = tk.Menu(self.root, tearoff=0)
        for item in items:
            m.add_separator() if item is None else m.add_command(label=item[0], command=item[1])
        b = self.app.ribbon[label]
        m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def stamp_menu(self):
        if self.may_change():
            self.drop_menu('Stamp', [(t.capitalize(), lambda t=t, c=c: self.hold_stamp(t, c)) for t, c in STAMPS] + [None, ('Your own words…', self.own_stamp)])

    def own_stamp(self):
        text = simpledialog.askstring(self.k.APP, 'Words on the stamp:', parent=self.root)
        if text and text.strip():
            self.hold_stamp(text.strip()[:60].upper(), self.ink)

    def hold_stamp(self, text, color):
        sub = '   '.join(v for v in (self.author(), time.strftime('%Y-%m-%d %H:%M')) if v)
        self.hold(annots.new('stamp', self.author(), color=color, text=text, sub=sub), max(120, min(320, annots.text_width(text, 20) + 30)), 46)

    def hold(self, mark, w, h):
        """Something ready to be put on the page with the next click."""
        self.set_mode('select', passing=True)
        self.pending = (mark, w, h)
        self.show_cursor()
        self.status()

    def place(self, i, box, still):
        mark, w, h = self.pending
        for_page = mark.pop('page', False)
        t, page = self.tab, self.tab.d.pages[i]
        if still:
            u, v = self.turn_point(page, box[0], box[1])
            full = t.d.size(page)
            k = min(1, full[0] * 0.9 / w, full[1] * 0.9 / h)
            box = self.upright(page, u - w * k / 2, v - h * k / 2, w * k, h * k)
        elif mark['kind'] in ('sign', 'image'):
            a, b = (h, w) if page.turn % 180 else (w, h)
            k = max(0.02, min((box[2] - box[0]) / a, (box[3] - box[1]) / b))
            box = [box[0], box[1], box[0] + a * k, box[1] + b * k]
        mark['box'], mark['turn'] = [round(v, 2) for v in box], (360 - page.turn) % 360
        if for_page:
            self.pending = None
            self.place_picture(i, mark)
            return
        t.d.checkpoint()
        t.d.on_page(page).append(mark)
        self.set_mode('select', passing=True)
        t.selected = (page.uid, mark['id'])
        self.changed()

    def add_picture(self):
        if not self.may_change():
            return
        path = filedialog.askopenfilename(parent=self.root, filetypes=PICTURES)
        got = path and self.read_picture(path)
        if got:
            data, w, h = got
            k = min(0.75, 260 / max(w, h))
            self.hold(annots.new('image', self.author(), data=data), w * k, h * k)

    def read_picture(self, path):
        """(PNG as text, width, height), or None after saying why not."""
        try:
            img = ImageOps.exif_transpose(Image.open(path)).convert('RGBA')
            img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            return as_png(img)
        except Exception as exc:
            messagebox.showerror(self.k.APP, 'That picture could not be read.\n\n%s' % exc, parent=self.root)
            return None

    def sign_menu(self):
        if not self.may_change():
            return
        saved = [s for s in self.app.settings.get('signatures') or [] if isinstance(s, dict)]
        if not saved:
            self.new_signature()
            return
        self.drop_menu('Signature', [('Place signature' + (' %d' % (n + 1) if len(saved) > 1 else ''), lambda v=s: self.hold_signature(v))
                                     for n, s in enumerate(saved)] + [None, ('New signature…', self.new_signature), ('Forget saved signatures', self.forget_signatures)])

    def forget_signatures(self):
        if messagebox.askyesno(self.k.APP, 'Remove the saved signatures from this computer? Documents already signed keep theirs.', parent=self.root):
            self.app.settings.pop('signatures', None)
            self.app.write_settings()

    def new_signature(self):
        s = self.k.SignDialog(self.root, self).run()
        if s:
            if s.pop('keep'):
                self.app.settings['signatures'] = ([s] + (self.app.settings.get('signatures') or []))[:5]
                self.app.write_settings()
            self.hold_signature(s)

    def hold_signature(self, s):
        mark = annots.new('sign', self.author(), color='#1a2f6b', ink=s['ink']) if 'ink' in s else annots.new('image', self.author(), data=s.get('data', ''))
        ratio = max(0.2, min(12, float(s.get('ratio') or 3)))
        if annots.valid(dict(mark, box=[0, 0, 1, 1])):
            w = 150 if ratio > 1 else 150 * ratio
            self.hold(mark, w, w / ratio)

    # ------------------------------------------------------------ page tools
    def chosen(self):
        """The pages to work on: those picked in the thumbnails, else the one being read."""
        t = self.tab
        return {p.uid for p in t.d.pages if p.uid in t.picked} or {t.d.pages[self.current()].uid}

    def turn(self, by):
        if self.may_change():
            keep = self.current()
            self.tab.d.checkpoint()
            self.tab.d.turn(self.chosen(), by)
            self.changed(pages=True)
            self.go_page(keep)

    def delete_pages(self):
        if not self.may_change():
            return
        t, uids = self.tab, self.chosen()
        if len(uids) == len(t.d.pages):
            messagebox.showinfo(self.k.APP, 'A PDF needs at least one page.', parent=self.root)
            return
        keep = min(t.d.place(u) for u in uids)
        t.d.checkpoint()
        t.d.remove(uids)
        t.picked, t.selected = set(), None
        self.changed(pages=True)
        self.go_page(keep)
        self.status('%s deleted.   Ctrl+Z brings back what was deleted.' % many(len(uids), 'page'))

    def insert(self, adding):
        """Put pages in after the chosen ones; `adding(position)` returns the new pages."""
        d = self.tab.d
        at = max(d.place(u) for u in self.chosen()) + 1
        before, redo = d._snapshot(), d.redo_stack
        d.checkpoint()
        try:
            new = adding(at)
        except Exception as exc:
            d._restore(before)
            d.undo_stack.pop()
            d.redo_stack = redo
            messagebox.showerror(self.k.APP, 'Those pages could not be inserted.\n\n%s' % exc, parent=self.root)
            return
        self.tab.picked = set(new)
        self.changed(pages=True)
        self.go_page(at)

    def insert_file(self):
        path = self.may_change() and filedialog.askopenfilename(parent=self.root, initialdir=self.app.start_dir(), filetypes=PDFS)
        if path:
            self.insert(lambda at: self.tab.d.insert_file(path, at))

    def insert_blank(self):
        if self.may_change():
            self.insert(lambda at: [self.tab.d.insert_blank(at, self.tab.d.size(self.tab.d.pages[at - 1]))])

    def stem(self):
        return os.path.splitext(self.tab.name)[0]

    def ask_save(self, name, kind='.pdf', folder=None):
        """A name to save under, never one that is open here. None when called off."""
        path = filedialog.asksaveasfilename(parent=self.root, initialdir=folder or os.path.dirname(self.tab.d.path), initialfile=name, defaultextension=kind,
                                            filetypes=[('PDF file' if kind == '.pdf' else 'Text file', '*' + kind)])
        if path and any(same_file(path, t.d.path) for t in self.tabs):
            messagebox.showinfo(self.k.APP, 'That file is open. Choose another name.', parent=self.root)
            return None
        return path or None

    def extract(self):
        if not self.may_change():
            return
        t, uids = self.tab, self.chosen()
        pages = [p for p in t.d.pages if p.uid in uids]
        nums = [t.d.place(p.uid) + 1 for p in pages]
        path = self.ask_save('%s - page %s.pdf' % (self.stem(), nums[0] if len(nums) == 1 else '%d-%d' % (nums[0], nums[-1])))
        if path and self.attempt(lambda: t.d.save(path, pages)):
            self.status('%s saved to %s.' % (many(len(pages), 'page'), os.path.basename(path)))

    def attempt(self, action):
        self.root.config(cursor='watch')
        self.root.update_idletasks()
        try:
            action()
            return True
        except Exception as exc:
            messagebox.showerror(self.k.APP, 'That did not work. If the file is open in another program, close it there or choose another name.\n\n%s' % exc,
                                 parent=self.root)
            return False
        finally:
            self.root.config(cursor='')

    def ask_folder(self, names):
        """A folder for several files: full paths, or None when called off."""
        folder = filedialog.askdirectory(parent=self.root, initialdir=os.path.dirname(self.tab.d.path), title='Folder for the new files')
        if not folder:
            return None
        paths = [os.path.join(folder, n) for n in names]
        there = sum(os.path.exists(p) for p in paths)
        if any(same_file(p, t.d.path) for p in paths for t in self.tabs):
            messagebox.showinfo(self.k.APP, 'One of these files is open here. Close it or choose another folder.', parent=self.root)
            return None
        if there and not messagebox.askyesno(self.k.APP, '%d of these files already exist in that folder. Replace them?' % there, parent=self.root):
            return None
        return paths

    def split(self):
        if not self.may_change():
            return
        t = self.tab
        every = simpledialog.askinteger(self.k.APP, 'Pages in each file:', parent=self.root, initialvalue=1, minvalue=1, maxvalue=len(t.d.pages))
        if not every:
            return
        parts = [t.d.pages[i:i + every] for i in range(0, len(t.d.pages), every)]
        paths = self.ask_folder(['%s - part %s.pdf' % (self.stem(), str(n + 1).zfill(len(str(len(parts))))) for n in range(len(parts))])

        def go():
            for n, (path, pages) in enumerate(zip(paths, parts)):
                self.status('Writing file %d of %d…' % (n + 1, len(parts)))
                self.root.update_idletasks()
                t.d.save(path, pages)
        if paths and self.attempt(go):
            self.status('%s written.' % many(len(parts), 'file'))
            self.app.reveal(paths[0])

    def combine(self):
        paths = filedialog.askopenfilenames(parent=self.root, initialdir=self.app.start_dir(), title='Files to combine', filetypes=MIXED)
        paths = paths and self.k.CombineDialog(self.root, self, list(paths)).run()
        target = paths and self.ask_save('Combined.pdf', folder=os.path.dirname(paths[0]))
        if target and self.attempt(lambda: docfile.combine(paths, target)):
            self.app.open_document(target)

    def may_copy(self):
        if self.tab and not self.tab.d.can_copy:
            messagebox.showinfo(self.k.APP, 'The author of this PDF does not allow its contents to be copied.', parent=self.root)
        return bool(self.tab) and self.tab.d.can_copy

    def export_images(self):
        if not self.may_copy():
            return
        t = self.tab
        pages = [p for p in t.d.pages if p.uid in t.picked] if len(t.picked) > 1 else list(t.d.pages)
        digits = len(str(len(t.d.pages)))
        paths = self.ask_folder(['%s - %s.png' % (self.stem(), str(t.d.place(p.uid) + 1).zfill(digits)) for p in pages])

        def go():
            for n, (p, path) in enumerate(zip(pages, paths)):
                self.status('Page %d of %d…' % (n + 1, len(pages)))
                self.root.update_idletasks()
                w, h = t.d.size(p)
                s = min(200 / 72, math.sqrt(80e6 / (w * h)))
                self.picture(t, p, s, (0, 0, w, h)).save(path, dpi=(s * 72, s * 72))
        if paths and self.attempt(go):
            self.status('%s saved.' % many(len(pages), 'image'))
            self.app.reveal(paths[0])

    def picture(self, t, page, s, box):
        """Part of a page as it will be saved, comments included."""
        return self.dressed(t.d.place(page.uid), self.render(t, page, s, box), box, s)

    def export_text(self):
        if not self.may_copy():
            return
        text = '\n\n'.join(self.page_text(i).replace('\r\n', '\n').strip() for i in range(len(self.tab.d.pages)))
        if not text.strip():
            messagebox.showinfo(self.k.APP, 'There is no text in this file. Its pages are probably scans, and GlyphPDF does not read text out of pictures.',
                                parent=self.root)
            return
        path = self.ask_save(self.stem() + '.txt', '.txt')

        def go():
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(text + '\n')
        if path and self.attempt(go):
            self.status('Text saved.')

    # ------------------------------------------------------------ saving, printing, details
    def save(self, path=None):
        self.stop_editor()
        t = self.tab
        if not t or not (path or t.d.dirty):
            return True
        if not self.may_change():
            return False
        if path is None and t.d.untitled:
            return self.save_as()
        if not self.settle_blackouts():
            return False
        if path is None and t.d.changed_outside() and not messagebox.askyesno(
                self.k.APP, '%s has been changed by another program since you opened it. Saving replaces that version with yours.\n\nSave anyway?' % t.name,
                parent=self.root):
            return False
        if path is None and t.d.signed() and not messagebox.askyesno(
                self.k.APP, '%s carries a digital signature. Your changes will show up as made after signing.\n\nSave?' % t.name, parent=self.root):
            return False
        old = self.recovery_path(t)             # named after the file it was opened from
        emptied, old_file = t.d.emptied, t.d.path
        if not self.attempt(lambda: t.d.save(path)):
            return False
        self.drop_recovery(old)
        if emptied:                             # the document starts afresh from what was saved
            t.cache.clear()
            t.thumbs.clear()
            self.item_cache, self.frames, t.toc, self.toc_for = {}, {}, None, None
            t.selected = t.text = t.item = t.field = None
            self.changed(pages=True)
            self.show_pane(self.pane)
        t.kept = None
        self.remember(t.d.path)
        self.draw_strip()
        self.app.update_title()
        self.status('Saved %s.%s' % (t.name, ' The version before blacking out is still in %s.' % os.path.basename(old_file)
                                    if emptied and path and os.path.exists(old_file) and not same_file(old_file, t.d.path) else ''))
        return True

    def save_as(self):
        self.stop_editor()
        if not self.may_change():
            return False
        t = self.tab
        path = filedialog.asksaveasfilename(parent=self.root, initialdir=os.path.dirname(t.d.path), initialfile=t.name, defaultextension='.pdf',
                                            filetypes=[('PDF file', '*.pdf')])
        if path and any(v is not t and same_file(path, v.d.path) for v in self.tabs):
            messagebox.showinfo(self.k.APP, 'That file is open in another tab. Choose another name.', parent=self.root)
            return False
        if path and same_file(path, t.d.path) and not t.d.untitled:
            return self.save()
        return bool(path) and self.save(path)

    def print(self):
        self.stop_editor()
        t = self.tab
        if not t:
            return
        if not t.d.can_print:
            messagebox.showinfo(self.k.APP, 'The author of this PDF does not allow printing.', parent=self.root)
            return
        send(self.app, self.k, t.name, [t.d.size(p) + (lambda s, box, v=p: self.picture(t, v, s, box),) for p in t.d.pages], self.current())

    def details(self):
        t = self.tab
        if not t:
            return
        d = t.d.sources[0]
        try:
            meta = d.pdf.get_metadata_dict(skip_empty=True)
        except Exception:
            meta = {}

        def date(v):
            m = re.match(r'D:(\d{4})(\d\d)(\d\d)(?:(\d\d)(\d\d))?', v)
            return v if not m else '-'.join(m.groups()[:3]) + (' %s:%s' % m.groups()[3:] if m.group(4) else '')
        w, h = t.d.size(t.d.pages[self.current()])
        rows = [('File', t.name), ('Folder', os.path.dirname(t.d.path)), ('Size', '{:,} KB'.format(max(1, len(d.data) // 1024))), ('Pages', len(t.d.pages)),
                ('This page', '%.2f × %.2f in   (%d × %d mm)' % (w / 72, h / 72, round(w / 72 * 25.4), round(h / 72 * 25.4)))]
        rows += [(a, date(meta[b])) for a, b in (('Title', 'Title'), ('Author', 'Author'), ('Subject', 'Subject'), ('Made with', 'Creator'),
                                                 ('PDF by', 'Producer'), ('Created', 'CreationDate'), ('Changed', 'ModDate')) if meta.get(b)]
        rows += [('Printing', 'Allowed' if t.d.can_print else 'Not allowed'), ('Changes', 'Protected by the author' if t.d.locked else 'Allowed'),
                 ('Signed', 'Carries a digital signature (not checked)' if t.d.signed() else 'No')]
        dlg = self.k.Dialog(self.root, 'Document details')
        for r, (a, b) in enumerate(rows):
            dlg.label(dlg.body, a, fg=self.k.MUTED).grid(row=r, column=0, sticky='nw', padx=(0, 18), pady=2)
            dlg.label(dlg.body, str(b), fg=self.k.TEXT, wraplength=430, justify='left').grid(row=r, column=1, sticky='w', pady=2)
        dlg.run()

    def to_map(self):
        """Look at this file as a map."""
        t = self.tab
        if not t:
            self.app.set_view('map')
            return
        if t.password:
            messagebox.showinfo(self.k.APP, 'A PDF with a password cannot be opened as a map.', parent=self.root)
            return
        self.stop_editor()
        if t.d.dirty and not (messagebox.askyesno(self.k.APP, 'The map view opens the saved file. Save your changes first?', parent=self.root) and self.save()):
            return
        self.app.open_as(t.d.path, 'map')

    def help(self):
        messagebox.showinfo(self.k.APP, (
            'READING\nThe wheel scrolls, Ctrl + wheel zooms, the middle button drags. The panel on the left has pages, bookmarks, comments and search (Ctrl+F).\n\n'
            'COMMENTING\nThe Comment tab marks text, writes, draws, stamps and signs. Click a comment to select it: drag to move it, drag its square to resize, '
            'Del to delete, double-click to edit. They are saved as standard PDF comments, so other PDF programs show them too.\n\n'
            'FILLING IN FORMS\nClick a field and type. Tab goes to the next one. A red outline must be filled in. Click a signature field to sign it. Entries saves what was '
            'typed as a table, fills the form from one, or makes a filled copy for each of its rows. Flat Copy is the version to send: its entries cannot be changed by accident.\n\n'
            'MAKING FORMS\nFind Blanks on the Forms tab turns the underlines and boxes of a printed form into fields. Or pick a kind of field and click where it goes. '
            'Edit Fields moves, resizes and renames them.\n\n'
            'EDITING A PAGE\nEdit Content picks up the text, pictures and shapes already on the page. Click text twice to retype it, drag to move, Del to delete. Text is '
            'edited a line at a time and does not flow to the next line.\n\n'
            'TOOLS\nDistance and Area measure the ground on a georeferenced page, and use the scale you set on any other. Compare shows what changed between two '
            'versions: red went, blue came. Mark what has to be blacked out, then Apply: the page becomes a picture, so there is nothing left under the black.\n\n'
            'PAGES\nDrag thumbnails to reorder them. Ctrl or Shift picks several. The Pages tab rotates, deletes, inserts, extracts, splits and combines.\n\n'
            'MAPS\nA georeferenced PDF opens in the map view. Document and Map at the top right switch between the two.\n\n'
            'NOT INCLUDED\nReading or editing text in scans, and certificate signatures. '
            'A signature placed here is a picture of one.'), parent=self.root)


def as_png(img):
    buf = io.BytesIO()
    img.save(buf, 'PNG')
    return base64.b64encode(buf.getvalue()).decode('ascii'), img.width, img.height


def send(app, k, title, pages, here):
    """Ask what to print and how large, then hand it to the printer. Shared by both views."""
    if not printing.AVAILABLE:
        messagebox.showinfo(k.APP, 'Printing works on Windows only.', parent=app.root)
        return
    got = k.PrintDialog(app.root, app, len(pages), here).run()
    if not got:
        return
    nums, mode = got
    app.settings['print_size'] = mode
    try:
        picked = printing.choose(app.root.winfo_id(), len(nums))
        if not picked:
            return
        hdc, span, copies = picked
        if span:
            nums = nums[span[0] - 1:span[1]]

        def progress(n):
            app.status.config(text='Printing page %d of %d…' % (n + 1, len(nums) * copies))
            app.root.update_idletasks()
        printing.run(hdc, title, [pages[n] for n in nums], mode, copies, progress=progress)
        app.status.config(text='Sent to the printer.')
    except Exception as exc:
        messagebox.showerror(k.APP, 'It could not be printed.\n\n%s' % exc, parent=app.root)


def make_dialogs(k):
    """This view's dialogs, built on the program's own dialog style (`k.Dialog`)."""

    class PrintDialog(k.Dialog):
        """Which pages, and how large on the paper."""

        def __init__(self, parent, app, count, here):
            super().__init__(parent, 'Print')
            self.count, self.here = count, here
            self.which, self.typed = tk.StringVar(value='all'), tk.StringVar(value=str(here + 1))
            self.size = tk.StringVar(value=app.settings.get('print_size') or 'shrink')
            b = self.body

            def head(text, row):
                self.label(b, text, fg=k.TEXT, font=k.semi(11)).grid(row=row, column=0, columnspan=2, sticky='w', pady=(14 if row else 0, 4))

            def pick(var, value, text, row, span=2):
                tk.Radiobutton(b, text=text, variable=var, value=value, bg=k.BG, fg=k.TEXT, selectcolor='#ffffff', activebackground=k.BG,
                               font=(k.FONT, 10)).grid(row=row, column=0, columnspan=span, sticky='w')
            head('Pages', 0)
            pick(self.which, 'all', 'All (%d)' % count, 1)
            pick(self.which, 'here', 'The one showing (%d)' % (here + 1), 2)
            pick(self.which, 'some', 'These:', 3, 1)
            e = tk.Entry(b, textvariable=self.typed, font=(k.FONT, 10), width=22, relief='solid', bd=1)
            e.grid(row=3, column=1, sticky='w')
            e.bind('<Button-1>', lambda ev: self.which.set('some'))
            head('Size', 4)
            pick(self.size, 'shrink', 'Shrink to fit the paper if needed', 5)
            pick(self.size, 'fit', 'Fill the paper', 6)
            pick(self.size, 'actual', 'True size (keeps a map to scale)', 7)
            self.ok_cancel('Choose printer…')

        def ok(self):
            try:
                nums = {'all': list(range(self.count)), 'here': [self.here]}.get(self.which.get()) or parse_pages(self.typed.get(), self.count)
            except ValueError as exc:
                messagebox.showinfo(k.APP, str(exc), parent=self)
                return
            self.result = nums, self.size.get()
            self.destroy()

    class SignDialog(k.Dialog):
        """Draw a signature, or use a picture of it."""

        def __init__(self, parent, view):
            super().__init__(parent, 'Signature')
            self.view, self.ink, self.data = view, [], None
            b = self.body
            self.label(b, 'Draw your signature, or use a picture of it.', fg=k.TEXT).pack(anchor='w', pady=(0, 8))
            self.pad = tk.Canvas(b, width=480, height=170, bg='white', highlightthickness=1, highlightbackground='#c4c9cf', cursor='pencil')
            self.pad.pack()
            self.pad.create_line(30, 130, 450, 130, fill='#d5dae0')
            self.pad.bind('<ButtonPress-1>', self.start)
            self.pad.bind('<B1-Motion>', self.go)
            row = tk.Frame(b, bg=k.BG)
            row.pack(fill='x', pady=8)
            k.make_button(row, 'Clear', self.clear).pack(side='left')
            k.make_button(row, 'Use a picture…', self.load).pack(side='left', padx=6)
            self.keep = tk.BooleanVar(value=True)
            tk.Checkbutton(row, text='Keep it on this computer', variable=self.keep, bg=k.BG, fg=k.TEXT, selectcolor='#ffffff', activebackground=k.BG,
                           font=(k.FONT, 9)).pack(side='right')
            self.label(b, 'This puts a picture of your signature on the page. It is not a certificate signature.', fg=k.MUTED, font=(k.FONT, 9)).pack(anchor='w')
            self.ok_cancel('Place it')

        def start(self, e):
            if self.data:
                self.clear()
            self.ink.append([(e.x, e.y)])

        def go(self, e):
            if self.ink:
                a = self.ink[-1][-1]
                if abs(e.x - a[0]) + abs(e.y - a[1]) >= 2:
                    self.ink[-1].append((e.x, e.y))
                    self.pad.create_line(*a, e.x, e.y, width=3, fill='#1a2f6b', capstyle='round', tags='ink')

        def clear(self):
            self.ink, self.data = [], None
            self.pad.delete('ink')

        def load(self):
            path = filedialog.askopenfilename(parent=self, filetypes=PICTURES)
            got = path and self.view.read_picture(path)
            if not got:
                return
            self.clear()
            img = Image.open(io.BytesIO(base64.b64decode(got[0]))).convert('RGBA')
            if img.getchannel('A').getextrema()[0] > 250:       # white paper around a scanned signature becomes clear
                img.putalpha(img.convert('L').point(lambda v: 0 if v > 225 else 255 if v < 150 else int((225 - v) * 255 / 75)))
                box = img.getchannel('A').getbbox()
                img = img.crop(box) if box else img
            data, w, h = as_png(img)
            self.data = data, w / h
            img.thumbnail((440, 150))
            self.photo = ImageTk.PhotoImage(img)
            self.pad.create_image(240, 85, image=self.photo, tags='ink')

        def ok(self):
            strokes = [s for s in self.ink if len(s) > 1]
            if self.data:
                self.result = {'data': self.data[0], 'ratio': self.data[1]}
            elif strokes:
                xs, ys = [p[0] for s in strokes for p in s], [p[1] for s in strokes for p in s]
                w, h = max(20, max(xs) - min(xs)), max(20, max(ys) - min(ys))
                self.result = {'ink': [[[round((x - min(xs)) / w, 4), round((y - min(ys)) / h, 4)] for x, y in s] for s in strokes], 'ratio': w / h}
            else:
                messagebox.showinfo(k.APP, 'Draw a signature first.', parent=self)
                return
            self.result['keep'] = bool(self.keep.get())
            self.destroy()

    class CombineDialog(k.Dialog):
        """Put the files to combine in order."""

        def __init__(self, parent, view, paths):
            super().__init__(parent, 'Combine files')
            self.view, self.paths = view, paths
            b = self.body
            self.label(b, 'The new file follows this order, top to bottom.', fg=k.TEXT).grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
            self.box = tk.Listbox(b, width=58, height=12, font=(k.FONT, 10), relief='solid', bd=1, activestyle='none', exportselection=False)
            self.box.grid(row=1, column=0)
            col = tk.Frame(b, bg=k.BG)
            col.grid(row=1, column=1, sticky='n', padx=(10, 0))
            for text, action in (('Move up', lambda: self.shift(-1)), ('Move down', lambda: self.shift(1)), ('Add files…', self.add), ('Remove', self.drop)):
                k.make_button(col, text, action).pack(fill='x', pady=(0, 6))
            self.fill(0)
            self.ok_cancel('Combine…')

        def fill(self, at):
            self.box.delete(0, 'end')
            for p in self.paths:
                self.box.insert('end', os.path.basename(p))
            if self.paths:
                self.box.selection_set(max(0, min(at, len(self.paths) - 1)))

        def at(self):
            return (self.box.curselection() or (0,))[0]

        def shift(self, way):
            a = self.at()
            if self.paths and 0 <= a + way < len(self.paths):
                self.paths[a], self.paths[a + way] = self.paths[a + way], self.paths[a]
                self.fill(a + way)

        def add(self):
            self.paths += filedialog.askopenfilenames(parent=self, filetypes=MIXED)
            self.fill(len(self.paths) - 1)

        def drop(self):
            if self.paths:
                a = self.at()
                del self.paths[a]
                self.fill(a)

        def ok(self):
            if len(self.paths) < 2:
                messagebox.showinfo(k.APP, 'Choose at least two files.', parent=self)
                return
            self.result = self.paths
            self.destroy()

    return {'PrintDialog': PrintDialog, 'SignDialog': SignDialog, 'CombineDialog': CombineDialog}
