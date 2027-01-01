"""The Forms and Edit Page tabs of the document view: making and changing form fields, working with
what has been filled in, and changing the text, pictures and shapes already on a page.
Mixed into DocView (docview.py); the work itself is done by formfields.py and pagedit.py.
"""
import csv
import io
import math
import os
import re
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

import annots
import docfile
import formfields
import pagedit
import pdfdoc

MAKE = {'field_text': 'text', 'field_date': 'text', 'field_check': 'check', 'field_radio': 'radio', 'field_choice': 'choice', 'field_sign': 'sign'}
HINTS = {'content': 'Click text, a picture or a shape to select it. Click text again to retype it. Drag to move, Del to delete.',
         'newtext': 'Click where the text goes.', 'fields': 'Click a field to select it. Drag to move, drag its square to resize, double-click for its settings.',
         'field_radio': 'Click once for each option of the question. Press the button again for a new question.   Esc when done.'}
HINTS.update({m: 'Click where the field goes, or drag its size. Keep going for more.   Esc when done.' for m in MAKE if m != 'field_radio'})
PAPERS = {'Letter': (612, 792), 'Letter, sideways': (792, 612), 'Legal': (612, 1008), 'Tabloid (11 × 17)': (792, 1224), 'A4': (595.28, 841.89), 'A3': (841.89, 1190.55)}


