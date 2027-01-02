"""The document view: reading, commenting on and filling in ordinary PDFs.

It shares the window with the map view. Each open file is a tab; pages scroll continuously
and only what is on screen is ever drawn, so a thousand-page file opens like a short one.
Page tools, search, thumbnails, stamps, saving and printing are in docactions.py.
"""
import collections
import ctypes
import getpass
import math
import os
import re
import tkinter as tk
import webbrowser
from tkinter import colorchooser, font as tkfont, messagebox, ttk

import pypdfium2.raw as pdfium
from PIL import Image, ImageTk

import annots
import docactions
import docforms
import docmore
import formfields
import pdfdoc

GAP = 14                    # between pages, in screen pixels
MARGIN = 20
WHOLE = 5_000_000           # a page picture up to this many pixels is kept whole; bigger ones are drawn in part
MIN_ZOOM, MAX_ZOOM = 0.1, 16.0
STEPS = (0.1, 0.25, 0.33, 0.5, 0.67, 0.75, 0.9, 1, 1.1, 1.25, 1.5, 2, 2.5, 3, 4, 6, 8, 12, 16)
COLORS = ('#e03131', '#f08c00', '#ffe600', '#2f9e44', '#1971c2', '#7048e8', '#e64980', '#212529')
ON = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}
BACK = {90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_270}
HINTS = {'hand': 'Drag to move. Wheel scrolls, Ctrl + wheel zooms.', 'select': 'Drag across text to select it, or click a comment to change it.',
         'highlight': 'Drag across text to highlight it.', 'underline': 'Drag across text to underline it.',
         'strike': 'Drag across text to strike it out.', 'note': 'Click where the note goes.', 'text': 'Drag a box, or click, then type.',
         'pen': 'Draw on the page. Each stroke is added as you lift.', 'line': 'Drag a line. Hold Shift to keep it straight.',
         'arrow': 'Drag an arrow towards what it points at.', 'rect': 'Drag a rectangle.', 'ellipse': 'Drag an ellipse.',
         'place': 'Click where it goes, or drag to size it.   Esc to cancel.'}


class Tab:
    """One open file and how it is being looked at."""

    def __init__(self, document, password=None):
        self.d, self.password = document, password
        self.zoom, self.fit = 1.0, 'width'
        self.x = self.y = 0.0               # scroll position in layout pixels
        self.last = 0                       # the page being read
        self.picked, self.picked_last = set(), None     # page uids chosen in the thumbnails
        self.selected = None                # (page uid, mark id) or (page uid, description of a comment made elsewhere)
        self.text = None                    # ((page position, letter), (page position, letter))
        self.find, self.hits, self.at = '', [], -1
        self.cache = collections.OrderedDict()      # drawn pages
        self.thumbs = collections.OrderedDict()
        self.toc = self.item = self.field = None      # item: (page uid, pagedit item); field: (page uid, its id or number)
        self.kept = None

    @property
    def name(self):
        return os.path.basename(self.d.path)