class FormTools:
    def start_forms(self):
        self.show_fields, self.radio_name, self.over = True, None, None
        self.item_cache = {}

    def forms_ribbon(self, add_tab, group, rbtn):
        t = add_tab('Edit Page')
        g = group(t, 'On the page')
        self.buttons['content'] = rbtn(g, 'editpage', 'Edit Content', lambda: self.set_mode('content'), True)
        self.buttons['newtext'] = rbtn(g, 'text', 'Add Text', lambda: self.set_mode('newtext'))
        rbtn(g, 'picture', 'Add Picture', self.page_picture)
        g = group(t, 'Selected')
        rbtn(g, 'color', 'Text Colour', self.item_color)
        rbtn(g, 'bigger', 'Larger', lambda: self.item_scale(1.1))
        rbtn(g, 'smaller', 'Smaller', lambda: self.item_scale(1 / 1.1))
        rbtn(g, 'swap', 'Swap Picture', self.swap_picture)
        rbtn(g, 'trash', 'Delete', self.delete)
        g = group(t, 'Every page')
        rbtn(g, 'header', 'Header, Footer', self.header_footer)
        rbtn(g, 'watermark', 'Watermark', self.watermark)
        g = group(t, 'Undo')
        rbtn(g, 'undo', 'Undo', self.undo)
        rbtn(g, 'redo', 'Redo', lambda: self.undo(False))

        t = add_tab('Forms')
        g = group(t, 'Make a form')
        rbtn(g, 'findfields', 'Find Blanks', self.find_blanks, True)
        for mode, icon, label in (('field_text', 'field', 'Text'), ('field_date', 'date', 'Date'), ('field_check', 'check', 'Tick Box'),
                                  ('field_radio', 'radio', 'Option'), ('field_choice', 'choice', 'Drop-down'), ('field_sign', 'sign', 'Sign Here')):
            self.buttons[mode] = rbtn(g, icon, label, lambda m=mode: self.field_tool(m))
        g = group(t, 'Change fields')
        self.buttons['fields'] = rbtn(g, 'select', 'Edit Fields', lambda: self.set_mode('fields'))
        rbtn(g, 'settings', 'Settings', self.field_settings)
        rbtn(g, 'copy', 'Duplicate', self.copy_field)
        rbtn(g, 'trash', 'Delete', self.delete)
        g = group(t, 'Fill in')
        self.fields_btn = rbtn(g, 'eye', 'Show Fields', self.toggle_fields)
        rbtn(g, 'next', 'Next Field', lambda: self.next_field(None, 1))
        rbtn(g, 'clear', 'Clear Form', self.clear_form)
        rbtn(g, 'table', 'Entries', self.entries_menu)
        rbtn(g, 'flat', 'Flat Copy', self.flat_copy)
        self.fields_btn.config(bg=self.k.BTN_ON)

    def status_hint(self):
        return HINTS.get(self.mode)

    def editing(self):
        """True in the modes this file looks after."""
        return self.mode in ('content', 'newtext', 'fields') or self.mode in MAKE

    # ------------------------------------------------------------ what is on the page
    def items(self, i):
        """Things on a page that can be picked: pagedit items with their box in page coordinates."""
        page = self.tab.d.pages[i]
        key = page.uid, len(page.ops), str(page.ops[-1:])[:200]
        if key not in self.item_cache:
            doc = self.tab.d.doc(page)
            m, out = doc.affine(page.index), []
            try:
                for item in pagedit.Editor(doc, page.index).items():
                    a, b = pdfdoc.apply(m, *item['box'][:2]), pdfdoc.apply(m, *item['box'][2:])
                    out.append(dict(item, rect=[min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])]))
            except Exception:           # a page too broken to take apart simply has nothing to pick
                pass
            while len(self.item_cache) > 6:
                self.item_cache.pop(next(iter(self.item_cache)))
            self.item_cache[key] = out
        return self.item_cache[key]

    def item_at(self, i, x, y):
        """The smallest thing under a spot, text first."""
        slack = 2.5 / self.scale()
        under = [v for v in self.items(i) if v['rect'][0] - slack <= x <= v['rect'][2] + slack and v['rect'][1] - slack <= y <= v['rect'][3] + slack]
        size = lambda v: (v['rect'][2] - v['rect'][0]) * (v['rect'][3] - v['rect'][1])
        return min(under, key=lambda v: (v['kind'] != pagedit.TEXT, size(v)), default=None)

    def picked_item(self):
        """(item, page position) of the selected thing on the page."""
        t = self.tab
        if not t or not t.item:
            return None, None
        i = t.d.place(t.item[0])
        return (t.item[1], i) if i is not None else (None, None)

    def change_page(self, i, *ops, begin=True):
        """Make an edit to a page, or explain why not. True when it was made."""
        t, page = self.tab, self.tab.d.pages[i]
        if begin:
            t.d.checkpoint()
        self.root.config(cursor='watch')
        self.root.update_idletasks()
        try:
            stand_in = t.d.edit(t.d.pages[i], *ops)
        except pagedit.Refused as exc:
            if begin:
                t.d.undo_stack.pop()
            messagebox.showinfo(self.k.APP, str(exc), parent=self.root)
            return False
        finally:
            self.root.config(cursor='')
        self.forget_picture(page)
        t.item = t.text = None
        t.hits, t.at = [], -1
        self.changed()
        self.status('The font on the page lacks some of those letters, so %s was used for them.' % stand_in if stand_in else 'Done.   Ctrl+Z undoes it.')
        return True

    def user_move(self, i, dx, dy):
        """A move in page coordinates as one in PDF user space."""
        page = self.tab.d.pages[i]
        back = pdfdoc.invert(self.tab.d.doc(page).affine(page.index))
        a, b = pdfdoc.apply(back, 0, 0), pdfdoc.apply(back, dx, dy)
        return b[0] - a[0], b[1] - a[1]

    def upright_matrix(self, i, u, v, angle=0.0):
        """Matrix for text that starts at (u, v) of the page as it is turned and reads level (or at `angle` degrees) there."""
        page = self.tab.d.pages[i]
        back = pdfdoc.invert(self.tab.d.doc(page).affine(page.index))
        at = lambda x, y: pdfdoc.apply(back, *self.turn_point(page, x, y, True))
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        o, r, up = at(u, v), at(u + c, v - s), at(u - s, v - c)
        return [round(x, 5) for x in (r[0] - o[0], r[1] - o[1], up[0] - o[0], up[1] - o[1], o[0], o[1])]

    def edit_item_text(self):
        """Retype the selected line where it is."""
        item, i = self.picked_item()
        if not item or item['kind'] != pagedit.TEXT or not self.may_change():
            return
        page = self.tab.d.pages[i]
        m = self.tab.d.doc(page).affine(page.index)
        level = math.degrees(math.atan2(-(m[1] * math.cos(item['angle']) + m[3] * math.sin(item['angle'])),
                                        m[0] * math.cos(item['angle']) + m[2] * math.sin(item['angle']))) - page.turn
        if abs((level + 180) % 360 - 180) > 2:             # slanted text cannot be typed over in place
            text = simpledialog.askstring(self.k.APP, 'Text:', initialvalue=item['text'], parent=self.root)
            if text is not None and text.strip() and text != item['text']:
                self.change_page(i, {'op': 'line', 'n': item['n'], 'text': text})
            return
        box = tk.Entry(self.canvas, font=(self.k.FONT, -max(7, round(item['size'] * self.scale()))), fg=item['color'] if item['color'] != '#ffffff' else '#000000',
                       relief='flat', highlightthickness=1, highlightcolor=self.k.ACCENT, highlightbackground=self.k.ACCENT)
        box.insert(0, item['text'])
        self.editor = {'widget': box, 'page': page.uid, 'item': item}
        self.place_editor()
        box.bind('<Return>', lambda e: (self.stop_editor(), 'break')[1])
        box.bind('<Escape>', lambda e: (self.stop_editor(keep=False), 'break')[1])
        box.bind('<KeyRelease>', lambda e: self.place_editor())
        box.focus_set()
        self.status('Change the text, then press Enter. Esc leaves it as it was.')

    def start_new_text(self, i, x, y):
        page = self.tab.d.pages[i]
        u, v = self.turn_point(page, x, y)
        rect = self.upright(page, u, v - self.text_size * 0.9, 240, self.text_size * 1.3)
        box = tk.Entry(self.canvas, font=(self.k.FONT, -max(7, round(self.text_size * self.scale()))), fg=self.color['text'], relief='flat',
                       highlightthickness=1, highlightcolor=self.k.ACCENT, highlightbackground=self.k.ACCENT)
        self.editor = {'widget': box, 'page': page.uid, 'item': {'rect': rect, 'n': None, 'text': '', 'size': self.text_size}, 'at': (u, v)}
        self.place_editor()
        box.bind('<Return>', lambda e: (self.stop_editor(), 'break')[1])
        box.bind('<Escape>', lambda e: (self.stop_editor(keep=False), 'break')[1])
        box.bind('<KeyRelease>', lambda e: self.place_editor())
        box.focus_set()
        self.status('Type the text, then press Enter. It becomes part of the page; its size and colour are on the Comment tab.')

    def finish_item(self, ed, text, keep):
        """The text typed for something on the page, from stop_editor."""
        i, item = self.tab.d.place(ed['page']), ed['item']
        if not keep or i is None or text == item['text']:
            return
        if item['n'] is None:
            if text.strip():
                self.change_page(i, {'op': 'text', 'text': text.rstrip(), 'm': self.upright_matrix(i, *ed['at']), 'size': self.text_size, 'color': self.color['text']})
                self.set_mode('content')
        elif text.strip():
            self.change_page(i, {'op': 'line', 'n': item['n'], 'text': text})
        else:
            self.change_page(i, {'op': 'remove', 'n': item['n']})

    def need_item(self, *kinds):
        item, i = self.picked_item()
        if not item or (kinds and item['kind'] not in kinds):
            if self.mode != 'content':
                self.set_mode('content')
            self.status('First click %s on the page.' % ('the text' if kinds == (pagedit.TEXT,) else 'the picture' if kinds == (pagedit.IMAGE,) else 'what to change'))
            return None, None
        return (item, i) if self.may_change() else (None, None)

    def item_color(self):
        item, i = self.need_item(pagedit.TEXT)
        color = item and colorchooser.askcolor(item['color'], parent=self.root)[1]
        if color:
            self.change_page(i, {'op': 'style', 'n': item['n'], 'color': color})

    def item_scale(self, k):
        item, i = self.need_item(pagedit.TEXT, pagedit.IMAGE)
        if item and item['kind'] == pagedit.TEXT:
            self.change_page(i, {'op': 'style', 'n': item['n'], 'scale': round(k, 4)})
        elif item:
            self.resize_item(item, i, k)
        else:
            return
        self.reselect(i, item)

    def resize_item(self, item, i, k):
        """Scale about the corner that is top left on the page."""
        page = self.tab.d.pages[i]
        x, y = pdfdoc.apply(pdfdoc.invert(self.tab.d.doc(page).affine(page.index)), item['rect'][0], item['rect'][1])
        return self.change_page(i, {'op': 'move', 'n': item['n'], 'm': [round(v, 5) for v in (k, 0, 0, k, x - k * x, y - k * y)]})

    def reselect(self, i, item):
        """Keep hold of a thing after changing it: its numbers on the page have not moved."""
        again = next((v for v in self.items(i) if v['n'] == item['n'] and v['kind'] == item['kind']), None)
        if again and self.mode == 'content':
            self.tab.item = (self.tab.d.pages[i].uid, again)
            self.overlay()

    def page_picture(self):
        if not self.may_change():
            return
        path = filedialog.askopenfilename(parent=self.root, filetypes=[('Pictures', '*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff')])
        got = path and self.read_picture(path)
        if got:
            data, w, h = got
            k = min(0.75, 260 / max(w, h))
            self.hold(dict(annots.new('image', self.author(), data=data), page=True), w * k, h * k)

    def place_picture(self, i, mark):
        """A picture from `page_picture` has its spot: make it part of the page."""
        page = self.tab.d.pages[i]
        w, h, frame = annots.frame(mark)
        back = pdfdoc.invert(self.tab.d.doc(page).affine(page.index))
        at = lambda x, y: pdfdoc.apply(back, frame[0] * x + frame[2] * y + frame[4], frame[1] * x + frame[3] * y + frame[5])
        o, r, up = at(0, h), at(w, h), at(0, 0)
        if self.change_page(i, {'op': 'image', 'data': mark['data'], 'm': [round(v, 4) for v in (r[0] - o[0], r[1] - o[1], up[0] - o[0], up[1] - o[1], o[0], o[1])]}):
            self.set_mode('content')

    def swap_picture(self):
        item, i = self.need_item(pagedit.IMAGE)
        path = item and filedialog.askopenfilename(parent=self.root, filetypes=[('Pictures', '*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff')])
        got = path and self.read_picture(path)
        if got:
            page = self.tab.d.pages[i]
            editor = pagedit.Editor(self.tab.d.doc(page), page.index)
            m = list(pagedit._matrix(editor.objects()[item['n'][0]]))
            old = math.hypot(m[0], m[1]) / max(1e-6, math.hypot(m[2], m[3]))
            k = (got[1] / got[2]) / old             # the new picture keeps its own proportions, inside the old one's place
            x, y = (1, 1 / k) if k > 1 else (k, 1)
            dx, dy = (1 - x) / 2, (1 - y) / 2
            fit = [m[0] * x, m[1] * x, m[2] * y, m[3] * y, m[4] + m[0] * dx + m[2] * dy, m[5] + m[1] * dx + m[3] * dy]
            self.change_page(i, {'op': 'remove', 'n': item['n']}, {'op': 'image', 'data': got[0], 'm': [round(v, 4) for v in fit], 'at': item['n'][0]})

    # ---- the same thing on many pages
    def on_pages(self, which, make):
        """Apply `make(position)` -> [ops] to pages, as one step to undo. Pages that refuse are named."""
        t, refused = self.tab, []
        t.d.checkpoint()
        for n, i in enumerate(which):
            self.status('Page %d of %d…' % (n + 1, len(which)))
            self.root.update_idletasks()
            ops = make(i)
            try:
                if ops:
                    t.d.edit(t.d.pages[i], *ops)
                    self.forget_picture(t.d.pages[i])
            except pagedit.Refused:
                refused.append(i + 1)
        if len(refused) == len(which):
            t.d.undo_stack.pop()
        self.changed()
        self.status('Done.   Ctrl+Z undoes it.')
        if refused:
            messagebox.showinfo(self.k.APP, 'Left alone, because changing %s would have disturbed something else: page %s.' % (
                'it' if len(refused) == 1 else 'them', ', '.join(map(str, refused[:30]))), parent=self.root)

    def header_footer(self):
        if not self.may_change():
            return
        got = self.k.HeaderDialog(self.root, len(self.tab.d.pages)).run()
        if not got:
            return
        t = self.tab
        words = {'{pages}': str(len(t.d.pages)), '{date}': time.strftime('%Y-%m-%d'), '{file}': self.stem()}

        def make(i):
            w, h = t.d.size(t.d.pages[i])
            ops = []
            for (row, side), text in got['texts'].items():
                for a, b in words.items():
                    text = text.replace(a, b)
                text = text.replace('{page}', str(i + got['first']))
                if text.strip():
                    wide = pagedit.measure(text, got['size'])
                    u = {'left': 36, 'middle': (w - wide) / 2, 'right': w - 36 - wide}[side]
                    v = 30 + got['size'] * 0.3 if row == 'top' else h - 24
                    ops.append({'op': 'text', 'text': text, 'm': self.upright_matrix(i, u, v), 'size': got['size'], 'color': '#333333'})
            return ops
        self.on_pages(got['pages'], make)

    def watermark(self):
        if not self.may_change():
            return
        got = self.k.WatermarkDialog(self.root, len(self.tab.d.pages)).run()
        if not got:
            return

        def make(i):
            w, h = self.tab.d.size(self.tab.d.pages[i])
            angle = math.degrees(math.atan2(h, w)) if got['slant'] else 0
            size = min(150.0, 0.72 * (math.hypot(w, h) if got['slant'] else w) / max(0.1, pagedit.measure(got['text'], 1, 'Helvetica')))
            wide, c, s = pagedit.measure(got['text'], size), math.cos(math.radians(angle)), math.sin(math.radians(angle))
            u, v = w / 2 - wide / 2 * c + size * 0.33 * s, h / 2 + wide / 2 * s + size * 0.33 * c
            return [{'op': 'text', 'text': got['text'], 'm': self.upright_matrix(i, u, v, angle), 'size': round(size, 2), 'color': got['color'], 'alpha': got['alpha']}]
        self.on_pages(got['pages'], make)

    # ------------------------------------------------------------ form fields: making and changing
    def field_tool(self, mode):
        self.radio_name = None
        if self.may_change():
            self.set_mode(mode)

    def picked_field(self):
        """(the selected field, its page's position)."""
        t = self.tab
        if not t or not t.field:
            return None, None
        i = t.d.place(t.field[0])
        if i is None:
            return None, None
        return next((w for w in t.d.widgets(t.d.pages[i]) if (w.get('design') or w.get('n')) == t.field[1]), None), i

    def any_field_at(self, i, x, y):
        slack = 2 / self.scale()
        return next((w for w in reversed(self.tab.d.widgets(self.tab.d.pages[i])) if w['rect'][0] - slack <= x <= w['rect'][2] + slack
                     and w['rect'][1] - slack <= y <= w['rect'][3] + slack), None)

    def pick_field(self, i, w):
        self.tab.field = (self.tab.d.pages[i].uid, w.get('design') or w.get('n'))

    def take_field(self, i, w):
        """The changeable version of a field, selected. The caller has made the undo step."""
        page = self.tab.d.pages[i]
        was_in_file = 'design' not in w
        f = self.tab.d.design(page, w)
        self.tab.field = (page.uid, f['id'])
        if was_in_file:
            self.forget_picture(page)
        return f

    def make_field(self, i, x, y, box):
        """Put a new field on the page where it was clicked or dragged, named after the words beside it."""
        t, page, kind = self.tab, self.tab.d.pages[i], MAKE[self.mode]
        if box is None:
            w, h = formfields.SIZES[kind]
            u, v = self.turn_point(page, x, y)
            box = self.upright(page, u if kind not in ('check', 'radio') else u - w / 2, v - h / 2, w, h)
        doc = t.d.doc(page)
        try:
            beside = formfields.label_beside(doc, page.index, box, kind)
        except Exception:
            beside = ''
        names = t.d.field_names()
        more = {'turn': (360 - page.turn) % 360, 'tip': beside}
        if self.mode == 'field_date':
            more['format'] = 'date'
        if kind == 'radio':
            used = {w['on'] for p in t.d.pages for w in t.d.widgets(p) if w['name'] == self.radio_name} if self.radio_name else set()
            self.radio_name = name = self.radio_name or formfields.unique('Choice', set(names))
            n = len(used) + 1
            on = beside or 'Option %d' % n
            while '/' + formfields.pdf_word(on) in used:
                n += 1
                on = 'Option %d' % n
            more['on'] = on
        else:
            name = formfields.unique(beside or {'field_date': 'Date'}.get(self.mode, formfields.KINDS[kind]), set(names))
        if kind == 'choice':
            more['options'] = [['First choice', 'First choice'], ['Second choice', 'Second choice']]
        t.d.checkpoint()
        f = formfields.new(kind, box, name, **more)
        t.d.forms.setdefault(page.uid, []).append(f)
        t.field = (page.uid, f['id'])
        self.changed()
        if kind == 'choice':
            self.field_settings()

    def find_blanks(self):
        """Turn the underlines, boxes and little squares of a printed form into fields."""
        if not self.may_change():
            return
        t, made, looked = self.tab, 0, 0
        t.d.checkpoint()
        names = set(t.d.field_names())
        wide = messagebox.askyesno(self.k.APP, 'Look for blanks on every page?\n\nNo looks at this page only.', parent=self.root) if len(t.d.pages) > 1 else True
        for i in range(len(t.d.pages)) if wide else [self.current()]:
            page = t.d.pages[i]
            self.status('Looking at page %d…' % (i + 1))
            self.root.update_idletasks()
            try:
                found = formfields.find(t.d.doc(page), page.index, [w['rect'] for w in t.d.widgets(page)])
            except Exception:
                continue
            looked += 1
            for f in found:
                f['name'] = formfields.unique(f['name'], names)
            if found:
                t.d.forms.setdefault(page.uid, []).extend(found)
                made += len(found)
        if not made:
            t.d.undo_stack.pop()
            messagebox.showinfo(self.k.APP, 'No blanks were found. This looks for underlines, empty boxes and little squares drawn on the page; it cannot see them in a '
                                            'scan.\n\nUse the buttons beside this one to place fields yourself.', parent=self.root)
            self.status()
            return
        self.changed()
        self.set_mode('fields')
        messagebox.showinfo(self.k.APP, '%d field%s added, named after the words beside %s.\n\nLook them over: drag to move, Del to delete, double-click for settings. '
                                        'Ctrl+Z takes them all back.' % (made, '' if made == 1 else 's', 'it' if made == 1 else 'them'), parent=self.root)

    def field_settings(self):
        w, i = self.picked_field()
        if not w:
            self.set_mode('fields')
            self.status('First click a field.')
            return
        if not self.may_change():
            return
        d = self.tab.d
        got = self.k.FieldDialog(self.root, formfields.from_widget(w)).run()
        if not got:
            return
        others = {v['name']: v['kind'] for p in d.pages for v in d.widgets(p) if (v.get('design') or v.get('n'), p.uid) != (self.tab.field[1], self.tab.field[0])}
        name = got['name']
        if others.get(name, w['kind']) != w['kind'] or any(k.startswith(name + '.') or name.startswith(k + '.') for k in others):
            messagebox.showinfo(self.k.APP, 'Another field already uses the name "%s". Choose a different one.' % name, parent=self.root)
            return
        d.checkpoint()
        old = w['name']
        if w['kind'] == 'radio' and name != old:            # the whole question is renamed, not one of its options
            for k, p in enumerate(d.pages):
                for v in list(d.widgets(p)):
                    if v['name'] == old and v['kind'] == 'radio':
                        d.design(p, v)['name'] = name
        w, i = self.picked_field() if self.picked_field()[0] else (w, i)
        f = self.take_field(i, w)
        f.update(got)
        if name != old and old in d.fields:
            d.fields[name] = d.fields.pop(old)
        self.forget_picture(d.pages[i])
        self.changed()

    def copy_field(self):
        w, i = self.picked_field()
        if not w:
            self.set_mode('fields')
            self.status('First click a field.')
            return
        if not self.may_change():
            return
        d, page = self.tab.d, self.tab.d.pages[i]
        d.checkpoint()
        f = formfields.from_widget(w)
        r, high = f['rect'], d.base_size(page)[1]
        step = r[3] - r[1] + 6
        if r[3] + step > high:
            step = -step
        f['rect'] = [r[0], r[1] + step, r[2], r[3] + step]
        if f['kind'] == 'radio':
            used = {v['on'] for p in d.pages for v in d.widgets(p) if v['name'] == f['name']}
            n = len(used) + 1
            while '/Option_%d' % n in used:
                n += 1
            f['on'], f['tip'] = 'Option %d' % n, ''
        else:
            f['name'] = formfields.unique(re.sub(r' \d+$', '', f['name']), set(d.field_names()))
        f['value'] = ''
        d.forms.setdefault(page.uid, []).append(f)
        self.tab.field = (page.uid, f['id'])
        self.changed()

    def nudge(self, dx, dy):
        """Arrow keys move the selected field a little. True when there was one."""
        w, i = self.picked_field()
        if self.mode != 'fields' or not w or self.tab.d.locked:
            return False
        self.tab.d.checkpoint()
        f, page = self.take_field(i, w), self.tab.d.pages[i]
        a, b = self.turn_point(page, 0, 0, True), self.turn_point(page, dx, dy, True)
        f['rect'] = [round(v + (b[n % 2] - a[n % 2]), 2) for n, v in enumerate(f['rect'])]
        self.changed()
        return True

    # ------------------------------------------------------------ mouse
    def tool_press(self, e, i, x, y):
        """Pressing the button in one of this file's modes."""
        t = self.tab
        if self.mode == 'newtext':
            self.press = None
            if self.may_change():
                self.start_new_text(i, x, y)
            return
        if self.mode in MAKE:
            if self.may_change():
                self.draft = {'kind': 'newfield', 'page': i, 'pts': [(x, y), (x, y)]}
            return
        if self.mode == 'fields':
            w, at = self.picked_field()
            if w and at == i:
                hx, hy = self.to_screen(i, w['rect'][2], w['rect'][3])
                if abs(hx - e.x) <= 7 and abs(hy - e.y) <= 7 and not t.d.locked:
                    self.draft = {'kind': 'fieldsize', 'page': i, 'begun': False}
                    return
            w = self.any_field_at(i, x, y)
            t.field = None
            if w:
                self.pick_field(i, w)
                if not t.d.locked:
                    self.draft = {'kind': 'fieldmove', 'page': i, 'last': (x, y), 'begun': False}
            self.overlay()
            return
        item, at = self.picked_item()
        if item and at == i and item['kind'] == pagedit.IMAGE:
            hx, hy = self.to_screen(i, item['rect'][2], item['rect'][3])
            if abs(hx - e.x) <= 7 and abs(hy - e.y) <= 7:
                self.draft = {'kind': 'itemsize', 'page': i, 'k': 1.0}
                return
        hit = self.item_at(i, x, y)
        again = bool(hit and item and at == i and hit['n'] == item['n'])
        t.item = (t.d.pages[i].uid, hit) if hit else None
        if hit:
            self.draft = {'kind': 'itemmove', 'page': i, 'from': (x, y), 'by': (0, 0), 'again': again}
        self.overlay()
        self.status('%s selected.%s' % (pagedit.NAMES[hit['kind']], {pagedit.TEXT: '   Click again to retype it.', pagedit.FORM: '   It was placed as one piece, so the '
                    'text in it cannot be retyped.'}.get(hit['kind'], '')) if hit else None)

    def tool_drag(self, e, d, i, x, y, far):
        """Dragging, for the drafts that tool_press starts. False when it is not one of them."""
        t = self.tab
        if d['kind'] == 'newfield':
            d['pts'][1] = (x, y)
        elif d['kind'] in ('fieldmove', 'fieldsize'):
            if not d['begun']:
                if far < 4:
                    return True
                w, _ = self.picked_field()
                t.d.checkpoint()
                self.take_field(i, w)
                d['begun'] = True
            w, _ = self.picked_field()
            f = next(f for f in t.d.forms[t.d.pages[i].uid] if f['id'] == w['design'])
            r = f['rect']
            if d['kind'] == 'fieldmove':
                dx, dy = x - d['last'][0], y - d['last'][1]
                f['rect'], d['last'] = [round(v, 2) for v in (r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy)], (x, y)
            else:
                nx, ny = max(r[0] + 6, x), max(r[1] + 6, y)
                if f['kind'] in ('check', 'radio'):
                    nx = r[0] + max(nx - r[0], ny - r[1])
                    ny = r[1] + nx - r[0]
                f['rect'] = [r[0], r[1], round(nx, 2), round(ny, 2)]
            self.ready.pop(self.wanted(i)[0], None)
            self.paint(i)
        elif d['kind'] == 'itemmove':
            if far >= 4:
                d['by'] = (x - d['from'][0], y - d['from'][1])
        elif d['kind'] == 'itemsize':
            r = self.picked_item()[0]['rect']
            d['k'] = max(0.05, max((x - r[0]) / max(1, r[2] - r[0]), (y - r[1]) / max(1, r[3] - r[1])))
        else:
            return False
        self.overlay()
        return True

    def tool_release(self, d, still):
        """Letting go. False when the draft is not one of this file's."""
        i = d['page'] if 'page' in d else None
        if d['kind'] == 'newfield':
            (x0, y0), (x1, y1) = d['pts']
            box = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
            self.make_field(i, x0, y0, None if still or box[2] - box[0] < 6 or box[3] - box[1] < 6 else box)
        elif d['kind'] in ('fieldmove', 'fieldsize'):
            if d['begun']:
                self.changed()
        elif d['kind'] == 'itemmove':
            item, _ = self.picked_item()
            if d['by'] != (0, 0):
                if self.may_change():
                    dx, dy = self.user_move(i, *d['by'])
                    if self.change_page(i, {'op': 'move', 'n': item['n'], 'm': [1, 0, 0, 1, round(dx, 3), round(dy, 3)]}):
                        self.reselect(i, item)
            elif d['again'] and item['kind'] == pagedit.TEXT:
                self.edit_item_text()
            self.overlay()
        elif d['kind'] == 'itemsize':
            item, _ = self.picked_item()
            if abs(d['k'] - 1) > 0.01 and self.may_change() and self.resize_item(item, i, d['k']):
                self.reselect(i, item)
            self.overlay()
        else:
            return False
        return True

    def tool_overlay(self, seen):
        """Outlines for what can be picked, drawn over the page."""
        c, t, k = self.canvas, self.tab, self.k
        making = self.mode == 'fields' or self.mode in MAKE
        picked, at = self.picked_field() if making else (None, None)
        if making or (self.show_fields and self.mode in ('select', 'hand') and not t.d.locked):
            for i in seen:
                for w in t.d.widgets(t.d.pages[i]):
                    if w['locked'] and not making:
                        continue
                    box = self.box_on_screen(i, w['rect'])
                    self.tint(box, (40, 120, 255, 34))
                    if making:
                        c.create_rectangle(*box, outline='#e03131' if w['required'] else '#4c8dff', tags='over')
                        if box[3] - box[1] > 9 and w['kind'] not in ('check', 'radio'):
                            c.create_text(box[0] + 4, (box[1] + box[3]) / 2, text=w['name'], anchor='w', fill='#1a5fd0', font=(k.FONT, 8), tags='over',
                                          width=0)
                    elif w['required'] and t.d.value(w) in ('', '/Off'):
                        c.create_rectangle(*box, outline='#e03131', tags='over')
        if picked and at in seen:
            x0, y0, x1, y1 = self.box_on_screen(at, picked['rect'])
            c.create_rectangle(x0 - 2, y0 - 2, x1 + 2, y1 + 2, outline=k.ACCENT, width=2, tags='over')
            hx, hy = self.to_screen(at, picked['rect'][2], picked['rect'][3])
            c.create_rectangle(hx - 4, hy - 4, hx + 4, hy + 4, fill='white', outline=k.ACCENT, tags='over')
        if self.mode == 'content':
            if self.over and self.over[0] in seen:
                c.create_rectangle(*self.box_on_screen(*self.over), outline='#9db7d5', tags='over')
            item, i = self.picked_item()
            if item and i in seen:
                r, d = item['rect'], self.draft or {}
                if d.get('kind') == 'itemmove':
                    r = [r[0] + d['by'][0], r[1] + d['by'][1], r[2] + d['by'][0], r[3] + d['by'][1]]
                elif d.get('kind') == 'itemsize':
                    r = [r[0], r[1], r[0] + (r[2] - r[0]) * d['k'], r[1] + (r[3] - r[1]) * d['k']]
                x0, y0, x1, y1 = self.box_on_screen(i, r)
                c.create_rectangle(x0 - 2, y0 - 2, x1 + 2, y1 + 2, outline=k.ACCENT, width=2, tags='over')
                if item['kind'] == pagedit.IMAGE:
                    hx, hy = self.to_screen(i, r[2], r[3])
                    c.create_rectangle(hx - 4, hy - 4, hx + 4, hy + 4, fill='white', outline=k.ACCENT, tags='over')

    def tool_motion(self, i, x, y):
        """The outline that follows the mouse while editing content."""
        over = None
        if self.mode == 'content' and i is not None:
            hit = self.item_at(i, x, y)
            over = (i, hit['rect']) if hit else None
        if over != self.over:
            self.over = over
            self.overlay()
        self.canvas.config(cursor='hand2' if over or self.mode == 'fields' and i is not None and self.any_field_at(i, x, y) else
                           'xterm' if self.mode == 'newtext' else 'arrow' if self.mode in ('content', 'fields') else 'crosshair')

    def tool_menu(self, m, i, x, y):
        """Right click in these modes."""
        if self.mode == 'fields':
            w = self.any_field_at(i, x, y)
            if w:
                self.pick_field(i, w)
                self.overlay()
                for text, action in (('Settings…', self.field_settings), ('Duplicate', self.copy_field), ('Delete', self.delete)):
                    m.add_command(label=text, command=action)
                return True
        elif self.mode == 'content':
            hit = self.item_at(i, x, y)
            if hit:
                self.tab.item = (self.tab.d.pages[i].uid, hit)
                self.overlay()
                if hit['kind'] == pagedit.TEXT:
                    m.add_command(label='Retype…', command=self.edit_item_text)
                    m.add_command(label='Colour…', command=self.item_color)
                elif hit['kind'] == pagedit.IMAGE:
                    m.add_command(label='Swap for another picture…', command=self.swap_picture)
                m.add_command(label='Delete', command=self.delete)
                return True
        return False

    def tool_delete(self):
        """Del in these modes. True when something was selected."""
        if self.mode == 'content':
            item, i = self.picked_item()
            if item and self.may_change():
                self.change_page(i, {'op': 'remove', 'n': item['n']})
            return True
        if self.mode == 'fields' or self.mode in MAKE:
            w, i = self.picked_field()
            if w and self.may_change():
                d, page = self.tab.d, self.tab.d.pages[i]
                d.checkpoint()
                if 'design' in w:
                    d.forms[page.uid] = [f for f in d.forms[page.uid] if f['id'] != w['design']]
                else:
                    d.gone.add((page.src, page.index, w['n']))
                    self.forget_picture(page)
                self.tab.field = None
                self.changed()
            return True
        return False

    # ------------------------------------------------------------ filling in
    def toggle_fields(self):
        self.show_fields = not self.show_fields
        self.fields_btn.config(bg=self.k.BTN_ON if self.show_fields else self.k.PANEL)
        if self.tab:
            self.overlay()

    def sign_field(self, i, w):
        """A signature blank was clicked: put a saved signature in it, or ask for one."""
        saved = [s for s in self.app.settings.get('signatures') or [] if isinstance(s, dict)]
        s = saved[0] if saved else None
        if not s:
            s = self.k.SignDialog(self.root, self).run()
            if not s:
                return
            if s.pop('keep'):
                self.app.settings['signatures'] = [s]
                self.app.write_settings()
        mark = annots.new('sign', self.author(), color='#1a2f6b', ink=s['ink']) if 'ink' in s else annots.new('image', self.author(), data=s.get('data', ''))
        ratio = max(0.2, min(12, float(s.get('ratio') or 3)))
        page = self.tab.d.pages[i]
        r, turned = w['rect'], page.turn % 180
        bw, bh = (r[2] - r[0], r[3] - r[1]) if not turned else (r[3] - r[1], r[2] - r[0])
        h = min(bh * 0.9, bw * 0.95 / ratio)
        a, b = (ratio * h, h) if not turned else (h, ratio * h)
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        mark.update(box=[round(v, 2) for v in (cx - a / 2, cy - b / 2, cx + a / 2, cy + b / 2)], turn=(360 - page.turn) % 360)
        if annots.valid(mark):
            self.tab.d.checkpoint()
            self.tab.d.on_page(page).append(mark)
            self.changed()
            self.status('Signed with a picture of your signature.   Ctrl+Z takes it off.')

    def fillable(self):
        """[(page position, field)] in reading order."""
        d = self.tab.d
        return [(i, w) for i, p in enumerate(d.pages) for w in sorted(d.widgets(p), key=lambda w: (round(w['rect'][1] / 8), w['rect'][0])) if not w['locked']]

    def clear_form(self):
        if not self.may_change():
            return
        d = self.tab.d
        if not any(d.value(w) not in ('', '/Off') for _, w in self.fillable()):
            self.status('The form is already empty.')
            return
        d.checkpoint()
        for _, w in self.fillable():
            if w['kind'] != 'sign':
                d.fields[w['name']] = '/Off' if w['kind'] in ('check', 'radio') else ''
        self.changed()
        self.status('The form is empty.   Ctrl+Z brings the entries back.')

    def plain_value(self, w, value):
        """A form entry as a person would write it in a table."""
        if w['kind'] in ('check', 'radio'):
            return '' if value in ('', '/Off') else 'Yes' if w['kind'] == 'check' else value[1:]
        return dict(w['options']).get(value, value)

    def stored_value(self, widgets, text):
        """A table entry as the form stores it; None when the field cannot take it."""
        w, text = widgets[0], str(text or '').strip()
        if w['kind'] == 'check':
            return w['on'] if text.lower() in ('yes', 'y', 'true', '1', 'x', 'on', w['on'][1:].lower()) else '/Off' if text.lower() in ('', 'no', 'n', 'false', '0', 'off') else None
        if w['kind'] == 'radio':
            return '/Off' if not text else next((v['on'] for v in widgets if formfields.pdf_word(text).lower() == v['on'][1:].lower()), None)
        if w['kind'] == 'choice':
            found = next((a for a, b in w['options'] if text.lower() in (a.lower(), b.lower())), None)
            return '' if not text else found if found is not None else text if w['free'] else None
        return None if formfields.check(w, text) else text

    def by_name(self):
        out = {}
        for _, w in self.fillable():
            if w['kind'] != 'sign':
                out.setdefault(w['name'], []).append(w)
        return out

    def entries_menu(self):
        if self.tab:
            self.drop_menu('Entries', [('Save the entries as a table…', self.save_entries), ('Fill in from a table…', self.load_entries),
                                       ('One filled copy for each row of a table…', self.fill_many)])

    def save_entries(self):
        names = self.by_name()
        if not names:
            messagebox.showinfo(self.k.APP, 'This PDF has no form fields.', parent=self.root)
            return
        path = filedialog.asksaveasfilename(parent=self.root, initialdir=os.path.dirname(self.tab.d.path), initialfile=self.stem() + ' entries.csv', defaultextension='.csv',
                                            filetypes=[('Table (opens in Excel)', '*.csv')])
        d = self.tab.d
        value = {n: next((v for v in (self.plain_value(w, d.value(w)) for w in ws) if v), '') for n, ws in names.items()}

        def go():
            with open(path, 'w', newline='', encoding='utf-8-sig') as handle:
                out = csv.writer(handle)
                out.writerow(list(names))
                # a leading = + - @ would be run as a formula by a spreadsheet
                out.writerow(["'" + v if v[:1] in '=+-@' and not re.fullmatch(r'[+-]?[\d.,]+', v) else v for v in value.values()] if value else [])
        if path and self.attempt(go):
            self.status('Entries saved.')

    def read_table(self):
        """[{field name: text}] from a .csv with the field names in its first row."""
        path = filedialog.askopenfilename(parent=self.root, initialdir=self.app.start_dir(), filetypes=[('Table', '*.csv')])
        if not path:
            return None
        try:
            with open(path, 'rb') as handle:
                data = handle.read()
            try:
                text = data.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = data.decode('cp1252', 'replace')
            rows = [r for r in csv.reader(io.StringIO(text, newline='')) if any(c.strip() for c in r)]
        except (OSError, csv.Error) as exc:
            messagebox.showerror(self.k.APP, 'That table could not be read.\n\n%s' % exc, parent=self.root)
            return None
        names = {n.lower(): n for n in self.by_name()}
        heads = [names.get(h.strip().lower()) for h in rows[0]] if rows else []
        if not any(heads) or len(rows) < 2:
            messagebox.showinfo(self.k.APP, 'The first row of the table must hold the names of the fields, with the entries in the rows below.\n\n'
                                            '"Save the entries as a table" makes one to start from.', parent=self.root)
            return None
        return [{h: c[1:] if c[:1] == "'" and c[1:2] in tuple('=+-@') else c for h, c in zip(heads, r) if h} for r in rows[1:]]

    def take_row(self, row):
        """({name: stored value}, [what did not fit])."""
        names, good, bad = self.by_name(), {}, []
        for name, text in row.items():
            v = self.stored_value(names[name], text)
            if v is None:
                bad.append('%s: %s' % (name, text[:40]))
            else:
                good[name] = v
        return good, bad

    def load_entries(self):
        rows = self.may_change() and self.read_table()
        if not rows:
            return
        good, bad = self.take_row(rows[0])
        self.tab.d.checkpoint()
        self.tab.d.fields.update(good)
        self.changed()
        if bad:
            messagebox.showinfo(self.k.APP, 'These did not fit their fields and were left out:\n\n' + '\n'.join(bad[:15]), parent=self.root)
        elif len(rows) > 1:
            self.status('Filled in from the first row. For the others, use "One filled copy for each row".')

    def fill_many(self):
        rows = self.may_change() and self.read_table()
        if not rows:
            return
        d = self.tab.d
        digits = len(str(len(rows)))
        first = next(iter(rows[0]), None)
        tidy = lambda s: re.sub(r'[^\w .()-]+', '_', s).strip(' .')[:40]
        paths = self.ask_folder(['%s - %s%s.pdf' % (self.stem(), str(n + 1).zfill(digits), ' ' + tidy(r.get(first, '')) if tidy(r.get(first, '')) else '') for n, r in enumerate(rows)])
        if not paths:
            return
        keep, bad = dict(d.fields), []

        def go():
            for n, (row, path) in enumerate(zip(rows, paths)):
                self.status('Copy %d of %d…' % (n + 1, len(rows)))
                self.root.update_idletasks()
                good, wrong = self.take_row(row)
                bad.extend('Row %d, %s' % (n + 2, w) for w in wrong)
                d.fields = dict(keep, **good)
                docfile.write_checked(path, d.build(), len(d.pages))
        try:
            done = self.attempt(go)
        finally:
            d.fields = keep
        if done:
            self.status('%d filled copies written.' % len(rows))
            if bad:
                messagebox.showinfo(self.k.APP, 'These did not fit their fields and were left blank or as they were:\n\n' + '\n'.join(bad[:15]), parent=self.root)
            self.app.reveal(paths[0])

    def missing(self):
        """Names of required fields that are still empty."""
        d = self.tab.d
        return [n for n, ws in self.by_name().items() if ws[0]['required'] and all(d.value(w) in ('', '/Off') for w in ws)]

    def flat_copy(self):
        """A copy to send: entries and comments are part of the page, so nobody changes them by accident."""
        self.stop_editor()
        if not self.may_change() or not self.settle_blackouts():
            return
        gaps = self.missing()
        if gaps and not messagebox.askyesno(self.k.APP, 'Required, but still empty:\n\n%s\n\nMake the copy anyway?' % '\n'.join(gaps[:12]), parent=self.root):
            return
        path = self.ask_save(self.stem() + ' - flat.pdf')
        if path and self.attempt(lambda: docfile.write_checked(path, self.tab.d.flat(), len(self.tab.d.pages))):
            self.status('Flat copy saved as %s. Keep this one if you want to change entries later.' % os.path.basename(path))

    # ------------------------------------------------------------ a new document
    def new_document(self):
        size = self.k.PaperDialog(self.root).run()
        if size:
            names = {t.name for t in self.tabs}
            n = 1
            while ('Untitled.pdf' if n == 1 else 'Untitled %d.pdf' % n) in names:
                n += 1
            self.app.set_view('doc')
            tab = self.new_tab(docfile.Document(os.path.join(self.app.start_dir() or os.path.expanduser('~'), 'Untitled.pdf' if n == 1 else 'Untitled %d.pdf' % n), blank=size), None)
            self.tabs.append(tab)
            self.show(tab)


def make_dialogs(k):
    """The dialogs of these tabs."""
    def check(parent, text, var):
        return tk.Checkbutton(parent, text=text, variable=var, bg=k.BG, fg=k.TEXT, selectcolor='#ffffff', activebackground=k.BG, highlightthickness=0, font=(k.FONT, 10))

    def entry(parent, var, width=34):
        return tk.Entry(parent, textvariable=var, font=(k.FONT, 10), width=width, relief='solid', bd=1)

    class FieldDialog(k.Dialog):
        """What a form field is called and what it takes."""

        def __init__(self, parent, f):
            super().__init__(parent, formfields.KINDS[f['kind']] + ' field')
            self.f, self.row = f, 0
            b, kind = self.body, f['kind']
            self.v = {n: tk.StringVar(value=str(f[n])) for n in ('name', 'tip', 'on')}
            self.v.update({n: tk.BooleanVar(value=f[n]) for n in ('required', 'locked', 'lines', 'border', 'free')})
            self.limit, self.size = tk.StringVar(value=str(f['limit'] or '')), tk.StringVar(value='%g' % f['size'] if f['size'] else 'Automatic')
            self.format = tk.StringVar(value=formfields.FORMATS[f['format']])
            self.align = tk.StringVar(value=('Left', 'Middle', 'Right')[f['align']])

            def line(text, w):
                self.label(b, text).grid(row=self.row, column=0, sticky='w', pady=4, padx=(0, 14))
                w.grid(row=self.row, column=1, sticky='w')
                self.row += 1

            def tick(text, name):
                check(b, text, self.v[name]).grid(row=self.row, column=1, sticky='w')
                self.row += 1

            def pick(var, values, width=18, state='readonly'):
                return ttk.Combobox(b, textvariable=var, values=values, width=width, state=state, font=(k.FONT, 10))
            self.first = entry(b, self.v['name'])
            line('Question name' if kind == 'radio' else 'Name', self.first)
            if kind == 'radio':
                line('This option', entry(b, self.v['on']))
            line('Hint when pointed at', entry(b, self.v['tip']))
            if kind == 'text':
                line('Takes', pick(self.format, list(formfields.FORMATS.values())))
                line('Most letters', entry(b, self.limit, 8))
            if kind == 'choice':
                self.options = tk.Text(b, width=34, height=7, font=(k.FONT, 10), relief='solid', bd=1)
                self.options.insert('1.0', '\n'.join(o[1] for o in f['options']))
                self.options.bind('<Return>', lambda e: (self.options.insert('insert', '\n'), 'break')[1])
                line('Choices, one per line', self.options)
                tick('Something else may be typed', 'free')
            if kind in ('text', 'choice'):
                line('Letter size', pick(self.size, ('Automatic', '8', '9', '10', '11', '12', '14', '18'), 12, 'normal'))
            if kind == 'text':
                line('Lines up', pick(self.align, ('Left', 'Middle', 'Right'), 12))
                tick('Several lines', 'lines')
            tick('Must be filled in', 'required')
            tick('Cannot be changed when filling in', 'locked')
            tick('Draw a box around it', 'border')
            self.ok_cancel('OK')

        def ok(self):
            name = formfields.clean_name(self.v['name'].get())
            try:
                limit = int(self.limit.get() or 0)
                size = 0 if self.size.get().strip().lower() in ('', 'automatic') else float(self.size.get())
                if limit < 0 or not (size == 0 or 3 <= size <= 100):
                    raise ValueError
            except ValueError:
                messagebox.showinfo(k.APP, 'Letter size must be between 3 and 100, and "Most letters" a whole number.', parent=self)
                return
            if not name:
                messagebox.showinfo(k.APP, 'Every field needs a name.', parent=self)
                return
            out = {n: v.get() for n, v in self.v.items()}
            out.update(name=name, tip=out['tip'].strip(), on=out['on'].strip() or 'Yes', limit=limit, size=size,
                       format=next(a for a, t in formfields.FORMATS.items() if t == self.format.get()), align=('Left', 'Middle', 'Right').index(self.align.get()))
            if self.f['kind'] == 'choice':
                old = {b: a for a, b in self.f['options']}
                lines = list(dict.fromkeys(x.strip() for x in self.options.get('1.0', 'end').split('\n') if x.strip()))
                if not lines:
                    messagebox.showinfo(k.APP, 'Type at least one choice.', parent=self)
                    return
                out['options'] = [[old.get(x, x), x] for x in lines]
            self.result = out
            self.destroy()

        def run(self, focus=None):
            return super().run(focus or self.first)

    class Ranged(k.Dialog):
        """A dialog with a choice of pages."""

        def pages(self, row, count):
            self.count, self.which = count, tk.StringVar(value='All' if count == 1 else '1-%d' % count)
            self.label(self.body, 'Pages').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 14))
            entry(self.body, self.which, 16).grid(row=row, column=1, sticky='w')

        def chosen(self):
            import docactions
            text = self.which.get().strip()
            return list(range(self.count)) if text.lower() in ('', 'all') else docactions.parse_pages(text, self.count)

    class HeaderDialog(Ranged):
        """Words for the top and bottom of every page."""

        def __init__(self, parent, count):
            super().__init__(parent, 'Header and footer')
            b = self.body
            self.label(b, 'These become part of each page. {page}, {pages}, {date} and {file} are filled in.', fg=k.MUTED, font=(k.FONT, 9)).grid(
                row=0, column=0, columnspan=4, sticky='w', pady=(0, 8))
            self.v = {}
            for c, side in enumerate(('left', 'middle', 'right')):
                self.label(b, side.capitalize()).grid(row=1, column=c + 1, sticky='w')
            for r, row in enumerate(('top', 'bottom')):
                self.label(b, row.capitalize()).grid(row=r + 2, column=0, sticky='w', padx=(0, 14))
                for c, side in enumerate(('left', 'middle', 'right')):
                    self.v[row, side] = tk.StringVar(value='Page {page} of {pages}' if (row, side) == ('bottom', 'right') else '')
                    entry(b, self.v[row, side], 24).grid(row=r + 2, column=c + 1, padx=(0, 8), pady=4)
            self.size, self.begin = tk.StringVar(value='9'), tk.StringVar(value='1')
            self.label(b, 'Letter size').grid(row=4, column=0, sticky='w', pady=4)
            entry(b, self.size, 6).grid(row=4, column=1, sticky='w')
            self.label(b, 'First page is').grid(row=5, column=0, sticky='w', pady=4, padx=(0, 14))
            entry(b, self.begin, 6).grid(row=5, column=1, sticky='w')
            self.pages(6, count)
            self.ok_cancel('Add')

        def ok(self):
            try:
                self.result = {'texts': {w: v.get() for w, v in self.v.items() if v.get().strip()}, 'size': max(4.0, min(40.0, float(self.size.get()))),
                               'first': int(self.begin.get()), 'pages': self.chosen()}
            except ValueError as exc:
                self.result = None
                messagebox.showinfo(k.APP, str(exc) if 'page' in str(exc) else 'The letter size and first page must be numbers.', parent=self)
                return
            self.destroy()

    class WatermarkDialog(Ranged):
        """A large pale word across the page."""

        def __init__(self, parent, count):
            super().__init__(parent, 'Watermark')
            b = self.body
            self.text, self.slant, self.shade = tk.StringVar(value='DRAFT'), tk.BooleanVar(value=True), tk.StringVar(value='Pale')
            self.tone = tk.StringVar(value='Grey')
            self.label(b, 'Words').grid(row=0, column=0, sticky='w', pady=4, padx=(0, 14))
            entry(b, self.text).grid(row=0, column=1, sticky='w')
            self.label(b, 'Colour').grid(row=1, column=0, sticky='w', pady=4)
            ttk.Combobox(b, textvariable=self.tone, values=('Grey', 'Red', 'Blue'), state='readonly', width=12, font=(k.FONT, 10)).grid(row=1, column=1, sticky='w')
            self.label(b, 'Strength').grid(row=2, column=0, sticky='w', pady=4)
            ttk.Combobox(b, textvariable=self.shade, values=('Very pale', 'Pale', 'Strong'), state='readonly', width=12, font=(k.FONT, 10)).grid(row=2, column=1, sticky='w')
            check(b, 'Corner to corner', self.slant).grid(row=3, column=1, sticky='w')
            self.pages(4, count)
            self.ok_cancel('Add')

        def ok(self):
            try:
                pages = self.chosen()
            except ValueError as exc:
                messagebox.showinfo(k.APP, str(exc), parent=self)
                return
            if not self.text.get().strip():
                messagebox.showinfo(k.APP, 'Type the words first.', parent=self)
                return
            self.result = {'text': self.text.get().strip()[:60], 'slant': self.slant.get(), 'pages': pages, 'alpha': {'Very pale': 28, 'Pale': 56, 'Strong': 110}[self.shade.get()],
                           'color': {'Grey': '#606060', 'Red': '#d02020', 'Blue': '#1c5fc0'}[self.tone.get()]}
            self.destroy()

    class PaperDialog(k.Dialog):
        """The paper of a new document."""

        def __init__(self, parent):
            super().__init__(parent, 'New document')
            self.pick = tk.StringVar(value='Letter')
            self.label(self.body, 'Paper', fg=k.TEXT, font=k.semi(11)).pack(anchor='w', pady=(0, 4))
            for name in PAPERS:
                tk.Radiobutton(self.body, text=name, variable=self.pick, value=name, bg=k.BG, fg=k.TEXT, selectcolor='#ffffff', activebackground=k.BG,
                               font=(k.FONT, 10)).pack(anchor='w')
            self.ok_cancel('Create')

        def ok(self):
            self.result = PAPERS[self.pick.get()]
            self.destroy()

    return {c.__name__: c for c in (FieldDialog, HeaderDialog, WatermarkDialog, PaperDialog)}