class DocView(docmore.More, docforms.FormTools, docactions.Actions):
    def __init__(self, app, kit, parent):
        self.app, self.k, self.root = app, kit, app.root
        self.tabs, self.tab = [], None
        self.mode, self.pending = 'select', None
        self.color = {'highlight': '#ffe600', 'note': '#ffe600', 'text': '#212529'}
        self.ink, self.pen_width, self.text_size = '#e03131', 2.0, 12
        self.recall_style()
        self.layout, self.total, self.drawn_scale = [], (1, 1), 1
        self.press = self.draft = self.editor = self.hover = self.pan = None
        self.jobs, self.job = [], None
        self.photos, self.ready, self.tints, self.size = {}, {}, [], (1, 1)
        self.closed = False
        self.start_actions()
        self.start_forms()
        self.start_more()
        self.build(parent)
        self.root.after(4000, self.keep_recovery)

    # ------------------------------------------------------------ the window
    def build(self, parent):
        k = self.k
        self.frame = tk.Frame(parent, bg=k.LINE)
        self.strip = tk.Frame(self.frame, bg=k.PANEL)
        self.strip.pack(fill='x')
        self.body = tk.Frame(self.frame, bg=k.LINE)
        self.body.pack(fill='both', expand=True, pady=(1, 0))
        self.build_side()
        self.hbar = ttk.Scrollbar(self.body, orient='horizontal', command=lambda *a: self.scrolled('x', *a))
        self.vbar = ttk.Scrollbar(self.body, orient='vertical', command=lambda *a: self.scrolled('y', *a))
        self.canvas = c = tk.Canvas(self.body, bg=k.CANVAS, highlightthickness=0)
        self.vbar.pack(side='right', fill='y')
        self.hbar.pack(side='bottom', fill='x')
        c.pack(side='left', fill='both', expand=True)
        c.bind('<Configure>', lambda e: self.resized())
        c.bind('<MouseWheel>', lambda e: self.wheel(e, 1 if e.delta > 0 else -1))
        c.bind('<Button-4>', lambda e: self.wheel(e, 1))
        c.bind('<Button-5>', lambda e: self.wheel(e, -1))
        c.bind('<ButtonPress-1>', self.on_press)
        c.bind('<B1-Motion>', self.on_drag)
        c.bind('<ButtonRelease-1>', self.on_release)
        c.bind('<Double-Button-1>', self.on_double)
        c.bind('<Motion>', self.on_motion)
        c.bind('<ButtonPress-2>', self.pan_start)
        c.bind('<B2-Motion>', self.pan_move)
        c.bind('<ButtonRelease-2>', lambda e: self.pan_end())
        c.bind('<ButtonPress-3>', self.on_right)
        self.show_pane('Pages')

    def ribbon(self, add_tab, group, rbtn):
        """The document tabs of the ribbon."""
        k = self.k
        t = add_tab('Home')
        g = group(t, 'File')
        rbtn(g, 'open', 'Open', self.app.open_pdf_dialog, True)
        rbtn(g, 'save', 'Save', self.save)
        rbtn(g, 'saveas', 'Save As', self.save_as)
        rbtn(g, 'print', 'Print', self.print)
        g = group(t, 'Tools')
        self.buttons = {'hand': rbtn(g, 'explore', 'Hand', lambda: self.set_mode('hand')),
                        'select': rbtn(g, 'select', 'Select', lambda: self.set_mode('select'))}
        rbtn(g, 'find', 'Find', self.focus_find)
        g = group(t, 'View')
        rbtn(g, 'zoom_in', 'Zoom In', lambda: self.zoom_step(1))
        rbtn(g, 'zoom_out', 'Zoom Out', lambda: self.zoom_step(-1))
        rbtn(g, 'full', 'Fit Page', lambda: self.set_fit('page'))
        rbtn(g, 'width', 'Fit Width', lambda: self.set_fit('width'))
        rbtn(g, 'actual', 'Actual Size', lambda: self.set_zoom(1.0))
        box = tk.Frame(g, bg=k.PANEL)
        box.pack(side='left', padx=10)
        row = tk.Frame(box, bg=k.PANEL)
        row.pack()
        self.page_box = tk.Entry(row, width=5, justify='center', font=(k.FONT, 10), relief='solid', bd=1)
        self.page_box.pack(side='left', ipady=2)
        self.page_box.bind('<Return>', lambda e: (self.go_typed(), 'break')[1])
        self.page_of = tk.Label(row, text='of 0', bg=k.PANEL, fg=k.TEXT, font=(k.FONT, 10), width=8, anchor='w')
        self.page_of.pack(side='left', padx=(6, 0))
        tk.Label(box, text='Page', bg=k.PANEL, fg=k.TEXT, font=(k.FONT, 9)).pack(pady=(6, 0))

        t = add_tab('Comment')
        g = group(t, 'Text')
        for kind, label in (('highlight', 'Highlight'), ('underline', 'Underline'), ('strike', 'Strikeout')):
            self.buttons[kind] = rbtn(g, kind, label, lambda m=kind: self.text_tool(m))
        g = group(t, 'Write')
        for kind, icon, label in (('note', 'note', 'Note'), ('text', 'textbox', 'Text Box')):
            self.buttons[kind] = rbtn(g, icon, label, lambda m=kind: self.set_mode(m))
        g = group(t, 'Draw')
        for kind, icon, label in (('pen', 'create', 'Pen'), ('line', 'line', 'Line'), ('arrow', 'arrow', 'Arrow'), ('rect', 'rect', 'Rectangle'),
                                  ('ellipse', 'ellipse', 'Ellipse')):
            self.buttons[kind] = rbtn(g, icon, label, lambda m=kind: self.set_mode(m))
        rbtn(g, 'cloud', 'More Shapes', self.shapes_menu)
        g = group(t, 'Add')
        rbtn(g, 'stamp', 'Stamp', self.stamp_menu)
        rbtn(g, 'sign', 'Signature', self.sign_menu)
        rbtn(g, 'picture', 'Picture', self.add_picture)
        g = group(t, 'Style')
        colors = tk.Frame(g, bg=k.PANEL)
        colors.pack(side='left', padx=(6, 2), pady=6)
        self.swatches = {}
        for i, c in enumerate(COLORS):
            b = tk.Frame(colors, bg=c, width=20, height=20, cursor='hand2', highlightthickness=2, highlightbackground=k.PANEL)
            b.grid(row=i // 4, column=i % 4, padx=1, pady=1)
            b.bind('<Button-1>', lambda e, v=c: self.set_color(v))
            self.swatches[c] = b
        more = tk.Frame(g, bg=k.PANEL)
        more.pack(side='left', padx=(2, 4))
        k.make_button(more, 'More…', self.more_colors, padx=8, pady=3).pack(fill='x')
        size = tk.Frame(more, bg=k.PANEL)
        size.pack(pady=(5, 0))
        self.size_label = tk.Label(size, text='Width', bg=k.PANEL, fg=k.TEXT, font=(k.FONT, 9), width=5, anchor='w')
        self.size_label.pack(side='left')
        self.size_box = ttk.Combobox(size, width=4, font=(k.FONT, 9))
        self.size_box.pack(side='left')
        self.size_box.bind('<<ComboboxSelected>>', lambda e: self.set_size())
        self.size_box.bind('<Return>', lambda e: (self.set_size(), 'break')[1])
        g = group(t, 'Edit')
        rbtn(g, 'undo', 'Undo', self.undo)
        rbtn(g, 'redo', 'Redo', lambda: self.undo(False))
        rbtn(g, 'trash', 'Delete', self.delete)

        t = add_tab('Pages')
        g = group(t, 'Selected pages')
        rbtn(g, 'rot_left', 'Rotate Left', lambda: self.turn(-90))
        rbtn(g, 'rot_right', 'Rotate Right', lambda: self.turn(90))
        rbtn(g, 'trash', 'Delete Pages', self.delete_pages)
        rbtn(g, 'extract', 'Extract', self.extract)
        g = group(t, 'Add')
        rbtn(g, 'insert', 'Insert File', self.insert_file)
        rbtn(g, 'blank', 'Blank Page', self.insert_blank)
        g = group(t, 'Whole files')
        rbtn(g, 'combine', 'Combine', self.combine)
        rbtn(g, 'split', 'Split', self.split)
        g = group(t, 'Export')
        rbtn(g, 'picture', 'As Images', self.export_images)
        rbtn(g, 'text', 'As Text', self.export_text)
        self.forms_ribbon(add_tab, group, rbtn)
        self.more_ribbon(add_tab, group, rbtn)
        self.set_mode(self.last_tool())

    def menu(self):
        """The menu bar while documents are showing."""
        menu = tk.Menu(self.root)

        def add(title, *items):
            m = tk.Menu(menu, tearoff=0)
            for item in items:
                if item is None:
                    m.add_separator()
                elif item == 'recent':
                    self.recent = tk.Menu(m, tearoff=0, postcommand=lambda: app.fill_recent(self.recent))
                    m.add_cascade(label='Recent', menu=self.recent)
                else:
                    m.add_command(label=item[0], accelerator=item[1], command=item[2])
            menu.add_cascade(label=title, menu=m)
        app = self.app
        add('File', ('New blank document…', 'Ctrl+N', self.new_document), ('Open…', 'Ctrl+O', app.open_pdf_dialog), 'recent', None, ('Save', 'Ctrl+S', self.save), ('Save as…', 'Ctrl+Shift+S', self.save_as),
            ('Print…', 'Ctrl+P', self.print), None, ('Combine files…', '', self.combine),
            ('Show in its folder', '', lambda: self.tab and app.reveal(self.tab.d.path)), ('Document details…', 'Ctrl+D', self.details), None,
            ('Open as a map', '', self.to_map), ('Close tab', 'Ctrl+W', self.close_tab), ('Exit', '', app.close_app))
        add('Edit', ('Undo', 'Ctrl+Z', self.undo), ('Redo', 'Ctrl+Y', lambda: self.undo(False)), None, ('Copy', 'Ctrl+C', self.copy), ('Replace words everywhere…', 'Ctrl+H', self.replace_all),
            ('Select all text', 'Ctrl+A', self.select_all), ('Delete', 'Del', self.delete), None, ('Find…', 'Ctrl+F', self.focus_find))
        add('View', ('Fit page', 'Ctrl+0', lambda: self.set_fit('page')), ('Actual size', 'Ctrl+1', lambda: self.set_zoom(1.0)),
            ('Fit width', 'Ctrl+2', lambda: self.set_fit('width')), None, ('Side panel', 'F4', self.toggle_side), ('Night colours', '', self.toggle_night), ('Full screen', 'F11', self.full_screen))
        add('Setup', ('Make GlyphPDF the default PDF program…', '', app.make_default), ('Preferences…', '', app.preferences))
        add('Help', ('How to use', 'F1', self.help), ('Licences', '', app.show_licences),
            ('Check for updates', '', lambda: app.check_updates(silent=False)), None, ('Guide on the website', '', lambda: webbrowser.open(self.k.GUIDE)),
            ('What is new', '', lambda: webbrowser.open(self.k.NEWS)), (self.k.MAKER, '', lambda: webbrowser.open(self.k.SITE)), ('About', '', app.show_about))
        return menu

    def keys(self):
        """{key: action} while documents are showing."""
        return {'<Control-n>': self.new_document, '<Control-s>': self.save, '<Control-Shift-S>': self.save_as, '<Control-p>': self.print, '<Control-f>': self.focus_find, '<Control-h>': self.replace_all,
                '<Control-w>': self.close_tab, '<Control-d>': self.details, '<Control-Tab>': self.next_tab, '<Control-Shift-Tab>': lambda: self.next_tab(-1),
                '<Control-Key-0>': lambda: self.set_fit('page'), '<Control-Key-1>': lambda: self.set_zoom(1.0),
                '<Control-Key-2>': lambda: self.set_fit('width'), '<Control-plus>': lambda: self.zoom_step(1), '<Control-equal>': lambda: self.zoom_step(1),
                '<Control-minus>': lambda: self.zoom_step(-1), '<F3>': self.find_next, '<Shift-F3>': lambda: self.find_next(-1), '<F4>': self.toggle_side,
                '<F11>': self.full_screen, '<F1>': self.help, '<Escape>': self.escape}

    def plain_keys(self):
        """Keys that belong to a text box when one has the keyboard."""
        return {'<Control-z>': self.undo, '<Control-y>': lambda: self.undo(False), '<Control-c>': self.copy, '<Control-a>': self.select_all,
                '<Delete>': self.delete, '<Return>': self.finish_route, '<Prior>': lambda: self.key_scroll(0, -2), '<Next>': lambda: self.key_scroll(0, 2),
                '<KeyPress-space>': lambda: self.key_scroll(0, 2), '<Up>': lambda: self.nudge(0, -1) or self.key_scroll(0, -1), '<Down>': lambda: self.nudge(0, 1) or self.key_scroll(0, 1),
                '<Left>': lambda: self.nudge(-1, 0) or self.key_scroll(-1, 0), '<Right>': lambda: self.nudge(1, 0) or self.key_scroll(1, 0), '<Home>': lambda: self.go_page(0),
                '<End>': lambda: self.go_page(10 ** 9)}

    def full_screen(self):
        self.root.attributes('-fullscreen', not self.root.attributes('-fullscreen'))

    def status(self, text=None):
        if text is None:
            text = 'Open a PDF to start.' if not self.tab else \
                'This PDF is protected by its author: it can be read, not changed.' if self.tab.d.locked else \
                HINTS['place'] if self.pending else self.status_hint() or HINTS.get(self.mode, '')
        self.app.status.config(text=text)

    # ------------------------------------------------------------ layout
    def scale(self):
        return self.tab.zoom * 96 / 72

    def refit(self):
        t = self.tab
        if not t or not t.d.pages:
            return
        w, h = max(50, self.canvas.winfo_width()), max(50, self.canvas.winfo_height())
        if t.fit:
            pw, ph = t.d.size(t.d.pages[self.current()])
            z = (w - 2 * MARGIN) / (pw if t.fit == 'page' else max(t.d.size(p)[0] for p in t.d.pages[:400])) * 72 / 96
            if t.fit == 'page':
                z = min(z, (h - 2 * GAP) / ph * 72 / 96)
            t.zoom = max(MIN_ZOOM, min(MAX_ZOOM, z))
        self.arrange()

    def arrange(self):
        """Work out where every page sits at this zoom."""
        t, s, y = self.tab, self.scale(), GAP
        sizes = [t.d.size(p) for p in t.d.pages]
        across = max(max((w for w, _ in sizes), default=1) * s + 2 * MARGIN, self.canvas.winfo_width())
        self.layout = []
        for w, h in sizes:
            self.layout.append((round((across - w * s) / 2), y, w * s, h * s))
            y += round(h * s) + GAP
        self.total = (across, y)
        self.clamp()

    def clamp(self):
        t, w, h = self.tab, self.canvas.winfo_width(), self.canvas.winfo_height()
        t.x = max(0, min(t.x, self.total[0] - w))
        t.y = max(0, min(t.y, self.total[1] - h))
        self.hbar.set(t.x / self.total[0], min(1, (t.x + w) / self.total[0]))
        self.vbar.set(t.y / self.total[1], min(1, (t.y + h) / self.total[1]))

    def _near(self, y):
        """Position of the last page that starts at or above a layout height."""
        lo, hi = 0, len(self.layout) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if self.layout[mid][1] <= y else (lo, mid - 1)
        return lo

    def current(self, tab=None):
        """Position of the page being read: the one a third of the way down the window."""
        tab = tab or self.tab
        if tab is self.tab and self.layout and len(self.layout) == len(tab.d.pages):
            tab.last = self._near(tab.y + self.canvas.winfo_height() / 3)
        return max(0, min(tab.last, len(tab.d.pages) - 1))

    def on_screen(self):
        """Positions of the pages that show."""
        end = self.tab.y + self.canvas.winfo_height()
        out = []
        for i in range(self._near(self.tab.y), len(self.layout)):
            if self.layout[i][1] > end:
                break
            out.append(i)
        return out

    def resized(self):
        size = self.canvas.winfo_width(), self.canvas.winfo_height()
        was, self.size = self.size, size
        if self.tab and size != was:
            here, top, keep = self.current(), self.tab.y <= GAP, self.anchor()
            self.refit()
            if min(was) < 100:              # the window had not been laid out yet: nothing was being read
                self.tab.y = self.layout[here][1] - GAP if here else 0
                self.clamp()
            elif top:
                self.tab.y = 0
            else:
                self.restore(keep)
            self.place_editor()
        self.refresh()

    def anchor(self, x=None, y=None):
        """(page position, x, y in points, screen x, screen y) of a screen spot, to come back to after zooming."""
        if not self.layout or len(self.layout) != len(self.tab.d.pages):
            return None
        sx = self.canvas.winfo_width() / 2 if x is None else x
        sy = self.canvas.winfo_height() / 3 if y is None else y
        i = self._near(self.tab.y + sy)
        return i, (self.tab.x + sx - self.layout[i][0]) / self.drawn_scale, (self.tab.y + sy - self.layout[i][1]) / self.drawn_scale, sx, sy

    def restore(self, keep):
        if keep and keep[0] < len(self.layout):
            i, px, py, sx, sy = keep
            self.tab.x = self.layout[i][0] + px * self.scale() - sx
            self.tab.y = self.layout[i][1] + py * self.scale() - sy
            self.clamp()

    # ---- between the screen and a page. Page coordinates are those of the page before this session's turning
    def turn_point(self, page, x, y, back=False):
        """Page coordinates -> as the page is turned now (or back)."""
        w, h = self.tab.d.base_size(page)
        if back:
            return {0: (x, y), 90: (y, h - x), 180: (w - x, h - y), 270: (w - y, x)}[page.turn]
        return {0: (x, y), 90: (h - y, x), 180: (w - x, h - y), 270: (y, w - x)}[page.turn]

    def to_screen(self, i, x, y):
        u, v = self.turn_point(self.tab.d.pages[i], x, y)
        return self.layout[i][0] + u * self.scale() - self.tab.x, self.layout[i][1] + v * self.scale() - self.tab.y

    def box_on_screen(self, i, r):
        a, b = self.to_screen(i, r[0], r[1]), self.to_screen(i, r[2], r[3])
        return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])

    def from_screen(self, sx, sy, i=None):
        """(page position, x, y) under a screen spot; the position is None off the pages, unless it was given."""
        given = i is not None
        i = i if given else self._near(self.tab.y + sy)
        x0, y0, w, h = self.layout[i]
        u, v = self.tab.x + sx - x0, self.tab.y + sy - y0
        if not given and not (0 <= u <= w and 0 <= v <= h):
            return None, 0, 0
        return (i,) + self.turn_point(self.tab.d.pages[i], u / self.scale(), v / self.scale(), True)

    def upright(self, page, u, v, w, h):
        """A w x h box that looks upright at (u, v) on the page as it is turned, in page coordinates."""
        full = self.tab.d.size(page)
        u, v = max(0, min(u, full[0] - w)), max(0, min(v, full[1] - h))
        a, b = self.turn_point(page, u, v, True), self.turn_point(page, u + w, v + h, True)
        return [min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])]

    # ------------------------------------------------------------ drawing
    def refresh(self):
        """Show the pages on screen: at once from what is already drawn, and properly as soon as there is time."""
        c, t = self.canvas, self.tab
        c.delete('page', 'paper', 'over', 'empty')
        if not t:
            self.page_of.config(text='of 0')
            self.page_box.delete(0, 'end')
            return
        self.drawn_scale = self.scale()
        self.photos, self.jobs = {}, []
        seen = self.on_screen()
        for i in seen:
            x, y, w, h = self.layout[i]
            c.create_rectangle(x - t.x - 1, y - t.y - 1, x - t.x + w + 1, y - t.y + h + 1, fill='#101010' if self.night else 'white', outline='#b9bfc6', tags='paper')
            self.paint(i)
        for i in (seen[-1] + 1, seen[0] - 1) if seen else ():           # the neighbours, ready for the next scroll
            if 0 <= i < len(self.layout) and self.layout[i][2] * self.layout[i][3] <= WHOLE and self.wanted(i)[0] not in t.cache:
                self.jobs.append(i)
        self.overlay()
        here = self.current()
        self.app.zoom_label.config(text='%d%%' % round(t.zoom * 100))
        self.page_of.config(text='of %d' % len(t.d.pages))
        if self.root.focus_get() is not self.page_box:
            self.page_box.delete(0, 'end')
            self.page_box.insert(0, str(here + 1))
        if self.jobs and self.job is None:
            self.job = self.root.after(1, self.work)
        self.reading(here)

    def wanted(self, i):
        """(key, box in the turned page, scale) of the picture a page needs now."""
        t, page, s = self.tab, self.tab.d.pages[i], self.scale()
        x, y, w, h = self.layout[i]
        box = (0, 0, w / s, h / s)
        if w * h > WHOLE:           # only the part in view, with room to scroll; snapped so small moves reuse it
            step = 256
            a, b = max(0, math.floor((t.x - x) / step - 0.5) * step), max(0, math.floor((t.y - y) / step - 0.5) * step)
            c, d = a + (math.ceil(self.canvas.winfo_width() / step) + 2) * step, b + (math.ceil(self.canvas.winfo_height() / step) + 2) * step
            box = (min(a, w - step) / s, min(b, h - step) / s, min(w, c) / s, min(h, d) / s)
        return (page.uid, page.turn, round(s, 5), tuple(round(v, 2) for v in box)), box, s

    def paint(self, i):
        """Put the page's picture on the canvas: the right one, or the nearest thing to hand while it is made."""
        t = self.tab
        key, box, s = self.wanted(i)
        found = t.cache.get(key)
        if found is not None:
            t.cache.move_to_end(key)
            if key not in self.ready:
                while len(self.ready) > 8:
                    self.ready.pop(next(iter(self.ready)))
                self.ready[key] = ImageTk.PhotoImage(self.for_screen(self.dressed(i, found, box, s)))
            self.put(i, self.ready[key], box[0] * s, box[1] * s)
            return
        self.jobs.append(i)
        old = next((v for v in reversed(t.cache) if v[:2] == key[:2]), None)
        if old:
            a, img = old[3], t.cache[old]
            size = max(1, round((a[2] - a[0]) * s)), max(1, round((a[3] - a[1]) * s))
            if size[0] * size[1] < 9e6:
                self.put(i, ImageTk.PhotoImage(self.for_screen(img.resize(size, Image.Resampling.BILINEAR))), a[0] * s, a[1] * s)

    def put(self, i, photo, dx, dy):
        self.canvas.delete('p%d' % i)
        self.photos[i] = photo
        self.canvas.create_image(round(self.layout[i][0] - self.tab.x + dx), round(self.layout[i][1] - self.tab.y + dy), image=photo,
                                 anchor='nw', tags=('page', 'p%d' % i))

    def dressed(self, i, img, box, s):
        """The bare page picture with this session's comments and form entries on it."""
        t, page = self.tab, self.tab.d.pages[i]
        marks = t.d.on_page(page)
        filled = [w for w in t.d.widgets(page) if 'design' in w or w['name'] in t.d.fields]
        if not marks and not filled:
            return img
        a, b = self.turn_point(page, box[0], box[1], True), self.turn_point(page, box[2], box[3], True)
        img = img.transpose(BACK[page.turn]) if page.turn else img.copy()       # drawn in the page's own frame, then turned
        annots.draw(img, self.filled_marks(t, filled) + marks, s, (min(a[0], b[0]), min(a[1], b[1])))
        return img.transpose(ON[page.turn]) if page.turn else img

    @staticmethod
    def filled_marks(t, widgets):
        """Fields made here, and form entries not saved yet, as things to draw over the page."""
        out = []
        for w in widgets:
            x0, y0, x1, y1 = w['rect']
            value = t.d.value(w)
            if 'design' not in w:
                out.append(annots.new('rect', color='#f4f8ff', width=0.1, fill='#f4f8ff', box=[x0 + 1, y0 + 1, x1 - 1, y1 - 1]))
            elif w['border']:
                out.append(annots.new('ellipse' if w['kind'] == 'radio' else 'rect', color='#495057', width=0.8, box=[x0 + 0.4, y0 + 0.4, x1 - 0.4, y1 - 0.4]))
            if w['kind'] in ('check', 'radio'):
                if value == w['on']:
                    a, b = x1 - x0, y1 - y0
                    if w['kind'] == 'radio':
                        out.append(annots.new('ellipse', color='#212529', fill='#212529', width=0.5, box=[x0 + a * 0.28, y0 + b * 0.28, x1 - a * 0.28, y1 - b * 0.28]))
                        continue
                    out.append(annots.new('pen', color='#212529', width=max(1, min(a, b) * 0.13), strokes=[
                        [[x0 + a * 0.22, y0 + b * 0.52], [x0 + a * 0.42, y0 + b * 0.74], [x0 + a * 0.78, y0 + b * 0.26]]]))
            elif value:
                wide, high, f = annots.frame({'box': w['rect'], 'turn': w['turn']})     # the field as it is read, whichever way the page lies
                size = formfields.text_size(w)
                text = '•' * len(value) if w['secret'] else dict(w['options']).get(value, value)
                if w['lines']:
                    left, top, right, low = 0, 0, wide, high
                else:
                    text = text.replace('\n', ' ')
                    while annots.text_width(text, size) > wide - 4 and len(text) > 1:
                        text = text[:-1]
                    spare = wide - annots.text_width(text, size) - 2 * annots.PAD
                    left = max(0, spare * w['align'] / 2)
                    top = (high - size * annots.LEAD) / 2 - annots.PAD
                    right, low = left + wide + 200, top + size * 1.2 + 6
                (ax, ay), (bx, by) = ((f[0] * u + f[2] * v + f[4], f[1] * u + f[3] * v + f[5]) for u, v in ((left, top), (right, low)))
                out.append(annots.new('text', color='#212529', text=text, size=size, turn=w['turn'], box=[min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)]))
        return out

    def work(self):
        """Draw one waiting page, then come back for the next: the window never stalls."""
        self.job = None
        t = self.tab
        if not t or self.closed:
            return
        while self.jobs:
            i = self.jobs.pop(0)
            if i >= len(self.layout):
                continue
            key, box, s = self.wanted(i)
            if key not in t.cache:
                try:
                    t.cache[key] = self.render(t, t.d.pages[i], s, box)
                except Exception:
                    t.cache[key] = Image.new('RGB', (max(1, round((box[2] - box[0]) * s)), max(1, round((box[3] - box[1]) * s))), '#f3f4f6')
                    self.status('Page %d is damaged and cannot be drawn.' % (i + 1))
                while len(t.cache) > 4 and sum(m.width * m.height for m in t.cache.values()) > 9 * WHOLE:
                    t.cache.popitem(last=False)
            if i in self.on_screen():
                self.paint(i)
                self.canvas.tag_raise('over')
                self.canvas.tag_raise('editor')
            break
        if self.jobs:
            self.job = self.root.after(1, self.work)

    @staticmethod
    def render(tab, page, s, box):
        """Draw part of a page as it is turned now. `box` is in turned page coordinates."""
        tab.d.sync_hidden(page)
        w, h = tab.d.base_size(page)
        x0, y0, x1, y1 = box
        own = {0: box, 90: (y0, h - x1, y1, h - x0), 180: (w - x1, h - y1, w - x0, h - y0), 270: (w - y1, x0, w - y0, x1)}[page.turn]
        img = tab.d.doc(page).render(page.index, s, own)
        return img.transpose(ON[page.turn]) if page.turn else img

    def overlay(self):
        """Everything drawn on top: selected text, search hits, the selected comment, what is being drawn."""
        c, t = self.canvas, self.tab
        c.delete('over')
        if not t:
            return
        seen, self.tints = set(self.on_screen()), []
        for n, (uid, rects) in enumerate(t.hits):
            i = t.d.place(uid)
            if i in seen:
                for r in rects:
                    self.tint(self.box_on_screen(i, r), (255, 140, 0, 130) if n == t.at else (255, 214, 0, 105))
        for i, rects in self.text_rects().items():
            if i in seen:
                for r in rects:
                    self.tint(self.box_on_screen(i, r), (30, 120, 230, 85))
        m, i = self.mark()
        if m and i in seen:
            x0, y0, x1, y1 = self.box_on_screen(i, m['rect'] if 'rect' in m else annots.bounds(m))
            c.create_rectangle(x0 - 3, y0 - 3, x1 + 3, y1 + 3, outline=self.k.ACCENT, dash=(4, 3), tags='over')
            for x, y in self.handles(m, i):
                c.create_rectangle(x - 4, y - 4, x + 4, y + 4, fill='white', outline=self.k.ACCENT, tags='over')
        self.tool_overlay(seen)
        if self.draft:
            self.draw_draft()

    def tint(self, box, color):
        """A see-through patch, so the words under it stay readable."""
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        x0, y0, x1, y1 = max(0, round(box[0])), max(0, round(box[1])), min(w, round(box[2])), min(h, round(box[3]))
        if x1 > x0 and y1 > y0:
            self.tints.append(ImageTk.PhotoImage(Image.new('RGBA', (x1 - x0, y1 - y0), color)))
            self.canvas.create_image(x0, y0, image=self.tints[-1], anchor='nw', tags='over')

    def changed(self, pages=False):
        """After an edit: redraw, and show the unsaved dot."""
        self.ready = {}
        for i in self.on_screen() if not pages else ():
            self.forget_thumb(self.tab.d.pages[i])
        if pages:
            self.refit()
            self.tab.hits, self.tab.at, self.tab.text = [], -1, None
        self.refresh()
        self.draw_thumbs()
        self.show_dirty()
        if self.pane == 'Comments':
            self.fill_comments()

    # ------------------------------------------------------------ moving around
    def scrolled(self, axis, what, amount, unit=None):
        if not self.tab:
            return
        down = axis == 'y'
        size = self.canvas.winfo_height() if down else self.canvas.winfo_width()
        now = float(amount) * self.total[1 if down else 0] if what == 'moveto' else \
            (self.tab.y if down else self.tab.x) + int(amount) * (size * 0.9 if unit == 'pages' else 60)
        if down:
            self.tab.y = now
        else:
            self.tab.x = now
        self.moved()

    def moved(self):
        self.clamp()
        self.refresh()
        self.place_editor()

    def scroll(self, dx, dy):
        if self.tab:
            self.tab.x += dx
            self.tab.y += dy
            self.moved()

    def wheel(self, e, way):
        if self.tab:
            if e.state & 4:
                self.set_zoom(self.tab.zoom * (1.15 if way > 0 else 1 / 1.15), e.x, e.y)
            elif e.state & 1:
                self.scroll(-way * 90, 0)
            else:
                self.scroll(0, -way * 90)
        return 'break'

    def set_zoom(self, zoom, x=None, y=None):
        if self.tab:
            self.stop_editor()
            keep = self.anchor(x, y)
            self.tab.fit, self.tab.zoom = None, max(MIN_ZOOM, min(MAX_ZOOM, zoom))
            self.arrange()
            self.restore(keep)
            self.refresh()

    def zoom_step(self, way):
        if self.tab:
            z = self.tab.zoom
            self.set_zoom(next((s for s in STEPS if s > z * 1.02), MAX_ZOOM) if way > 0 else next((s for s in reversed(STEPS) if s < z * 0.98), MIN_ZOOM))

    def set_fit(self, fit):
        if self.tab:
            self.stop_editor()
            i = self.current()
            self.tab.fit = fit
            self.refit()
            self.go_page(i)

    def go_page(self, i, x=None, y=None):
        """Bring a page to the top of the window, or a spot on it into comfortable view."""
        if not self.tab or not self.layout:
            return
        i = max(0, min(i, len(self.layout) - 1))
        if y is None:
            self.tab.y = self.layout[i][1] - GAP
        else:
            sx, sy = self.to_screen(i, x, y)
            w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
            if not 40 < sy < h - 60:
                self.tab.y += sy - h / 3
            if not 20 < sx < w - 20:
                self.tab.x += sx - w / 3
        self.moved()

    def go_typed(self):
        try:
            self.go_page(int(self.page_box.get()) - 1)
        except ValueError:
            pass
        self.canvas.focus_set()

    def key_scroll(self, dx, dy):
        self.scroll(dx * 60, dy * 60 if abs(dy) < 2 else self.canvas.winfo_height() * 0.45 * dy)

    def pan_start(self, e):
        if self.tab:
            self.pan = (e.x, e.y, self.tab.x, self.tab.y)
            self.canvas.config(cursor='fleur')

    def pan_move(self, e):
        if self.tab and self.pan:
            self.tab.x, self.tab.y = self.pan[2] - (e.x - self.pan[0]), self.pan[3] - (e.y - self.pan[1])
            self.moved()

    def pan_end(self):
        self.pan = None
        self.show_cursor()

    # ------------------------------------------------------------ tools
    PASSING = ('calibrate', 'redact', 'snap')       # done once and left: never the tool to come back to

    def set_mode(self, mode, passing=False):
        """Pick up a tool. It is the one to come back to next time, unless it is only needed in `passing`."""
        self.stop_editor()
        if not passing and mode not in self.PASSING:
            self.app.settings['doc_tool'] = mode
        self.route = self.at_mouse = None
        if mode != self.mode:
            self.radio_name = self.over = None
            if self.tab:
                self.tab.item = self.tab.field = None
        self.mode, self.pending, self.draft = mode, None, None
        for name, b in self.buttons.items():
            b.config(bg=self.k.BTN_ON if name == mode else self.k.PANEL)
        if mode not in ('select', 'hand') and self.tab:
            self.tab.selected = None
        self.show_cursor()
        self.show_style()
        if self.tab:
            self.status()
            self.overlay()

    def last_tool(self):
        """The tool that was in hand last, also when that was before GlyphPDF was closed."""
        tool = self.app.settings.get('doc_tool')
        known = tool in self.buttons or tool in ('cloud', 'callout', 'polyline', 'polygon')
        if not known or tool in self.PASSING or (self.tab and self.tab.d.locked and tool != 'hand'):
            return 'select'
        return tool

    def recall_style(self):
        """Colours and sizes as they were left."""
        kept = self.app.settings.get('doc_style')
        if not isinstance(kept, dict):
            return
        color = lambda c: isinstance(c, str) and re.fullmatch('#[0-9a-fA-F]{6}', c)
        self.color.update({k: c for k, c in (kept.get('color') or {}).items() if k in self.color and color(c)} if isinstance(kept.get('color'), dict) else {})
        self.ink = kept['ink'] if color(kept.get('ink')) else self.ink
        size = lambda name, low, high, now: kept[name] if isinstance(kept.get(name), (int, float)) and low <= kept[name] <= high else now
        self.pen_width, self.text_size = size('pen', 0.25, 40, self.pen_width), size('text', 4, 200, self.text_size)

    def keep_style(self):
        self.app.settings['doc_style'] = {'color': dict(self.color), 'ink': self.ink, 'pen': self.pen_width, 'text': self.text_size}

    def show_cursor(self):
        self.canvas.config(cursor='crosshair' if self.pending else {'hand': 'fleur', 'select': 'arrow', 'content': 'arrow', 'fields': 'arrow', 'newtext': 'xterm', 'highlight': 'xterm', 'underline': 'xterm',
                                                                   'strike': 'xterm'}.get(self.mode, 'crosshair'))

    def may_change(self):
        if self.tab and self.tab.d.locked:
            messagebox.showinfo(self.k.APP, 'This PDF is protected by its author, so it can be read but not changed.', parent=self.root)
        return bool(self.tab) and not self.tab.d.locked

    def text_tool(self, kind):
        """Mark up the text that is selected now, or switch to marking text as it is dragged over."""
        if self.tab and self.tab.text:
            self.mark_text(kind)
        else:
            self.set_mode(kind)

    def mark_text(self, kind):
        if not self.may_change():
            return
        found = {i: r for i, r in self.text_rects().items() if r}
        if not found:
            return
        words = {i: self.words(i)[:300] for i in found}
        self.tab.d.checkpoint()
        for i, rects in found.items():
            self.tab.d.on_page(self.tab.d.pages[i]).append(annots.new(
                kind, self.author(), color=self.color.get(kind, self.ink), rects=[[round(v, 2) for v in r] for r in rects], quote=words[i]))
        self.tab.text = None
        self.changed()

    def author(self):
        name = self.app.settings.get('author')
        if not name:
            try:
                name = getpass.getuser()
            except Exception:
                name = ''
        return name

    # ---- colour and width belong to the tool, or to the comment that is selected
    def style_of(self):
        m, _ = self.mark()
        return m if m and 'rect' not in m else None

    def show_style(self):
        m = self.style_of()
        kind = m['kind'] if m else self.mode
        now = m['color'] if m else self.color.get(kind, self.ink)
        for c, b in self.swatches.items():
            b.config(highlightbackground=self.k.TEXT if c == now else self.k.PANEL)
        written = kind == 'text'
        self.size_label.config(text='Size' if written else 'Width')
        self.size_box.config(values=('8', '9', '10', '11', '12', '14', '16', '18', '24', '36', '48') if written else ('0.5', '1', '1.5', '2', '3', '5', '8'))
        self.size_box.set('%g' % ((m or {'size': self.text_size})['size'] if written else m['width'] if m else self.pen_width))

    def set_color(self, color):
        if self.style_of():
            self.tab.d.checkpoint()
            self.style_of()['color'] = color
            self.changed()
        elif self.mode in self.color:
            self.color[self.mode] = color
        else:
            self.ink = color
        self.keep_style()
        self.show_style()

    def more_colors(self):
        color = colorchooser.askcolor(parent=self.root)[1]
        if color:
            self.set_color(color)

    def set_size(self):
        try:
            v = float(self.size_box.get())
        except ValueError:
            self.show_style()
            return
        m = self.style_of()
        written = (m['kind'] if m else self.mode) == 'text'
        v = max(4, min(200, v)) if written else max(0.25, min(40, v))
        if m:
            self.tab.d.checkpoint()
            m['size' if written else 'width'] = v
            if written:
                annots.fit_text(m)
            self.changed()
        elif written:
            self.text_size = v
        else:
            self.pen_width = v
        self.keep_style()
        self.show_style()
        self.canvas.focus_set()

    # ---- the selected comment
    def mark(self):
        """(the selected comment, its page's position). One made in another program comes back as its description."""
        t = self.tab
        i = t.d.place(t.selected[0]) if t and t.selected else None
        if i is None:
            return None, None
        uid, what = t.selected
        return (what if isinstance(what, dict) else next((m for m in t.d.marks.get(uid, []) if m['id'] == what), None)), i

    def handles(self, m, i):
        """Screen spots to drag for reshaping: the corner of a box, the ends of a line."""
        if 'box' in m:
            return [self.to_screen(i, m['box'][2], m['box'][3])]
        if m.get('kind') in ('line', 'arrow', 'polyline', 'polygon') and 'pts' in m:
            return [self.to_screen(i, *p) for p in m['pts']]
        return []

    def delete(self):
        if self.tab and self.tool_delete():
            return
        m, i = self.mark()
        if not m or not self.may_change():
            return
        d, page = self.tab.d, self.tab.d.pages[i]
        d.checkpoint()
        if 'rect' in m:
            d.gone.add((page.src, page.index, m['number']))
            self.forget_picture(page)
        else:
            d.marks[page.uid] = [v for v in d.marks[page.uid] if v['id'] != m['id']]
        self.tab.selected = None
        self.changed()

    def forget_picture(self, page):
        for key in [v for v in self.tab.cache if v[0] == page.uid]:
            del self.tab.cache[key]
        self.forget_thumb(page)

    def forget_thumb(self, page):
        for key in [v for v in self.tab.thumbs if v[0] == page.uid]:
            del self.tab.thumbs[key]

    def undo(self, back=True):
        self.stop_editor()
        t = self.tab
        if not t:
            return
        gone, order, ops = set(t.d.gone), [(p.uid, p.turn) for p in t.d.pages], {p.uid: p.ops for p in t.d.pages}
        if t.d.undo(back):
            for src, index, _ in gone ^ t.d.gone:
                for p in t.d.pages:
                    if (p.src, p.index) == (src, index):
                        self.forget_picture(p)
            for p in t.d.pages:
                if ops.get(p.uid, p.ops) != p.ops:
                    self.forget_picture(p)
                    t.text, t.hits, t.at = None, [], -1
            t.item = None
            t.thumbs.clear()
            t.picked &= {p.uid for p in t.d.pages}
            self.changed(pages=order != [(p.uid, p.turn) for p in t.d.pages])
            self.show_style()

    def escape(self):
        if self.editor:
            self.stop_editor(keep=False)
        elif self.drop_route():
            pass
        elif self.root.attributes('-fullscreen'):
            self.full_screen()
        elif self.pending or self.draft or self.mode != 'select':
            self.set_mode('select')
        elif self.tab:
            self.tab.text = self.tab.selected = None
            self.overlay()
            self.show_style()

    # ------------------------------------------------------------ mouse
    def on_press(self, e):
        self.canvas.focus_set()
        t = self.tab
        if not t:
            return
        typing = bool(self.editor and self.editor.get('fresh'))
        self.stop_editor()
        if typing:                      # this click only ends the typing; the tool is still in hand for the next one
            self.press = None
            return
        i, x, y = self.from_screen(e.x, e.y)
        self.press = (e.x, e.y, i, x, y)
        if self.mode == 'hand' and not self.pending:
            self.pan_start(e)
            return
        if i is None:
            if self.mode == 'select':
                t.selected = t.text = None
                self.overlay()
                self.show_style()
            elif self.editing():
                t.item = t.field = None
                self.overlay()
            self.press = None
            return
        if self.pending:
            self.draft = {'kind': 'box', 'page': i, 'pts': [(x, y), (x, y)]}
            return
        if self.editing():
            self.tool_press(e, i, x, y)
            return
        if self.mode == 'select' and self.press_select(e, i, x, y):
            return
        if self.mode == 'select' or self.mode in annots.TEXT_KINDS:
            letter = self.letter(i, x, y)
            t.text = None
            self.draft = {'kind': 'text', 'start': None if letter is None else (i, letter)}
            self.overlay()
            return
        if not self.may_change():
            self.press = None
        elif self.mode == 'note':
            self.press = None
            self.add_note(i, x, y)
        elif self.mode == 'pen':
            self.draft = {'kind': 'pen', 'page': i, 'pts': [(x, y)]}
        else:
            self.draft = {'kind': 'box' if self.mode == 'text' else self.mode, 'page': i, 'pts': [(x, y), (x, y)]}

    def press_select(self, e, i, x, y):
        """Select mode: a handle, a comment or a form field under the mouse. False when there is none."""
        t = self.tab
        m, at = self.mark()
        if m and 'rect' not in m and at == i and not t.d.locked:
            for n, (hx, hy) in enumerate(self.handles(m, i)):
                if abs(hx - e.x) <= 7 and abs(hy - e.y) <= 7:
                    self.draft = {'kind': 'handle', 'n': n, 'page': i, 'begun': False}
                    return True
        hit = self.hit(i, x, y)
        if hit:
            t.selected, t.text = (t.d.pages[i].uid, hit if 'rect' in hit else hit['id']), None
            if 'rect' not in hit and hit['kind'] not in annots.TEXT_KINDS and not t.d.locked:
                self.draft = {'kind': 'move', 'page': i, 'last': (x, y), 'begun': False}
        field = None if hit else self.field_at(i, x, y)
        if not hit:
            t.selected = None
        self.overlay()
        self.show_style()
        if field:
            self.press = None
            self.edit_field(i, field)
        return bool(hit or field)

    def on_drag(self, e):
        if self.mode == 'hand' and not self.pending:
            self.pan_move(e)
            return
        d, t = self.draft, self.tab
        if not d or not t or not self.press:
            return
        if d['kind'] == 'text':
            h = self.canvas.winfo_height()
            if not 0 <= e.y <= h:           # keep selecting past the edge
                self.scroll(0, e.y if e.y < 0 else e.y - h)
            i = self._near(t.y + e.y)
            letter = self.letter(*self.from_screen(e.x, e.y, i), loose=True)
            if letter is not None:
                d['start'] = d['start'] or (i, letter)
                t.text = (d['start'], (i, letter))
                self.overlay()
            return
        i = d['page']
        _, x, y = self.from_screen(e.x, e.y, i)
        w, h = t.d.base_size(t.d.pages[i])
        x, y = max(0, min(w, x)), max(0, min(h, y))
        if d['kind'] in ('move', 'handle'):
            self.reshape(d, i, x, y, math.hypot(e.x - self.press[0], e.y - self.press[1]))
            return
        if self.tool_drag(e, d, i, x, y, math.hypot(e.x - self.press[0], e.y - self.press[1])):
            return
        a = d['pts'][0]
        if d['kind'] == 'pen':
            if math.hypot(x - d['pts'][-1][0], y - d['pts'][-1][1]) * self.scale() >= 2:
                d['pts'].append((x, y))
        else:
            if e.state & 1 and d['kind'] in ('line', 'arrow'):
                ang, r = round(math.atan2(y - a[1], x - a[0]) / (math.pi / 4)) * math.pi / 4, math.hypot(x - a[0], y - a[1])
                x, y = a[0] + r * math.cos(ang), a[1] + r * math.sin(ang)
            elif e.state & 1 and d['kind'] in ('rect', 'ellipse'):
                r = max(abs(x - a[0]), abs(y - a[1]))
                x, y = a[0] + math.copysign(r, x - a[0]), a[1] + math.copysign(r, y - a[1])
            d['pts'][1] = (x, y)
        self.overlay()

    def reshape(self, d, i, x, y, far):
        """Move the selected comment, or drag one of its handles."""
        if not d['begun']:
            if far < 4:
                return
            self.tab.d.checkpoint()
            d['begun'] = True
        m, _ = self.mark()
        if d['kind'] == 'move':
            annots.move(m, x - d['last'][0], y - d['last'][1])
            d['last'] = (x, y)
        elif 'pts' in m:
            m['pts'][d['n']] = [x, y]
            self.remeasure(m, i)
        else:
            b = m['box']
            nx, ny = max(b[0] + 8, x), max(b[1] + 8, y)
            if m['kind'] in ('image', 'sign'):              # keeps its proportions
                k = max((nx - b[0]) / (b[2] - b[0]), (ny - b[1]) / (b[3] - b[1]))
                nx, ny = b[0] + (b[2] - b[0]) * k, b[1] + (b[3] - b[1]) * k
            m['box'] = [b[0], b[1], nx, ny]
            if m['kind'] == 'text':
                m['fixed'] = True
                annots.fit_text(m)
        self.ready.pop(self.wanted(i)[0], None)
        self.paint(i)
        self.overlay()

    def draw_draft(self):
        d, c = self.draft, self.canvas
        if 'pts' not in d:
            return
        flat = [v for q in d['pts'] for v in self.to_screen(d['page'], *q)]
        look = {'width': max(1, self.pen_width * self.scale()), 'tags': 'over'}
        if d['kind'] == 'pen':
            if len(flat) > 2:
                c.create_line(*flat, fill=self.ink, capstyle='round', joinstyle='round', **look)
        elif d['kind'] in ('line', 'arrow', 'callout'):
            c.create_line(*flat, fill=self.ink, arrow='last' if d['kind'] == 'arrow' else 'none', **look)
        elif d['kind'] in ('ellipse', 'rect'):
            (c.create_oval if d['kind'] == 'ellipse' else c.create_rectangle)(*flat, outline=self.ink, **look)
        else:
            c.create_rectangle(*flat, outline=self.k.ACCENT, dash=(4, 3), tags='over')

    def on_release(self, e):
        d, t, press = self.draft, self.tab, self.press
        self.draft = self.press = None
        if self.mode == 'hand' and not self.pending:
            self.pan_end()
            if press and math.hypot(e.x - press[0], e.y - press[1]) < 4:
                self.follow_link(*press[2:])
            return
        if not d or not t or not press:
            return
        still = math.hypot(e.x - press[0], e.y - press[1]) < 4
        if d['kind'] == 'text':
            if still:
                t.text = None
                self.overlay()
                if self.mode == 'select':
                    self.follow_link(*press[2:])
            elif self.mode in annots.TEXT_KINDS:
                if t.text:
                    self.mark_text(self.mode)
                else:
                    self.status('There is no text there. Scanned pages are pictures: use the pen or a rectangle.')
            return
        if d['kind'] in ('move', 'handle'):
            if d['begun']:
                self.changed()
            return
        if self.tool_release(d, still):
            return
        i, page = d['page'], t.d.pages[d['page']]
        (x0, y0), (x1, y1) = d['pts'][0], d['pts'][-1]
        box = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
        if self.pending:
            self.place(i, box, still)
        elif self.mode == 'text':
            if still:
                box = self.upright(page, *self.turn_point(page, x0, y0), 180, 20)
            self.write(i, annots.new('text', self.author(), color=self.color['text'], size=self.text_size, box=box, turn=(360 - page.turn) % 360,
                                     **({} if still else {'fixed': True})), True)
        elif still:
            self.overlay()
        else:
            mark = annots.new(d['kind'], self.author(), color=self.ink, width=self.pen_width)
            if d['kind'] == 'pen':
                mark['strokes'] = [[[round(a, 2), round(b, 2)] for a, b in d['pts']]]
            elif d['kind'] in ('line', 'arrow'):
                mark['pts'] = [[x0, y0], [x1, y1]]
            else:
                mark['box'] = box
            t.d.checkpoint()
            t.d.on_page(page).append(mark)
            self.changed()

    def on_double(self, e):
        t = self.tab
        if self.route:
            self.on_press(e)
            self.finish_route()
            return
        if t and self.mode == 'fields' and not self.pending:
            self.on_press(e)
            self.press = self.draft = None
            if t.field:
                self.field_settings()
            return
        if not t or self.mode != 'select' or self.pending:
            self.on_press(e)
            return
        i, x, y = self.from_screen(e.x, e.y)
        self.press = self.draft = None
        if i is None:
            return
        m = self.hit(i, x, y)
        if m and 'rect' not in m:
            if m['kind'] == 'text':
                self.write(i, m, False)
            elif m['kind'] not in ('stamp', 'sign', 'image'):
                self.comment_on(i, m)
            return
        a = b = self.letter(i, x, y)
        if a is not None:                  # a word
            text = self.page_text(i)
            while a > 0 and (text[a - 1].isalnum() or text[a - 1] in "'-_"):
                a -= 1
            while b + 1 < len(text) and (text[b + 1].isalnum() or text[b + 1] in "'-_"):
                b += 1
            t.text = ((i, a), (i, b))
            self.overlay()

    def on_motion(self, e):
        t = self.tab
        if not t or self.press or self.editor:
            return
        i, x, y = self.from_screen(e.x, e.y)
        if self.editing() and not self.pending:
            self.tool_motion(i, x, y)
            return
        tip, cursor = '', None
        if i is not None and self.mode in ('select', 'hand') and not self.pending:
            m, field = self.hit(i, x, y), self.field_at(i, x, y)
            link = None if m or field else self.link(i, x, y)
            if m:
                tip = '  '.join(v for v in (m.get('author') and m['author'] + ':', (m.get('text') or '').replace('\n', ' ')) if v)
                cursor = 'hand2'
            elif field:
                tip, cursor = field.get('tip') or '', 'xterm' if field['kind'] == 'text' else 'hand2'
            elif link:
                tip, cursor = link[1] if link[0] == 'web' else 'Go to page %d' % (link[1] + 1), 'hand2'
            elif self.mode == 'select' and self.letter(i, x, y) is not None:
                cursor = 'xterm'
        if cursor:
            self.canvas.config(cursor=cursor)
        else:
            self.show_cursor()
        if tip != self.hover:
            self.hover = tip
            self.status(tip[:200] or None)

    def on_right(self, e):
        t = self.tab
        if not t:
            return
        self.stop_editor()
        i, x, y = self.from_screen(e.x, e.y)
        m = tk.Menu(self.root, tearoff=0)
        if i is not None and self.tool_menu(m, i, x, y):
            m.tk_popup(e.x_root, e.y_root)
            return
        hit = self.hit(i, x, y) if i is not None else None
        if hit:
            t.selected = (t.d.pages[i].uid, hit if 'rect' in hit else hit['id'])
            self.overlay()
            self.show_style()
            if 'rect' in hit:
                if hit['text']:
                    m.add_command(label='Read…', command=lambda: messagebox.showinfo(self.k.APP, '%s\n\n%s' % (hit['author'], hit['text']), parent=self.root))
            elif hit['kind'] == 'text':
                m.add_command(label='Edit text', command=lambda: self.write(i, hit, False))
            elif hit['kind'] not in ('stamp', 'sign', 'image'):
                m.add_command(label='Comment…', command=lambda: self.comment_on(i, hit))
            m.add_command(label='Delete', command=self.delete)
        elif t.text:
            m.add_command(label='Copy', command=self.copy)
            for kind in annots.TEXT_KINDS:
                m.add_command(label=annots.NAMES[kind], command=lambda v=kind: self.mark_text(v))
        else:
            if i is not None:
                m.add_command(label='Add a note here', command=lambda: self.may_change() and self.add_note(i, x, y))
                m.add_separator()
            m.add_command(label='Select all text', command=self.select_all)
            m.add_command(label='Print…', command=self.print)
            m.add_command(label='Document details…', command=self.details)
        m.tk_popup(e.x_root, e.y_root)

    def hit(self, i, x, y):
        page, slack = self.tab.d.pages[i], 5 / self.scale()
        mine = next((m for m in reversed(self.tab.d.on_page(page)) if annots.hit(m, x, y, slack)), None)
        return mine or self.tab.d.note_at(page, x, y)

    # ------------------------------------------------------------ text on the page
    def _tp(self, i):
        page = self.tab.d.pages[i]
        doc = self.tab.d.doc(page)
        return doc.textpage(page.index), doc.affine(page.index)

    def letter(self, i, x, y, loose=False):
        """Index of the letter at a spot. `loose` takes the nearest one in reach of a drag."""
        tp, m = self._tp(i)
        if tp is None:
            return None
        ux, uy = pdfdoc.apply(pdfdoc.invert(m), x, y)
        for reach in (4, 24, 120, 4000) if loose else (6,):
            n = pdfium.FPDFText_GetCharIndexAtPos(tp, ux, uy, reach, reach)
            if n >= 0:
                return n
        return None

    def page_text(self, i):
        tp, _ = self._tp(i)
        return tp.get_text_range() if tp else ''

    def span(self):
        """The selected text as [(page position, first letter, letter count)]."""
        t = self.tab
        if not t or not t.text:
            return []
        a, b = sorted(t.text)
        out = []
        for i in range(a[0], min(b[0], len(t.d.pages) - 1) + 1):
            tp, _ = self._tp(i)
            if tp is not None:
                first = a[1] if i == a[0] else 0
                last = b[1] if i == b[0] else tp.count_chars() - 1
                if last >= first:
                    out.append((i, first, last - first + 1))
        return out

    def text_rects(self):
        want = self.tab, self.tab.text, len(self.tab.d.pages)
        if getattr(self, '_rects_for', None) != want:
            self._rects_for, self._rects = want, {i: self.rects(i, first, n) for i, first, n in self.span()}
        return self._rects

    def rects(self, i, first, count):
        """Boxes around a run of letters, one per line."""
        tp, m = self._tp(i)
        out = []
        for n in range(tp.count_rects(first, count)):
            left, bottom, right, top = tp.get_rect(n)
            a, c = pdfdoc.apply(m, left, bottom), pdfdoc.apply(m, right, top)
            box = [min(a[0], c[0]), min(a[1], c[1]), max(a[0], c[0]), max(a[1], c[1])]
            tall = box[3] - box[1]
            # one line can come in pieces of different height: join them
            if out and abs(out[-1][1] + out[-1][3] - box[1] - box[3]) < tall * 0.8 and -2 <= box[0] - out[-1][2] < tall * 1.5:
                p = out[-1]
                out[-1] = [p[0], min(p[1], box[1]), max(p[2], box[2]), max(p[3], box[3])]
            elif box[2] - box[0] > 0.1:
                out.append(box)
        return out

    def words(self, only=None):
        return '\n'.join(self._tp(i)[0].get_text_range(first, n) for i, first, n in self.span()
                         if only is None or i == only).replace('\r\n', '\n').replace('\ufffe', '-')

    def copy(self):
        if not self.tab or not self.tab.text:
            return
        if not self.tab.d.can_copy:
            messagebox.showinfo(self.k.APP, 'The author of this PDF does not allow its text to be copied.', parent=self.root)
            return
        text = self.words()
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status('%d characters copied.' % len(text))

    def select_all(self):
        if self.tab:
            last = next((i for i in range(len(self.tab.d.pages) - 1, -1, -1) if self._tp(i)[0] is not None), None)
            if last is not None:
                self.tab.text = ((0, 0), (last, max(0, self._tp(last)[0].count_chars() - 1)))
                self.overlay()

    # ---- links
    def link(self, i, x, y):
        """('page', position) or ('web', address) under a spot."""
        t, page = self.tab, self.tab.d.pages[i]
        doc = t.d.doc(page)
        ux, uy = pdfdoc.apply(pdfdoc.invert(doc.affine(page.index)), x, y)
        found = pdfium.FPDFLink_GetLinkAtPoint(doc.page(page.index), ux, uy)
        if not found:
            return None
        dest = pdfium.FPDFLink_GetDest(doc.pdf, found)
        if not dest:
            action = pdfium.FPDFLink_GetAction(found)
            kind = pdfium.FPDFAction_GetType(action) if action else 0
            if kind == pdfium.PDFACTION_URI:
                size = pdfium.FPDFAction_GetURIPath(doc.pdf, action, None, 0)
                buf = ctypes.create_string_buffer(size)
                pdfium.FPDFAction_GetURIPath(doc.pdf, action, buf, size)
                return 'web', buf.value.decode('utf-8', 'replace')
            if kind != pdfium.PDFACTION_GOTO:
                return None
            dest = pdfium.FPDFAction_GetDest(doc.pdf, action)
        index = pdfium.FPDFDest_GetDestPageIndex(doc.pdf, dest) if dest else -1
        at = next((n for n, p in enumerate(t.d.pages) if (p.src, p.index) == (page.src, index)), None)
        return None if at is None else ('page', at)

    def follow_link(self, i, x, y):
        found = self.link(i, x, y) if i is not None else None
        if not found:
            return
        if found[0] == 'page':
            self.go_page(found[1])
        elif re.match(r'(?i)(https?://|mailto:)', found[1]):
            if messagebox.askyesno(self.k.APP, 'Open this address?\n\n%s' % found[1][:400], parent=self.root):
                webbrowser.open(found[1])
        else:
            messagebox.showinfo(self.k.APP, 'This link is not a web address, so it was not opened:\n\n%s' % found[1][:400], parent=self.root)

    # ------------------------------------------------------------ typing on the page
    def add_note(self, i, x, y):
        text = self.ask_text('Note', '')
        if text:
            self.tab.d.checkpoint()
            self.tab.d.on_page(self.tab.d.pages[i]).append(
                annots.new('note', self.author(), color=self.color['note'], text=text, pts=[[x - annots.NOTE / 2, y - annots.NOTE / 2]]))
            self.changed()

    def comment_on(self, i, mark):
        text = self.ask_text(annots.NAMES[mark['kind']], mark.get('text') or '')
        if text is not None and text != mark.get('text') and self.may_change():
            self.tab.d.checkpoint()
            next(m for m in self.tab.d.marks[self.tab.d.pages[i].uid] if m['id'] == mark['id'])['text'] = text
            self.changed()

    def ask_text(self, title, text):
        k = self.k
        dlg = k.Dialog(self.root, title)
        box = tk.Text(dlg.body, width=46, height=8, font=(k.FONT, 10), relief='solid', bd=1, wrap='word', padx=8, pady=6)
        box.pack()
        box.insert('1.0', text)

        def ok():
            dlg.result = box.get('1.0', 'end').strip()
            dlg.destroy()

        def new_line(e):
            box.insert('insert', '\n')
            box.see('insert')
            return 'break'
        dlg.ok = ok
        box.bind('<Control-Return>', lambda e: (ok(), 'break')[1])
        box.bind('<Return>', new_line)
        dlg.ok_cancel('OK')
        return dlg.run(box)

    def write(self, i, mark, fresh):
        """Type a text box straight onto the page."""
        if not self.may_change():
            return
        self.stop_editor()
        self.tab.selected = None
        box = tk.Text(self.canvas, font=(self.k.FONT, -max(6, round(mark['size'] * self.scale()))), fg=mark['color'], relief='flat', bd=0,
                      highlightthickness=1, highlightbackground=self.k.ACCENT, highlightcolor=self.k.ACCENT, wrap='word', undo=True,
                      padx=max(0, round(annots.PAD * self.scale()) - 1), pady=1, insertbackground=mark['color'])
        box.insert('1.0', mark['text'])
        self.editor = {'widget': box, 'page': self.tab.d.pages[i].uid, 'mark': mark, 'fresh': fresh}
        self.place_editor()
        box.bind('<Escape>', lambda e: (self.stop_editor(), 'break')[1])
        box.bind('<KeyRelease>', lambda e: self.place_editor())
        box.focus_set()
        self.status('Type the text. Click outside it when you are done.')

    def field_at(self, i, x, y):
        return next((w for w in self.tab.d.widgets(self.tab.d.pages[i]) if not w['locked'] and w['rect'][0] <= x <= w['rect'][2] and w['rect'][1] <= y <= w['rect'][3]), None)

    def edit_field(self, i, w):
        """Fill in a form field where it is."""
        if not self.may_change():
            return
        d = self.tab.d
        if w['kind'] == 'sign':
            self.sign_field(i, w)
            return
        if w['kind'] in ('check', 'radio'):
            d.checkpoint()
            d.fields[w['name']] = w['on'] if d.value(w) != w['on'] or w['kind'] == 'radio' else '/Off'
            self.changed()
            return
        value = d.value(w)
        look = {'font': (self.k.FONT, -max(7, round((w['size'] or max(6, min(12, (w['rect'][3] - w['rect'][1]) * 0.66))) * self.scale())))}
        if w['kind'] == 'choice':
            box = ttk.Combobox(self.canvas, values=[b for _, b in w['options']], state='normal' if w['free'] else 'readonly', **look)
            box.set(dict(w['options']).get(value, value))
            box.bind('<<ComboboxSelected>>', lambda e: self.stop_editor())
        elif w['lines']:
            box = tk.Text(self.canvas, relief='flat', highlightthickness=1, highlightcolor=self.k.ACCENT, wrap='word', padx=2, pady=1, **look)
            box.insert('1.0', value)
        else:
            box = tk.Entry(self.canvas, relief='flat', highlightthickness=1, highlightcolor=self.k.ACCENT, show='•' if w['secret'] else '', **look)
            box.insert(0, value)
            box.select_range(0, 'end')
            if w['limit']:
                box.config(validate='key', validatecommand=(self.root.register(lambda s, n=w['limit']: len(s) <= n), '%P'))
        self.editor = {'widget': box, 'page': d.pages[i].uid, 'field': w}
        self.place_editor()
        if not w['lines']:
            box.bind('<Return>', lambda e: (self.stop_editor(), 'break')[1])
        box.bind('<Escape>', lambda e: (self.stop_editor(keep=False), 'break')[1])
        box.bind('<Tab>', lambda e: (self.next_field(w, 1), 'break')[1])
        box.bind('<Shift-Tab>' if self.root.tk.call('tk', 'windowingsystem') != 'x11' else '<ISO_Left_Tab>', lambda e: (self.next_field(w, -1), 'break')[1])
        box.focus_set()

    def next_field(self, w, way):
        self.stop_editor()
        if not self.tab or not self.may_change():
            return
        if self.mode != 'select':
            self.set_mode('select', passing=True)
        d, here = self.tab.d, self.current()
        if w is None:
            i, v = next(((i, v) for i, v in self.fillable() if i >= here and v['kind'] in ('text', 'choice') and not d.value(v)), (None, None))
            if v:
                self.go_page(i, v['rect'][0], v['rect'][1])
                self.edit_field(i, v)
            else:
                self.status('No empty fields from here on.')
            return
        listing = [(i, v) for i in range(max(0, here - 20), min(len(d.pages), here + 20)) for v in d.widgets(d.pages[i]) if v['kind'] in ('text', 'choice') and not v['locked']]
        at = next((n for n, (_, v) in enumerate(listing) if (v['name'], v['rect']) == (w['name'], w['rect'])), None)
        if at is not None:
            i, v = listing[(at + way) % len(listing)]
            self.go_page(i, v['rect'][0], v['rect'][1])
            self.edit_field(i, v)

    def place_editor(self):
        """Keep the box being typed in over its place on the page."""
        ed = self.editor
        i = self.tab.d.place(ed['page']) if ed else None
        if i is None:
            return
        self.canvas.delete('editor')
        if 'field' in ed:
            x0, y0, x1, y1 = self.box_on_screen(i, ed['field']['rect'])
            w, h = max(24, x1 - x0), max(18, y1 - y0)
        elif 'item' in ed:
            x0, y0, x1, y1 = self.box_on_screen(i, ed['item']['rect'])
            font = tkfont.Font(font=ed['widget'].cget('font'))
            w, h = max(x1 - x0, font.measure(ed['widget'].get())) + 14, max(y1 - y0, font.metrics('linespace')) + 4
            x0, y0 = x0 - 3, (y0 + y1 - h) / 2
        else:
            m, s = ed['mark'], self.scale()
            x0, y0, x1, y1 = self.box_on_screen(i, m['box'])
            lines = len(annots.wrap(ed['widget'].get('1.0', 'end-1c'), m['size'], (x1 - x0) / s - 2 * annots.PAD))
            w, h = x1 - x0, max(y1 - y0, (lines + 0.4) * m['size'] * annots.LEAD * s + 6)
        self.canvas.create_window(x0, y0, width=w, height=h, anchor='nw', window=ed['widget'], tags='editor')

    def stop_editor(self, keep=True):
        """Finish typing: what was written becomes the comment or the form entry."""
        ed, self.editor = self.editor, None
        if not ed:
            return
        w, d = ed['widget'], self.tab.d
        text = w.get('1.0', 'end-1c') if isinstance(w, tk.Text) else w.get()
        self.canvas.delete('editor')
        w.destroy()
        self.canvas.focus_set()
        if 'item' in ed:
            self.finish_item(ed, text, keep)
            return
        if 'field' in ed:
            f = ed['field']
            if f['kind'] == 'choice':
                text = next((a for a, b in f['options'] if b == text), text)
            wrong = formfields.check(f, text) if keep and text != d.value(f) else None
            if wrong:
                messagebox.showinfo(self.k.APP, '%s\n\n"%s" was not entered.' % (wrong, text[:60]), parent=self.root)
                return
            if keep and text != d.value(f):
                d.checkpoint()
                d.fields[f['name']] = text
                self.changed()
            return
        m, text = ed['mark'], text.rstrip()
        if ed['fresh']:
            if keep and text:
                d.checkpoint()
                m['text'] = text
                annots.fit_text(m)
                d.on_page(d.pages[d.place(ed['page'])]).append(m)
                self.changed()
        elif keep and text != m['text']:
            d.checkpoint()
            if text:
                m['text'] = text
                annots.fit_text(m)
            else:
                d.marks[ed['page']] = [v for v in d.marks[ed['page']] if v['id'] != m['id']]
            self.changed()
