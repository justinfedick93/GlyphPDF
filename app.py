"""GlyphPDF — PDF viewer and map markup tool with a shared shape library."""
import collections
import copy
import csv
import datetime
import json
import math
import os
import re
import subprocess
import sys
import webbrowser
import zipfile
import threading
import time
import tempfile
import types
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

from PIL import Image, ImageTk

import checks
import docactions
import docforms
import docmore
import docview
import export
import geo
import icons
import importer
import interchange
import instance
import library
import listbuild
import measures
import opening
import pdfdoc
import pdfsave
import schema as sch
import sourcedb
import starters
import symbols
import tour
import updater

APP = 'GlyphPDF'
VERSION = '1.17.1'
# Light theme. BG is the dialog / window surface; the map sits on CANVAS.
BG = '#f7f8f9'
CANVAS = '#dde1e6'
PANEL = '#f3f4f6'        # ribbon body
PANEL2 = '#ffffff'       # panes, tab strip
LINE = '#d9dde2'         # hairlines between regions
BTN = '#e9ecef'
BTN_ON = '#d3e6f8'       # the active tool
BTN_HOVER = '#e3eefa'
BTN_HI = '#0b6bcb'       # primary action
ACCENT = '#0b6bcb'
TEXT = '#1f2328'
MUTED = '#6b7480'
WARN = '#fff4ce'
FONT = 'Segoe UI'
SEMIBOLD = 'Segoe UI Semibold'       # None when the system has no semibold cut
MONO = 'Consolas'


def semi(size):
    """A semibold font for headings: the real cut where it exists, bold otherwise."""
    return (SEMIBOLD, size) if SEMIBOLD else (FONT, size, 'bold')


def resolve_fonts(root):
    """Pick the interface font once the window system is up.

    Windows has Segoe UI, the same face the system and most desktop GIS programs
    use. Elsewhere the first clean sans-serif available is taken, so the program
    never falls back to a typewriter face.
    """
    global FONT, SEMIBOLD
    import tkinter.font as tkfont
    have = {f.lower(): f for f in tkfont.families(root)}
    for name in ('Segoe UI', 'Inter', 'Helvetica Neue', 'Noto Sans', 'DejaVu Sans', 'Liberation Sans',
                 'Arial', 'Helvetica', 'Latin Modern Sans'):
        if name.lower() in have:
            FONT = have[name.lower()]
            break
    SEMIBOLD = have.get((FONT + ' Semibold').lower())
    for named in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont', 'TkTooltipFont'):
        try:
            tkfont.nametofont(named, root=root).configure(family=FONT, size=9)
        except tk.TclError:
            pass
PROJECT_FORMAT = 'glyph-plan-project'
MIN_ZOOM, MAX_ZOOM = 0.05, 32.0
PICK_PX = 8
FILTERS = {'all': 'Show: everything on this map', 'map': 'Show: only drawn on this map',
           'block': 'Show: current block only'}
GEOM_ICON = {'point': '●', 'slope': '➚', 'line': '╱', 'polygon': '▰'}


def resource(name):
    return os.path.join(getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__))), name)


def set_icon(win):
    path = resource('glyph.ico')
    if os.path.isfile(path):
        try:
            win.iconbitmap(path)
        except tk.TclError:
            try:        # platforms that cannot take an .ico
                win._glyph_icon = ImageTk.PhotoImage(Image.open(resource('glyph.png')).resize((64, 64)))
                win.iconphoto(False, win._glyph_icon)
            except Exception:
                pass


def make_button(parent, label, action, emphasis=False, **kw):
    """A flat push button; `emphasis` makes it the blue primary action."""
    opts = dict(bg=BTN_HI if emphasis else BTN, fg='white' if emphasis else TEXT,
                activebackground='#0957a8' if emphasis else '#c9dff5',
                activeforeground='white' if emphasis else TEXT, relief='flat', bd=0, padx=14, pady=6,
                font=(FONT, 9), cursor='hand2', highlightthickness=0)
    opts.update(kw)
    b = tk.Button(parent, text=label, command=action, **opts)
    idle = opts['bg']
    hover = '#0a5fb4' if emphasis else '#dfe3e8'
    b.bind('<Enter>', lambda e: b.cget('bg') == idle and b.config(bg=hover))
    b.bind('<Leave>', lambda e: b.cget('bg') == hover and b.config(bg=idle))
    return b


def segment_in_box(p, q, x0, y0, x1, y1):
    """True when any part of the segment p-q is inside the box."""
    lo, hi = 0.0, 1.0
    for a, d, low, high in ((p[0], q[0] - p[0], x0, x1), (p[1], q[1] - p[1], y0, y1)):
        if abs(d) < 1e-12:
            if not low <= a <= high:
                return False
            continue
        t, u = sorted(((low - a) / d, (high - a) / d))
        lo, hi = max(lo, t), min(hi, u)
    return lo <= hi


def dist_to_segment(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    den = dx * dx + dy * dy
    t = 0.0 if den == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / den))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def point_in_polygon(px, py, pts):
    inside = False
    j = len(pts) - 1
    for i in range(len(pts)):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


# ==========================================================================
# Dialogs
# ==========================================================================
MAKER, SITE = 'Atlas Endeavour Projects', 'https://atlasendeavour.ca'
GUIDE, NEWS = SITE + '/docs/glyphpdf/', SITE + '/releases/#glyphpdf'


def before():
    """Where settings were kept up to 1.16.0."""
    return os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'ATLAS Projects')


def own_folder():
    """The folder for settings, saved lists and recovery copies. One from an earlier version is moved here whole."""
    new = os.path.join(os.path.dirname(before()), MAKER, 'GlyphPDF')
    old = os.path.join(before(), 'Glyph')
    if os.path.isdir(old) and not os.path.exists(new):
        try:
            os.makedirs(os.path.dirname(new), exist_ok=True)
            os.rename(old, new)
        except OSError:
            return old                  # something has it open: carry on there and move it next time
        try:
            os.rmdir(before())          # only when nothing else is in it
        except OSError:
            pass
    return new


SIZE = '{size}'             # in a markup's own map label: its length or area, worked out as it is shown
RULERS = {'line': sch.layer('Measured Distance', 'line', 'MEASURED_DISTANCE', '#e8590c', 1.2, fields=[sch.field('NAME', label='Name')]),
          'polygon': sch.layer('Measured Area', 'polygon', 'MEASURED_AREA', '#e8590c', 1.2, fields=[sch.field('NAME', label='Name')])}
for _ruler in RULERS.values():
    _ruler['group'] = 'Measurements'


class Dialog(tk.Toplevel):
    """Modal dark dialog. Subclasses fill self.body and set self.result."""

    def __init__(self, parent, title):
        super().__init__(parent)
        self.withdraw()
        self.title(title)
        self.configure(bg=BG)
        self.transient(parent)
        set_icon(self)
        self.result = None
        self.body = tk.Frame(self, bg=BG, padx=22, pady=18)
        self.body.pack(fill='both', expand=True)
        self.buttons = tk.Frame(self, bg=BG, padx=22)
        self.buttons.pack(fill='x', pady=(0, 18))
        self.bind('<Escape>', lambda e: self.cancel())
        self.protocol('WM_DELETE_WINDOW', self.cancel)

    def label(self, parent, text, **kw):
        opts = dict(bg=BG, fg='#3b424a', font=(FONT, 10), anchor='w')
        opts.update(kw)
        return tk.Label(parent, text=text, **opts)

    def entry(self, parent, var=None, width=28):
        return tk.Entry(parent, textvariable=var, width=width, bg='#ffffff', fg=TEXT,
                        insertbackground=TEXT, relief='flat', font=(FONT, 10),
                        highlightthickness=1, highlightbackground='#c4c9cf', highlightcolor=ACCENT)

    def ok_cancel(self, ok_text='OK'):
        make_button(self.buttons, 'Cancel', self.cancel).pack(side='right')
        make_button(self.buttons, ok_text, self.ok, True, padx=22).pack(side='right', padx=(0, 8))

    def ok(self):
        self.destroy()

    def cancel(self):
        self.result = None
        self.destroy()

    def run(self, focus=None):
        self.update_idletasks()
        p = self.master
        x = p.winfo_rootx() + (p.winfo_width() - self.winfo_reqwidth()) // 2
        y = p.winfo_rooty() + (p.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry('+%d+%d' % (max(0, x), max(0, y)))
        self.deiconify()
        self.grab_set()
        (focus or self).focus_set()
        self.wait_window()
        return self.result


class AttrDialog(Dialog):
    """Fill in the custom fields for one feature."""

    def __init__(self, parent, layer, attrs, title=None):
        super().__init__(parent, title or layer['name'])
        self.layer = layer
        self.vars = {}
        self.first = None
        self.label(self.body, layer['name'], fg=TEXT, font=semi(13)).grid(
            row=0, column=0, columnspan=2, sticky='w', pady=(0, 12))
        self.shown = {}     # field -> {text shown in the pick list: stored code}
        for r, fld in enumerate(layer['fields'], 1):
            text = fld.get('label') or fld['name']
            self.label(self.body, text).grid(row=r, column=0, sticky='w', padx=(0, 14), pady=4)
            current = str(attrs.get(fld['name'], fld.get('default', '')))
            if fld['choices']:
                labels = fld.get('labels') or {}
                shown = {('%s  -  %s' % (c, labels[c]) if labels.get(c) else c): c for c in fld['choices']}
                self.shown[fld['name']] = shown
                var = tk.StringVar(value=next((k for k, v in shown.items() if v == current), current))
                w = ttk.Combobox(self.body, textvariable=var, values=list(shown),
                                 state='readonly', width=28, font=(FONT, 10))
            else:
                var = tk.StringVar(value=current)
                w = self.entry(self.body, var)
            w.grid(row=r, column=1, sticky='we', pady=4, ipady=3)
            self.vars[fld['name']] = var
            if self.first is None:
                self.first = w
        self.err = self.label(self.body, '', fg='#b3261e')
        self.err.grid(row=len(layer['fields']) + 1, column=0, columnspan=2, sticky='w')
        self.ok_cancel()
        self.bind('<Return>', lambda e: self.ok())

    def run(self, focus=None):
        if isinstance(self.first, tk.Entry):
            self.first.select_range(0, 'end')
            self.first.icursor('end')
        return super().run(self.first)

    def ok(self):
        out = {}
        for fld in self.layer['fields']:
            val = self.vars[fld['name']].get().strip()
            val = self.shown.get(fld['name'], {}).get(val, val)
            if fld['type'] == 'number' and val and export._number(val) is None:
                self.err.config(text='%s must be a number.' % (fld.get('label') or fld['name']))
                return
            out[fld['name']] = val
        self.result = out
        self.destroy()


class FieldDialog(Dialog):
    def __init__(self, parent, fld=None):
        super().__init__(parent, 'Field')
        fld = fld or sch.field('')
        self.keep_labels = dict(fld.get('labels') or {})
        self.name = tk.StringVar(value=fld['name'])
        self.ask = tk.StringVar(value=fld.get('label') if fld.get('label') != fld['name'] else '')
        self.type = tk.StringVar(value=fld['type'])
        self.choices = tk.StringVar(value=', '.join(fld['choices']))
        self.default = tk.StringVar(value=fld['default'])
        self.show = tk.StringVar(value=fld.get('show', ''))
        b = self.body
        rows = (('Field name', self.name, 'A short key, up to 10 letters, digits or _. Use it as {NAME} in a database mapping.'),
                ('Question', self.ask, 'What the tech sees, e.g. "Slope %". Optional.'),
                (None, None, None),
                ('Pick list', self.choices, 'Optional. Comma-separated values the tech must choose from.'),
                ('Default', self.default, ''),
                ('Map label', self.show, 'Optional. How the value is written on the map, e.g. "FC {}" or "{}%".'))
        r = 0
        for cap, var, hint in rows:
            if cap is None:
                self.label(b, 'Type').grid(row=r, column=0, sticky='w', pady=4)
                ttk.Combobox(b, textvariable=self.type, values=('text', 'number'), state='readonly',
                             width=12).grid(row=r, column=1, sticky='w')
                r += 1
                continue
            self.label(b, cap).grid(row=r, column=0, sticky='w', pady=4, padx=(0, 12))
            e = self.entry(b, var, 44)
            e.grid(row=r, column=1, sticky='we', ipady=3)
            if cap == 'Field name':
                self.first = e
            r += 1
            if hint:
                self.label(b, hint, fg=MUTED, font=(FONT, 9)).grid(row=r, column=1, sticky='w')
                r += 1
        self.err = self.label(b, '', fg='#b3261e')
        self.err.grid(row=r, column=0, columnspan=2, sticky='w')
        self.ok_cancel()
        self.bind('<Return>', lambda ev: self.ok())

    def ok(self):
        name = sch.clean_field_name(self.name.get())
        if not name:
            self.err.config(text='Give the field a name.')
            return
        if name in sch.RESERVED:
            self.err.config(text='%s is filled in automatically; pick another name.' % name)
            return
        choices = [c.strip() for c in self.choices.get().split(',') if c.strip()]
        self.result = sch.field(name, self.type.get(), choices, self.default.get().strip(),
                                label=self.ask.get().strip() or name, show=self.show.get().strip())
        self.result['labels'] = {k: v for k, v in self.keep_labels.items() if k in choices}
        self.destroy()


class FeatureListEditor(Dialog):
    """Build the list of feature types a tech can draw."""

    def __init__(self, parent, schema, used_counts, start_dir):
        super().__init__(parent, 'Feature list')
        self.schema = copy.deepcopy(schema)
        self.used = used_counts
        self.start_dir = start_dir
        self.current = None
        self.loading = False
        b = self.body
        top = tk.Frame(b, bg=BG)
        top.grid(row=0, column=0, columnspan=2, sticky='we', pady=(0, 10))
        self.label(top, 'List name').pack(side='left', padx=(0, 8))
        self.list_name = tk.StringVar(value=self.schema['name'])
        self.entry(top, self.list_name, 30).pack(side='left', ipady=3)
        self.menu_button(top, 'Save list', (
            ('Feature list for a tech (.gfl)…', self.export_file),
            ('Spreadsheet to edit in Excel (.csv)…', self.export_sheet))).pack(side='right')
        self.menu_button(top, 'Build or load a list', (
            ('From a file geodatabase (.gdb folder)…', lambda: self.from_database(True)),
            ('From a GeoPackage or zipped geodatabase…', lambda: self.from_database(False)),
            ('From a filled-in spreadsheet (.csv)…', self.import_sheet),
            ('From a feature list file (.gfl)…', self.import_file), None,
            ('Save a blank spreadsheet template…', lambda: self.export_sheet(blank=True)), None,
            ('Start with an empty list', self.start_empty), None) + tuple(
                ('Ready-made: %s' % n, lambda n=n: self.reset(n)) for n in starters.names())).pack(side='right', padx=6)

        left = tk.Frame(b, bg=BG)
        left.grid(row=1, column=0, sticky='ns')
        self.listbox = tk.Listbox(left, width=34, height=26, bg='#ffffff', fg=TEXT, relief='flat',
                                  selectbackground=BTN_ON, selectforeground=TEXT,
                                  font=(FONT, 10), exportselection=False, activestyle='none',
                                  highlightthickness=1, highlightbackground='#c4c9cf')
        sb = ttk.Scrollbar(left, orient='vertical', command=self.listbox.yview)
        self.listbox.config(yscrollcommand=sb.set)
        self.listbox.grid(row=0, column=0, sticky='ns')
        sb.grid(row=0, column=1, sticky='ns')
        self.listbox.bind('<<ListboxSelect>>', lambda e: self.on_select())
        row = tk.Frame(left, bg=BG)
        row.grid(row=1, column=0, columnspan=2, sticky='we', pady=(8, 0))
        for text, cmd in (('Add', self.add), ('Copy', self.duplicate), ('Delete', self.delete),
                          ('Up', lambda: self.move(-1)), ('Down', lambda: self.move(1))):
            make_button(row, text, cmd, padx=9, pady=5).pack(side='left', padx=(0, 4))

        right = tk.Frame(b, bg=BG, padx=18)
        right.grid(row=1, column=1, sticky='nsew')
        self.v_name = tk.StringVar()
        self.v_geom = tk.StringVar()
        self.v_file = tk.StringVar()
        self.v_width = tk.StringVar()
        self.v_kind = tk.StringVar()
        self.v_size = tk.StringVar()
        self.v_text = tk.StringVar()
        self.v_group = tk.StringVar()
        r = 0
        self.label(right, 'Name').grid(row=r, column=0, sticky='w', pady=4, padx=(0, 12))
        self.entry(right, self.v_name, 34).grid(row=r, column=1, columnspan=2, sticky='w', ipady=3)
        r += 1
        self.label(right, 'Drawn as').grid(row=r, column=0, sticky='w', pady=4)
        self.geom_box = ttk.Combobox(right, textvariable=self.v_geom, state='readonly', width=30,
                                     values=[sch.GEOMETRY_LABELS[g] for g in sch.GEOMETRIES])
        self.geom_box.grid(row=r, column=1, columnspan=2, sticky='w')
        r += 1
        self.label(right, 'Shapefile').grid(row=r, column=0, sticky='w', pady=4)
        self.has_db = bool(self.schema.get('databases'))
        self.entry(right, self.v_file, 34).grid(row=r, column=1, columnspan=2, sticky='w', ipady=3)
        r += 1
        self.label(right, 'Used when the list has no database attached. Types that share a name share a shapefile.',
                   fg=MUTED, font=(FONT, 9), justify='left').grid(row=r, column=1, columnspan=2, sticky='w')
        r += 1
        self.map_box = None
        if self.has_db:
            self.label(right, 'Database').grid(row=r, column=0, sticky='nw', pady=4)
            self.map_box = tk.Text(right, width=96, height=len(self.schema['databases']), wrap='none',
                                   bg='#ffffff', fg=TEXT, insertbackground=TEXT, relief='flat',
                                   font=(MONO, 9), highlightthickness=1, highlightbackground='#c4c9cf',
                                   highlightcolor=ACCENT)
            self.map_box.grid(row=r, column=1, columnspan=2, sticky='w', pady=4)
            self.map_box.bind('<FocusOut>', lambda e: self.store_mapping())
            r += 1
            self.label(right, 'One line per database:  Name: FEATURECLASS | Field=value; Field=value\n'
                              'Values may use {azimuth} {year} {today} {area_ha} {length_m}, a project field such\n'
                              'as {Block}, or one of the custom fields below such as {SLOPE}.',
                       fg=MUTED, font=(FONT, 9), justify='left').grid(row=r, column=1, columnspan=2, sticky='w')
            r += 1
        self.label(right, 'Symbol').grid(row=r, column=0, sticky='w', pady=4)
        self.kind_box = ttk.Combobox(right, textvariable=self.v_kind, state='readonly', width=40)
        self.kind_box.grid(row=r, column=1, columnspan=2, sticky='w')
        r += 1
        self.label(right, 'Colours').grid(row=r, column=0, sticky='w', pady=4)
        crow = tk.Frame(right, bg=BG)
        crow.grid(row=r, column=1, columnspan=2, sticky='w')
        self.color_btns, self.color_lbls = [], []
        for i in range(3):
            btn = tk.Button(crow, width=4, relief='flat', bd=0, cursor='hand2',
                            command=lambda i=i: self.pick_color(i))
            btn.pack(side='left')
            lab = self.label(crow, '', fg=MUTED, font=(FONT, 9), width=9)
            lab.pack(side='left', padx=(4, 6))
            self.color_btns.append(btn)
            self.color_lbls.append(lab)
        r += 1
        self.label(right, 'Sizes').grid(row=r, column=0, sticky='w', pady=4)
        wrow = tk.Frame(right, bg=BG)
        wrow.grid(row=r, column=1, columnspan=2, sticky='w')
        self.label(wrow, 'Line width (pt)').pack(side='left', padx=(0, 6))
        ttk.Combobox(wrow, textvariable=self.v_width, width=5,
                     values=('0.5', '0.7', '1', '1.2', '1.5', '2', '2.5', '3', '4')).pack(side='left')
        self.size_lbl = self.label(wrow, 'Symbol size (pt)', width=15)
        self.size_lbl.pack(side='left', padx=(14, 6))
        self.size_box = ttk.Combobox(wrow, textvariable=self.v_size, width=5,
                                     values=[str(v) for v in (6, 7.5, 9, 10.5, 12, 14, 16, 20)])
        self.size_box.pack(side='left')
        self.label(wrow, 'Letter').pack(side='left', padx=(14, 6))
        self.text_entry = self.entry(wrow, self.v_text, 4)
        self.text_entry.pack(side='left', ipady=2)
        r += 1
        self.label(right, 'Preview').grid(row=r, column=0, sticky='w', pady=4)
        self.preview = tk.Label(right, bg='white', bd=0)
        self.preview.grid(row=r, column=1, columnspan=2, sticky='w', pady=4)
        r += 1
        self.label(right, 'Group').grid(row=r, column=0, sticky='w', pady=4)
        self.group_box = ttk.Combobox(right, textvariable=self.v_group, width=30)
        self.group_box.grid(row=r, column=1, columnspan=2, sticky='w')
        r += 1
        self.label(right, 'Groups are the headings in the tech\'s feature list. Pick one or type a new name.\n'
                          'A list file can be saved with only the groups you choose.', fg=MUTED,
                   font=(FONT, 9), justify='left').grid(row=r, column=1, columnspan=2, sticky='w')
        r += 1
        self.label(right, 'Custom fields', fg=TEXT, font=semi(11)).grid(
            row=r, column=0, columnspan=3, sticky='w', pady=(14, 2))
        r += 1
        self.label(right, 'What the tech is asked for each feature of this type.' if self.has_db else
                   'FEATURE and the job name are added to every shapefile automatically.',
                   fg=MUTED, font=(FONT, 9)).grid(row=r, column=0, columnspan=3, sticky='w')
        r += 1
        self.fields = ttk.Treeview(right, columns=('type', 'choices', 'default'), height=4,
                                   selectmode='browse')
        self.fields.heading('#0', text='Field')
        self.fields.heading('type', text='Type')
        self.fields.heading('choices', text='Pick list')
        self.fields.heading('default', text='Default')
        self.fields.column('#0', width=110)
        self.fields.column('type', width=70)
        self.fields.column('choices', width=200)
        self.fields.column('default', width=80)
        self.fields.grid(row=r, column=0, columnspan=3, sticky='we', pady=(4, 6))
        self.fields.bind('<Double-1>', lambda e: self.edit_field())
        r += 1
        frow = tk.Frame(right, bg=BG)
        frow.grid(row=r, column=0, columnspan=3, sticky='w')
        for text, cmd in (('Add field', self.add_field), ('Edit', self.edit_field),
                          ('Remove', self.remove_field)):
            make_button(frow, text, cmd, padx=9, pady=5).pack(side='left', padx=(0, 4))
        self.err = self.label(b, '', fg='#b3261e', wraplength=760, justify='left')
        self.err.grid(row=2, column=0, columnspan=2, sticky='w', pady=(10, 0))
        self.ok_cancel('Use this list')
        for var in (self.v_name, self.v_geom, self.v_file, self.v_width, self.v_kind, self.v_size,
                    self.v_text, self.v_group):
            var.trace_add('write', lambda *a: self.store())
        self.refresh_list(0)

    # ----- building and loading
    def menu_button(self, parent, text, items):
        b = make_button(parent, text + '  ▾', lambda: None)

        def show():
            m = tk.Menu(self, tearoff=0)
            for item in items:
                if item is None:
                    m.add_separator()
                else:
                    m.add_command(label=item[0], command=item[1])
            m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
        b.config(command=show)
        return b

    def take(self, new, what, note=''):
        """Replace the current list with `new` or add to it, then reopen the editor on the result."""
        ans = True
        if self.layers():
            ans = messagebox.askyesnocancel(
                'Feature list', '%s has %d feature types in %d group(s).\n\n'
                'Yes  =  replace the current list with it\nNo   =  add to the current list (types with the same '
                'name are linked, not doubled)' % (what, len(new['layers']), len(sch.groups(new))), parent=self)
            if ans is None:
                return
        current = self.cleaned()
        if ans:
            result, moved = sch.merge_keep_used(new, current, {k for k, v in self.used.items() if v})
            result = sch.normalise(result)
            kept = len(result['layers']) - len(new['layers'])
            note = (note + '\n' if note else '') + 'The list now has %d feature types.' % len(result['layers'])
            if kept:
                note += ' %d from the old list stayed because markups use them.' % kept
        else:
            result, added, linked = listbuild.combine(current, new)
            moved = {}
            note = (note + '\n' if note else '') + 'Added %d feature types; %d were already in the list.' % (added, linked)
        self.reopen(result, moved, note + ' Nothing changes until you choose "Use this list".')

    def reopen(self, schema, moved, note):
        """The window is laid out for the databases of its list, so a new list gets a new window."""
        ids = {k: moved.get(v, v) for k, v in (self.id_map or {}).items()}
        ids.update({k: v for k, v in moved.items() if k not in ids})
        self.result = ('reopen', schema, ids, note)
        self.destroy()

    def from_database(self, folder):
        if folder:
            path = filedialog.askdirectory(parent=self, initialdir=self.start_dir, mustexist=True,
                                           title='Choose the .gdb folder')
        else:
            path = filedialog.askopenfilename(parent=self, initialdir=self.start_dir, filetypes=[
                ('GeoPackage or zipped geodatabase', '*.gpkg *.zip'), ('All files', '*.*')])
        if not path:
            return
        try:
            source = sourcedb.open_source(os.path.normpath(path))
        except (OSError, ValueError) as exc:
            messagebox.showerror('Feature list', '%s\n\n%s' % (os.path.basename(path), exc), parent=self)
            return
        try:
            new = SourceDialog(self, source).run()
        finally:
            source.close()
        if new:
            self.take(new, new['name'])

    def import_sheet(self):
        path = filedialog.askopenfilename(parent=self, initialdir=self.start_dir,
                                          filetypes=[('Spreadsheet (CSV)', '*.csv'), ('All files', '*.*')])
        if not path:
            return
        try:
            new, notes = listbuild.read_template(path, self.cleaned())
        except (OSError, ValueError) as exc:
            messagebox.showerror('Feature list', '%s\n\n%s' % (os.path.basename(path), exc), parent=self)
            return
        self.take(new, os.path.basename(path), '\n'.join(notes[:4]))

    def export_sheet(self, blank=False):
        name = 'Feature list template' if blank else sch.clean_file_name(self.list_name.get() or 'Feature_list')
        path = filedialog.asksaveasfilename(parent=self, initialdir=self.start_dir, defaultextension='.csv',
                                            initialfile=name + '.csv', filetypes=[('Spreadsheet (CSV)', '*.csv')])
        if not path:
            return
        try:
            listbuild.write_template(path, None if blank else self.cleaned())
        except OSError as exc:
            messagebox.showerror('Feature list', 'Could not write that file. Is it open in Excel?\n\n%s' % exc, parent=self)
            return
        self.err.config(text='Saved %s. Edit it in Excel, keep it as CSV, then use Build or load a list › '
                             'From a filled-in spreadsheet.' % os.path.basename(path))

    def start_empty(self):
        new = sch.normalise({'format': sch.FORMAT, 'version': 4, 'name': 'Feature list', 'layers': [],
                             'project_fields': copy.deepcopy(sch.PLAIN_PROJECT)})
        if messagebox.askyesno('Feature list', 'Clear this list and start from nothing?\n\nTypes that already have '
                               'markups are kept.', parent=self):
            result, moved = sch.merge_keep_used(new, self.cleaned(), {k for k, v in self.used.items() if v})
            self.reopen(sch.normalise(result), moved, 'Use Add to make the first feature type.')

    # ----- list handling
    def layers(self):
        return self.schema['layers']

    @staticmethod
    def row_text(lyr):
        return ' %s  %s    ·  %s' % (GEOM_ICON[lyr['geometry']], lyr['name'], sch.group_of(lyr))

    def refresh_list(self, select=None):
        self.listbox.delete(0, 'end')
        for lyr in self.layers():
            self.listbox.insert('end', self.row_text(lyr))
        if select is not None and self.layers():
            select = max(0, min(len(self.layers()) - 1, select))
            self.listbox.selection_set(select)
            self.listbox.see(select)
        self.on_select()

    def on_select(self):
        self.store_mapping()
        sel = self.listbox.curselection()
        self.current = sel[0] if sel else None
        self.loading = True
        if self.current is None:
            for v in (self.v_name, self.v_file):
                v.set('')
        else:
            lyr = self.layers()[self.current]
            st = symbols.style_of(lyr)
            lyr['style'] = st
            self.v_name.set(lyr['name'])
            self.v_geom.set(sch.GEOMETRY_LABELS[lyr['geometry']])
            self.v_file.set(lyr['file'])
            self.v_width.set('%g' % lyr['width'])
            self.v_size.set('%g' % float(st['size']))
            self.v_text.set(st['text'])
            self.v_group.set(lyr.get('group', ''))
            self.group_box.config(values=sch.groups(self.schema))
            if self.map_box is not None:
                self.map_box.delete('1.0', 'end')
                lines = []
                for d in self.schema['databases']:
                    t = (lyr.get('targets') or {}).get(d['name'])
                    lines.append('%s: %s' % (d['name'], sch.describe_target(t) if t else ''))
                self.map_box.insert('1.0', '\n'.join(lines))
            locked = self.used.get(lyr['id'], 0) > 0
            self.geom_box.config(state='disabled' if locked else 'readonly')
        self.loading = False
        self.show_geometry_options()
        self.refresh_fields()

    def show_geometry_options(self):
        """Offer the symbols that suit this geometry and label the colour buttons to match."""
        if self.current is None:
            return
        lyr = self.layers()[self.current]
        geom = lyr['geometry']
        st = symbols.style_of(lyr)
        lyr['style'] = st
        was = self.loading
        self.loading = True
        kinds = symbols.KINDS[geom]
        self.kind_box.config(values=[lab for _, lab in kinds])
        self.v_kind.set(dict(kinds)[st['kind']])
        self.loading = was
        kind = st['kind']
        if geom == 'polygon':
            caps = ['Outline', 'Fill' if kind in ('fill', 'hatch_fill') else '',
                    'Hatch' if kind in ('hatch', 'hatch_fill') else 'Dots' if kind == 'dots' else '']
        elif geom == 'line':
            caps = ['Line', 'Band' if kind == 'double_dashed_band' else '', '']
        elif geom == 'slope':
            caps = ['Arrow', '', '']
        else:
            second = {'culvert': 'Bars', 'circle': 'Outline', 'square': 'Outline', 'burst': 'Outline',
                      'letter_square': 'Outline', 'letter_circle': 'Outline'}.get(kind, '')
            caps = ['Symbol', second, '']
        colors = [lyr['color'], st['color2'], st['color3']]
        for btn, lab, cap, col in zip(self.color_btns, self.color_lbls, caps, colors):
            lab.config(text=cap)
            btn.config(bg=col if cap else BG, activebackground=col if cap else BG,
                       state='normal' if cap else 'disabled')
        self.size_box.config(state='normal' if geom in ('point', 'slope') else 'disabled')
        self.size_lbl.config(text='Arrow length (pt)' if geom == 'slope' else 'Symbol size (pt)')
        self.text_entry.config(state='normal' if kind in symbols.LETTER_KINDS else 'disabled')
        self.show_preview()

    def show_preview(self):
        if self.current is None:
            return
        try:
            img = symbols.swatch(self.layers()[self.current], 150, 50, bg='#ffffff')
            self.preview_photo = ImageTk.PhotoImage(img)
            self.preview.config(image=self.preview_photo)
        except Exception:
            pass

    def store(self):
        if self.loading or self.current is None:
            return
        lyr = self.layers()[self.current]
        st = symbols.style_of(lyr)
        lyr['name'] = self.v_name.get().strip() or lyr['name']
        for g, lab in sch.GEOMETRY_LABELS.items():
            if lab == self.v_geom.get() and g != lyr['geometry']:
                lyr['geometry'] = g
                st['kind'] = symbols.DEFAULT_KIND[g]
        for k, lab in symbols.KINDS[lyr['geometry']]:
            if lab == self.v_kind.get():
                st['kind'] = k
        lyr['file'] = self.v_file.get()
        try:
            lyr['width'] = max(0.25, min(8.0, float(self.v_width.get())))
        except ValueError:
            pass
        try:
            st['size'] = max(4.0, min(30.0, float(self.v_size.get())))
        except ValueError:
            pass
        st['text'] = self.v_text.get().strip()[:2]
        lyr['style'] = st
        lyr['group'] = self.v_group.get().strip()[:40]
        lyr['anchor'] = 'middle' if lyr['geometry'] == 'slope' else 'start'
        self.listbox.delete(self.current)
        self.listbox.insert(self.current, self.row_text(lyr))
        self.listbox.selection_set(self.current)
        self.show_geometry_options()

    def store_mapping(self):
        """Read the database lines back into the selected feature type. Returns True when all are valid."""
        if self.map_box is None or self.current is None or self.loading:
            return True
        lyr = self.layers()[self.current]
        dbs = {d['name'].lower(): d for d in self.schema['databases']}
        targets, problems = {}, []
        for line in self.map_box.get('1.0', 'end').splitlines():
            if not line.strip():
                continue
            name, _, rest = line.partition(':')
            d = dbs.get(name.strip().lower())
            if d is None:
                problems.append('Unknown database "%s".' % name.strip())
                continue
            target, err = sch.parse_target(rest, d)
            if err:
                problems.append(err)
            elif target:
                targets[d['name']] = sch.keep_codes(target, (lyr.get('targets') or {}).get(d['name']))
        if problems:
            self.err.config(text='%s: %s' % (lyr['name'], ' '.join(problems)))
            return False
        lyr['targets'] = targets
        self.err.config(text='')
        return True

    def add(self):
        base = self.layers()[self.current] if self.current is not None else None
        lyr = sch.layer('New feature', base['geometry'] if base else 'point',
                        base['file'] if base else 'FEATURES', '#ff3030')
        lyr['group'] = base.get('group', '') if base else ''
        at = (self.current + 1) if self.current is not None else len(self.layers())
        self.layers().insert(at, lyr)
        self.refresh_list(at)

    def duplicate(self):
        if self.current is None:
            return
        lyr = copy.deepcopy(self.layers()[self.current])
        lyr['id'] = sch.new_id()
        lyr['name'] += ' copy'
        self.layers().insert(self.current + 1, lyr)
        self.refresh_list(self.current + 1)

    def delete(self):
        if self.current is None:
            return
        lyr = self.layers()[self.current]
        n = self.used.get(lyr['id'], 0)
        if n:
            messagebox.showwarning('Feature list', '"%s" has %d drawn feature(s) in this project. '
                                   'Delete those features first.' % (lyr['name'], n), parent=self)
            return
        del self.layers()[self.current]
        self.refresh_list(self.current)

    def move(self, step):
        i = self.current
        if i is None or not 0 <= i + step < len(self.layers()):
            return
        ls = self.layers()
        ls[i], ls[i + step] = ls[i + step], ls[i]
        self.refresh_list(i + step)

    def pick_color(self, which=0):
        if self.current is None:
            return
        lyr = self.layers()[self.current]
        st = symbols.style_of(lyr)
        now = [lyr['color'], st['color2'], st['color3']][which]
        col = colorchooser.askcolor(now, parent=self, title='Colour')[1]
        if col:
            if which == 0:
                lyr['color'] = col
            else:
                st['color%d' % (which + 1)] = col
            lyr['style'] = st
            self.show_geometry_options()

    # ----- fields
    def refresh_fields(self):
        self.fields.delete(*self.fields.get_children())
        if self.current is None:
            return
        for i, f in enumerate(self.layers()[self.current]['fields']):
            self.fields.insert('', 'end', iid=str(i), text=f['name'],
                               values=(f['type'], ', '.join(f['choices']), f['default']))

    def _field_index(self):
        sel = self.fields.selection()
        return int(sel[0]) if sel else None

    def add_field(self):
        if self.current is None:
            return
        fld = FieldDialog(self).run()
        if fld:
            flds = self.layers()[self.current]['fields']
            if any(f['name'] == fld['name'] for f in flds):
                messagebox.showwarning('Field', 'This feature type already has a %s field.' % fld['name'], parent=self)
                return
            flds.append(fld)
            self.refresh_fields()

    def edit_field(self):
        i = self._field_index()
        if self.current is None or i is None:
            return
        flds = self.layers()[self.current]['fields']
        fld = FieldDialog(self, flds[i]).run()
        if fld:
            if any(f['name'] == fld['name'] for j, f in enumerate(flds) if j != i):
                messagebox.showwarning('Field', 'This feature type already has a %s field.' % fld['name'], parent=self)
                return
            flds[i] = fld
            self.refresh_fields()

    def remove_field(self):
        i = self._field_index()
        if self.current is not None and i is not None:
            del self.layers()[self.current]['fields'][i]
            self.refresh_fields()

    # ----- files
    def cleaned(self):
        self.store_mapping()
        self.schema['name'] = self.list_name.get().strip() or 'Feature list'
        return sch.normalise(self.schema)

    def import_file(self):
        path = filedialog.askopenfilename(parent=self, initialdir=self.start_dir,
                                          filetypes=[('GlyphPDF feature list', '*.gfl'),
                                                     ('Glyph Plan project', '*.gplan'), ('All files', '*.*')])
        if not path:
            return
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                data = json.load(handle)
            if isinstance(data, dict) and 'schema' in data:
                data = data['schema']
            new = sch.normalise(data)
        except Exception as exc:
            messagebox.showerror('Feature list', 'Could not read that file.\n\n%s' % exc, parent=self)
            return
        self.take(new, '"%s"' % new['name'])

    def export_file(self):
        data = self.cleaned()
        problems = sch.validate(data)
        if problems:
            self.err.config(text='\n'.join(problems))
            return
        names = sch.groups(data)
        if len(names) > 1:
            picked = GroupChooser(self, data).run()
            if not picked:
                return
            if len(picked) < len(names):
                data = sch.subset(data, picked, picked[0] if len(picked) == 1 else data['name'])
        path = filedialog.asksaveasfilename(parent=self, initialdir=self.start_dir, defaultextension='.gfl',
                                            initialfile=sch.clean_file_name(data['name']) + '.gfl',
                                            filetypes=[('GlyphPDF feature list', '*.gfl')])
        if path:
            sch.save(data, path)
            self.err.config(text='Saved %s with %d feature type(s). Send this file to your tech.'
                                 % (os.path.basename(path), len(data['layers'])))

    def reset(self, name):
        if messagebox.askyesno('Feature list', 'Replace this list with the ready-made "%s" list?\n\nIt has no '
                               'database attached. Types that already have markups are kept.' % name, parent=self):
            result, moved = sch.merge_keep_used(starters.build(name), self.cleaned(), {k for k, v in self.used.items() if v})
            self.reopen(sch.normalise(result), moved, 'This is the ready-made list.')

    id_map = None

    def ok(self):
        if not self.store_mapping():
            return
        data = self.cleaned()
        problems = sch.validate(data)
        if problems:
            self.err.config(text='\n'.join(problems))
            return
        self.result = (data, self.id_map or {})
        self.destroy()


class SourceDialog(Dialog):
    """Choose what becomes a feature type from an office database. Returns a feature list."""

    def __init__(self, parent, source):
        super().__init__(parent, 'Feature types from ' + source.name)
        self.source = source
        self.picks = {c: listbuild.suggest(source, c) for c in source.classes}
        self.current, self.loading = None, False
        self.images = {on: ImageTk.PhotoImage(icons.checkbox(on, 16)) for on in (True, False)}
        b = self.body
        top = tk.Frame(b, bg=BG)
        top.grid(row=0, column=0, columnspan=3, sticky='we', pady=(0, 10))
        guess = listbuild.block_fields(source)
        self.block = tk.StringVar(value=guess[0] if guess else '(none)')
        self.label(top, 'Job or block name goes in field').pack(side='left', padx=(0, 8))
        ttk.Combobox(top, textvariable=self.block, state='readonly', width=24, font=(FONT, 10),
                     values=['(none)'] + listbuild.text_fields(source)).pack(side='left')
        self.slopes = tk.BooleanVar(value=True)
        tk.Checkbutton(top, text='Draw points called "Slope" as slope arrows', variable=self.slopes, bg=BG, fg=TEXT,
                       selectcolor='#ffffff', activebackground=BG, font=(FONT, 10)).pack(side='left', padx=(24, 0))
        make_button(top, 'Only what the data uses', self.only_used).pack(side='right')

        def tree(col, title, width, height=20):
            box = tk.Frame(b, bg=BG)
            box.grid(row=1, column=col, sticky='ns', padx=(0, 14 if col < 2 else 0))
            head = self.label(box, title, fg=TEXT, font=semi(10))
            head.pack(anchor='w', pady=(0, 4))
            extra = tk.Frame(box, bg=BG)
            extra.pack(fill='x')
            hold = tk.Frame(box, bg=BG)
            hold.pack(fill='both', expand=True)
            t = ttk.Treeview(hold, columns=('n',), show='tree', height=height, selectmode='browse', style='Contents.Treeview')
            t.column('#0', width=width)
            t.column('n', width=56, anchor='e')
            sb = ttk.Scrollbar(hold, orient='vertical', command=t.yview)
            t.config(yscrollcommand=sb.set)
            t.pack(side='left', fill='y')
            sb.pack(side='left', fill='y')
            return t, head, extra
        self.classes, _, _ = tree(0, 'Feature classes', 230)
        self.values, self.values_head, extra = tree(1, 'Feature types', 270, 18)
        self.label(extra, 'One type per value of').pack(side='left', padx=(0, 6), pady=(0, 6))
        self.field = tk.StringVar()
        self.field_box = ttk.Combobox(extra, textvariable=self.field, state='readonly', width=22, font=(FONT, 10))
        self.field_box.pack(side='left', pady=(0, 6))
        self.field_box.bind('<<ComboboxSelected>>', lambda e: self.on_field())
        self.asks, _, _ = tree(2, 'Tech fills in', 220)
        row = tk.Frame(b, bg=BG)
        row.grid(row=2, column=1, sticky='w', pady=(6, 0))
        for text, on in (('All', True), ('None', False)):
            make_button(row, text, lambda on=on: self.all_values(on), padx=9, pady=4).pack(side='left', padx=(0, 4))
        self.note = self.label(b, '', fg=MUTED, font=(FONT, 9))
        self.note.grid(row=3, column=0, columnspan=3, sticky='w', pady=(10, 0))
        self.classes.bind('<Button-1>', self.click_class)
        self.values.bind('<Button-1>', lambda e: self.click(e, self.values, 'values'))
        self.asks.bind('<Button-1>', lambda e: self.click(e, self.asks, 'ask'))
        self.classes.bind('<<TreeviewSelect>>', lambda e: self.show_class())
        for name, cls in source.classes.items():
            self.classes.insert('', 'end', iid=name, text=' %s  %s' % (GEOM_ICON[cls['geometry']], name))
        first = next((c for c in source.classes if self.picks[c]['use']), next(iter(source.classes)))
        self.classes.selection_set(first)
        self.show_class(first)
        self.refresh()
        self.ok_cancel('Build the list')

    WHOLE = '(the whole class is one type)'

    def count(self, name):
        pick = self.picks[name]
        return 0 if not pick['use'] else len(pick['values']) if pick['field'] else 1

    def refresh(self):
        total = 0
        for name in self.source.classes:
            n = self.count(name)
            total += n
            self.classes.item(name, image=self.images[bool(n)], values=(n or '',))
        self.note.config(text='%d feature types. Numbers beside a value show how often your data uses it. '
                              'The database is only read, never changed.' % total)
        return total

    def show_class(self, name=None):
        name = name or next(iter(self.classes.selection()), None)
        if not name:
            return
        self.current = name
        pick, cls = self.picks[name], self.source.classes[name]
        likely = [f for _, f in listbuild.type_fields(self.source, name)]
        rest = [f['name'] for f in cls['fields'] if f['name'] not in likely and f['type'] in ('text', 'int')]
        self.field_box.config(values=[self.WHOLE] + likely + rest)
        self.field.set(pick['field'] or self.WHOLE)
        self.show_values()
        self.asks.delete(*self.asks.get_children())
        for f in cls['fields']:
            if f['name'] != pick['field']:
                self.asks.insert('', 'end', iid=f['name'], text='  ' + f['name'], image=self.images[f['name'] in pick['ask']])

    def show_values(self):
        pick = self.picks[self.current]
        self.values.delete(*self.values.get_children())
        self.rows = listbuild.values_of(self.source, self.current, pick['field']) if pick['field'] else []
        for i, (code, label, n) in enumerate(self.rows):
            text = label if label.strip() == code.strip() else '%s  (%s)' % (label, code.strip())
            self.values.insert('', 'end', iid=str(i), text='  ' + text, values=(n or '',),
                               image=self.images[pick['use'] and code in pick['values']])

    def on_field(self):
        pick = self.picks[self.current]
        pick['field'] = '' if self.field.get() == self.WHOLE else self.field.get()
        pick['values'] = {v[0] for v in listbuild.values_of(self.source, self.current, pick['field'])[:60]} if pick['field'] else set()
        pick['ask'].discard(pick['field'])
        pick['use'] = True
        self.show_class(self.current)
        self.refresh()

    def click_class(self, e):
        name = self.classes.identify_row(e.y)
        if name and 'image' in str(self.classes.identify_element(e.x, e.y)):
            pick = self.picks[name]
            pick['use'] = not self.count(name)
            if pick['use'] and pick['field'] and not pick['values']:
                pick['values'] = {v[0] for v in listbuild.values_of(self.source, name, pick['field'])}
            self.classes.selection_set(name)
            self.show_class(name)
            self.refresh()
            return 'break'

    def click(self, e, tree, key):
        iid = tree.identify_row(e.y)
        if not iid:
            return
        pick = self.picks[self.current]
        value = self.rows[int(iid)][0] if key == 'values' else iid
        if key == 'values' and not pick['use']:
            pick['use'], pick['values'] = True, set()
        pick[key] ^= {value}
        tree.item(iid, image=self.images[value in pick[key]])
        self.refresh()
        return 'break'

    def all_values(self, on):
        pick = self.picks[self.current]
        pick['use'] = on
        pick['values'] = {r[0] for r in self.rows} if on else set()
        self.show_values()
        self.refresh()

    def only_used(self):
        """Keep the values that appear in the data, and drop classes with nothing in them."""
        for name, pick in self.picks.items():
            if pick['field']:
                pick['values'] = {c for c, _, n in listbuild.values_of(self.source, name, pick['field']) if n}
                pick['use'] = bool(pick['values'])
        self.show_class(self.current)
        self.refresh()

    def ok(self):
        if not self.refresh():
            self.note.config(text='Tick at least one feature class.')
            return
        block = '' if self.block.get() == '(none)' else self.block.get()
        self.result = listbuild.build(self.source, self.picks, block, self.slopes.get())
        self.destroy()


class GroupChooser(Dialog):
    """Pick which groups go into a saved list file."""

    def __init__(self, parent, schema):
        super().__init__(parent, 'Save list to file')
        self.label(self.body, 'Which groups should this file contain?', fg=TEXT,
                   font=semi(11)).pack(anchor='w', pady=(0, 8))
        self.vars = []
        for name in sch.groups(schema):
            n = sum(1 for l in schema['layers'] if sch.group_of(l) == name)
            var = tk.BooleanVar(value=True)
            tk.Checkbutton(self.body, text='%s   (%d)' % (name, n), variable=var, bg=BG, fg='#3b424a',
                           selectcolor='#ffffff', activebackground=BG, activeforeground=TEXT,
                           font=(FONT, 10)).pack(anchor='w')
            self.vars.append((name, var))
        row = tk.Frame(self.body, bg=BG)
        row.pack(anchor='w', pady=(8, 0))
        make_button(row, 'All', lambda: self.set_all(True), padx=9, pady=4).pack(side='left', padx=(0, 4))
        make_button(row, 'None', lambda: self.set_all(False), padx=9, pady=4).pack(side='left')
        self.ok_cancel('Save…')

    def set_all(self, value):
        for _, var in self.vars:
            var.set(value)

    def ok(self):
        self.result = [name for name, var in self.vars if var.get()]
        self.destroy()


class StartDialog(Dialog):
    """First start: pick the list that suits the work. The result is its name."""

    def __init__(self, parent, now):
        super().__init__(parent, 'Welcome to GlyphPDF')
        self.label(self.body, 'What will you mark on maps?', fg=TEXT, font=semi(13)).pack(anchor='w')
        self.label(self.body, 'This only sets the list of things to draw. Change it whenever you like, or build your own.', fg=MUTED,
                   font=(FONT, 9)).pack(anchor='w', pady=(2, 10))
        self.pick = tk.StringVar(value=starters.names()[0])
        for name, about, *_ in starters.LISTS:
            row = tk.Frame(self.body, bg=BG)
            row.pack(anchor='w', fill='x')
            tk.Radiobutton(row, text=name, value=name, variable=self.pick, bg=BG, fg=TEXT, selectcolor='#ffffff', activebackground=BG,
                           font=semi(10)).pack(anchor='w')
            self.label(row, about, fg=MUTED, font=(FONT, 9)).pack(anchor='w', padx=(24, 0), pady=(0, 6))
        self.label(self.body, 'Have a feature list or geodatabase from your office? Load it under Setup > Feature List.', fg=MUTED,
                   font=(FONT, 9)).pack(anchor='w', pady=(4, 0))
        self.ok_cancel('Start')

    def ok(self):
        self.result = self.pick.get()
        self.destroy()


class BlockDialog(Dialog):
    """Map settings: the block, site or project name, the only thing a map needs."""

    def __init__(self, parent, app):
        super().__init__(parent, 'Map settings')
        self.app = app
        self.var = tk.StringVar(value=app.block)
        self.label(self.body, app.job[0]).pack(anchor='w')
        self.first = self.entry(self.body, self.var, 34)
        self.first.pack(anchor='w', ipady=3, pady=(4, 6))
        self.label(self.body, 'Stamped on every markup drawn on this map.', fg=MUTED, font=(FONT, 9)).pack(anchor='w')
        self.ok_cancel()
        self.bind('<Return>', lambda e: self.ok())

    def ok(self):
        new = {k: v for k, v in self.app.pvals.items() if k != sch.block_field(self.app.schema)}
        if self.var.get().strip():
            new[sch.block_field(self.app.schema)] = self.var.get().strip()
        self.app.set_map_values(new)
        self.app.mark_dirty()
        self.result = True
        self.destroy()


class ReviewDialog(Dialog):
    """What looks unfinished before sending. The result is True to carry on."""

    def __init__(self, parent, app, found, action):
        super().__init__(parent, 'Check before sending' if action else 'Check markups')
        self.app, self.found = app, found
        n = len({i for _, ids in found for i in ids})
        self.label(self.body, '%d markup%s may need another look' % (n, '' if n == 1 else 's'), fg=TEXT, font=semi(12)).pack(anchor='w')
        self.label(self.body, 'Pick a line and choose Show on map. Nothing is changed for you.', fg=MUTED,
                   font=(FONT, 9)).pack(anchor='w', pady=(2, 8))
        self.list = ttk.Treeview(self.body, columns=('n',), show='tree', height=min(12, max(4, len(found))), selectmode='browse')
        self.list.column('#0', width=440)
        self.list.column('n', width=60, anchor='e')
        self.list.pack(fill='both', expand=True)
        for i, (text, ids) in enumerate(found):
            self.list.insert('', 'end', iid=str(i), text='  ' + text, values=(len(ids),))
        self.list.selection_set('0')
        self.list.bind('<Double-1>', lambda e: self.show())
        self.note = self.label(self.body, '', fg=MUTED, font=(FONT, 9))
        self.note.pack(anchor='w', pady=(6, 0))
        make_button(self.buttons, 'Close' if action is None else 'Go back', self.cancel).pack(side='right')
        if action:
            make_button(self.buttons, action, self.ok).pack(side='right', padx=(0, 8))
        make_button(self.buttons, 'Show on map', self.show, True).pack(side='left')

    def show(self):
        picked = self.list.selection()
        if picked and any(self.app.show_markup(i) for i in self.found[int(picked[0])][1]):
            self.cancel()
        else:
            self.note.config(text='That markup is on another map or page.')

    def ok(self):
        self.result = True
        self.destroy()


class ProjectDialog(Dialog):
    """UTM zone and, only if the PDF is not georeferenced, control points. Rarely needed."""

    def __init__(self, parent, app):
        super().__init__(parent, 'Georeferencing')
        self.app = app
        b = self.body
        self.first = None
        base = 0
        auto = app.auto_zone()
        self.zone = tk.StringVar(value='Auto' if app.zone is None else str(app.zone))
        self.label(b, 'UTM zone (NAD83)').grid(row=base + 0, column=0, sticky='w', pady=(12, 4))
        zrow = tk.Frame(b, bg=BG)
        zrow.grid(row=base + 0, column=1, sticky='w', pady=(12, 4))
        self.manual = any(len(v) >= 1 for v in app.gcps.values())
        ttk.Combobox(zrow, textvariable=self.zone, state='disabled' if self.manual else 'readonly', width=8,
                     values=['Auto'] + [str(z) for z in range(7, 23)]).pack(side='left')
        note = ('   set by the control points' if self.manual else
                '   Auto = zone %s for this map' % auto if auto else '   set when you add control points')
        self.label(zrow, note, fg=MUTED, font=(FONT, 9)).pack(side='left')
        self.label(b, 'Georeferencing', fg=TEXT, font=semi(11)).grid(
            row=base + 1, column=0, columnspan=2, sticky='w', pady=(16, 2))
        self.label(b, app.georef_summary(), justify='left', wraplength=520).grid(
            row=base + 2, column=0, columnspan=2, sticky='w')
        gcps = app.gcps.get(app.page_index, [])
        self.label(b, 'Manual control points on this page: %d' % len(gcps), fg=MUTED).grid(
            row=base + 3, column=0, columnspan=2, sticky='w', pady=(10, 4))
        row = tk.Frame(b, bg=BG)
        row.grid(row=base + 4, column=0, columnspan=2, sticky='w')
        make_button(row, 'Add control point…', self.add_gcp, padx=9, pady=5).pack(side='left', padx=(0, 4))
        make_button(row, 'Clear control points', self.clear_gcps, padx=9, pady=5).pack(side='left')
        self.label(b, 'Only needed when the PDF has no built-in georeferencing. Click a known spot on the\n'
                      'map, type its UTM easting and northing, and repeat for at least two spots.',
                   fg=MUTED, font=(FONT, 9), justify='left').grid(row=base + 5, column=0, columnspan=2, sticky='w', pady=(6, 0))
        self.ok_cancel()
        self.bind('<Return>', lambda e: self.ok())

    def apply(self):
        if not self.manual:
            self.app.zone = None if self.zone.get() == 'Auto' else int(self.zone.get())
        self.app.mark_dirty()

    def add_gcp(self):
        self.apply()
        self.result = 'gcp'
        self.destroy()

    def clear_gcps(self):
        self.apply()
        self.app.gcps.pop(self.app.page_index, None)
        self.app.view_force = True
        self.app.mark_dirty()
        self.result = 'reopen'
        self.destroy()

    def ok(self):
        self.apply()
        self.result = 'ok'
        self.destroy()


class ExportDialog(Dialog):
    """Which markups to export."""

    def __init__(self, parent, app, counts, title):
        super().__init__(parent, title)
        b = self.body
        self.label(b, 'What should go in it?', fg=TEXT, font=semi(11)).pack(anchor='w', pady=(0, 6))
        texts = {'map': 'Markups on this map', 'block': 'Markups for %s %s' % (app.job[1], app.block or '(none set)'),
                 'all': 'The whole library'}
        first = next((k for k in ('map', 'block', 'all') if counts.get(k)), 'all')
        self.scope = tk.StringVar(value=first)
        for key in ('map', 'block', 'all'):
            if key not in counts:
                continue
            tk.Radiobutton(b, text='%s   (%d)' % (texts[key], counts[key]), value=key, variable=self.scope,
                           state='normal' if counts[key] else 'disabled', bg=BG, fg='#3b424a', selectcolor='#ffffff',
                           activebackground=BG, activeforeground=TEXT, font=(FONT, 10)).pack(anchor='w')
        self.app = app
        self.ok_cancel('Continue')
        self.bind('<Return>', lambda e: self.ok())

    def ok(self):
        self.result = self.scope.get()
        self.destroy()


class ImportDialog(Dialog):
    """Say what the shapes in a file are, a whole row at a time. Returns {plan, block}."""
    AS_FILE, LEAVE_OUT, MATCHED = 'New type, as it looks in the file', "Don't import", 'As matched by the file'

    def __init__(self, parent, app, shapes, source):
        super().__init__(parent, 'Import ' + os.path.basename(source))
        self.app, self.shapes, self.schema = app, shapes, app.schema
        self.rules = app.settings.get('import_rules') or {}
        self.matches = [interchange.match_layer(s, self.schema) for s in shapes]
        self.rows, self.images, self.keep, self.loading = [], {}, {}, False
        self.usable = importer.fields(shapes)
        b = self.body
        self.label(b, '%d shape%s. Pick what each row is; select several rows to set them together.' % (
            len(shapes), '' if len(shapes) == 1 else 's'), fg=TEXT, font=semi(11)).grid(row=0, column=0, columnspan=2, sticky='w')
        top = tk.Frame(b, bg=BG)
        top.grid(row=1, column=0, columnspan=2, sticky='we', pady=(8, 8))
        self.ways = dict(importer.ways(shapes))
        by = importer.best_way(shapes, self.schema, self.rules)
        self.by = tk.StringVar(value=next(t for t, v in self.ways.items() if v == by))
        self.label(top, 'One row per').pack(side='left', padx=(0, 8))
        box = ttk.Combobox(top, textvariable=self.by, values=list(self.ways), state='readonly', width=24, font=(FONT, 10))
        box.pack(side='left')
        box.bind('<<ComboboxSelected>>', lambda e: self.fill())
        self.label(top, app.job[0]).pack(side='left', padx=(24, 8))
        field = next((f for f in self.usable if importer.norm(f) in (
            'block', 'blockname', 'blockid', 'planlabel', 'cutblock', importer.norm(app.job[0]), importer.norm(app.job[1]))), None)
        self.block = tk.StringVar(value='[%s]' % field if field else app.block or importer.BLANK)
        ttk.Combobox(top, textvariable=self.block, values=self.sources(), width=22, font=(FONT, 10)).pack(side='left')

        hold = tk.Frame(b, bg=BG)
        hold.grid(row=2, column=0, sticky='nswe')
        self.tree = ttk.Treeview(hold, columns=('n', 'to', 'label'), height=17, selectmode='extended', style='Contents.Treeview')
        for key, text, width, anchor in (('#0', 'In the file', 250, 'w'), ('n', 'Shapes', 60, 'e'),
                                         ('to', 'Becomes', 220, 'w'), ('label', 'Map label', 120, 'w')):
            self.tree.heading(key, text=text, anchor=anchor)
            self.tree.column(key, width=width, anchor=anchor)
        bar = ttk.Scrollbar(hold, orient='vertical', command=self.tree.yview)
        self.tree.config(yscrollcommand=bar.set)
        self.tree.pack(side='left', fill='both', expand=True)
        bar.pack(side='left', fill='y')
        self.tree.bind('<<TreeviewSelect>>', lambda e: self.show())
        self.tree.bind('<Control-a>', lambda e: (self.tree.selection_set(self.tree.get_children()), 'break')[1])
        self.side = tk.Frame(b, bg=BG, width=300)
        self.side.grid(row=2, column=1, sticky='ns', padx=(18, 0))
        self.side.pack_propagate(False)
        self.remember = tk.BooleanVar(value=True)
        tk.Checkbutton(b, text='Remember these choices for the next file', variable=self.remember, bg=BG, fg='#3b424a',
                       selectcolor='#ffffff', activebackground=BG, font=(FONT, 10)).grid(row=3, column=0, sticky='w', pady=(10, 0))
        self.ok_cancel('Import')
        self.fill()

    def sources(self, *first):
        return list(first or (importer.BLANK,)) + [importer.NAME, importer.FOLDER] + ['[%s]' % f for f in self.usable]

    def fill(self):
        self.rows = [[r, importer.start(r, self.shapes, self.schema, self.rules, self.matches)]
                     for r in importer.rows(self.shapes, self.ways[self.by.get()])]
        self.tree.delete(*self.tree.get_children())
        for i, (row, _) in enumerate(self.rows):
            self.tree.insert('', 'end', iid=str(i), text='  ' + row['label'], image=self.picture(importer.new_type(row, self.shapes)))
            self.refresh(i)
        first = next((i for i, (_, s) in enumerate(self.rows) if s['to'] == importer.NEW), 0)
        self.tree.selection_set(str(first))
        self.tree.see(str(first))

    def picture(self, lyr, w=30, h=20):
        key = json.dumps([w, lyr['geometry'], lyr['color'], lyr['width'], lyr.get('style')], sort_keys=True)
        if key not in self.images:
            self.images[key] = ImageTk.PhotoImage(symbols.swatch(lyr, w, h, bg='#ffffff'))
        return self.images[key]

    def type_name(self, to):
        return {importer.NEW: self.AS_FILE, importer.SKIP: self.LEAVE_OUT, importer.AUTO: self.MATCHED}.get(to) or \
            next((l['name'] for l in self.schema['layers'] if l['id'] == to), '')

    def refresh(self, i):
        row, s = self.rows[i]
        to = self.type_name(s['to'])
        if s['to'] == importer.AUTO:
            names = list(dict.fromkeys(self.matches[k][0]['name'] for k in row['items']))
            to = names[0] if len(names) == 1 else '%d types, as matched' % len(names)
        elif s['to'] == importer.NEW:
            to = 'New type, same look'
        label = '' if s['to'] == importer.SKIP or s['label'] == importer.NONE else s['label']
        self.tree.item(str(i), values=(len(row['items']), to, label))

    def picked(self):
        return [int(i) for i in self.tree.selection()]

    def show(self):
        """The right-hand side: everything that can be set for the selected rows."""
        for w in self.side.winfo_children():
            w.destroy()
        chosen = self.picked()
        if not chosen:
            return
        row, s = self.rows[chosen[0]]
        chosen = [i for i in chosen if self.rows[i][0]['geometry'] == row['geometry']]
        b = self.side
        self.label(b, row['label'] if len(chosen) == 1 else '%d rows (%ss)' % (len(chosen), row['geometry']), fg=TEXT,
                   font=semi(11), wraplength=290, justify='left').pack(anchor='w')
        kinds = importer.allowed(row['geometry'], [self.shapes[k] for i in chosen for k in self.rows[i][0]['items']])
        names = {}
        for kind in kinds:
            for l in self.schema['layers']:
                if l['geometry'] == kind:
                    names[l['name'] if kind == row['geometry'] or kind == 'slope' else '%s  (as %s)' % (l['name'], 'an area' if kind == 'polygon' else 'an outline')] = l['id']
        extra = {self.AS_FILE: importer.NEW, self.LEAVE_OUT: importer.SKIP}
        if all(self.matches[k][0] for i in chosen for k in self.rows[i][0]['items']):
            extra[self.MATCHED] = importer.AUTO
        names = {**extra, **names}

        def choice(title, current, values, done, readonly=False):
            self.label(b, title).pack(anchor='w', pady=(10, 2))
            var = tk.StringVar(value=current)
            w = ttk.Combobox(b, textvariable=var, values=values, state='readonly' if readonly else 'normal', font=(FONT, 10), height=18)
            w.pack(fill='x')

            def commit(e=None):
                if var.get().strip() != current or e is None:
                    done(var.get().strip())
            w.bind('<<ComboboxSelected>>', commit)
            if not readonly:
                w.bind('<KeyRelease>', commit)
            return w

        def become(name):
            for i in chosen:
                self.rows[i][1] = importer.choose(self.rows[i][0], names[name], self.shapes, self.schema)
                self.refresh(i)
            self.show()
        choice('Becomes', next((n for n, v in names.items() if v == s['to']), self.AS_FILE), list(names), become, True)
        lyr = next((l for l in self.schema['layers'] if l['id'] == s['to']), None)
        look = lyr or (importer.new_type(row, self.shapes) if s['to'] == importer.NEW else None)
        if look:
            tk.Label(b, image=self.picture(look, 120, 44), bg=BG).pack(anchor='w', pady=(8, 0))
        if s['to'] == importer.SKIP:
            return

        def setter(part, key=None):
            def done(text):
                text = text or importer.BLANK
                for i in chosen:
                    target = self.rows[i][1]
                    if key is None:
                        target[part] = text
                    elif target['to'] == s['to']:
                        target[part][key] = text
                    self.refresh(i)
            return done
        kind = lyr['geometry'] if lyr else row['geometry']
        firsts = (importer.USUAL, importer.NONE) if kind in ('point', 'slope') or s['to'] == importer.AUTO else (importer.NONE,)
        choice('Map label', s['label'], self.sources(*firsts), setter('label'))
        if kind == 'slope' and row['geometry'] == 'point':
            choice('Direction (0 = north, 90 = east)', s['angle'], self.sources(), setter('angle'))
        for fld in lyr['fields'] if lyr else []:
            choice(fld.get('label') or fld['name'], s['fields'].get(fld['name'], importer.BLANK),
                   self.sources() + list(fld['choices']), setter('fields', fld['name']))
        self.label(b, 'Name, Folder and [fields] come from the file.\nAnything else you type goes on every shape.', fg=MUTED,
                   font=(FONT, 9), justify='left').pack(anchor='w', pady=(12, 0))

    def ok(self):
        if all(s['to'] == importer.SKIP for _, s in self.rows):
            messagebox.showinfo(APP, "Every row is set to Don't import.", parent=self)
            return
        bad = [r['label'] for r, s in self.rows if s['angle'] == importer.BLANK and r['geometry'] == 'point'
               and any(l['id'] == s['to'] and l['geometry'] == 'slope' for l in self.schema['layers'])]
        if bad:
            messagebox.showinfo(APP, 'Slope points need a direction. Choose the field that holds it for:\n\n' + '\n'.join(bad[:8]), parent=self)
            return
        if self.remember.get():
            for row, s in self.rows:
                if row['label'] != '(none)' and s['to'] != importer.AUTO and importer.norm(row['label']):
                    self.rules.pop(importer.rule_key(row), None)
                    self.rules[importer.rule_key(row)] = importer.rule(row, s, self.schema)
            self.app.settings['import_rules'] = dict(list(self.rules.items())[-500:])
        self.result = {'plan': [tuple(r) for r in self.rows], 'block': self.block.get().strip()}
        self.destroy()


class ChangeDialog(Dialog):
    """Change the type, label, details or block of many markups at once."""
    SAME = '(no change)'

    def __init__(self, parent, app, feats):
        super().__init__(parent, 'Change %d markup%s' % (len(feats), '' if len(feats) == 1 else 's'))
        self.app, self.feats = app, feats
        self.layers = {l['id']: l for l in app.schema['layers']}
        self.geoms = {self.layers[f['layer']]['geometry'] for f in feats}
        self.same_kind = [l for l in app.schema['layers'] if l['geometry'] in self.geoms] if len(self.geoms) == 1 else []
        self.to = tk.StringVar(value=self.SAME)
        self.text = tk.StringVar(value=self.SAME)
        self.blockv = tk.StringVar(value=self.SAME)
        self.vars = {}
        b = self.body
        b.columnconfigure(1, weight=1)
        types = collections.Counter(self.layers[f['layer']]['name'] for f in feats)
        self.label(b, ',  '.join('%s (%d)' % t for t in types.most_common(5)) + (' …' if len(types) > 5 else ''), fg=MUTED,
                   font=(FONT, 9), wraplength=420, justify='left').grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 10))
        self.label(b, 'Feature type').grid(row=1, column=0, sticky='w', pady=4, padx=(0, 14))
        box = ttk.Combobox(b, textvariable=self.to, values=[self.SAME] + [l['name'] for l in self.same_kind], width=34, height=18,
                           state='readonly' if self.same_kind else 'disabled', font=(FONT, 10))
        box.grid(row=1, column=1, sticky='we')
        box.bind('<<ComboboxSelected>>', lambda e: self.fill())
        if not self.same_kind:
            self.label(b, 'Points, lines and areas are mixed here. Select one kind to change its type.', fg=MUTED,
                       font=(FONT, 9)).grid(row=2, column=1, sticky='w')
        self.label(b, 'Map label').grid(row=3, column=0, sticky='w', pady=4, padx=(0, 14))
        ttk.Combobox(b, textvariable=self.text, values=(self.SAME, importer.USUAL, importer.NONE, 'Feature type', app.job[0]),
                     font=(FONT, 10)).grid(row=3, column=1, sticky='we')
        self.label(b, app.job[0]).grid(row=4, column=0, sticky='w', pady=4, padx=(0, 14))
        ttk.Combobox(b, textvariable=self.blockv, values=[self.SAME] + ([app.block] if app.block else []),
                     font=(FONT, 10)).grid(row=4, column=1, sticky='we')
        self.more = []
        self.fill()
        self.ok_cancel('Change all')

    def target(self):
        return next((l for l in self.same_kind if l['name'] == self.to.get()), None)

    def fill(self):
        """Details can be set for all when the markups are, or become, one type."""
        for w in self.more:
            w.destroy()
        self.vars, self.more = {}, []
        ids = {f['layer'] for f in self.feats}
        lyr = self.target() or (self.layers[next(iter(ids))] if len(ids) == 1 else None)
        for r, fld in enumerate(lyr['fields'] if lyr else []):
            name = self.label(self.body, fld.get('label') or fld['name'])
            name.grid(row=r + 5, column=0, sticky='w', pady=4, padx=(0, 14))
            self.vars[fld['name']] = (fld, tk.StringVar(value=self.SAME))
            box = ttk.Combobox(self.body, textvariable=self.vars[fld['name']][1], values=[self.SAME] + list(fld['choices']),
                               state='readonly' if fld['choices'] else 'normal', font=(FONT, 10))
            box.grid(row=r + 5, column=1, sticky='we')
            self.more += [name, box]

    def ok(self):
        values = {}
        for name, (fld, var) in self.vars.items():
            if var.get() == self.SAME:
                continue
            values[name], bad = importer.fit(fld, var.get())
            if bad:
                messagebox.showinfo(APP, '%s must be a number.' % (fld.get('label') or name), parent=self)
                return
        to, text, block = self.target(), self.text.get(), self.blockv.get()
        if not to and not values and text == self.SAME and block == self.SAME:
            self.cancel()
            return
        self.result = {'to': to, 'values': values, 'label': None if text == self.SAME else text.strip(),
                       'block': None if block == self.SAME else block.strip()}
        self.destroy()


class InventoryDialog(Dialog):
    """Everything in the library, by the PDF it was drawn on (or the file it was imported from)."""

    def __init__(self, parent, app):
        super().__init__(parent, 'Markup inventory')
        self.app = app
        b = self.body
        top = tk.Frame(b, bg=BG)
        top.pack(fill='x', pady=(0, 8))
        self.summary = self.label(top, '', fg=TEXT, font=semi(11))
        self.summary.pack(side='left')
        self.group = tk.StringVar(value='Source PDF')
        box = ttk.Combobox(top, textvariable=self.group, values=('Source PDF', self.app.job[1].capitalize()), state='readonly', width=14)
        box.pack(side='right')
        box.bind('<<ComboboxSelected>>', lambda e: self.fill())
        self.label(top, 'Group by').pack(side='right', padx=(0, 8))
        holder = tk.Frame(b, bg=BG)
        holder.pack(fill='both', expand=True)
        cols = ('n', 'blocks', 'by', 'first', 'last')
        self.tree = ttk.Treeview(holder, columns=cols, height=18, selectmode='extended')
        for key, text, width, anchor in (('#0', 'Source / feature type', 380, 'w'), ('n', 'Markups', 70, 'e'),
                                         ('blocks', self.app.job[1].capitalize(), 150, 'w'), ('by', 'Drawn by', 110, 'w'),
                                         ('first', 'First', 90, 'w'), ('last', 'Last edited', 90, 'w')):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor)
        sb = ttk.Scrollbar(holder, orient='vertical', command=self.tree.yview)
        self.tree.config(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.tree.pack(side='left', fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', lambda e: self.show_selection())
        self.note = self.label(b, 'Select one or more rows. A source row means everything from it; a row under it '
                                  'means just that feature type.', fg=MUTED, font=(FONT, 9))
        self.note.pack(anchor='w', pady=(8, 0))
        for text, cmd, strong in (('Close', self.cancel, False),
                                  ('Back up whole library…', self.backup_all, False),
                                  ('Inventory to CSV…', self.to_csv, False),
                                  ('Save selected as library…', self.save_selected, False),
                                  ('Export selected…', self.export_selected, False),
                                  ('Delete selected…', self.delete_selected, True)):
            make_button(self.buttons, text, cmd, strong, padx=10).pack(side='right', padx=(6, 0))
        self.rows = {}
        self.fill()

    # ----- data
    def source_of(self, rec):
        if self.group.get() != 'Source PDF':
            return (rec.get('values') or {}).get(sch.block_field(self.app.schema)) or '(no %s)' % self.app.job[1]
        return self.app.source_name(rec)

    def fill(self):
        app = self.app
        app.flush_view()
        layers = {l['id']: l['name'] for l in app.schema['layers']}
        block_field = sch.block_field(app.schema)
        groups = {}
        for rec in app.lib.live():
            groups.setdefault(self.source_of(rec), {}).setdefault(layers.get(rec.get('layer'), '(type removed from the list)'), []).append(rec)
        self.tree.delete(*self.tree.get_children())
        self.rows = {}

        def stats(recs):
            blocks = sorted({(r.get('values') or {}).get(block_field) for r in recs} - {None, ''})
            by = sorted({r.get('by') for r in recs} - {None, ''})
            first = min((str(r.get('created', ''))[:10] for r in recs), default='')
            last = max((str(r.get('modified', ''))[:10] for r in recs), default='')
            shown = ', '.join(blocks[:4]) + (' +%d' % (len(blocks) - 4) if len(blocks) > 4 else '')
            return (len(recs), shown, ', '.join(by[:2]), first, last)
        total = 0
        for k, (src, types) in enumerate(sorted(groups.items(), key=lambda kv: kv[0].lower())):
            everything = [r for recs in types.values() for r in recs]
            top = self.tree.insert('', 'end', iid='g%d' % k, text=' ' + src, values=stats(everything), open=False)
            self.rows[top] = [r['id'] for r in everything]
            total += len(everything)
            for m, (tname, recs) in enumerate(sorted(types.items())):
                child = self.tree.insert(top, 'end', iid='g%d_%d' % (k, m), text=tname, values=stats(recs))
                self.rows[child] = [r['id'] for r in recs]
        self.summary.config(text='%s  -  %d markup%s from %d %s' % (
            app.lib.data.get('name') or 'Library', total, '' if total == 1 else 's', len(groups),
            (self.app.job[1] if self.group.get() != 'Source PDF' else 'source') + ('' if len(groups) == 1 else 's')))
        self.note.config(text='Library file: %s' % app.lib.path)

    def selected_ids(self):
        ids, seen = [], set()
        for iid in self.tree.selection():
            for fid in self.rows.get(iid, []):
                if fid not in seen:
                    seen.add(fid)
                    ids.append(fid)
        return ids

    def selected_name(self):
        sel = self.tree.selection()
        if len(sel) == 1:
            top = sel[0].split('_')[0]
            text = self.tree.item(top, 'text').strip()
            return re.sub(r'[^A-Za-z0-9 _.-]+', '_', os.path.splitext(text)[0]).strip() or 'selection'
        return 'selection'

    def show_selection(self):
        n = len(self.selected_ids())
        self.note.config(text='%d markup%s selected.' % (n, '' if n == 1 else 's') if n else
                         'Library file: %s' % self.app.lib.path)

    def need_selection(self):
        ids = self.selected_ids()
        if not ids:
            messagebox.showinfo(APP, 'Select one or more rows first.', parent=self)
        return ids

    # ----- actions
    def delete_selected(self):
        ids = self.need_selection()
        if not ids:
            return
        names = [self.tree.item(i, 'text').strip() for i in self.tree.selection()][:6]
        if not messagebox.askyesno(APP, 'Delete %d markup%s from the library?\n\n%s\n\nThey disappear from every map. '
                                   'A backup of the library as it is now is kept first, so this can be undone with '
                                   'File > Library > Restore from a backup.' % (
                                       len(ids), '' if len(ids) == 1 else 's', '\n'.join(names)), parent=self):
            return
        app = self.app
        app.save()
        app.lib._last_backup = 0        # force a backup copy of the library as it stands
        app.lib.dirty = True
        if not app.save(announce=True):
            return
        for fid in ids:
            app.lib.delete(fid)
        app.features = [f for f in app.features if f['id'] not in set(ids)]
        for fid in ids:
            app.view_sig.pop(fid, None)
            app.view_pts.pop(fid, None)
        app.selected = None
        app.undo_stack, app.redo_stack = [], []
        app.save()
        app.update_counts()
        app.redraw()
        self.fill()

    def export_selected(self):
        ids = self.need_selection()
        if not ids:
            return
        feats, kept, loose = self.app.records_to_features(ids)
        if not feats:
            messagebox.showinfo(APP, 'None of those markups are georeferenced, so there is nothing to export.', parent=self)
            return
        what = 'inventory selection: ' + ', '.join(self.tree.item(i, 'text').strip() for i in self.tree.selection())[:300]
        self.app.write_zip(feats, kept, loose, self.selected_name(), what, parent=self)

    def save_selected(self):
        ids = self.need_selection()
        if not ids:
            return
        path = filedialog.asksaveasfilename(parent=self, initialdir=self.app.start_dir(), defaultextension=library.EXT,
                                            initialfile=self.selected_name() + library.EXT,
                                            filetypes=[('GlyphPDF library', '*' + library.EXT)])
        if not path:
            return
        if os.path.abspath(path) == os.path.abspath(self.app.lib.path):
            messagebox.showwarning(APP, 'Pick a different name: that is the library you are working in.', parent=self)
            return
        try:
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(self.app.lib.subset(ids, os.path.splitext(os.path.basename(path))[0]).to_text())
        except OSError as exc:
            messagebox.showerror(APP, 'Could not write that file.\n\n%s' % exc, parent=self)
            return
        self.note.config(text='Saved %d markups to %s' % (len(ids), path))

    def backup_all(self):
        app = self.app
        if not app.save(announce=True):
            return
        path = filedialog.asksaveasfilename(
            parent=self, initialdir=app.start_dir(), defaultextension=library.EXT,
            initialfile='%s backup %s%s' % (app.lib.data.get('name') or 'Glyph Library',
                                           datetime.date.today().strftime('%Y-%m-%d'), library.EXT),
            filetypes=[('GlyphPDF library', '*' + library.EXT)])
        if not path or os.path.abspath(path) == os.path.abspath(app.lib.path):
            return
        try:
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(app.lib.to_text())
            library._read_file(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror(APP, 'The backup could not be written.\n\n%s' % exc, parent=self)
            return
        self.note.config(text='Backed up %d markups to %s' % (len(app.lib.live()), path))

    def to_csv(self):
        app = self.app
        path = filedialog.asksaveasfilename(parent=self, initialdir=app.start_dir(), defaultextension='.csv',
                                            initialfile='%s inventory.csv' % (app.lib.data.get('name') or 'GlyphPDF'),
                                            filetypes=[('CSV file', '*.csv')])
        if not path:
            return
        layers = {l['id']: l for l in app.schema['layers']}
        pf = [p['name'] for p in app.schema['project_fields']]
        try:
            with open(path, 'w', newline='', encoding='utf-8-sig') as handle:
                w = csv.writer(handle)
                w.writerow(['Source', 'Feature type', 'Group'] + pf + ['Attributes', 'Longitude', 'Latitude',
                           'Georeferenced', 'This map only', 'Drawn by', 'Created', 'Last edited', 'Markup id'])
                for rec in sorted(app.lib.live(), key=lambda r: (app.source_name(r).lower(), str(r.get('created')))):
                    lyr = layers.get(rec.get('layer'))
                    geo_ok = rec.get('space') == 'geo'
                    xs = [p[0] for p in rec.get('pts') or [[0, 0]]]
                    ys = [p[1] for p in rec.get('pts') or [[0, 0]]]
                    vals = rec.get('values') or {}
                    w.writerow([app.source_name(rec), lyr['name'] if lyr else '', sch.group_of(lyr) if lyr else ''] +
                               [vals.get(k, '') for k in pf] +
                               ['; '.join('%s=%s' % kv for kv in (rec.get('attrs') or {}).items() if kv[1] != ''),
                                '%.7f' % (sum(xs) / len(xs)) if geo_ok else '', '%.7f' % (sum(ys) / len(ys)) if geo_ok else '',
                                'yes' if geo_ok else 'no', 'yes' if rec.get('only') else '', rec.get('by', ''),
                                rec.get('created', ''), rec.get('modified', ''), rec['id']])
        except OSError as exc:
            messagebox.showerror(APP, 'Could not write that file.\n\n%s' % exc, parent=self)
            return
        self.note.config(text='Inventory written to %s' % path)


class GcpDialog(Dialog):
    def __init__(self, parent, zone, zone_locked):
        super().__init__(parent, 'Control point')
        self.e = tk.StringVar()
        self.n = tk.StringVar()
        self.zone = tk.StringVar(value=str(zone))
        b = self.body
        self.label(b, 'NAD83 UTM coordinates of the spot you clicked').grid(
            row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
        self.label(b, 'UTM zone').grid(row=1, column=0, sticky='w', pady=4, padx=(0, 12))
        ttk.Combobox(b, textvariable=self.zone, values=[str(z) for z in range(7, 23)], width=6,
                     state='disabled' if zone_locked else 'readonly').grid(row=1, column=1, sticky='w')
        self.label(b, 'Easting (m)').grid(row=2, column=0, sticky='w', pady=4, padx=(0, 12))
        self.first = self.entry(b, self.e, 18)
        self.first.grid(row=2, column=1, sticky='w', ipady=3)
        self.label(b, 'Northing (m)').grid(row=3, column=0, sticky='w', pady=4)
        self.entry(b, self.n, 18).grid(row=3, column=1, sticky='w', ipady=3)
        self.err = self.label(b, '', fg='#b3261e')
        self.err.grid(row=4, column=0, columnspan=2, sticky='w')
        self.ok_cancel()
        self.bind('<Return>', lambda ev: self.ok())

    def ok(self):
        e, n = export._number(self.e.get()), export._number(self.n.get())
        if e is None or n is None or not (100000 <= e <= 900000) or not (0 < n < 10000000):
            self.err.config(text='Enter a valid UTM easting and northing in metres.')
            return
        self.result = (e, n, int(self.zone.get()))
        self.destroy()


# ==========================================================================
# Main application
# ==========================================================================
class Glyph(opening.Opening):
    def __init__(self, root):
        self.root = root
        root.title(APP)
        set_icon(root)
        try:
            root.iconbitmap(default=resource('glyph.ico'))
        except tk.TclError:
            pass
        self.settings_path = os.path.join(own_folder(), 'settings.json')
        self.old_settings_path = os.path.join(before(), 'Glyph Plan', 'settings.json')
        self.settings = self.read_settings()
        root.geometry(self.settings.get('geometry', '1320x860'))
        root.minsize(960, 600)
        root.configure(bg=BG)
        root.protocol('WM_DELETE_WINDOW', self.close_app)

        # document state
        self.doc = None
        self.pdf_path = None
        self.page_index = 0
        self.pdf_georefs = {}
        # library state: every markup lives in the library, in real-world coordinates
        self.lib = None
        self.fp = None              # fingerprint of the open PDF
        self.dirty = False
        self.pvals = {}             # job values stamped on new markups: block, licence, CP...
        self.zone = None
        self.gcps = {}              # page -> [[px, py, E, N], ...]
        self.features = []          # working copies, in page coordinates, of what shows on this page
        self.view_sig = {}          # id -> signature when loaded, to spot edits
        self.view_pts = {}
        self.view_force = False     # georeferencing changed: re-project everything on this page
        self.view_filter = 'all'    # all / map / block
        self.hidden = set(self.settings.get('hidden') or [])
        self.save_job = None
        self.open_library(self.settings.get('library') or self.default_library_path(), startup=True)
        self.undo_stack, self.redo_stack = [], []
        # view state
        self.scale = 1.0
        self.ox = self.oy = 0.0
        self.base_cache = None      # (PIL image, clip rect tuple, scale)
        self.base_photo = None
        self.frame = None
        self.sharp_job = None
        # interaction state
        self.mode = 'pan'
        self.layer_id = None
        self.draft = None           # list of page points while drawing
        self.ruler, self.ruled = 'line', None       # what Measure draws, and the finished measurement: its page points
        self.press = None
        self.pan_from = None
        self.selected = None
        self.drag_vertex = None
        self.space = False
        self.mouse = (0, 0)
        self.snap_on = tk.BooleanVar(value=bool(self.settings.get('snap', True)))
        self.drawn = None               # the markup just drawn, shown in the Attributes pane
        self.swatches = {}
        self.group_open = {}
        self.autosave_job = None
        self.pending_update = None      # (installer, sha256, version) once downloaded and verified
        self.relaunch = False
        self.updating = False
        self.update_declined = set()    # not asked about again until GlyphPDF is restarted

        self.view = None                # 'map' or 'doc'
        self.build_ui()
        self.start_opening(self.kit)
        self.refresh_attr_pane(force=True)
        self.refresh_palette()
        self.set_mode('pan')
        self.update_title()
        root.after_idle(self.restore_window_state)
        root.after(200, self.load_arg)
        root.after(400, self.take_requests)
        root.after(2500, lambda: self.auto_check(launching=True))
        self.tour = None
        if not self.settings.get('list_rev'):           # once: harvest methods grouped, the block and its reserves last
            self.settings['list_rev'] = 1
            newer = sch.refine(self.schema, add=not self.schema['databases'])
            if newer:
                self.reorder(newer, 'The Logging Plan list now has Harvest methods, and the block and its reserves are at the bottom.')
        if not self.settings.get('tour_done') and not self.lib.live() and self.view == 'map' and len(sys.argv) < 2:
            root.after(1200, self.first_run)       # a new tech, nothing drawn yet
        root.bind('<FocusIn>', self.on_focus, add='+')
        if self.lib_note:
            root.after(600, lambda: messagebox.showwarning(APP, self.lib_note, parent=self.root))

    @property
    def block(self):
        return self.pvals.get(sch.block_field(self.schema), '')

    @property
    def job(self):
        """(label, word, ask) for what the feature list calls the job: block, site, project..."""
        return sch.job_field(self.schema)

    @property
    def schema(self):
        return self.lib.schema

    @schema.setter
    def schema(self, value):
        self.lib.schema = value

    # ------------------------------------------------------------------ UI
    def build_ui(self):
        root = self.root
        style = ttk.Style()
        try:
            style.theme_use('clam')
        except tk.TclError:
            pass
        style.configure('Treeview', background=PANEL2, fieldbackground=PANEL2, foreground=TEXT,
                        borderwidth=0, rowheight=24, font=(FONT, 9), indent=10)
        style.configure('Contents.Treeview', background=PANEL2, fieldbackground=PANEL2, foreground=TEXT,
                        borderwidth=0, rowheight=26, font=(FONT, 9), indent=10)
        style.layout('Contents.Treeview', [('Treeview.treearea', {'sticky': 'nswe'})])
        style.configure('Treeview.Heading', background=PANEL, foreground='#3b424a', relief='flat',
                        font=semi(9), padding=(6, 4))
        style.map('Treeview.Heading', background=[('active', BTN)])
        style.map('Treeview', background=[('selected', BTN_ON)], foreground=[('selected', TEXT)])
        style.map('Contents.Treeview', background=[('selected', BTN_ON)], foreground=[('selected', TEXT)])
        for bar in ('Vertical.TScrollbar', 'Horizontal.TScrollbar'):
            style.configure(bar, background='#c9ced4', troughcolor='#f3f4f6', bordercolor='#f3f4f6',
                            arrowcolor='#5b6470', lightcolor='#c9ced4', darkcolor='#c9ced4', relief='flat')
            style.map(bar, background=[('active', '#aeb5bd')])
        style.configure('TCombobox', fieldbackground='#ffffff', background='#ffffff', foreground=TEXT,
                        arrowcolor='#3b424a', bordercolor='#c4c9cf', lightcolor='#ffffff', darkcolor='#ffffff',
                        padding=(4, 3))
        style.map('TCombobox', fieldbackground=[('readonly', '#ffffff'), ('disabled', '#eef0f2')],
                  foreground=[('readonly', TEXT), ('disabled', '#9aa1a9')],
                  bordercolor=[('focus', ACCENT)],
                  selectbackground=[('readonly', '#ffffff')], selectforeground=[('readonly', TEXT)])
        root.option_add('*TCombobox*Listbox.background', '#ffffff')
        root.option_add('*TCombobox*Listbox.foreground', TEXT)
        root.option_add('*TCombobox*Listbox.selectBackground', BTN_ON)
        root.option_add('*TCombobox*Listbox.selectForeground', TEXT)
        root.option_add('*TCombobox*Listbox.font', (FONT, 9))

        menu = tk.Menu(root)
        m = tk.Menu(menu, tearoff=0)
        m.add_command(label='Open PDF…', accelerator='Ctrl+O', command=self.open_pdf_dialog)
        recent = tk.Menu(m, tearoff=0)
        recent.config(postcommand=lambda: self.fill_recent(recent))
        m.add_cascade(label='Recent', menu=recent)
        m.add_command(label='Close this map', accelerator='Ctrl+W', command=self.close_map)
        m.add_command(label='Save', accelerator='Ctrl+S', command=lambda: self.save(announce=True))
        m.add_command(label='Print…', accelerator='Ctrl+P', command=self.print_map)
        m.add_separator()
        imp = tk.Menu(m, tearoff=0)
        imp.add_command(label='Shapefile…', command=self.import_shapefile)
        imp.add_command(label='KML / KMZ…', command=self.import_kml)
        imp.add_command(label='GlyphPDF library (merge)…', command=self.import_library)
        imp.add_command(label='Old Glyph Plan project (.gplan)…', command=self.import_project_dialog)
        m.add_cascade(label='Import', menu=imp)
        exp = tk.Menu(m, tearoff=0)
        exp.add_command(label='Share export (ZIP)…', accelerator='Ctrl+E', command=self.share_zip)
        exp.add_command(label='KMZ only…', command=self.export_kmz)
        exp.add_command(label='Select on the map…', command=self.pick_export)
        exp.add_command(label='PDF with the markups in it…', command=self.save_pdf)
        m.add_cascade(label='Export', menu=exp)
        m.add_separator()
        libm = tk.Menu(m, tearoff=0)
        libm.add_command(label='Markup inventory…', accelerator='Ctrl+I', command=self.show_inventory)
        libm.add_separator()
        libm.add_command(label='Open another library…', command=self.switch_library)
        libm.add_command(label='New library…', command=self.new_library)
        libm.add_command(label='Show library folder', command=lambda: self.reveal(self.lib.path))
        libm.add_command(label='Restore from a backup…', command=self.restore_backup)
        m.add_cascade(label='Library', menu=libm)
        m.add_separator()
        m.add_command(label='Exit', command=self.close_app)
        menu.add_cascade(label='File', menu=m)
        m = tk.Menu(menu, tearoff=0)
        m.add_command(label='Undo', accelerator='Ctrl+Z', command=self.undo)
        m.add_command(label='Redo', accelerator='Ctrl+Y', command=self.redo)
        m.add_separator()
        m.add_command(label='Edit attributes', accelerator='Enter', command=self.edit_selected)
        m.add_command(label='Delete feature', accelerator='Del', command=self.delete_selected)
        m.add_separator()
        m.add_command(label='Keep on this map only (toggle)', accelerator='M', command=self.toggle_map_only)
        m.add_separator()
        m.add_checkbutton(label='Snap to existing vertices', variable=self.snap_on)
        menu.add_cascade(label='Edit', menu=m)
        m = tk.Menu(menu, tearoff=0)
        m.add_command(label='Feature list…', command=self.edit_feature_list)
        m.add_command(label='Map settings…', command=self.edit_block)
        m.add_command(label='Georeferencing (UTM zone, control points)…', command=self.project_settings)
        m.add_separator()
        m.add_command(label='Make GlyphPDF the default PDF program…', command=self.make_default)
        m.add_command(label='Preferences…', command=self.preferences)
        menu.add_cascade(label='Setup', menu=m)
        m = tk.Menu(menu, tearoff=0)
        m.add_command(label='How to use', accelerator='F1', command=self.show_help)
        m.add_command(label='Walkthrough', command=self.start_tour)
        m.add_command(label='Licences', command=self.show_licences)
        m.add_command(label='Check for updates', command=lambda: self.check_updates(silent=False))
        m.add_command(label='Guide on the website', command=lambda: webbrowser.open(GUIDE))
        m.add_command(label='What is new', command=lambda: webbrowser.open(NEWS))
        m.add_command(label=MAKER, command=lambda: webbrowser.open(SITE))
        m.add_command(label='About', command=self.show_about)
        menu.add_cascade(label='Help', menu=m)
        self.menus = {'map': menu}

        # ---- ribbon: a strip of tabs over a band of grouped, icon-topped commands
        ribbon = tk.Frame(root, bg=PANEL2)
        ribbon.pack(fill='x')
        tabbar = tk.Frame(ribbon, bg=PANEL2)
        tabbar.pack(fill='x')
        self.logo_small = self.logo(22)
        tk.Label(tabbar, image=self.logo_small, text=' GlyphPDF', compound='left', bg=PANEL2, fg=TEXT, font=semi(12),
                 padx=14, pady=4).pack(side='left')
        self.switch = tk.Frame(tabbar, bg=LINE, padx=1, pady=1)
        self.switch.pack(side='right', padx=12)
        self.switch_to = {}
        for name, text, action in (('doc', 'Document', self.switch_document), ('map', 'Map', self.switch_map)):
            lab = tk.Label(self.switch, text=text, bg=PANEL2, fg=TEXT, font=(FONT, 9), padx=14, pady=3, cursor='hand2')
            lab.pack(side='left')
            lab.bind('<Button-1>', lambda e, a=action: a())
            self.switch_to[name] = lab
        self.update_note = tk.Label(tabbar, bg=BTN_ON, fg=ACCENT, font=semi(9), padx=12, pady=4, cursor='hand2')
        self.update_note.bind('<Button-1>', lambda e: self.on_update_note())
        tk.Frame(ribbon, bg=LINE, height=1).pack(fill='x')
        self.tab_body = tk.Frame(ribbon, bg=PANEL, height=92)
        self.tab_body.pack(fill='x')
        self.tab_body.pack_propagate(False)
        tk.Frame(ribbon, bg=LINE, height=1).pack(fill='x')
        self.tabs, self.tab_buttons, self.tab_lines, self.tab = {}, {}, {}, None
        self.view_tabs, self.view_last, building = {'map': [], 'doc': []}, {'map': 'Map', 'doc': 'Home'}, ['map']
        self.icon_refs = []
        self.ribbon = {}                # ribbon buttons by label, for the walkthrough

        def add_tab(name):
            frame = tk.Frame(self.tab_body, bg=PANEL)
            self.tabs[name] = frame
            holder = tk.Frame(tabbar, bg=PANEL2)
            self.view_tabs[building[0]].append((name, holder))
            lab = tk.Label(holder, text=name, bg=PANEL2, fg=TEXT, font=(FONT, 10), padx=14, pady=5, cursor='hand2')
            lab.pack()
            line = tk.Frame(holder, bg=PANEL2, height=3)
            line.pack(fill='x')
            lab.bind('<Button-1>', lambda e, n=name: self.show_tab(n))
            lab.bind('<Enter>', lambda e, n=name: self.tab != n and lab.config(fg=ACCENT))
            lab.bind('<Leave>', lambda e, n=name: self.tab != n and lab.config(fg=TEXT))
            self.tab_buttons[name], self.tab_lines[name] = lab, line
            return frame

        def group(tab, title):
            outer = tk.Frame(tab, bg=PANEL)
            outer.pack(side='left', fill='y')
            row = tk.Frame(outer, bg=PANEL)
            row.pack(side='top', fill='both', expand=True, padx=5, pady=(5, 0))
            tk.Label(outer, text=title, bg=PANEL, fg='#7a838e', font=(FONT, 8)).pack(side='bottom', pady=(0, 3))
            tk.Frame(tab, bg=LINE, width=1).pack(side='left', fill='y', pady=7)
            return row

        def rbtn(parent, icon, label, action, emphasis=False):
            img = ImageTk.PhotoImage(icons.icon(icon, 28))
            self.icon_refs.append(img)
            b = tk.Button(parent, image=img, text=label, compound='top', command=action, bg=PANEL, fg=TEXT,
                          activebackground='#c9dff5', activeforeground=TEXT, relief='flat', bd=0,
                          padx=9, pady=4, font=semi(9) if emphasis else (FONT, 9), cursor='hand2',
                          highlightthickness=1, highlightbackground=PANEL, highlightcolor=PANEL)
            b.pack(side='left', padx=1, fill='y')

            def enter(e):
                if b.cget('bg') == PANEL:
                    b.config(bg=BTN_HOVER, highlightbackground='#9cc6ee')

            def leave(e):
                if b.cget('bg') == BTN_HOVER:
                    b.config(bg=PANEL, highlightbackground=PANEL)
            b.bind('<Enter>', enter)
            b.bind('<Leave>', leave)
            self.ribbon.setdefault(label, b)
            return b

        t = add_tab('Map')
        g = group(t, 'Document')
        rbtn(g, 'open', 'Open PDF', self.open_pdf_dialog, True)
        rbtn(g, 'import', 'Import', self.import_menu)
        rbtn(g, 'print', 'Print', self.print_map)
        g = group(t, 'Navigate')
        self.pan_btn = rbtn(g, 'explore', 'Explore', lambda: self.set_mode('pan'))
        rbtn(g, 'zoom_in', 'Zoom In', lambda: self.zoom_by(1.25))
        rbtn(g, 'zoom_out', 'Zoom Out', lambda: self.zoom_by(1 / 1.25))
        rbtn(g, 'full', 'Full Page', self.fit_page)
        rbtn(g, 'width', 'Fit Width', self.fit_width)
        self.page_frame = tk.Frame(g, bg=PANEL)
        for name, step in (('back', -1), ('fwd', 1)):
            img = ImageTk.PhotoImage(icons.icon(name, 18))
            self.icon_refs.append(img)
            b = tk.Button(self.page_frame, image=img, command=lambda s=step: self.go_page(s), bg=PANEL,
                          activebackground='#c9dff5', relief='flat', bd=0, padx=6, pady=6, cursor='hand2')
            if step == 1:
                self.page_label = tk.Label(self.page_frame, text='', bg=PANEL, fg=TEXT, font=(FONT, 9), width=7)
                self.page_label.pack(side='left')
            b.pack(side='left')
        g = group(t, 'Show')
        self.this_map_btn = rbtn(g, 'thismap', 'This Map Only', self.toggle_this_map)
        g = group(t, 'Inquiry')
        self.text_btn = rbtn(g, 'text', 'Copy Text', lambda: self.set_mode('text'))
        self.ruler_btns = {'line': rbtn(g, 'ruler', 'Distance', lambda: self.start_measure('line')),
                           'polygon': rbtn(g, 'area', 'Area', lambda: self.start_measure('polygon'))}
        g = group(t, 'Map')
        rbtn(g, 'gear', 'Map Settings', self.edit_block)

        t = add_tab('Edit')
        g = group(t, 'Selection')
        self.select_btn = rbtn(g, 'select', 'Select', lambda: self.set_mode('select'))
        self.many_btn = rbtn(g, 'pick', 'Select Many', self.pick_export)
        rbtn(g, 'clear', 'Clear', self.clear_selection)
        g = group(t, 'Features')
        rbtn(g, 'create', 'Create', self.focus_contents)
        rbtn(g, 'modify', 'Modify', lambda: self.set_mode('select'))
        rbtn(g, 'table', 'Attributes', self.toggle_attr_pane)
        rbtn(g, 'trash', 'Delete', self.delete_selected)
        g = group(t, 'Undo')
        rbtn(g, 'undo', 'Undo', self.undo)
        rbtn(g, 'redo', 'Redo', self.redo)
        g = group(t, 'Options')
        self.snap_btn = rbtn(g, 'snap', 'Snapping', self.toggle_snap)
        rbtn(g, 'pin', 'Pin To Map', self.toggle_map_only)
        rbtn(g, 'ruler', 'Show Size', self.toggle_size)

        t = add_tab('Share')
        g = group(t, 'Export')
        rbtn(g, 'share', 'Share Export', self.share_zip, True)
        rbtn(g, 'pdf', 'Save PDF', self.save_pdf)
        rbtn(g, 'check', 'Check Markups', self.check_markups)
        rbtn(g, 'globe', 'KMZ', self.export_kmz)
        self.pick_btn = rbtn(g, 'pick', 'Select Export', self.pick_export)
        g = group(t, 'Library')
        rbtn(g, 'list', 'Inventory', self.show_inventory)
        rbtn(g, 'restore', 'Restore Backup', self.restore_backup)
        rbtn(g, 'library', 'Open Library', self.switch_library)

        t = add_tab('Setup')
        g = group(t, 'Feature list')
        rbtn(g, 'layers', 'Feature List', self.edit_feature_list)
        g = group(t, 'Program')
        rbtn(g, 'gear', 'Preferences', self.preferences)
        rbtn(g, 'update', 'Updates', lambda: self.check_updates(silent=False))
        rbtn(g, 'help', 'How To Use', self.show_help)
        self.snap_btn.config(bg=BTN_ON if self.snap_on.get() else PANEL)

        # ---- status bar
        tk.Frame(root, bg=LINE, height=1).pack(side='bottom', fill='x')
        bar = tk.Frame(root, bg=PANEL)
        bar.pack(side='bottom', fill='x')
        tk.Frame(root, bg=LINE, height=1).pack(side='bottom', fill='x')
        self.coords = tk.Label(bar, text='', bg=PANEL, fg=TEXT, font=(FONT, 9), padx=12)
        self.coords.pack(side='right')
        self.zoom_label = tk.Label(bar, text='100%', width=6, bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.zoom_label.pack(side='right')
        self.status = tk.Label(bar, text='', bg=PANEL, fg=MUTED, anchor='w', pady=5, padx=10, font=(FONT, 9))
        self.status.pack(side='left', fill='x', expand=True)
        self.warn_label = tk.Label(root, text='', bg=WARN, fg='#5c4500', anchor='w', padx=12, pady=6, font=(FONT, 9))

        self.main = tk.Frame(root, bg=LINE)
        side = tk.Frame(self.main, bg=PANEL2, width=320)
        side.pack(side='left', fill='y', padx=(0, 1))
        side.pack_propagate(False)
        tk.Label(side, text='Map markup', bg=PANEL2, fg=TEXT, font=semi(11),
                 anchor='w', padx=12).pack(fill='x', pady=(8, 0))
        line = tk.Frame(side, bg=PANEL2)
        line.pack(fill='x', pady=(0, 6))
        self.list_label = tk.Label(line, text='', bg=PANEL2, fg=ACCENT, font=(FONT, 9), anchor='w', padx=12, cursor='hand2')
        self.list_label.pack(side='left')
        self.sort_label = tk.Label(line, text='Sort  ▾', bg=PANEL2, fg=ACCENT, font=(FONT, 9), padx=12, cursor='hand2')
        self.sort_label.pack(side='right')
        self.sort_label.bind('<Button-1>', self.sort_menu)
        self.list_label.bind('<Button-1>', self.list_menu)
        tk.Frame(side, bg=LINE, height=1).pack(fill='x')
        self.block_label = tk.Label(side, text='', bg=PANEL2, fg=ACCENT, font=(FONT, 9), anchor='w',
                                    padx=12, cursor='hand2')
        self.block_label.pack(fill='x', pady=(8, 6))
        self.block_label.bind('<Button-1>', lambda e: self.edit_block())
        holder = tk.Frame(side, bg=PANEL2)
        holder.pack(fill='both', expand=True)
        self.filter_var = tk.StringVar()
        self.filter_box = ttk.Combobox(side, textvariable=self.filter_var, state='readonly', values=list(FILTERS.values()))
        self.filter_box.pack(fill='x', padx=10, pady=(0, 8), before=holder)
        self.filter_box.bind('<<ComboboxSelected>>', lambda e: self.set_filter())
        self.filter_var.set(FILTERS['all'])
        self.palette = ttk.Treeview(holder, columns=('n',), show='tree', selectmode='browse', style='Contents.Treeview')
        self.palette.column('#0', width=260)
        self.palette.column('n', width=34, anchor='e')
        self.palette.bind('<Button-1>', self.on_palette_click, add='+')
        self.palette.bind('<ButtonPress-3>', self.palette_menu)
        self.palette.bind('<B1-Motion>', self.palette_drag)
        self.palette.bind('<ButtonRelease-1>', self.palette_drop)
        self.palette_held = self.palette_to = None
        psb = ttk.Scrollbar(holder, orient='vertical', command=self.palette.yview)
        self.palette.config(yscrollcommand=psb.set)
        psb.pack(side='right', fill='y')
        self.palette.pack(side='left', fill='both', expand=True)
        self.palette.bind('<<TreeviewSelect>>', self.on_palette_select)
        tk.Frame(side, bg=LINE, height=1).pack(fill='x')
        tk.Label(side, text='Click a name to draw that feature.\nClick its checkbox to turn it off or on.', bg=PANEL2, fg=MUTED, justify='left',
                 font=(FONT, 9), anchor='w', padx=12, pady=8).pack(fill='x')

        # ---- attributes pane, docked on the right
        self.attr_pane = tk.Frame(self.main, bg=PANEL2, width=300)
        self.attr_pane.pack(side='right', fill='y', padx=(1, 0))
        self.attr_pane.pack_propagate(False)
        tk.Label(self.attr_pane, text='Attributes', bg=PANEL2, fg=TEXT, font=semi(11),
                 anchor='w', padx=12, pady=8).pack(fill='x')
        tk.Frame(self.attr_pane, bg=LINE, height=1).pack(fill='x')
        self.attr_body = tk.Frame(self.attr_pane, bg=PANEL2)
        self.attr_body.pack(fill='both', expand=True)
        self.attr_for = None
        self.attr_vars = {}
        self.attr_info = None
        self.move_from = None

        self.map_area = tk.Frame(self.main, bg=LINE)
        self.map_area.pack(side='left', fill='both', expand=True)
        self.map_strip = tk.Frame(self.map_area, bg=PANEL)
        self.canvas = tk.Canvas(self.map_area, bg=CANVAS, highlightthickness=0, cursor='fleur')
        self.picked, self.pick_from = set(), None
        self.pick_bar = tk.Frame(self.canvas, bg=PANEL, highlightthickness=1, highlightbackground=ACCENT, padx=10, pady=6)
        self.pick_label = tk.Label(self.pick_bar, bg=PANEL, fg=TEXT, font=semi(10), anchor='w')
        self.pick_label.pack(side='left', padx=(0, 8))
        self.pick_needs = []
        for text, command in (('Same Type', self.pick_same), ('Change…', self.pick_change), ('Export ZIP', self.pick_zip),
                              ('Export KMZ', self.pick_kmz), ('Clear', self.pick_clear),
                              ('Done', lambda: self.set_mode('pan'))):
            b = make_button(self.pick_bar, text, command, text == 'Change…', padx=10, pady=4)
            b.pack(side='left', padx=(4, 0))
            if text != 'Done':
                self.pick_needs.append(b)
        self.ruler_bar = tk.Frame(self.canvas, bg=PANEL, highlightthickness=1, highlightbackground=ACCENT, padx=10, pady=6)
        self.ruler_label = tk.Label(self.ruler_bar, bg=PANEL, fg=TEXT, font=semi(10), anchor='w', justify='left')
        self.ruler_label.pack(side='left', padx=(0, 8))
        self.ruler_needs = []
        for text, command in (('Save', self.save_measure), ('Save As…', self.save_measure_as), ('Copy', self.copy_measure),
                              ('Clear', self.clear_measure), ('Done', lambda: self.set_mode('pan'))):
            b = make_button(self.ruler_bar, text, command, text == 'Save', padx=10, pady=4)
            b.pack(side='left', padx=(4, 0))
            if text != 'Done':
                self.ruler_needs.append(b)
        self.canvas.pack(side='left', fill='both', expand=True)
        c = self.canvas
        c.bind('<Configure>', self.on_resize)
        c.bind('<MouseWheel>', self.on_wheel)
        c.bind('<Button-4>', lambda e: self.zoom_by(1.15, e.x, e.y))
        c.bind('<Button-5>', lambda e: self.zoom_by(1 / 1.15, e.x, e.y))
        c.bind('<ButtonPress-1>', self.on_press)
        c.bind('<B1-Motion>', self.on_drag)
        c.bind('<ButtonRelease-1>', self.on_release)
        c.bind('<Double-Button-1>', self.on_double)
        c.bind('<Motion>', self.on_motion)
        c.bind('<ButtonPress-2>', self.on_pan_start)
        c.bind('<B2-Motion>', self.on_pan_move)
        c.bind('<ButtonRelease-2>', self.on_pan_end)
        c.bind('<ButtonPress-3>', self.on_right)
        c.bind('<Leave>', lambda e: self.coords.config(text=''))
        map_keys = {
            '<Control-o>': (False, lambda: self.open_pdf_dialog()),
            '<Control-s>': (False, lambda: self.save(announce=True)),
            '<Control-i>': (False, lambda: self.show_inventory()),
            '<Key-m>': (True, self.toggle_map_only),
            '<Prior>': (False, lambda: self.go_page(-1)),
            '<Next>': (False, lambda: self.go_page(1)),
            '<Control-e>': (False, lambda: self.share_zip()),
            '<Control-z>': (True, lambda: self.undo()),
            '<Control-y>': (True, lambda: self.redo()),
            '<Escape>': (False, lambda: self.on_escape()),
            '<Return>': (True, lambda: self.on_enter()),
            '<BackSpace>': (True, lambda: self.on_backspace()),
            '<Delete>': (True, lambda: self.delete_selected()),
            '<F1>': (False, lambda: self.show_help()),
            '<KeyPress-space>': (True, lambda: self.set_space(True)),
            '<KeyRelease-space>': (False, lambda: self.set_space(False)),
            '<Control-w>': (False, self.close_map),
            '<Control-Tab>': (False, self.next_map),
            '<Control-Shift-Tab>': (False, lambda: self.next_map(-1)),
            '<Control-p>': (False, self.print_map)}
        kit = types.SimpleNamespace(APP=APP, MAKER=MAKER, SITE=SITE, GUIDE=GUIDE, NEWS=NEWS, FONT=FONT, BG=BG, PANEL=PANEL, PANEL2=PANEL2, LINE=LINE, CANVAS=CANVAS, TEXT=TEXT, MUTED=MUTED,
                                    ACCENT=ACCENT, BTN_ON=BTN_ON, semi=semi, make_button=make_button, Dialog=Dialog)
        kit.__dict__.update(docactions.make_dialogs(kit))
        kit.__dict__.update(docforms.make_dialogs(kit))
        kit.__dict__.update(docmore.make_dialogs(kit))
        self.kit = kit
        self.docs = docview.DocView(self, kit, root)
        building[0] = 'doc'
        self.docs.ribbon(add_tab, group, rbtn)
        self.menus['doc'] = self.docs.menu()
        doc_keys = {k: (False, f) for k, f in self.docs.keys().items()}
        doc_keys.update({k: (True, f) for k, f in self.docs.plain_keys().items()})
        doc_keys['<Control-o>'] = map_keys['<Control-o>']
        self.key_maps = {'map': map_keys, 'doc': doc_keys}
        for seq in set(map_keys) | set(doc_keys):
            root.bind(seq, lambda e, s=seq: self.on_key(s))
        if self.settings.get('doc_ribbon') in [n for n, _ in self.view_tabs['doc']]:
            self.view_last['doc'] = self.settings['doc_ribbon']
        self.set_view(self.settings.get('view') if self.settings.get('view') in ('map', 'doc') else 'map')

    # ------------------------------------------------------- ribbon / panes
    def on_key(self, seq):
        """A shortcut, for whichever view is showing. Plain keys stay with a text box that has the keyboard."""
        plain, action = self.key_maps[self.view].get(seq, (False, None))
        if action and not (plain and self.typing()):
            action()

    def set_view(self, view):
        """Show the map side or the document side of the window."""
        if view == self.view:
            return
        if self.view == 'map':
            self.finish_draft()
            self.set_mode('pan')
            self.warn_label.pack_forget()
        if self.view:
            self.view_last[self.view] = self.tab
        if self.view == 'doc':
            self.docs.stop_editor()
        first, self.view = self.view is None, view
        self.settings['view'] = view
        for v, tabs in self.view_tabs.items():
            for _, holder in tabs:
                holder.pack_forget()
                if v == view:
                    holder.pack(side='left', padx=2)
        for v, frame in (('map', self.main), ('doc', self.docs.frame)):
            frame.pack_forget()
            if v == view:
                frame.pack(fill='both', expand=True)
        for v, lab in self.switch_to.items():
            lab.config(bg=BTN_ON if v == view else PANEL2, fg=ACCENT if v == view else TEXT, font=semi(9) if v == view else (FONT, 9))
        self.root.config(menu=self.menus[view])
        self.show_tab(self.view_last[view])
        self.coords.config(text='')
        if first:
            return
        if view == 'map':
            self.update_georef_banner()
            self.zoom_label.config(text='%d%%' % round(self.scale * 100))
            self.set_status()
        else:
            self.docs.status()
            self.docs.refresh()
        self.update_title()

    def switch_document(self):
        """Look at the open map as a plain document."""
        if self.view == 'map':
            if self.doc and not any(docactions.same_file(t.d.path, self.pdf_path) for t in self.docs.tabs):
                self.save()
                self.open_as(self.pdf_path, 'doc')
            else:
                self.set_view('doc')

    def switch_map(self):
        if self.view == 'doc':
            t = self.docs.tab
            if t and not (self.doc and docactions.same_file(t.d.path, self.pdf_path)):
                self.docs.to_map()
            else:
                self.set_view('map')

    def open_as(self, path, view):
        """Open a file in the view the person asked for, and remember that for this file."""
        views = {k: v for k, v in (self.settings.get('views') or {}).items() if k != os.path.abspath(path)}
        views[os.path.abspath(path)] = view
        self.settings['views'] = dict(list(views.items())[-200:])
        if view == 'map':
            self.open_map(path)
        else:
            self.open_document(path)

    def typing(self):
        """True while the keyboard belongs to a text box, so map shortcuts must stay out of the way."""
        try:
            w = self.root.focus_get()
        except (KeyError, tk.TclError):
            return False
        return isinstance(w, (tk.Entry, ttk.Combobox, tk.Text, ttk.Entry))

    def logo(self, px):
        """The application icon as a Tk image (None if the icon file is missing)."""
        try:
            img = Image.open(resource('glyph.png')).convert('RGBA').resize((px, px), Image.Resampling.LANCZOS)
            return ImageTk.PhotoImage(img)
        except Exception:
            return None

    def show_tab(self, name):
        if self.tab == name:
            return
        for n, frame in self.tabs.items():
            frame.pack_forget()
            self.tab_buttons[n].config(fg=TEXT, font=(FONT, 10))
            self.tab_lines[n].config(bg=PANEL2)
        self.tabs[name].pack(fill='both', expand=True)
        self.tab_buttons[name].config(fg=ACCENT, font=semi(10))
        self.tab_lines[name].config(bg=ACCENT)
        self.tab = name
        if self.view == 'doc':
            self.settings['doc_ribbon'] = name

    def clear_selection(self):
        self.selected = None
        self.redraw()

    def focus_contents(self):
        self.set_status('Create: click a feature type in the list on the left, then draw it on the map.')
        self.palette.focus_set()

    def toggle_snap(self):
        self.snap_on.set(not self.snap_on.get())
        self.snap_btn.config(bg=BTN_ON if self.snap_on.get() else PANEL)
        self.settings['snap'] = bool(self.snap_on.get())
        self.set_status('Snapping to existing vertices is %s.' % ('on' if self.snap_on.get() else 'off'))

    def toggle_attr_pane(self):
        if self.attr_pane.winfo_ismapped():
            self.attr_pane.pack_forget()
        else:
            self.attr_pane.pack(side='right', fill='y', padx=(1, 0), before=self.map_area)
            if self.mode != 'select':
                self.set_mode('select')

    def pane_feature(self):
        """What the Attributes pane shows: the selected markup or, while drawing, the one just drawn."""
        if self.mode == 'select':
            return self.selected_feature()
        if self.mode == 'draw':
            return next((f for f in self.features if f['id'] == self.drawn), None)
        return None

    def refresh_attr_pane(self, force=False):
        """Show the selected markup in the Attributes pane. Rebuilt only when the selection changes."""
        f = self.pane_feature()
        key = (f['id'], f['layer']) if f else None
        if key == self.attr_for and not force:
            self.update_attr_info(f)
            return
        self.attr_for = key
        for w in self.attr_body.winfo_children():
            w.destroy()
        self.attr_vars, self.attr_info = {}, None
        b = self.attr_body
        if not f:
            tk.Label(b, text='Nothing selected.\n\nChoose Select on the Edit tab and click a\nmarkup to change it here.\n\n'
                             'Drag a markup to move it; drag its\nsquares to reshape it.',
                     bg=PANEL2, fg=MUTED, font=(FONT, 9), justify='left', anchor='nw', padx=12).pack(fill='x')
            return
        lyr = self.layer(f['layer'])

        def heading(text):
            tk.Label(b, text=text, bg=PANEL2, fg='#5b6470', font=semi(9), anchor='w',
                     padx=12).pack(fill='x', pady=(10, 2))

        def row(label):
            tk.Label(b, text=label, bg=PANEL2, fg='#3b424a', font=(FONT, 9), anchor='w', padx=12).pack(fill='x')

        def entry(var, choices=None, readonly=False):
            if choices is not None:
                w = ttk.Combobox(b, textvariable=var, values=choices, state='readonly' if readonly else 'normal',
                                 font=(FONT, 10))
                w.bind('<<ComboboxSelected>>', lambda e: self.apply_attr_pane())
            else:
                w = tk.Entry(b, textvariable=var, bg='#ffffff', fg=TEXT, insertbackground=TEXT, relief='flat',
                             font=(FONT, 10), highlightthickness=1, highlightbackground='#c4c9cf',
                             highlightcolor=ACCENT)
            w.pack(fill='x', padx=12, pady=(1, 5), ipady=2)
            w.bind('<Return>', lambda e: (self.apply_attr_pane(), self.canvas.focus_set()))
            w.bind('<FocusOut>', lambda e: self.apply_attr_pane())
            return w

        heading('FEATURE TYPE')
        same = [l['name'] for l in self.schema['layers'] if l['geometry'] == lyr['geometry']]
        self.attr_vars['__type'] = tk.StringVar(value=lyr['name'])
        entry(self.attr_vars['__type'], same, readonly=True)
        if lyr['fields']:
            heading('ATTRIBUTES')
        self.attr_shown = {}
        for fld in lyr['fields']:
            row(fld.get('label') or fld['name'])
            current = str(f['attrs'].get(fld['name'], ''))
            if fld['choices']:
                labels = fld.get('labels') or {}
                shown = {('%s  -  %s' % (c, labels[c]) if labels.get(c) else c): c for c in fld['choices']}
                self.attr_shown[fld['name']] = shown
                var = tk.StringVar(value=next((k for k, v in shown.items() if v == current), current))
                entry(var, list(shown), readonly=True)
            else:
                var = tk.StringVar(value=current)
                entry(var)
            self.attr_vars[fld['name']] = var
        if importer.LABEL in f['attrs']:
            row('Map label')
            self.attr_vars['__label'] = tk.StringVar(value=f['attrs'][importer.LABEL])
            entry(self.attr_vars['__label'])
            if SIZE in f['attrs'][importer.LABEL]:
                tk.Label(b, text='%s becomes its length or area. Add words around it if you like.' % SIZE, bg=PANEL2, fg=MUTED, font=(FONT, 8),
                         anchor='w', justify='left', wraplength=270, padx=12).pack(fill='x')
        details = bool(self.settings.get('pane_details'))
        if not lyr['fields'] and '__label' not in self.attr_vars and not details:
            tk.Label(b, text='Nothing to fill in for this feature.', bg=PANEL2, fg=MUTED, font=(FONT, 9),
                     anchor='w', padx=12).pack(fill='x', pady=(8, 0))
        if details:
            # the office view: job values, map-only switch, where it came from
            heading('JOB')
            for item in self.schema['project_fields']:
                row(item['label'])
                var = tk.StringVar(value=(f.get('values') or {}).get(item['name'], ''))
                entry(var, item['choices'] or None)
                self.attr_vars['__job_' + item['name']] = var
            self.attr_vars['__only'] = tk.BooleanVar(value=bool(f.get('only')))
            tk.Checkbutton(b, text='Show on this map only', variable=self.attr_vars['__only'],
                           command=self.apply_attr_pane, bg=PANEL2, fg='#3b424a', selectcolor='#ffffff',
                           activebackground=PANEL2, activeforeground=TEXT, font=(FONT, 9)).pack(anchor='w', padx=8, pady=(4, 0))
            heading('GEOMETRY')
        self.attr_info = tk.Label(b, text='', bg=PANEL2, fg=MUTED if not details else '#3b424a', font=(FONT, 9),
                                  justify='left', anchor='w', padx=12)
        self.attr_info.pack(fill='x', pady=(8 if not details else 0, 0))
        if details:
            rec = self.lib.data['features'].get(f['id']) or {}
            heading('SOURCE')
            src = self.source_name(rec) if rec else os.path.basename(self.pdf_path or '')
            when = str(rec.get('modified') or '')[:10]
            tk.Label(b, text='%s\n%s%s' % (src, ('by %s' % rec['by']) if rec.get('by') else 'new',
                                           ('   edited %s' % when) if when else ''),
                     bg=PANEL2, fg='#3b424a', font=(FONT, 9), justify='left', anchor='w', padx=12, wraplength=270).pack(fill='x')
        self.attr_err = tk.Label(b, text='', bg=PANEL2, fg='#b3261e', font=(FONT, 9), anchor='w', padx=12, wraplength=270, justify='left')
        self.attr_err.pack(fill='x', pady=(6, 0))
        make_button(b, 'Delete this markup', lambda: self.delete_selected(self.pane_feature()), padx=10, pady=5).pack(anchor='w', padx=12, pady=(8, 0))
        self.update_attr_info(f)

    def update_attr_info(self, f):
        if not f or self.attr_info is None:
            return
        lyr = self.layer(f['layer'])
        lines = []
        utm = [self.to_utm(self.page_index, x, y) for x, y in f['pts']]
        if lyr and all(u is not None for u in utm) and utm:
            geom = lyr['geometry']
            if geom == 'slope' and len(utm) >= 2:
                mx, my = (utm[0][0] + utm[1][0]) / 2, (utm[0][1] + utm[1][1]) / 2
                az = int(round(export.azimuth(utm[0][0], utm[0][1], utm[1][0], utm[1][1]))) % 360
                lines += ['Angle  %d°  (0 = N, 90 = E)' % az, 'E {:,.1f}   N {:,.1f}'.format(mx, my)]
            elif geom == 'point':
                lines.append('E {:,.1f}   N {:,.1f}'.format(*utm[0]))
            elif geom == 'line':
                lines += ['Length  ' + self.size_words(export.line_length(utm)), '%d vertices' % len(utm)]
            else:
                lines += ['Area  ' + self.size_words(None, abs(export.ring_area([list(u) for u in utm])) / 10000),
                          'Perimeter  ' + self.size_words(export.line_length(utm + [utm[0]])), '%d vertices' % len(utm)]
            lines.append('NAD83 UTM zone %sN' % self.effective_zone())
        else:
            lines.append('Not georeferenced')
        if not self.settings.get('pane_details'):
            lines = lines[:1]
        self.attr_info.config(text='\n'.join(lines))

    def apply_attr_pane(self):
        """Write what is typed in the Attributes pane into the markup it shows."""
        f = self.pane_feature()
        if not f or self.attr_for != (f['id'], f['layer']) or not self.attr_vars:
            return
        lyr = self.layer(f['layer'])
        new_attrs = dict(f['attrs'])
        for fld in lyr['fields']:
            if fld['name'] not in self.attr_vars:
                continue
            val = self.attr_vars[fld['name']].get().strip()
            val = self.attr_shown.get(fld['name'], {}).get(val, val)
            if fld['type'] == 'number' and val and export._number(val) is None:
                self.attr_err.config(text='%s must be a number.' % (fld.get('label') or fld['name']))
                return
            new_attrs[fld['name']] = val
        if '__label' in self.attr_vars:
            new_attrs[importer.LABEL] = self.attr_vars['__label'].get().strip()
        self.attr_err.config(text='')
        if '__only' in self.attr_vars:      # the detailed view is open
            new_values = {}
            for item in self.schema['project_fields']:
                v = self.attr_vars['__job_' + item['name']].get().strip()
                if v:
                    new_values[item['name']] = v
            new_only = self.fp if self.attr_vars['__only'].get() else None
        else:
            new_values, new_only = dict(f.get('values') or {}), f.get('only')
        target = next((l for l in self.schema['layers'] if l['name'] == self.attr_vars['__type'].get()
                       and l['geometry'] == lyr['geometry']), lyr)
        old_attrs = {k: v for k, v in f['attrs'].items()}
        changed = (new_attrs != old_attrs or new_values != (f.get('values') or {})
                   or bool(new_only) != bool(f.get('only')) or target['id'] != lyr['id'])
        if not changed:
            return
        self.checkpoint()
        f['attrs'], f['values'], f['only'] = new_attrs, new_values, new_only
        if target['id'] != lyr['id']:
            keep = {fl['name'] for fl in target['fields']}
            f['attrs'] = {k: v for k, v in f['attrs'].items() if k in keep or k == importer.LABEL}
            f['layer'] = target['id']
            if target['geometry'] == 'slope':
                self.resize_slopes()
            self.update_counts()
        self.redraw()

    # ------------------------------------------------------------ settings
    def read_settings(self):
        for path in (self.settings_path, self.old_settings_path):
            try:
                with open(path, 'r', encoding='utf-8') as handle:
                    data = json.load(handle)
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError, TypeError):
                continue
        return {}

    def write_settings(self):
        try:
            os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
            with open(self.settings_path, 'w', encoding='utf-8') as handle:
                json.dump(self.settings, handle)
        except OSError:
            pass

    def restore_window_state(self):
        if self.settings.get('maximized'):
            try:
                self.root.state('zoomed')
            except tk.TclError:
                pass

    def start_dir(self):
        if self.pdf_path:
            return os.path.dirname(self.pdf_path)
        d = self.settings.get('last_dir')
        return d if d and os.path.isdir(d) else os.path.expanduser('~')

    def close_app(self):
        if not self.relaunch and not self.close_tabs():
            return
        if not self.save():
            if not messagebox.askyesno(APP, 'The library could not be saved. Close anyway and lose the last changes?',
                                       parent=self.root):
                return
        if not self.docs.close_all():
            self.relaunch = False
            return
        try:
            maximized = self.root.state() == 'zoomed'
            self.settings['maximized'] = maximized
            if not maximized:
                self.settings['geometry'] = self.root.wm_geometry()
        except tk.TclError:
            pass
        self.settings.pop('schema', None)
        self.settings['hidden'] = sorted(self.hidden)
        self.settings['library'] = self.lib.path
        self.write_settings()
        if self.doc:
            self.doc.close()
        if self.pending_update:
            try:
                updater.run_installer(*self.pending_update[:2], relaunch=self.relaunch)
            except Exception as exc:
                messagebox.showwarning(APP, 'The update could not be started. GlyphPDF will offer it again next time.'
                                       '\n\n%s' % exc, parent=self.root)
        self.root.destroy()

    def load_arg(self):
        named = [a for a in sys.argv[1:] if os.path.isfile(a)]
        if named:
            self.take_files(named)
        elif not self.doc:
            self.set_status()

    # -------------------------------------------------------------- titles
    def project_name(self):
        """A short name for what is being worked on: the block, else the PDF."""
        if self.block:
            return re.sub(r'[^A-Za-z0-9 _.-]+', '_', self.block).strip() or 'GlyphPDF'
        if self.pdf_path:
            return os.path.splitext(os.path.basename(self.pdf_path))[0]
        return self.lib.data.get('name') or 'GlyphPDF'

    def update_title(self):
        lib = self.lib.data.get('name') or ''
        if self.view == 'doc':
            t = self.docs.tab
            self.root.title('%s%s — %s' % ('● ' if t.d.dirty else '', t.name, APP) if t else APP)
        elif not self.doc:
            self.root.title('%s — %s' % (lib, APP))
        else:
            self.root.title('%s — %s — %s' % (os.path.basename(self.pdf_path), lib, APP))
        self.block_label.config(text=('%s: %s' % (self.job[1].capitalize(), self.block)) if self.block else
                                ('Set %s…' % self.job[0].lower() if self.doc else ''))

    def mark_dirty(self):
        """Something changed: write it to the library shortly (saves are cheap and atomic)."""
        self.dirty = True
        if self.save_job is not None:
            self.root.after_cancel(self.save_job)
        self.save_job = self.root.after(1500, self.save)

    def set_status(self, text=None):
        if self.view == 'doc':
            return                          # the document side writes its own
        if text is None:
            if not self.doc:
                text = 'Open a PDF to start. Markups already in the library appear on any map that overlaps them.'
            elif self.mode == 'gcp':
                text = 'Click a spot on the map whose UTM coordinates you know.   Esc to cancel.'
            elif self.mode == 'draw':
                lyr = self.layer()
                geom = lyr['geometry'] if lyr else ''
                text = {'point': 'Click to place the point.',
                        'slope': 'Draw a short line pointing downslope: click, then click again (or drag). It becomes one arrow point at the middle of your line.',
                        'line': 'Click to add points.   Double-click, Enter or right-click to finish.   Backspace removes the last point.   Esc cancels.',
                        'polygon': 'Click around the area.   Double-click, Enter or right-click to close it.   Backspace removes the last point.   Esc cancels.',
                        }.get(geom, '')
                if lyr:
                    text = '%s  —  %s' % (lyr['name'].upper(), text)
            elif self.mode == 'measure':
                text = 'Click to measure.   Double-click, Enter or right-click to finish.   Backspace removes the last point.   Esc when done.'
            elif self.mode == 'text':
                text = 'Drag a box around text on the PDF to copy it to the clipboard.'
            elif self.mode == 'pick':
                text = 'Click markups to add or remove them, or drag a box around them. Then use the bar above the map.   Esc to finish.'
            elif self.mode == 'select':
                text = 'Click a markup to select it.   Drag it to move it, drag its squares to reshape it.   Del deletes.'
            else:
                text = 'Drag to pan.   Mouse wheel zooms at the cursor.   Middle button or Space + drag pans in any tool.'
        self.status.config(text='  ' + text)

    # ------------------------------------------------------------- georef
    def page_georefs(self, page=None):
        page = self.page_index if page is None else page
        gcps = self.gcps.get(page, [])
        if len(gcps) >= 2:
            try:
                return [geo.manual_georef(gcps, self.effective_zone() or 11)]
            except ValueError:
                pass
        if page not in self.pdf_georefs and self.doc:
            try:
                self.pdf_georefs[page] = geo.read_page_georefs(self.doc, page)
            except Exception:
                self.pdf_georefs[page] = []
        return self.pdf_georefs.get(page, [])

    def auto_zone(self):
        if not self.doc:
            return None
        for page in [self.page_index] + list(range(self.doc.page_count)):
            refs = self.pdf_georefs.get(page)
            if refs is None:
                try:
                    refs = self.pdf_georefs[page] = geo.read_page_georefs(self.doc, page)
                except Exception:
                    refs = self.pdf_georefs[page] = []
            if refs:
                try:
                    return refs[0].default_zone()
                except Exception:
                    pass
        return None

    def effective_zone(self):
        return self.zone or self.auto_zone()

    def to_utm(self, page, x, y):
        refs = self.page_georefs(page)
        zone = self.effective_zone()
        if not refs or not zone:
            return None
        g = geo.pick_georef(refs, x, y)
        try:
            return g.to_utm(x, y, zone)
        except (ValueError, ZeroDivisionError, OverflowError):
            return None

    def georef_summary(self):
        if not self.doc:
            return 'No PDF open.'
        refs = self.page_georefs()
        if not refs:
            return ('This page has no built-in georeferencing. Features can be drawn, but shapefiles '
                    'cannot be exported until control points are added below.')
        g = refs[0]
        lines = ['Source: %s' % ('manual control points' if g.source == 'manual' else 'built into the PDF'),
                 'Map projection: %s' % g.label,
                 'Map scale: about 1:%s' % format(int(round(g.metres_per_point() * 72 / 0.0254, -1)), ','),
                 'Fit of the reference points: %.2f m' % g.residual]
        if len(refs) > 1:
            lines.append('%d georeferenced map frames on this page.' % len(refs))
        if not g.exact:
            lines.append('The projection was not recognised, so positions are approximate.')
        return '\n'.join(lines)

    def update_georef_banner(self):
        text = ''
        if self.doc:
            refs = self.page_georefs()
            if not refs:
                text = ('This PDF is not georeferenced. Markups stay with this PDF only and are left out of exports '
                        'unless control points are added (Setup menu › Georeferencing).')
            elif not refs[0].exact:
                text = '⚠ The PDF projection was not recognised; exported positions will be approximate.'
        if text:
            self.warn_label.config(text=text)
            self.warn_label.pack(fill='x', before=self.main)
        else:
            self.warn_label.pack_forget()

    # ------------------------------------------------------------- opening
    # ------------------------------------------------------------- library
    @staticmethod
    def default_library_path():
        docs = os.path.join(os.path.expanduser('~'), 'Documents')
        base = docs if os.path.isdir(docs) else os.path.expanduser('~')
        return os.path.join(base, 'Glyph', 'Glyph Library' + library.EXT)

    def open_library(self, path, startup=False):
        """Make `path` the working library. Returns True on success."""
        self.lib_note = ''
        try:
            lib = library.Library.open(path)
        except (OSError, ValueError) as exc:
            if not startup:
                messagebox.showerror(APP, 'That library could not be opened.\n\n%s' % exc, parent=self.root)
                return False
            fallback = self.default_library_path()
            if os.path.abspath(path) != os.path.abspath(fallback):
                self.lib_note = '%s could not be opened (%s). The default library is in use instead.' % (path, exc)
                return self.open_library(fallback, startup=True)
            # even the default is unreadable with no backup: start an empty one beside it, never overwrite
            alt = os.path.splitext(fallback)[0] + ' (new)' + library.EXT
            self.lib_note = '%s\n\nA new empty library was started: %s' % (exc, alt)
            lib = library.Library(alt)
            lib.dirty = True
        if lib.recovered_from:
            self.lib_note = ('The library file was damaged (%s), so the newest good backup was opened instead:\n\n%s'
                             '\n\nAnything drawn after that backup needs to be redrawn. The damaged file was kept '
                             'beside the library.' % (lib.problem, os.path.basename(lib.recovered_from)))
        old = self.settings.pop('schema', None)     # a feature list from before libraries existed
        if old and not lib.live() and not os.path.exists(lib.path) and not sch.is_old_builtin(old):
            try:
                lib.schema = sch.normalise(old)
            except Exception:
                pass
        self.lib = lib
        self.settings['library'] = lib.path
        if lib.dirty:
            try:
                lib.save()
            except OSError as exc:
                self.lib_note = (self.lib_note + '\n\n' if self.lib_note else '') + \
                    'The library cannot be saved to %s (%s).' % (lib.path, exc)
        return True

    def _change_library(self, path):
        self.save()
        if not self.open_library(path):
            return
        self.write_settings()
        self.layer_id = None
        self.swatches = {}
        if self.doc:
            self.attach_doc()
            self.load_view()
        self.refresh_palette()
        self.update_title()
        self.set_mode('pan')
        if self.lib_note:
            messagebox.showwarning(APP, self.lib_note, parent=self.root)

    def switch_library(self):
        path = filedialog.askopenfilename(parent=self.root, initialdir=os.path.dirname(self.lib.path),
                                          filetypes=[('GlyphPDF library', '*' + library.EXT)])
        if path:
            self._change_library(path)

    def new_library(self):
        path = filedialog.asksaveasfilename(parent=self.root, initialdir=os.path.dirname(self.lib.path),
                                            defaultextension=library.EXT, initialfile='New Library' + library.EXT,
                                            filetypes=[('GlyphPDF library', '*' + library.EXT)])
        if not path:
            return
        if os.path.exists(path):
            messagebox.showinfo(APP, 'That library already exists, so it will be opened as it is.', parent=self.root)
        else:
            keep = self.schema
            self.save()
            fresh = library.Library(path)
            fresh.schema = keep         # a new library starts with the feature list you already use
            try:
                fresh.save()
            except OSError as exc:
                messagebox.showerror(APP, 'Could not create the library.\n\n%s' % exc, parent=self.root)
                return
        self._change_library(path)

    def restore_backup(self):
        backups = self.lib.backups()
        if not backups:
            messagebox.showinfo(APP, 'This library has no backups yet. One is kept every few minutes while you work.',
                                parent=self.root)
            return
        path = filedialog.askopenfilename(parent=self.root, initialdir=self.lib.backup_dir,
                                          title='Pick the backup to go back to',
                                          filetypes=[('GlyphPDF library', '*' + library.EXT)])
        if not path:
            return
        try:
            old = library.Library.open(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror(APP, 'That backup cannot be read.\n\n%s' % exc, parent=self.root)
            return
        if not messagebox.askyesno(APP, 'Go back to this backup?\n\n%s\n%d markups (now: %d)\n\nThe current library '
                                   'is itself kept as a backup first.' % (
                                       os.path.basename(path), len(old.live()), len(self.lib.live())), parent=self.root):
            return
        self.save()
        self.lib._last_backup = 0
        self.lib.data = old.data
        self.lib.dirty = True
        self.features, self.view_sig, self.view_pts = [], {}, {}
        self.save()
        if self.doc:
            self.attach_doc()
            self.load_view()
        self.refresh_palette()
        self.redraw()

    def save(self, announce=False):
        """Write everything to the library file. Returns False when the disk refused."""
        if self.save_job is not None:
            self.root.after_cancel(self.save_job)
            self.save_job = None
        if self.lib is None:
            return True
        self.flush_view()
        if self.doc and self.fp:
            d = self.lib.doc(self.fp, os.path.basename(self.pdf_path))
            state = {'values': dict(self.pvals), 'gcps': {str(k): v for k, v in self.gcps.items()},
                     'zone': self.zone, 'filter': self.view_filter}
            if any(d.get(k) != v for k, v in state.items()):
                d.update(state)
                self.lib.dirty = True
            if self.pvals and self.lib.data.get('values') != self.pvals:
                self.lib.data['values'] = dict(self.pvals)
                self.lib.dirty = True
        if self.lib.dirty:
            try:
                self.lib.save()
            except OSError as exc:
                self.set_status('⚠ Could not save the library: %s' % exc)
                if announce:
                    messagebox.showerror(APP, 'The library could not be saved.\n\n%s\n\n%s' % (self.lib.path, exc),
                                         parent=self.root)
                return False
            self.show_absorbed()
        self.dirty = False
        if announce:
            self.set_status('Saved to %s' % os.path.basename(self.lib.path))
            self.root.after(2500, self.set_status)
        return True

    def show_absorbed(self):
        """Another window changed the library: refresh this one without disturbing what is being drawn."""
        if not self.lib.absorbed:
            return
        self.lib.absorbed = False
        if self.doc and self.fp:
            keep = self.selected, self.draft, self.drawn
            self.load_view()
            ids = {f['id'] for f in self.features}
            self.selected = keep[0] if keep[0] in ids else None
            self.drawn = keep[2] if keep[2] in ids else None
            self.draft = keep[1]
        self.swatches = {}
        self.refresh_palette()
        self.redraw()

    def on_focus(self, e):
        """Coming back to this window: pick up markups drawn in another one."""
        if e.widget is not self.root or self.view != 'map' or self.draft or self.drag_vertex is not None:
            return
        try:
            self.apply_attr_pane()
            self.flush_view()
            self.lib.sync()
            self.show_absorbed()
        except OSError:
            pass

    # ----------------------------------------------- library <-> this page
    def shown(self, f):
        return f['layer'] not in self.hidden

    def load_view(self):
        """Pull every markup that falls on this page out of the library, into page coordinates."""
        self.features, self.view_sig, self.view_pts = [], {}, {}
        self.undo_stack, self.redo_stack = [], []
        self.selected = self.draft = self.ruled = None
        if self.mode == 'pick':
            self.root.after_idle(self.pick_changed)     # forget picks that are not on this page
        if not self.doc:
            return
        refs = self.page_georefs()
        boxes = []
        for g in refs:
            try:
                boxes.append(g.lonlat_box(g.bbox or self.page_rect()))
            except Exception:
                boxes.append(None)
        layers = {l['id'] for l in self.schema['layers']}
        block_field, block = sch.block_field(self.schema), self.block
        promote = []
        for rec in self.lib.live():
            if rec.get('layer') not in layers or not rec.get('pts'):
                continue
            if rec.get('only') and rec['only'] != self.fp:
                continue
            if self.view_filter == 'map' and rec.get('doc') != self.fp:
                continue
            if self.view_filter == 'block' and block and (rec.get('values') or {}).get(block_field) != block:
                continue
            if rec.get('space') == 'page':
                if rec.get('doc') != self.fp or rec.get('page') != self.page_index:
                    continue
                pts = [[float(p[0]), float(p[1])] for p in rec['pts']]
                if refs:
                    promote.append(rec['id'])       # the page has since been georeferenced
            else:
                if not refs:
                    continue
                lons = [p[0] for p in rec['pts']]
                lats = [p[1] for p in rec['pts']]
                g = None
                for cand, b in zip(refs, boxes):
                    if b and not (max(lons) < b[0] or min(lons) > b[2] or max(lats) < b[1] or min(lats) > b[3]):
                        g = cand
                        break
                if g is None:
                    continue
                try:
                    pts = [list(g.from_lonlat(lon, lat)) for lon, lat in rec['pts']]
                except (ValueError, ZeroDivisionError, OverflowError):
                    continue
                x0, y0, x1, y1 = g.bbox or self.page_rect()
                if max(p[0] for p in pts) < x0 or min(p[0] for p in pts) > x1 or \
                        max(p[1] for p in pts) < y0 or min(p[1] for p in pts) > y1:
                    continue
            self.features.append({'id': rec['id'], 'layer': rec['layer'], 'page': self.page_index, 'pts': pts,
                                  'attrs': dict(rec.get('attrs') or {}), 'values': dict(rec.get('values') or {}),
                                  'only': rec.get('only')})
        self.resize_slopes()
        for f in self.features:
            self.view_pts[f['id']] = json.dumps(f['pts'])
            if f['id'] not in promote:
                self.view_sig[f['id']] = self.signature(f)
            else:
                self.view_sig[f['id']] = ''
        self.update_counts()

    @staticmethod
    def signature(f):
        return json.dumps([f['pts'], f['attrs'], f.get('values'), f['layer'], f.get('only')], sort_keys=True)

    def flush_view(self):
        """Write edits made on this page back to the library, in real-world coordinates."""
        if not self.doc or self.lib is None or not self.fp:
            return
        refs = self.page_georefs()
        current = set()
        for f in self.features:
            current.add(f['id'])
            sig = self.signature(f)
            if not self.view_force and self.view_sig.get(f['id']) == sig:
                continue
            old = self.lib.data['features'].get(f['id'])
            rec = dict(old) if old and not old.get('deleted') else {
                'id': f['id'], 'doc': self.fp, 'doc_name': os.path.basename(self.pdf_path), 'source': 'drawn'}
            rec.update(layer=f['layer'], attrs=dict(f['attrs']), values=dict(f.get('values') or {}),
                       only=f.get('only'))
            moved = self.view_force or self.view_pts.get(f['id']) != json.dumps(f['pts']) \
                or not self.view_sig.get(f['id']) or 'pts' not in rec
            if moved:
                if refs:
                    g = geo.pick_georef(refs, f['pts'][0][0], f['pts'][0][1])
                    try:
                        rec['pts'] = [list(g.to_lonlat(x, y)) for x, y in f['pts']]
                        rec['space'] = 'geo'
                        rec.pop('page', None)
                    except (ValueError, ZeroDivisionError, OverflowError):
                        continue
                else:
                    rec.update(space='page', pts=[list(p) for p in f['pts']], doc=self.fp, page=self.page_index)
            self.lib.put(rec)
            self.view_sig[f['id']] = sig
            self.view_pts[f['id']] = json.dumps(f['pts'])
        for fid in [i for i in self.view_sig if i not in current]:
            self.lib.delete(fid)
            del self.view_sig[fid]
            self.view_pts.pop(fid, None)
        self.view_force = False

    def source_name(self, rec):
        """Where a markup came from: the PDF it was drawn on, or the file it was imported from."""
        if rec.get('doc_name'):
            return rec['doc_name']
        name = (self.lib.data['docs'].get(rec.get('doc')) or {}).get('name') if rec.get('doc') else ''
        if name:
            return name
        src = str(rec.get('source') or '')
        if src.startswith('import:'):
            return 'Imported: ' + src[7:]
        return '(unknown source)'

    def show_inventory(self):
        self.finish_draft()
        InventoryDialog(self.root, self).run()
        if self.doc:
            self.redraw()

    def set_filter(self):
        key = next((k for k, v in FILTERS.items() if v == self.filter_var.get()), 'all')
        if key != self.view_filter and self.doc:
            self.finish_draft()
            self.flush_view()
            self.view_filter = key
            self.lib.dirty = True
            self.load_view()
            self.redraw()
        self.show_filter_state()
        self.canvas.focus_set()

    def toggle_this_map(self):
        """One click: only the markups drawn on this map, and back to everything."""
        if not self.doc:
            self.set_status('Open a PDF first.')
            return
        self.filter_var.set(FILTERS['all' if self.view_filter == 'map' else 'map'])
        self.set_filter()
        self.set_status('Showing only the markups drawn on this map.' if self.view_filter == 'map' else
                        'Showing every markup that falls on this map.')
        self.root.after(4000, self.set_status)

    def show_filter_state(self):
        on = self.view_filter == 'map'
        self.this_map_btn.config(bg=BTN_ON if on else PANEL, highlightbackground=PANEL)

    def toggle_map_only(self):
        f = self.selected_feature()
        if not f:
            self.set_status('Select a markup first, then press M to keep it on this map only (or release it).')
            return
        self.checkpoint()
        f['only'] = None if f.get('only') else self.fp
        self.set_status('This markup now shows %s.' % ('on this map only' if f['only'] else
                                                       'on every map that overlaps it'))

    # ------------------------------------------------------------- opening
    def open_pdf_dialog(self):
        path = filedialog.askopenfilename(parent=self.root, initialdir=self.start_dir(),
                                          filetypes=[('PDF files', '*.pdf')])
        if path:
            self.open_pdf(path)

    def load_document(self, path):
        candidate = pdfdoc.Doc(path)        # raises ValueError with a readable reason
        if self.doc:
            self.doc.close()
        self.doc, self.pdf_path = candidate, path
        self.pdf_georefs = {}
        self.page_index = 0
        self.base_cache = None
        self.settings['last_dir'] = os.path.dirname(path)

    def attach_doc(self):
        """Recall what the library knows about this PDF: block and job values, control points, zone."""
        carried = self.carried = pdfsave.embedded(self.doc)
        if carried:         # a copy saved with its markups is still the same map: same block, same control points
            self.fp = str(carried['fp'])
            if self.fp not in self.lib.data['docs'] and isinstance(carried.get('record'), dict):
                self.lib.data['docs'][self.fp] = dict({'values': {}, 'gcps': {}, 'zone': None}, **carried['record'])
                self.lib.dirty = True
        else:
            self.fp = library.fingerprint(self.pdf_path)
        known = self.fp in self.lib.data['docs']
        d = self.lib.doc(self.fp, None if carried and known else os.path.basename(self.pdf_path))
        if known:
            self.pvals = {str(k): str(v) for k, v in (d.get('values') or {}).items() if str(v).strip()}
        else:       # a new map: carry the job over, but not the block
            block_field = sch.block_field(self.schema)
            self.pvals = {}         # nothing carries over unseen from the last map
        self.zone = d.get('zone') if isinstance(d.get('zone'), int) else None
        self.gcps = {}
        for k, v in (d.get('gcps') or {}).items():
            try:
                self.gcps[int(k)] = [[float(a) for a in p[:4]] for p in v]
            except (TypeError, ValueError):
                pass
        self.view_filter = d.get('filter') if d.get('filter') in FILTERS else 'all'
        self.filter_var.set(FILTERS[self.view_filter])
        self.show_filter_state()

    def view_for(self, path):
        """'map' for a PDF that knows where it is on the ground (or was given control points or markups here), else 'doc'."""
        chosen = (self.settings.get('views') or {}).get(os.path.abspath(path))
        if chosen in ('map', 'doc'):
            return chosen
        try:
            doc = pdfdoc.Doc(path)
        except (OSError, ValueError):
            return 'doc'                    # which asks for the password, or says what is wrong
        try:
            if pdfsave.embedded(doc):
                return 'map'
            fp = library.fingerprint(path)
            if (self.lib.data['docs'].get(fp) or {}).get('gcps') or any(r.get('doc') == fp for r in self.lib.live()):
                return 'map'
            return 'map' if any(geo.read_page_georefs(doc, i) for i in range(min(doc.page_count, 12))) else 'doc'
        except Exception:
            return 'doc'
        finally:
            doc.close()

    def open_pdf(self, path):
        """Open a PDF in the view that suits it."""
        if self.view_for(path) == 'map':
            self.open_map(path)
        else:
            self.open_document(path)

    def open_document(self, path):
        self.set_view('doc')
        return self.docs.open(path)

    def take_requests(self):
        """Files opened from Explorer while this window is up come here as tabs."""
        def willing(path):
            return not self.root.grab_current() and os.path.isfile(path)
        try:
            instance.answer(self.spool(), willing, lambda path: self.root.after(1, lambda: (self.come_forward(), self.open_pdf(path))))
        except OSError:
            pass
        self.root.after(350, self.take_requests)

    def spool(self):
        return os.path.join(os.path.dirname(self.settings_path), 'open')

    def come_forward(self):
        if self.root.state() == 'iconic':
            self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def open_map(self, path):
        self.set_view('map')
        self.finish_draft()
        self.save()
        self.keep_place()
        try:
            self.load_document(path)
        except Exception as exc:
            messagebox.showerror(APP + ' — Open failed', str(exc), parent=self.root)
            return
        try:
            self.attach_doc()
        except OSError as exc:
            messagebox.showerror(APP + ' — Open failed', str(exc), parent=self.root)
            return
        self.docs.remember(path)
        self.features, self.view_sig, self.view_pts = [], {}, {}
        self.take_carried()
        self.after_open()
        if self.map_opened(path):
            self.root.after(50, self.ask_block)

    def take_carried(self):
        """A PDF saved with markups: offer the ones this library lacks, then show them live instead of as artwork."""
        if not self.carried:
            return
        try:
            other = library.Library(self.lib.path)
            other._adopt(library.parse(self.carried['library']))
        except (ValueError, KeyError, TypeError):
            return
        mine = self.lib.data['features']
        fresh = [i for i, r in other.data['features'].items() if not r.get('deleted') and (
            i not in mine or (not mine[i].get('deleted') and str(r.get('modified', '')) > str(mine[i].get('modified', ''))))]
        if fresh:
            if not messagebox.askyesno(
                    APP, 'This PDF carries %d markup%s that %s not in your library.\n\nAdd %s, so you can edit and export '
                    '%s?\n\nIf not, the PDF is shown as it was saved.' % (
                        len(fresh), *(('', 'is', 'it', 'it') if len(fresh) == 1 else ('s', 'are', 'them', 'them'))),
                    parent=self.root):
                return
            self.lib.merge(other)
            self.save()
            self.swatches = {}
        self.doc.without_ours()     # only in memory: the live markups take their place
        self.base_cache = None

    def ask_block(self):
        if self.doc and not self.block and self.job[2] and self.page_georefs():
            self.edit_block()

    def edit_block(self):
        if self.doc:
            dlg = BlockDialog(self.root, self)
            dlg.run(dlg.first)
            self.update_title()

    def set_map_values(self, new):
        """Block, licence... of this map. Markups drawn on it under the old values follow the correction."""
        old = self.pvals
        if new == old:
            return
        for f in self.features:
            if not f.get('values') or f.get('values') == old:
                f['values'] = dict(new)
        self.pvals = new

    def after_open(self):
        self.page_frame.pack_forget()
        if self.doc.page_count > 1:
            self.page_frame.pack(side='left', padx=(8, 4))
        self.update_georef_banner()
        self.root.update_idletasks()
        self.load_view()
        self.refresh_palette()
        self.update_title()
        self.set_mode('pan')
        self.fit_page()
        n = len(self.features)
        if n:
            self.set_status('%d markup%s from the library fall%s on this map.' % (n, '' if n == 1 else 's',
                                                                               's' if n == 1 else ''))
            self.root.after(4000, self.set_status)

    # -------------------------------------------------------------- import
    def import_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label='Shapefile…', command=self.import_shapefile)
        m.add_command(label='KML / KMZ…', command=self.import_kml)
        m.add_command(label='GlyphPDF library (merge)…', command=self.import_library)
        m.add_command(label='Old Glyph Plan project (.gplan)…', command=self.import_project_dialog)
        m.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    def add_shapes(self, shapes, source, notes):
        """Ask what the shapes in a file are, then put them in the library."""
        if not shapes:
            messagebox.showinfo(APP, '\n\n'.join(['Nothing to import was found in that file.'] + notes), parent=self.root)
            return
        if len(shapes) > 20000 and not messagebox.askyesno(
                APP, 'That file holds %d shapes. Import them all?' % len(shapes), parent=self.root):
            return
        self.apply_attr_pane()
        choice = ImportDialog(self.root, self, shapes, source).run()
        if not choice:
            return
        self.write_settings()
        self.flush_view()
        records, added, more = importer.build(shapes, choice['plan'], self.schema, [interchange.match_layer(s, self.schema) for s in shapes],
                                              choice['block'], sch.block_field(self.schema))
        if added:
            new = copy.deepcopy(self.schema)
            new['layers'] += added
            self.schema = sch.normalise(new)
        names = {l['id']: l['name'] for l in self.schema['layers']}
        there = {importer.mark(r) for r in self.lib.live() if r.get('space') == 'geo'}
        tally, again = {}, 0
        for rec in records:
            if importer.mark(rec) in there:
                again += 1
                continue
            rec['source'] = 'import:' + os.path.basename(source)
            self.lib.put(rec)
            tally[names[rec['layer']]] = tally.get(names[rec['layer']], 0) + 1
        self.save()
        if self.doc:
            self.load_view()
        self.refresh_palette()
        self.redraw()
        n = sum(tally.values())
        lines = ['%d shape%s imported from %s.' % (n, '' if n == 1 else 's', os.path.basename(source)), '']
        lines += ['  %s: %d' % kv for kv in sorted(tally.items(), key=lambda kv: -kv[1])[:14]]
        if len(tally) > 14:
            lines.append('  and %d more types' % (len(tally) - 14))
        if again:
            more = more + ['%d already in the library at the same spot %s left as %s.' % (
                again, 'was' if again == 1 else 'were', 'it is' if again == 1 else 'they are')]
        if self.doc and n:
            mine = sum(1 for f in self.features if (self.lib.data['features'].get(f['id']) or {}).get('source') == 'import:' + os.path.basename(source))
            lines += ['', '%d of this file\'s shapes show on this map.' % mine if mine else 'None of them fall on this map.']
            if self.view_filter != 'all':
                lines.append('The list on the left is set to "%s", which can hide some.' % FILTERS[self.view_filter])
        if n:
            lines += ['', 'To take them out again: Share > Inventory, select the file, Delete selected.']
        messagebox.showinfo(APP, '\n'.join(lines + ([''] + more + notes if more or notes else [])), parent=self.root)

    def import_shapefile(self, path=None):
        paths = [path] if path else filedialog.askopenfilenames(parent=self.root, initialdir=self.start_dir(),
                                            filetypes=[('Shapefile', '*.shp')])
        for path in paths or []:
            try:
                shapes, notes = interchange.read_shapefile(path)
            except (ValueError, OSError) as exc:
                messagebox.showerror(APP, '%s\n\n%s' % (os.path.basename(path), exc), parent=self.root)
                continue
            self.add_shapes(shapes, path, notes)

    def import_kml(self, path=None):
        path = path or filedialog.askopenfilename(parent=self.root, initialdir=self.start_dir(),
                                          filetypes=[('KML / KMZ', '*.kml *.kmz')])
        if not path:
            return
        try:
            notes = []
            shapes = interchange.read_kml(path, notes)
        except (ValueError, OSError, zipfile.BadZipFile) as exc:
            messagebox.showerror(APP, '%s\n\n%s' % (os.path.basename(path), exc), parent=self.root)
            return
        self.add_shapes(shapes, path, notes)

    def import_library(self, path=None):
        path = path or filedialog.askopenfilename(parent=self.root, initialdir=self.start_dir(),
                                                  filetypes=[('GlyphPDF library', '*' + library.EXT)])
        if not path:
            return
        try:
            other = library.Library.open(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror(APP, 'That library cannot be read.\n\n%s' % exc, parent=self.root)
            return
        self.flush_view()
        added, updated, removed = self.lib.merge(other)
        held = self.lib.held_back
        if held and messagebox.askyesno(
                APP, '%d markup%s in that file %s deleted from this library earlier.\n\nBring %s back?' % (
                    held, '' if held == 1 else 's', 'was' if held == 1 else 'were', 'it' if held == 1 else 'them'),
                parent=self.root):
            more = self.lib.merge(other, revive=True)
            added += more[0]
        self.save()
        if self.doc:
            self.load_view()
        self.refresh_palette()
        self.redraw()
        messagebox.showinfo(APP, 'Merged %s.\n\n%d new, %d updated, %d removed.\nMarkups already here and unchanged '
                            'were left alone.' % (os.path.basename(path), added, updated, removed), parent=self.root)

    def import_project_dialog(self):
        path = filedialog.askopenfilename(parent=self.root, initialdir=self.start_dir(),
                                          filetypes=[('Glyph Plan project', '*.gplan')])
        if path:
            self.import_project(path)

    def import_project(self, path):
        """Bring a project saved by Glyph Plan 1.x into the library, then open its map."""
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                data = json.load(handle)
            if not isinstance(data, dict) or data.get('format') != PROJECT_FORMAT:
                raise ValueError('This is not a Glyph Plan project file.')
            old_builtin = sch.is_old_builtin(data.get('schema'))
            schema = sch.normalise(data.get('schema'))
        except Exception as exc:
            messagebox.showerror(APP + ' — Import failed', str(exc), parent=self.root)
            return
        pdf = data.get('pdf') or {}
        candidates = [pdf.get('path'), os.path.join(os.path.dirname(path), pdf.get('name') or '')]
        pdf_path = next((p for p in candidates if p and os.path.isfile(p)), None)
        if not pdf_path:
            messagebox.showinfo(APP, 'The PDF for this project (%s) is needed to place its markups. Please locate it.'
                                % (pdf.get('name') or 'unknown'), parent=self.root)
            pdf_path = filedialog.askopenfilename(parent=self.root, initialdir=os.path.dirname(path),
                                                  filetypes=[('PDF files', '*.pdf')])
            if not pdf_path:
                return
        feats = [f for f in data.get('features') or [] if isinstance(f, dict) and f.get('pts')]
        if old_builtin:
            schema = sch.adopt_builtin(schema, feats)
        vals = data.get('values') if isinstance(data.get('values'), dict) else {}
        vals = {str(k): str(v) for k, v in vals.items() if str(v).strip()}
        if data.get('block') and not vals.get(sch.block_field(schema)):
            vals[sch.block_field(schema)] = str(data['block'])
        zone = data.get('zone') if isinstance(data.get('zone'), int) else None
        gcps = {}
        for k, v in (data.get('gcps') or {}).items():
            try:
                gcps[int(k)] = [[float(a) for a in p[:4]] for p in v]
            except (TypeError, ValueError):
                pass
        try:
            src = pdfdoc.Doc(pdf_path)
            fp = library.fingerprint(pdf_path)
        except Exception as exc:
            messagebox.showerror(APP + ' — Import failed', str(exc), parent=self.root)
            return
        other = library.Library(path)
        other.data['schema'] = schema
        layers = {l['id']: l for l in schema['layers']}
        refs_by_page, count = {}, 0
        try:
            for f in feats:
                try:
                    page = int(f.get('page', 0))
                    pts = [[float(p[0]), float(p[1])] for p in f['pts']]
                    if f['layer'] not in layers or not 0 <= page < src.page_count:
                        continue
                    if page not in refs_by_page:
                        refs = []
                        if len(gcps.get(page, [])) >= 2 and zone:
                            refs = [geo.manual_georef(gcps[page], zone)]
                        refs_by_page[page] = refs or geo.read_page_georefs(src, page)
                    refs = refs_by_page[page]
                    rec = {'layer': f['layer'], 'attrs': {str(k): str(v) for k, v in (f.get('attrs') or {}).items()},
                           'values': dict(vals), 'only': None, 'doc': fp, 'doc_name': os.path.basename(pdf_path),
                           'source': 'drawn'}
                    if refs:
                        g = geo.pick_georef(refs, pts[0][0], pts[0][1])
                        rec.update(space='geo', pts=[list(g.to_lonlat(x, y)) for x, y in pts])
                    else:
                        rec.update(space='page', pts=pts, page=page)
                    other.put(rec)
                    count += 1
                except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError):
                    continue
        finally:
            src.close()
        other.data['docs'][fp] = {'name': os.path.basename(pdf_path), 'values': vals, 'zone': zone, 'filter': 'all',
                                  'gcps': {str(k): v for k, v in gcps.items()}}
        self.flush_view()
        self.lib.merge(other)
        if fp == self.fp:       # that very map is open: take the project's block and control points now
            self.pvals, self.zone, self.gcps = dict(vals), zone, gcps
            self.lib.data['docs'][fp].update(other.data['docs'][fp])
        self.save()
        self.open_pdf(pdf_path)
        messagebox.showinfo(APP, '%d markup%s from %s are now in the library.' % (
            count, '' if count == 1 else 's', os.path.basename(path)), parent=self.root)

    # -------------------------------------------------------------- export
    def export_set(self, scope):
        """Library markups to export: (features with lon/lat points, ids, number left out as not georeferenced)."""
        self.flush_view()
        in_view = {f['id'] for f in self.features}
        block_field, block = sch.block_field(self.schema), self.block
        layers = {l['id'] for l in self.schema['layers']}
        out, ids, loose = [], [], 0
        for rec in self.lib.live():
            if rec.get('layer') not in layers:
                continue
            if scope == 'map' and rec['id'] not in in_view:
                continue
            if scope == 'block' and (rec.get('values') or {}).get(block_field) != block:
                continue
            if rec.get('space') != 'geo':
                loose += 1
                continue
            out.append({'id': rec['id'], 'layer': rec['layer'], 'page': None, 'pts': rec['pts'],
                        'attrs': rec.get('attrs') or {}, 'values': rec.get('values') or {}})
            ids.append(rec['id'])
        return out, ids, loose

    def export_zone(self, feats):
        zone = self.effective_zone() if self.doc else None
        if not zone and feats:
            lons = [p[0] for f in feats for p in f['pts']]
            zone = geo.utm_zone_for(sum(lons) / len(lons))
        return zone

    def choose_export(self, title):
        counts = {k: len(self.export_set(k)[0]) for k in (('map', 'block', 'all') if self.doc else ('all',))}
        if not any(counts.values()):
            messagebox.showinfo(APP, 'There is nothing to export yet. Draw or import some markups on a '
                                'georeferenced map first.', parent=self.root)
            return None
        dlg = ExportDialog(self.root, self, counts, title)
        return dlg.run()

    def share_zip(self):
        self.finish_draft()
        choice = self.choose_export('Share export')
        if not choice:
            return
        scope = choice
        feats, ids, loose = self.export_set(scope)
        if not feats:
            messagebox.showinfo(APP, 'Nothing matches that choice.', parent=self.root)
            return
        if not self.review(feats):
            return
        name = self.project_name() if scope != 'all' else (self.lib.data.get('name') or 'GlyphPDF')
        what = {'map': 'markups on the map ' + os.path.basename(self.pdf_path or ''),
                'block': 'markups for block ' + self.block, 'all': 'the whole library'}[scope]
        self.write_zip(feats, ids, loose, name, what)

    def review(self, feats, action='Send anyway'):
        """Show what looks unfinished. True to carry on."""
        found = checks.review(feats, self.schema['layers'], sch.block_field(self.schema), self.job)
        return not found or bool(ReviewDialog(self.root, self, found, action).run())

    def check_markups(self):
        """The same look-over on request."""
        self.finish_draft()
        self.apply_attr_pane()
        feats = self.export_set('map' if self.doc else 'all')[0]
        if feats and self.review(feats, None) and not checks.review(feats, self.schema['layers'], sch.block_field(self.schema), self.job):
            messagebox.showinfo(APP, 'Nothing looks unfinished in %d markup%s.' % (len(feats), '' if len(feats) == 1 else 's'),
                                parent=self.root)
        elif not feats:
            messagebox.showinfo(APP, 'There are no markups to check yet.', parent=self.root)

    def show_markup(self, fid):
        """Centre on a markup of this map and select it. False when it is not on this page."""
        f = next((x for x in self.features if x['id'] == fid), None)
        if not f:
            return False
        self.show_tab('Edit')
        self.set_mode('select')
        self.selected = fid
        cx = (min(p[0] for p in f['pts']) + max(p[0] for p in f['pts'])) / 2
        cy = (min(p[1] for p in f['pts']) + max(p[1] for p in f['pts'])) / 2
        self.scale = max(self.scale, 2.0)
        self.ox = self.canvas.winfo_width() / 2 - cx * self.scale
        self.oy = self.canvas.winfo_height() / 2 - cy * self.scale
        self.redraw()
        return True

    def records_to_features(self, ids):
        """Export features for hand-picked library records: (features, ids kept, number not georeferenced)."""
        layers = {l['id'] for l in self.schema['layers']}
        out, kept, loose = [], [], 0
        for fid in ids:
            rec = self.lib.data['features'].get(fid)
            if not rec or rec.get('deleted') or rec.get('layer') not in layers:
                continue
            if rec.get('space') != 'geo':
                loose += 1
                continue
            out.append({'id': rec['id'], 'layer': rec['layer'], 'page': None, 'pts': rec['pts'],
                        'attrs': rec.get('attrs') or {}, 'values': rec.get('values') or {}})
            kept.append(fid)
        return out, kept, loose

    # ---- export only what is picked on the map
    def pick_export(self):
        """Pick markups on the map by clicking or boxing them, then export or change just those."""
        if self.mode == 'pick':
            self.set_mode('pan')
            return
        self.finish_draft()
        if not self.doc:
            messagebox.showinfo(APP, 'Open a PDF first.', parent=self.root)
            return
        self.apply_attr_pane()
        start = {self.selected} if self.selected else set()
        self.set_mode('pick')
        self.picked = start
        self.pick_changed()

    def pick_same(self):
        """Add everything showing on this map that is the same type as what is selected."""
        kinds = {f['layer'] for f in self.features if f['id'] in self.picked}
        self.picked |= {f['id'] for f in self.features if f['layer'] in kinds and self.shown(f)}
        self.pick_changed()

    def pick_change(self):
        """Change all the selected markups in one go; Undo puts them all back."""
        feats = [f for f in self.features if f['id'] in self.picked and self.layer(f['layer'])]
        if not feats:
            return
        new = ChangeDialog(self.root, self, feats).run()
        if not new:
            return
        self.checkpoint()
        block = sch.block_field(self.schema)
        for f in feats:
            lyr = self.layer(f['layer'])
            if new['to'] and new['to']['id'] != f['layer']:
                old, lyr = lyr, new['to']
                attrs = {fld['name']: f['attrs'].get(fld['name'], fld.get('default', '')) for fld in lyr['fields']}
                named = str(f['attrs'].get('NAME') or '')
                if named and old.get('group') == interchange.IMPORT_GROUP and lyr['fields'] and lyr['fields'][0]['type'] == 'text' \
                        and not lyr['fields'][0]['choices'] and not attrs[lyr['fields'][0]['name']]:
                    attrs[lyr['fields'][0]['name']] = importer.fit(lyr['fields'][0], named)[0]     # an imported shape keeps its name
                if importer.LABEL in f['attrs']:
                    attrs[importer.LABEL] = f['attrs'][importer.LABEL]
                f['layer'], f['attrs'] = lyr['id'], attrs
            f['attrs'].update(new['values'])
            if new['block'] is not None:
                f['values'] = dict(f.get('values') or {}, **{block: new['block']})
            if new['label'] is not None:
                text = new['label']
                if text == importer.USUAL:
                    f['attrs'].pop(importer.LABEL, None)
                else:
                    f['attrs'][importer.LABEL] = {importer.NONE: '', 'Feature type': lyr['name'],
                                                  self.job[0]: (f.get('values') or {}).get(block, '')}.get(text, text)
        self.resize_slopes()
        self.update_counts()
        self.attr_for = None
        self.pick_changed()
        self.set_status('%d markup%s changed.   Ctrl+Z puts them back.' % (len(feats), '' if len(feats) == 1 else 's'))

    def pick_changed(self):
        self.picked &= {f['id'] for f in self.features}
        n = len(self.picked)
        self.pick_label.config(text='%d markup%s selected' % (n, '' if n == 1 else 's') if n else
                               'Click or box markups')
        for b in self.pick_needs:
            b.config(state='normal' if n else 'disabled')
        self.redraw()

    def pick_clear(self):
        self.picked = set()
        self.pick_changed()

    def pick_box(self, a, b):
        """Add every visible markup that touches the box."""
        x0, x1, y0, y1 = min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])
        layers = {l['id']: l for l in self.schema['layers']}
        for f in self.features:
            if f['page'] != self.page_index or f['layer'] not in layers or not self.shown(f):
                continue
            xy = [self.p2s(*p) for p in f['pts']]
            if layers[f['layer']]['geometry'] == 'polygon':
                xy.append(xy[0])
            if any(segment_in_box(p, q, x0, y0, x1, y1) for p, q in zip(xy, xy[1:] or xy)):
                self.picked.add(f['id'])

    def picked_features(self):
        """(features, ids, number left out) for the picked markups, or None after saying why not."""
        self.apply_attr_pane()
        self.flush_view()
        self.pick_changed()
        if not self.picked:
            messagebox.showinfo(APP, 'Select some markups first: click them, or drag a box around them.', parent=self.root)
            return None
        feats, ids, loose = self.records_to_features([f['id'] for f in self.features if f['id'] in self.picked])
        if not feats:
            messagebox.showinfo(APP, 'This map is not georeferenced, so these markups cannot be exported.\n\nAdd control '
                                'points under Map > Map Settings first.', parent=self.root)
            return None
        return feats, ids, loose

    def pick_zip(self):
        got = self.picked_features()
        if got and self.review(got[0]):
            self.write_zip(*got, self.project_name() + '_selected',
                           'selected markups on the map ' + os.path.basename(self.pdf_path or ''))

    def pick_kmz(self):
        got = self.picked_features()
        if got:
            self.write_kmz(got[0], self.project_name() + '_selected')

    def package(self, ids, name):
        """The markups as a library to send along, without the office database setup."""
        out = self.lib.subset(ids, name)
        out.data['schema'] = sch.without_databases(out.data['schema'])
        return out

    def write_zip(self, feats, ids, loose, name, what, parent=None):
        parent = parent or self.root
        zone = self.export_zone(feats)
        zip_path = filedialog.asksaveasfilename(
            parent=parent, initialdir=self.start_dir(), defaultextension='.zip',
            initialfile='%s_export_%s.zip' % (name, datetime.date.today().strftime('%Y%m%d')),
            filetypes=[('ZIP file', '*.zip')])
        if not zip_path:
            return
        tm = geo.utm(zone)
        notes = ['Library:  ' + (self.lib.data.get('name') or ''), 'Contains: ' + what]
        if loose:
            notes.append('%d markup(s) on maps with no georeferencing were left out.' % loose)
        try:
            kmz = os.path.join(os.path.dirname(zip_path), '.%s.kmz.tmp' % name)
            interchange.write_kmz(kmz, name, self.schema['layers'], feats, self.label_abroad)
            summary, total, skipped = export.export_zip(
                zip_path, name, self.package(ids, name).to_text(), self.schema, feats,
                lambda page, lon, lat: tm.fwd(lon, lat), zone, self.pvals, self.block, notes,
                extra_files=[(kmz, name + '.kmz')])
        except Exception as exc:
            messagebox.showerror(APP, 'Could not create the ZIP.\n\n%s' % exc, parent=parent)
            return
        finally:
            try:
                os.remove(kmz)
            except OSError:
                pass
        msg = 'Ready to send (NAD83 UTM zone %dN):\n\n%s\n\n%s' % (zone, '\n'.join(summary), zip_path)
        if skipped:
            msg += '\n\n%d markup(s) were skipped because they are incomplete.' % skipped
        if messagebox.askyesno(APP, msg + '\n\nShow the file in its folder?', parent=parent):
            self.reveal(zip_path)

    def export_kmz(self):
        self.finish_draft()
        choice = self.choose_export('Export KMZ')
        if not choice:
            return
        feats = self.export_set(choice)[0]
        if feats:
            self.write_kmz(feats, self.project_name() if choice != 'all' else (self.lib.data.get('name') or 'GlyphPDF'))

    def write_kmz(self, feats, name):
        path = filedialog.asksaveasfilename(parent=self.root, initialdir=self.start_dir(), defaultextension='.kmz',
                                            initialfile=name + '.kmz', filetypes=[('KMZ file', '*.kmz')])
        if not path:
            return
        try:
            n = interchange.write_kmz(path, name, self.schema['layers'], feats, self.label_abroad)
        except Exception as exc:
            messagebox.showerror(APP, 'Could not create the KMZ.\n\n%s' % exc, parent=self.root)
            return
        if messagebox.askyesno(APP, '%d markup%s written to\n\n%s\n\nShow the file in its folder?' % (
                n, '' if n == 1 else 's', path), parent=self.root):
            self.reveal(path)

    def gather(self):
        """Every visible markup by page: ({page: [(layer, points, label)]}, ids, pages placed with control points)."""
        layers = {l['id']: l for l in self.schema['layers']}
        pages, ids, placed = {}, set(), {}
        keep = {k: getattr(self, k) for k in ('page_index', 'features', 'view_sig', 'view_pts', 'undo_stack',
                                              'redo_stack', 'selected', 'draft')}
        try:
            for index in range(self.doc.page_count):
                self.page_index = index
                self.load_view()
                items = []
                for f in self.features:
                    if f['layer'] in layers and self.shown(f):
                        lyr = layers[f['layer']]
                        items.append((lyr, [list(p) for p in f['pts']], self.label_for(f, lyr)))
                        ids.add(f['id'])
                pages[index] = items
                if len(self.gcps.get(index, [])) >= 2 and self.page_georefs(index):
                    placed[index] = (self.page_georefs(index)[0], self.effective_zone() or 11)
        finally:
            for k, v in keep.items():
                setattr(self, k, v)
        return pages, ids, placed

    def print_map(self):
        """Print the map with what shows on it."""
        self.finish_draft()
        if not self.doc:
            messagebox.showinfo(APP, 'Open a PDF first.', parent=self.root)
            return
        self.apply_attr_pane()
        self.flush_view()
        pages, ids, placed = self.gather()
        tmp = doc = None
        try:
            if ids:
                handle, tmp = tempfile.mkstemp('.pdf')
                os.close(handle)
                pdfsave.save_copy(self.pdf_path, tmp, pages, {'format': pdfsave.FORMAT, 'version': 1, 'fp': self.fp, 'record': {}, 'library': ''}, placed)
                doc = pdfdoc.Doc(tmp)
            use = doc or self.doc
            docactions.send(self, self.kit, os.path.basename(self.pdf_path), [
                use.size(i) + (lambda s, box, n=i: use.render(n, s, box),) for i in range(use.page_count)], self.page_index)
        except Exception as exc:
            messagebox.showerror(APP, 'The map could not be prepared for printing.\n\n%s' % exc, parent=self.root)
        finally:
            if doc:
                doc.close()
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def save_pdf(self):
        """A copy of this PDF with the markups drawn in and carried as data. Georeferencing stays."""
        self.finish_draft()
        if not self.doc:
            messagebox.showinfo(APP, 'Open a PDF first.', parent=self.root)
            return
        self.apply_attr_pane()
        self.flush_view()
        self.save()
        pages, ids, placed = self.gather()
        if not ids:
            messagebox.showinfo(APP, 'There are no visible markups on this PDF to save.', parent=self.root)
            return
        if not self.review(self.records_to_features(ids)[0], 'Save anyway'):
            return
        stem = os.path.splitext(os.path.basename(self.pdf_path))[0]
        path = filedialog.asksaveasfilename(
            parent=self.root, initialdir=self.start_dir(), defaultextension='.pdf', title='Save PDF with markups',
            initialfile=stem + ('' if self.carried else ' - marked up') + '.pdf', filetypes=[('PDF file', '*.pdf')])
        if not path:
            return
        same = os.path.exists(path) and os.path.samefile(path, self.pdf_path)
        if same and not self.carried:
            messagebox.showinfo(APP, 'Choose a new name. The original PDF is always left as it is.', parent=self.root)
            return
        record = dict(self.lib.data['docs'].get(self.fp) or {})
        record.pop('filter', None)
        sub = self.lib.subset(ids)
        sub.data['schema'] = dict(sch.subset_used(self.schema, {r['layer'] for r in sub.data['features'].values()}))
        package = {'format': pdfsave.FORMAT, 'version': 1, 'fp': self.fp, 'record': record, 'library': sub.to_text()}
        try:
            done = pdfsave.save_copy(self.pdf_path, path, pages, package, placed)
        except Exception as exc:
            messagebox.showerror(APP, 'The PDF could not be saved. If that file is open in another program, close it '
                                 'or pick another name.\n\n%s' % exc, parent=self.root)
            return
        geo_note = ('It is still georeferenced.' if any(self.page_georefs(i) for i in pages) else
                    'This PDF has no georeferencing, so the copy has none either.')
        note = '%d markup%s saved into\n\n%s\n\n%s%s' % (
            len(ids), '' if len(ids) == 1 else 's', path, geo_note,
            '' if same else ' The PDF you have open was not changed.')
        if done['failed']:
            note += '\n\n%d could not be drawn, but their data is in the file.' % done['failed']
        if messagebox.askyesno(APP, note + '\n\nShow the file in its folder?', parent=self.root):
            self.reveal(path)

    # ------------------------------------------------------------- updates
    def update_url(self):
        url = (self.settings.get('update_url') or '').strip()
        return url if url and url != self.FIRST_URL else self.built_in_url()       # an address saved without being changed follows the program's own

    FIRST_URL = 'https://github.com/justinfedick93/GlyphPDF/releases/latest/download/latest.json'

    @staticmethod
    def built_in_url():
        try:
            with open(resource('config.json'), 'r', encoding='utf-8') as handle:
                return str(json.load(handle).get('update_url') or '').strip()
        except (OSError, ValueError):
            return ''

    def preferences(self):
        """Settings for this computer: how much the Attributes pane shows, snapping, updates."""
        dlg = Dialog(self.root, 'Preferences')
        b = dlg.body
        full = tk.BooleanVar(value=bool(self.settings.get('pane_details')))
        snap = tk.BooleanVar(value=self.settings.get('snap', True))
        auto = tk.BooleanVar(value=self.auto_update())
        every = tk.StringVar(value=self.EVERY_NAMES[self.update_every()])
        url = tk.StringVar(value=self.update_url())

        def check(var, text, hint):
            tk.Checkbutton(b, text=text, variable=var, bg=BG, fg=TEXT, selectcolor='#ffffff', activebackground=BG,
                           activeforeground=TEXT, font=(FONT, 10)).pack(anchor='w')
            dlg.label(b, hint, fg=MUTED, font=(FONT, 9), justify='left').pack(anchor='w', padx=(24, 0), pady=(0, 10))

        dlg.label(b, 'Attributes pane', fg=TEXT, font=semi(11)).pack(anchor='w', pady=(0, 6))
        check(full, 'Show the full attribute table for the selected markup',
              'Off: only what the tech fills in (for example Slope % or FC number).\n'
              'On: also block, CP and licence per markup, "this map only", measurements and its source PDF.')
        dlg.label(b, 'Drawing', fg=TEXT, font=semi(11)).pack(anchor='w', pady=(4, 6))
        check(snap, 'Snap to existing vertices', 'New points jump onto a nearby corner of another markup.')
        ask = tk.BooleanVar(value=self.settings.get('ask_close') is not False)
        check(ask, 'Ask before closing several tabs', 'When GlyphPDF closes with more than one tab open.')
        dlg.label(b, 'Units', fg=TEXT, font=semi(11)).pack(anchor='w', pady=(4, 6))
        row = tk.Frame(b, bg=BG)
        row.pack(anchor='w')
        units = []
        for text, table, now in zip(('Lengths', 'Areas'), (measures.LENGTHS, measures.AREAS), measures.chosen(self.settings)):
            units.append(tk.StringVar(value=table[now][0]))
            dlg.label(row, text).pack(side='left', padx=(0, 8))
            ttk.Combobox(row, textvariable=units[-1], values=[v[0] for v in table.values()], state='readonly', width=17,
                         font=(FONT, 10)).pack(side='left', padx=(0, 18))
        dlg.label(b, 'For measuring and for sizes shown on the map. Exports stay in metres and hectares.\n'
                  'Measurements already in a document keep their units until they are changed.',
                  fg=MUTED, font=(FONT, 9), justify='left').pack(anchor='w', pady=(4, 10))
        dlg.label(b, 'Updates', fg=TEXT, font=semi(11)).pack(anchor='w', pady=(4, 6))
        check(auto, 'Update automatically',
              'On: new versions download in the background and install when you close GlyphPDF.\n'
              'Windows asks for administrator approval. Off: GlyphPDF asks before downloading.')
        row = tk.Frame(b, bg=BG)
        row.pack(anchor='w', pady=(0, 10))
        dlg.label(row, 'Check for updates').pack(side='left', padx=(0, 10))
        ttk.Combobox(row, textvariable=every, values=list(self.EVERY_NAMES.values()), state='readonly', width=24,
                     font=(FONT, 10)).pack(side='left')
        dlg.label(b, 'Update address (https)').pack(anchor='w')
        e = dlg.entry(b, url, 70)
        e.pack(anchor='w', ipady=3, pady=(3, 0))

        def ok():
            self.settings['pane_details'] = bool(full.get())
            self.settings['snap'] = bool(snap.get())
            self.settings['ask_close'] = bool(ask.get())
            self.settings['auto_update'] = bool(auto.get())
            self.settings['length_unit'] = next(k for k, v in measures.LENGTHS.items() if v[0] == units[0].get())
            self.settings['area_unit'] = next(k for k, v in measures.AREAS.items() if v[0] == units[1].get())
            self.settings.pop('units', None)
            self.settings['update_every'] = next(k for k, v in self.EVERY_NAMES.items() if v == every.get())
            self.settings.pop('check_updates', None)        # replaced by the two settings above
            self.settings['update_url'] = '' if url.get().strip() == self.built_in_url() else url.get().strip()
            self.write_settings()
            self.snap_on.set(bool(snap.get()))
            self.snap_btn.config(bg=BTN_ON if self.snap_on.get() else PANEL)
            dlg.result = True
            dlg.destroy()
        dlg.ok = ok
        dlg.ok_cancel('Save')
        if dlg.run():
            self.apply_attr_pane()
            self.refresh_attr_pane(force=True)
            self.redraw()
            self.show_measure()

    EVERY_NAMES = {'launch': 'Every time I launch', 'hour': 'Every hour', 'day': 'Every day', 'week': 'Every week',
                   'never': 'Never'}

    def auto_update(self):
        return bool(self.settings.get('auto_update', True))

    def update_every(self):
        every = self.settings.get('update_every')
        if every in self.EVERY_NAMES:
            return every
        return 'launch' if self.settings.get('check_updates', True) else 'never'    # the setting before 1.8.7

    def auto_check(self, launching=False):
        """Check when the chosen interval has passed, at start-up and while GlyphPDF stays open."""
        self.root.after(5 * 60 * 1000, self.auto_check)
        every = self.update_every()
        if every != 'never' and not self.updating and updater.check_due(
                every, self.settings.get('last_update_check'), time.time(), launching):
            self.check_updates(silent=True)

    def show_update_note(self, text):
        self.update_note.config(text=text)
        self.update_note.pack(side='right', padx=10, pady=4)

    def on_update_note(self):
        if self.pending_update:
            self.offer_restart()
        else:
            self.check_updates(silent=False)

    def offer_restart(self):
        if messagebox.askyesno(APP, 'GlyphPDF %s is ready. It is installed when GlyphPDF closes, and Windows will ask for '
                               'administrator approval.\n\nClose and update now?' % self.pending_update[2],
                               parent=self.root):
            self.relaunch = True
            self.close_app()
            self.relaunch = False       # still here: closing was cancelled

    def check_updates(self, silent=True):
        url = self.update_url()
        if not url:
            if not silent:
                messagebox.showinfo(APP, 'No update address is set. Add one under Setup › Preferences.',
                                    parent=self.root)
            return

        self.in_background(lambda: updater.fetch_manifest(url),
                           lambda manifest, err: self.on_manifest(manifest, err, silent))

    def in_background(self, job, done):
        """Run `job` off the main thread and hand (result, error text) to `done` back on it.

        The worker never touches Tk; the window polls for the answer.
        """
        box = {}

        def work():
            try:
                box['result'] = job()
            except Exception as exc:
                box['error'] = str(exc) or exc.__class__.__name__

        def poll():
            if thread.is_alive():
                self.root.after(150, poll)
            else:
                done(box.get('result'), box.get('error'))
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        self.root.after(150, poll)

    def on_manifest(self, manifest, err, silent):
        if silent and (self.draft or self.root.grab_current()):     # never interrupt drawing or an open dialog
            self.root.after(20000, lambda: self.on_manifest(manifest, err, silent))
            return
        if manifest or err == updater.NOT_PUBLISHED:
            self.settings['last_update_check'] = time.time()
            self.write_settings()
        if err or not manifest:
            if not silent and err == updater.NOT_PUBLISHED:
                messagebox.showinfo(APP, 'No updates to install.\n\nYou have GlyphPDF %s. Nothing has been published at the '
                                         'update address yet.' % VERSION, parent=self.root)
            elif not silent:
                messagebox.showwarning(APP, 'Could not check for updates.\n\n%s' % err, parent=self.root)
            return
        handled = False
        version = str(manifest['version'])
        newer = updater.is_newer(version, VERSION)
        if newer and self.pending_update and self.pending_update[2] == version:
            handled = True
            if not silent:
                self.offer_restart()
        elif newer and self.updating:
            handled = True
            if not silent:
                messagebox.showinfo(APP, 'GlyphPDF %s is already downloading.' % version, parent=self.root)
        elif newer and silent and self.auto_update():
            handled = True
            if updater.can_self_update():
                self.download_update(manifest, quiet=True)
            else:
                self.show_update_note('GlyphPDF %s is available' % version)
        elif newer and not (silent and version in self.update_declined):
            handled = True
            notes = str(manifest.get('notes') or '').strip()
            if messagebox.askyesno(APP, 'GlyphPDF %s is available (you have %s).%s\n\nDownload it now?' % (
                    manifest['version'], VERSION, '\n\n' + notes if notes else ''), parent=self.root):
                self.download_update(manifest)
            else:
                self.update_declined.add(version)
        fl = manifest.get('feature_list') if isinstance(manifest.get('feature_list'), dict) else None
        try:
            newer_list = fl and int(fl.get('revision') or 0) > int(self.schema.get('revision') or 0)
        except (TypeError, ValueError):
            newer_list = False
        if newer_list and fl.get('url') and not (silent and fl['url'] in self.update_declined):
            handled = True
            if messagebox.askyesno(APP, 'An updated feature list is available. Use it?\n\nMarkups already drawn are kept.',
                                   parent=self.root):
                self.fetch_feature_list(fl['url'])
            else:
                self.update_declined.add(fl['url'])
        if not handled and not silent:
            messagebox.showinfo(APP, 'GlyphPDF %s is up to date.' % VERSION, parent=self.root)

    def fetch_feature_list(self, url):
        try:
            new = sch.normalise(updater.fetch_json(url))
        except Exception as exc:
            messagebox.showwarning(APP, 'The feature list could not be downloaded.\n\n%s' % exc, parent=self.root)
            return
        self.flush_view()
        merged, id_map = sch.merge_keep_used(new, self.schema, set(self.lib.counts_by_layer()))
        self.lib.remap_layers(id_map)
        self.schema = sch.normalise(merged)
        self.save()
        if self.doc:
            self.load_view()
        self.swatches = {}
        self.refresh_palette()
        self.redraw()

    def download_update(self, manifest, quiet=False):
        """`quiet`: an automatic update, which reports in the tab strip instead of asking."""
        self.updating = True
        if not quiet:
            self.set_status('Downloading GlyphPDF %s…' % manifest['version'])

        self.in_background(lambda: updater.download(manifest.get('url'), manifest.get('sha256')),
                           lambda path, err: self.on_download(manifest, path, err, quiet))

    def on_download(self, manifest, path, err, quiet=False):
        self.updating = False
        if not quiet:
            self.set_status()
        if err:
            if quiet:                   # tried again at the next check; the button reports the reason
                self.show_update_note('GlyphPDF %s is available' % manifest['version'])
                return
            messagebox.showwarning(APP, 'The update was not installed.\n\n%s' % err, parent=self.root)
            return
        if not updater.can_self_update():
            messagebox.showinfo(APP, 'The update was downloaded and verified:\n\n%s\n\nThis copy is not a packaged '
                                'Windows program, so replace it by hand.' % path, parent=self.root)
            return
        self.pending_update = (path, manifest.get('sha256'), str(manifest['version']))
        self.show_update_note('GlyphPDF %s is ready: installs when you close' % manifest['version'])
        if not quiet:
            self.offer_restart()

    @staticmethod
    def reveal(path):
        try:
            if sys.platform.startswith('win'):
                subprocess.Popen(['explorer', '/select,', os.path.normpath(path)])
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', '-R', path])
            else:
                subprocess.Popen(['xdg-open', os.path.dirname(path)])
        except OSError:
            pass

    # ------------------------------------------------------- feature lists
    def layer(self, lid=None):
        lid = lid or self.layer_id
        return next((l for l in self.schema['layers'] if l['id'] == lid), None)

    def counts(self):
        out = {}
        for f in self.features:
            out[f['layer']] = out.get(f['layer'], 0) + 1
        return out

    def swatch(self, lyr):
        """Contents row picture: a checkbox (is this type shown?) followed by its map symbol."""
        on = lyr['id'] not in self.hidden
        key = json.dumps([on, lyr['geometry'], lyr['color'], lyr['width'], lyr.get('style')], sort_keys=True)
        if key not in self.swatches:
            img = Image.new('RGBA', (56, 20), (255, 255, 255, 0))
            box = icons.checkbox(on, 16)
            img.alpha_composite(box, (0, 2))
            try:
                sym = symbols.swatch(lyr, 30, 20, bg='#ffffff')
            except Exception:
                sym = Image.new('RGBA', (30, 20), lyr['color'])
            img.alpha_composite(sym.convert('RGBA'), (24, 0))
            self.swatches[key] = ImageTk.PhotoImage(img)
        return self.swatches[key]

    def group_check(self, name):
        ids = [l['id'] for l in self.schema['layers'] if sch.group_of(l) == name]
        off = sum(1 for i in ids if i in self.hidden)
        state = (off == 0, 0 < off < len(ids))
        key = ('group',) + state
        if key not in self.swatches:
            self.swatches[key] = ImageTk.PhotoImage(icons.checkbox(state[0], 16, state[1]))
        return self.swatches[key]

    # ---- which feature list is in use
    def lists_folder(self):
        return os.path.join(os.path.dirname(self.settings_path), 'lists')

    def own_lists(self):
        """Lists set aside on this computer when another one was chosen: {name: path}."""
        out = {}
        try:
            for f in sorted(os.listdir(self.lists_folder())):
                if f.endswith('.gfl'):
                    out[os.path.splitext(f)[0]] = os.path.join(self.lists_folder(), f)
        except OSError:
            pass
        return out

    def keep_list(self):
        """Set the current list aside before another takes its place, unless it is a ready-made one as it came."""
        now = self.schema
        bare = lambda s: [dict(l, id='') for l in s['layers']]
        if now['name'] in starters.names() and not now['databases'] and bare(starters.build(now['name'])) == bare(now):
            return
        os.makedirs(self.lists_folder(), exist_ok=True)
        name = re.sub(r'[^\w .()-]+', '_', now['name']).strip(' .') or 'My list'
        if name in starters.names():
            name += ' (mine)'
        sch.save(now, os.path.join(self.lists_folder(), name + '.gfl'))

    def list_menu(self, e=None):
        m = tk.Menu(self.root, tearoff=0)
        mine = self.own_lists()
        for n in starters.names():
            m.add_command(label=('✓  ' if n == self.schema['name'] else '     ') + n, command=lambda n=n: self.use_list(starters.build(n)))
        if mine:
            m.add_separator()
            for n, path in mine.items():
                m.add_command(label='     ' + n, command=lambda p=path: self.use_list_file(p))
        m.add_separator()
        m.add_command(label='Build or change a list…', command=self.edit_feature_list)
        m.tk_popup(self.list_label.winfo_rootx() + 12, self.list_label.winfo_rooty() + self.list_label.winfo_height())

    def use_list_file(self, path):
        try:
            self.use_list(sch.load(path))
        except (OSError, ValueError) as exc:
            messagebox.showerror(APP, 'That list could not be read.\n\n%s' % exc, parent=self.root)

    def use_list(self, new):
        """Switch to another feature list. Types that already have markups stay, whatever list they came from."""
        self.finish_draft()
        self.apply_attr_pane()
        self.flush_view()
        try:
            self.keep_list()
        except OSError as exc:
            if not messagebox.askyesno(APP, 'Your current list could not be set aside (%s). Switch anyway and lose it?' % exc, parent=self.root):
                return
        merged, id_map = sch.merge_keep_used(new, self.schema, set(self.lib.counts_by_layer()))
        self.take_list(sch.normalise(merged), id_map)
        self.set_status('Now using the %s list.   Your markups are all still here.' % self.schema['name'])

    def refresh_palette(self):
        self.list_label.config(text='List: %s  ▾' % self.schema['name'])
        FILTERS['block'] = 'Show: current %s only' % self.job[1]
        self.filter_box.config(values=list(FILTERS.values()))
        self.filter_var.set(FILTERS[self.view_filter])
        self.palette.unbind('<<TreeviewSelect>>')
        for iid in self.palette.get_children():     # remember which groups were folded
            self.group_open[iid] = bool(self.palette.item(iid, 'open'))
        self.palette.delete(*self.palette.get_children())
        counts = self.counts()
        names = sch.groups(self.schema)
        grouped = len(names) > 1
        for name in names if grouped else []:
            iid = 'group:' + name
            self.palette.insert('', 'end', iid=iid, text='  ' + name, image=self.group_check(name),
                                open=self.group_open.get(iid, True), tags=('group',))
        for lyr in self.schema['layers']:
            n = counts.get(lyr['id'], 0)
            parent = 'group:' + sch.group_of(lyr) if grouped else ''
            self.palette.insert(parent, 'end', iid=lyr['id'], image=self.swatch(lyr),
                                text='  ' + lyr['name'], values=(n if n else '',))
        self.palette.tag_configure('group', foreground=TEXT, font=semi(9))
        if self.mode == 'draw' and self.layer():
            self.palette.selection_set(self.layer_id)
        self.root.update_idletasks()
        self.palette.bind('<<TreeviewSelect>>', self.on_palette_select)

    def update_counts(self):
        counts = self.counts()
        for lyr in self.schema['layers']:
            if self.palette.exists(lyr['id']):
                n = counts.get(lyr['id'], 0)
                self.palette.set(lyr['id'], 'n', n if n else '')

    def on_palette_click(self, event):
        """A click on a row's checkbox turns that feature type (or whole group) off or on."""
        iid = self.palette.identify_row(event.y)
        self.palette_held, self.palette_to = (iid, event.y) if iid else None, None
        if not iid or self.palette.identify_column(event.x) != '#0':
            return None
        if 'image' not in str(self.palette.identify_element(event.x, event.y)):
            return None
        box = self.palette.bbox(iid, '#0')
        if not box:
            return None
        # the picture is the checkbox then the symbol; only its first 20 pixels are the checkbox
        probe = event.x
        while probe > box[0] and 'image' in str(self.palette.identify_element(probe - 1, event.y)):
            probe -= 1
        if event.x - probe > 20:
            return None
        self.palette_held = None
        if iid.startswith('group:'):
            ids = [l['id'] for l in self.schema['layers'] if 'group:' + sch.group_of(l) == iid]
            hide = not all(i in self.hidden for i in ids)
        else:
            ids, hide = [iid], iid not in self.hidden
        layers = {l['id']: l for l in self.schema['layers']}
        for i in ids:
            (self.hidden.add if hide else self.hidden.discard)(i)
            if self.palette.exists(i) and i in layers:
                self.palette.item(i, image=self.swatch(layers[i]))
        for g_iid in self.palette.get_children():
            if g_iid.startswith('group:'):
                self.palette.item(g_iid, image=self.group_check(g_iid[6:]))
        if self.selected_feature() and not self.shown(self.selected_feature()):
            self.selected = None
        self.redraw()
        return 'break'

    # ---- the order of the list, which is also what lies on top of what on the map
    def reorder(self, new, say=None):
        if [(l['id'], l.get('group')) for l in new['layers']] == [(l['id'], l.get('group')) for l in self.schema['layers']]:
            return
        self.schema = sch.normalise(new)
        self.refresh_palette()
        self.redraw()
        self.save()
        self.set_status(say or 'The list order is saved.   Things higher in the list are drawn over things of the same kind below them.')

    def sort_menu(self, e=None):
        m = tk.Menu(self.root, tearoff=0)
        for text, how in (('A to Z', 'name'), ('Points, lines, areas', 'kind'), ('Most used first', 'used')):
            m.add_command(label=text, command=lambda h=how: self.reorder(sch.arrange(self.schema, h, self.lib.counts_by_layer())))
        if sch.BOTTOM in sch.groups(self.schema):
            m.add_command(label='%s at the bottom' % sch.BOTTOM, command=lambda: self.reorder(sch.sink(self.schema)))
        m.add_separator()
        m.add_command(label='Or drag a name up or down', state='disabled')
        m.tk_popup(self.sort_label.winfo_rootx(), self.sort_label.winfo_rooty() + self.sort_label.winfo_height())

    def palette_menu(self, e):
        iid = self.palette.identify_row(e.y)
        if not iid:
            return
        beside = list(self.palette.get_children(self.palette.parent(iid)))
        at = beside.index(iid)
        m = tk.Menu(self.root, tearoff=0)
        for text, to, after, can in (('Move up', at - 1, False, at > 0), ('Move down', at + 1, True, at < len(beside) - 1),
                                     ('Move to the top', 0, False, at > 0), ('Move to the bottom', len(beside) - 1, True, at < len(beside) - 1)):
            m.add_command(label=text, state='normal' if can else 'disabled',
                          command=(lambda t=beside[to], a=after: self.reorder(sch.move(self.schema, iid, t, a))) if can else None)
        m.tk_popup(e.x_root, e.y_root)

    def palette_drag(self, e):
        held = self.palette_held
        if not held or (abs(e.y - held[1]) < 8 and not self.palette_to):
            return
        if not 12 < e.y < self.palette.winfo_height() - 12:
            self.palette.yview_scroll(-1 if e.y <= 12 else 1, 'units')
        row = self.palette.identify_row(e.y)
        if row and held[0].startswith('group:') and not row.startswith('group:'):
            row = self.palette.parent(row) or row
        box = self.palette.bbox(row) if row else None
        for r in self.palette.tag_has('drop'):
            self.palette.item(r, tags=[t for t in self.palette.item(r, 'tags') if t != 'drop'])
        if not row or row == held[0]:
            self.palette_to = (None, False)
            return
        # over the lower half of a row means after it; going down the list a whole group counts as its heading's lower half
        after = bool(box) and e.y > box[1] + box[3] / 2
        if held[0].startswith('group:'):
            rows = list(self.palette.get_children())
            after = rows.index(row) > rows.index(held[0])
        self.palette_to = (row, after)
        self.palette.item(row, tags=tuple(self.palette.item(row, 'tags')) + ('drop',))
        self.palette.tag_configure('drop', background=BTN_ON)
        self.palette.config(cursor='sb_v_double_arrow')

    def palette_drop(self, e):
        held, to, self.palette_held, self.palette_to = self.palette_held, self.palette_to, None, None
        if not to:
            return
        self.palette.config(cursor='')
        if self.mode == 'draw' and not self.draft:          # pressing the name had picked it up for drawing
            self.set_mode('pan')
        for r in self.palette.tag_has('drop'):
            self.palette.item(r, tags=[t for t in self.palette.item(r, 'tags') if t != 'drop'])
        if to[0]:
            self.reorder(sch.move(self.schema, held[0], to[0], to[1]))

    def on_palette_select(self, event=None):
        sel = self.palette.selection()
        if sel and sel[0].startswith('group:'):
            return
        if sel and self.doc:
            if self.mode == 'draw' and sel[0] == self.layer_id:
                return
            self.finish_draft()
            self.layer_id = sel[0]
            if sel[0] in self.hidden:       # drawing a hidden type would be drawing blind
                self.hidden.discard(sel[0])
                self.palette.item(sel[0], image=self.swatch(self.layer(sel[0])))
            self.set_mode('draw')

    def edit_feature_list(self):
        self.finish_draft()
        self.flush_view()
        schema, used, ids, note = self.schema, self.lib.counts_by_layer(), {}, ''
        while True:
            editor = FeatureListEditor(self.root, schema, used, self.start_dir())
            editor.id_map = ids
            editor.err.config(text=note, fg='#3b424a' if note else '#b3261e')
            result = editor.run()
            if not result:
                return
            if result[0] != 'reopen':
                break
            _, schema, ids, note = result
            counts = {}
            for k, n in self.lib.counts_by_layer().items():
                counts[ids.get(k, k)] = counts.get(ids.get(k, k), 0) + n
            used = counts
        self.take_list(*result)

    def take_list(self, new, id_map):
        self.lib.remap_layers(id_map)
        self.schema = new
        self.save()
        self.swatches = {}
        if not self.layer():
            self.layer_id = None
            if self.mode == 'draw':
                self.set_mode('pan')
        if self.doc:
            self.load_view()        # re-reads positions, so a changed arrow length never moves a point
        self.refresh_palette()
        self.update_title()
        self.attr_for = None
        self.refresh_attr_pane(force=True)
        self.redraw()

    def project_settings(self):
        if not self.doc:
            return
        while True:
            dlg = ProjectDialog(self.root, self)
            result = dlg.run(dlg.first)
            self.update_title()
            self.update_georef_banner()
            if result == 'gcp':
                self.set_mode('gcp')
                return
            if result != 'reopen':
                return

    # ---------------------------------------------------------------- view
    def page_rect(self):
        """(x0, y0, x1, y1) of the page on show, in page coordinates."""
        return self.doc.rect(self.page_index)

    def p2s(self, x, y):
        return x * self.scale + self.ox, y * self.scale + self.oy

    def s2p(self, x, y):
        return (x - self.ox) / self.scale, (y - self.oy) / self.scale

    def go_page(self, step):
        if not self.doc:
            return
        new = max(0, min(self.doc.page_count - 1, self.page_index + step))
        if new != self.page_index:
            self.finish_draft()
            self.flush_view()
            self.page_index = new
            self.base_cache = None
            self.selected = None
            self.update_georef_banner()
            self.load_view()
            self.fit_page()

    def fit_page(self):
        if not self.doc:
            return
        self.root.update_idletasks()
        rx0, ry0, rx1, ry1 = self.page_rect()
        cw, ch = max(100, self.canvas.winfo_width()), max(100, self.canvas.winfo_height())
        self.scale = max(MIN_ZOOM, min(MAX_ZOOM, min((cw - 30) / rx1, (ch - 30) / ry1)))
        self.ox = (cw - rx1 * self.scale) / 2 - rx0 * self.scale
        self.oy = (ch - ry1 * self.scale) / 2 - ry0 * self.scale
        self.view_changed()

    def fit_width(self):
        if not self.doc:
            return
        self.root.update_idletasks()
        rx0, ry0, rx1, ry1 = self.page_rect()
        cw = max(100, self.canvas.winfo_width())
        top = self.s2p(0, 0)[1]
        self.scale = max(MIN_ZOOM, min(MAX_ZOOM, (cw - 30) / rx1))
        self.ox = 15 - rx0 * self.scale
        self.oy = min(15 - ry0 * self.scale, -max(ry0, top) * self.scale + 15)
        self.view_changed()

    def zoom_by(self, factor, x=None, y=None):
        if not self.doc:
            return
        if x is None:
            x, y = self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2
        new = max(MIN_ZOOM, min(MAX_ZOOM, self.scale * factor))
        px, py = self.s2p(x, y)
        self.scale = new
        self.ox, self.oy = x - px * new, y - py * new
        self.view_changed()

    def on_wheel(self, e):
        self.zoom_by(1.15 if e.delta > 0 else 1 / 1.15, e.x, e.y)
        return 'break'

    def on_resize(self, event):
        if self.doc:
            self.view_changed()

    def view_changed(self):
        """Instant preview from the cached raster, then a crisp render once things settle."""
        self.zoom_label.config(text='%d%%' % round(self.scale * 100))
        if self.doc:
            self.page_label.config(text='%d / %d' % (self.page_index + 1, self.doc.page_count))
        first = self.base_cache is None
        self.draw_base(sharp=first)
        self.redraw(fast=not first)
        if self.sharp_job is not None:
            self.root.after_cancel(self.sharp_job)
        self.sharp_job = self.root.after(140, self.sharpen)

    def sharpen(self):
        self.sharp_job = None
        if self.doc:
            self.draw_base(sharp=True)
            self.compose()

    def visible_rect(self):
        rx0, ry0, rx1, ry1 = self.page_rect()
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        x0, y0 = self.s2p(0, 0)
        x1, y1 = self.s2p(cw, ch)
        x0, y0, x1, y1 = max(rx0, x0), max(ry0, y0), min(rx1, x1), min(ry1, y1)
        return (x0, y0, x1, y1) if x1 - x0 > 1e-6 and y1 - y0 > 1e-6 else None

    def draw_base(self, sharp):
        c = self.canvas
        c.delete('base')
        if not self.doc:
            return
        rx0, ry0, rx1, ry1 = self.page_rect()
        ax, ay = self.p2s(rx0, ry0)
        bx, by = self.p2s(rx1, ry1)
        c.create_rectangle(ax - 1, ay - 1, bx + 1, by + 1, fill='white', outline='#b7bdc4', tags=('base', 'pagebg'))
        vis = self.visible_rect()
        if vis:
            try:
                if sharp:
                    img = self.doc.render(self.page_index, self.scale, vis)
                    self.base_cache = (img, vis, self.scale)
                    shown, place = img, vis
                else:
                    img, clip, s = self.base_cache
                    ix0, iy0 = max(vis[0], clip[0]), max(vis[1], clip[1])
                    ix1, iy1 = min(vis[2], clip[2]), min(vis[3], clip[3])
                    shown = None
                    if ix1 - ix0 > 0.5 / s and iy1 - iy0 > 0.5 / s:
                        box = (int((ix0 - clip[0]) * s), int((iy0 - clip[1]) * s),
                               max(int((ix0 - clip[0]) * s) + 1, int(round((ix1 - clip[0]) * s))),
                               max(int((iy0 - clip[1]) * s) + 1, int(round((iy1 - clip[1]) * s))))
                        size = (max(1, int(round((ix1 - ix0) * self.scale))),
                                max(1, int(round((iy1 - iy0) * self.scale))))
                        shown = img.crop(box)
                        if shown.size != size:
                            shown = shown.resize(size, Image.Resampling.BILINEAR)
                        place = (ix0, iy0, ix1, iy1)
                self.frame = (shown, place) if shown is not None else None
            except Exception as exc:
                self.frame = None
                c.create_text(ax + 20, ay + 20, text='Could not draw this page: %s' % exc,
                              fill='#b00020', anchor='nw', tags='base')
        else:
            self.frame = None
        c.tag_lower('base')

    def compose(self, fast=False):
        """Paint the features, in legend symbology, onto the visible piece of the map."""
        c = self.canvas
        c.delete('pic')
        if not self.doc or not self.frame:
            return
        base, place = self.frame
        sx, sy = self.p2s(place[0], place[1])
        sx, sy = round(sx), round(sy)
        layers = {l['id']: l for l in self.schema['layers']}
        order = {'polygon': 0, 'line': 1, 'slope': 2, 'point': 3}
        feats = [f for f in self.features if f['page'] == self.page_index and f['layer'] in layers and self.shown(f)]
        place = {l['id']: -i for i, l in enumerate(self.schema['layers'])}       # top of the list, top of the pile
        feats.sort(key=lambda f: (order[layers[f['layer']]['geometry']], place[f['layer']]))
        img = base
        if feats:
            w, h = base.size
            painter = symbols.Painter((w, h), self.scale, ss=1 if fast else 2,
                                      origin=(self.ox - sx, self.oy - sy))
            pad = 40 + 20 * self.scale
            crowded, used = len(feats) > 1500, set()     # with thousands on show, labels that would pile up are skipped
            for f in feats:
                pts = [(x * self.scale + self.ox - sx, y * self.scale + self.oy - sy) for x, y in f['pts']]
                if max(p[0] for p in pts) < -pad or min(p[0] for p in pts) > w + pad or \
                        max(p[1] for p in pts) < -pad or min(p[1] for p in pts) > h + pad:
                    continue
                lyr = layers[f['layer']]
                text = '' if crowded and fast else self.label_for(f, lyr)
                if crowded and text:
                    spot = (int(sum(p[0] for p in pts) / len(pts) / 44), int(sum(p[1] for p in pts) / len(pts) / 16))
                    text = '' if spot in used else text
                    used.add(spot)
                painter.feature(lyr, pts, text, f['id'] == self.selected or f['id'] in self.picked)
            over = painter.result()
            img = base.copy()
            img.paste(over, (0, 0), over)
        self.base_photo = ImageTk.PhotoImage(img)
        c.create_image(sx, sy, image=self.base_photo, anchor='nw', tags=('base', 'pic'))
        c.tag_lower('pic')
        c.tag_lower('pagebg')

    # ------------------------------------------------------------- overlay
    def flat(self, pts):
        out = []
        for x, y in pts:
            sx, sy = self.p2s(x, y)
            out += [sx, sy]
        return out

    def size_words(self, metres, hectares=None):
        by = measures.chosen(self.settings)
        return measures.length(metres, by[0]) if hectares is None else measures.area(hectares, by[1])

    def size_of(self, f, lyr):
        """The length of a line or the area of a polygon, in words; '' when the map is not georeferenced."""
        if lyr['geometry'] not in ('line', 'polygon'):
            return ''
        closed = lyr['geometry'] == 'polygon'
        m = self.measure(f['pts'], closed, f['page'])
        return '' if not m else self.size_words(None, m[1]) if closed else self.size_words(m[0])

    def label_abroad(self, f, lyr):
        """label_for, for a markup whose points are already longitude and latitude, as in a KMZ."""
        own = str(f['attrs'].get(importer.LABEL, ''))
        if SIZE not in own:
            return self.label_for(f, lyr)
        zone = geo.utm_zone_for(f['pts'][0][0])
        utm = [geo.utm(zone).fwd(*p) for p in f['pts']]
        size = '' if lyr['geometry'] not in ('line', 'polygon') else self.size_words(export.line_length(utm)) if lyr['geometry'] == 'line' else \
            self.size_words(None, abs(export.ring_area([list(p) for p in utm])) / 10000)
        return own[:60].replace(SIZE, size).strip()

    def label_for(self, f, lyr):
        """Map label: the slope value on slope arrows, the first text field (e.g. FC number) on points."""
        geom = lyr['geometry']
        if importer.LABEL in f['attrs']:
            own = str(f['attrs'][importer.LABEL]).strip()[:60]
            return symbols.OwnLabel(own.replace(SIZE, self.size_of(f, lyr)).strip() if SIZE in own else own)
        if geom not in ('slope', 'point'):
            return ''
        for fld in lyr['fields']:
            if geom == 'point' and fld['type'] != 'text':
                continue
            val = str(f['attrs'].get(fld['name'], '')).strip()
            if val:
                show = fld.get('show') or ''
                if '{}' in show:
                    return show.replace('{}', val)[:24]
                if fld['name'].upper().endswith('PCT') and not val.endswith('%'):
                    val += '%'
                return val[:24]
            if geom == 'slope':
                break
        return ''

    def draw_feature(self, f, lyr, tags, selected=False):
        c = self.canvas
        col = lyr['color']
        w = max(2, int(round(lyr['width'] * self.scale))) + (2 if selected else 0)
        halo = '#ffffff'
        pts = f['pts']
        geom = lyr['geometry']
        if geom == 'point':
            x, y = self.p2s(*pts[0])
            r = 6 if not selected else 8
            c.create_oval(x - r, y - r, x + r, y + r, fill=col, outline=halo, width=2, tags=tags)
            lab = self.label_for(f, lyr)
            if lab:
                self.text(x + r + 4, y, lab, 'w', tags)
        elif geom == 'slope':
            xy = self.flat(pts)
            if len(pts) >= 2 and math.hypot(xy[2] - xy[0], xy[3] - xy[1]) > 1:
                c.create_line(*xy[:4], fill=halo, width=w + 3, arrow='last', arrowshape=(13, 15, 6), tags=tags)
                c.create_line(*xy[:4], fill=col, width=w, arrow='last', arrowshape=(11, 13, 5), tags=tags)
            ax, ay = (xy[0] + xy[-2]) / 2, (xy[1] + xy[-1]) / 2
            c.create_oval(ax - 4, ay - 4, ax + 4, ay + 4, fill=col, outline=halo, width=1, tags=tags)
            lab = self.label_for(f, lyr)
            if lab:
                mx, my = (xy[0] + xy[-2]) / 2, (xy[1] + xy[-1]) / 2
                self.text(mx + 8, my - 8, lab, 'sw', tags)
        elif geom == 'line':
            if len(pts) >= 2:
                xy = self.flat(pts)
                kw = dict(arrow='last', arrowshape=(12, 14, 5)) if symbols.style_of(lyr)['kind'] == 'arrow' else {}
                c.create_line(*xy, fill=halo, width=w + 2, capstyle='round', joinstyle='round', tags=tags)
                c.create_line(*xy, fill=col, width=w, capstyle='round', joinstyle='round', tags=tags, **kw)
        else:
            if len(pts) >= 3:
                xy = self.flat(pts)
                c.create_polygon(*xy, fill=col, outline='', stipple='gray12', tags=tags)
                c.create_polygon(*xy, fill='', outline=halo, width=w + 2, joinstyle='round', tags=tags)
                c.create_polygon(*xy, fill='', outline=col, width=w, joinstyle='round', tags=tags)

    def text(self, x, y, text, anchor, tags):
        c = self.canvas
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            c.create_text(x + dx, y + dy, text=text, anchor=anchor, fill='white',
                          font=(FONT, 9, 'bold'), tags=tags)
        c.create_text(x, y, text=text, anchor=anchor, fill='#101010', font=(FONT, 9, 'bold'), tags=tags)

    def redraw(self, fast=False):
        c = self.canvas
        c.delete('feat')
        c.delete('handle')
        if not self.doc:
            c.delete('draft')
            return
        layers = {l['id']: l for l in self.schema['layers']}
        self.compose(fast)
        sel = self.selected_feature()
        if sel and self.mode == 'select':
            lyr = layers[sel['layer']]
            pts = sel['pts']
            if lyr['geometry'] in ('line', 'polygon'):
                pairs = list(zip(pts, pts[1:]))
                if lyr['geometry'] == 'polygon':
                    pairs.append((pts[-1], pts[0]))
                for a, b in pairs:
                    x, y = self.p2s((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                    c.create_oval(x - 4, y - 4, x + 4, y + 4, fill='#ffffff', outline=ACCENT, tags='handle')
            for k, (x, y) in enumerate(self.p2s(*p) for p in self.handles(sel, lyr)):
                if lyr['geometry'] == 'slope' and k == 1:    # round handle on the arrow head turns it
                    c.create_oval(x - 5, y - 5, x + 5, y + 5, fill='#ffffff', outline=ACCENT, width=2, tags='handle')
                else:
                    c.create_rectangle(x - 5, y - 5, x + 5, y + 5, fill='white', outline='#0b7fa3', width=2, tags='handle')
        self.refresh_attr_pane()
        for i, (px, py, e, n) in enumerate(self.gcps.get(self.page_index, []), 1):
            x, y = self.p2s(px, py)
            c.create_line(x - 9, y, x + 9, y, fill='#ff2d95', width=2, tags='feat')
            c.create_line(x, y - 9, x, y + 9, fill='#ff2d95', width=2, tags='feat')
            self.text(x + 8, y - 8, 'CP%d' % i, 'sw', 'feat')
        self.draw_draft()
        if self.mode == 'measure' and not fast:
            self.show_ruler()

    def draw_draft(self):
        c = self.canvas
        c.delete('draft')
        self.draw_ruled()
        lyr = self.pen()
        if not self.draft or not lyr:
            return
        mp = self.snap(*self.mouse)
        pts = self.draft + [list(mp)]
        if lyr['geometry'] == 'slope':
            free = [self.draft[0], list(self.s2p(*self.mouse))]
            pts = sch.slope_points(sch.slope_anchor(free, lyr),
                                   (free[1][0] - free[0][0], free[1][1] - free[0][1]), lyr) or free
        fake = {'pts': pts, 'attrs': {}}
        geom = lyr['geometry']
        if geom == 'polygon' and len(pts) < 3:
            xy = self.flat(pts)
            c.create_line(*xy, fill=lyr['color'], width=2, tags='draft')
        else:
            self.draw_feature(fake, lyr, 'draft')
        for x, y in (self.p2s(*p) for p in self.draft):
            c.create_rectangle(x - 3, y - 3, x + 3, y + 3, fill='white', outline=lyr['color'], tags='draft')
        if geom in ('line', 'polygon'):
            self.draw_sizes(pts, geom == 'polygon', True)

    def draw_sizes(self, pts, closed, drawing):
        """Lengths along each side of a shape and, while it is drawn, its totals beside the mouse."""
        utm = [self.to_utm(self.page_index, x, y) for x, y in pts]
        if any(u is None for u in utm):
            return
        xy = [self.p2s(*p) for p in pts]
        sides = list(zip(xy, xy[1:], utm, utm[1:]))
        if closed and len(pts) > 2:
            sides.append((xy[-1], xy[0], utm[-1], utm[0]))
        many = len(pts) > 2
        for a, b, ua, ub in sides if many and len(sides) <= 60 else []:
            text = self.size_words(export.line_length([ua, ub]))
            if math.hypot(b[0] - a[0], b[1] - a[1]) > 9 * len(text):           # only where there is room for it
                self.text((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 - 9, text, 'center', 'draft')
        if not drawing:
            return
        lines = [(t, n == 0) for n, t in enumerate(self.totals(pts, closed))]
        if len(utm) > 1 and utm[-1] != utm[-2]:
            way = measures.bearing(utm[-2], utm[-1])
            lines.append(('This side %s   %s' % (self.size_words(export.line_length(utm[-2:])), way) if many else 'Bearing ' + way, False))
        if not lines:
            return
        c, (x, y) = self.canvas, self.mouse
        ids, top = [], y + 18
        for text, big in lines:
            ids.append(c.create_text(x + 26, top, text=text, anchor='nw', fill='#101010', font=semi(12) if big else (FONT, 9), tags='draft'))
            top = c.bbox(ids[-1])[3] + 1
        x0, y0, x1, y1 = c.bbox(*ids)
        dx = min(0, c.winfo_width() - 8 - x1 - 8) and -(x1 - x + 18)        # near the edge it goes to the other side of the mouse
        dy = min(0, c.winfo_height() - 8 - y1 - 6) and -(y1 - y + 14)
        box = c.create_rectangle(x0 - 8, y0 - 5, x1 + 8, y1 + 5, fill='#ffffff', outline=ACCENT, tags='draft')
        c.tag_lower(box, ids[0])
        for i in ids + [box]:
            c.move(i, dx, dy)

    def totals(self, pts, closed):
        """What a shape measures, most important first; [] when there is nothing to say."""
        m = self.measure(pts, closed)
        if not m:
            return []
        if closed and len(pts) > 2:
            return [self.size_words(None, m[1]), 'Perimeter ' + self.size_words(m[0])]
        return [self.size_words(m[0] / 2 if closed else m[0])]          # two corners: there and back is one side

    # ------------------------------------------------------------ measuring
    def pen(self):
        """The type being drawn: the one picked in the list, or the measuring line."""
        return dict(RULERS[self.ruler]) if self.mode == 'measure' else self.layer()

    def start_measure(self, what):
        if not self.doc:
            return
        if not self.page_georefs():
            messagebox.showinfo(APP, 'This page is not georeferenced, so it has no real size to measure.\n\nAdd control points under Setup > Georeferencing first, or measure it in the '
                                     'Document view with a scale.', parent=self.root)
            return
        self.set_mode('measure')
        self.ruler = what
        for k, b in self.ruler_btns.items():
            b.config(bg=BTN_ON if k == what else PANEL)
        self.show_ruler()

    def show_ruler(self):
        """The bar at the top of the map while measuring."""
        if self.mode != 'measure':
            self.ruler_bar.place_forget()
            return
        said = self.totals(self.ruled, self.ruler == 'polygon') if self.ruled else []
        self.ruler_label.config(text='     '.join(said) or {'line': 'Click along the distance. Double-click to finish.',
                                                            'polygon': 'Click each corner. Double-click to finish.'}[self.ruler])
        for b in self.ruler_needs:
            b.pack_forget()
        if self.ruled:
            last = self.ruler_label
            for b in self.ruler_needs:
                b.pack(side='left', padx=(4, 0), after=last)
                last = b
        self.ruler_bar.place(relx=0.5, y=12, anchor='n')

    def draw_ruled(self):
        if self.ruled and self.mode == 'measure':
            lyr = RULERS[self.ruler]
            self.draw_feature({'pts': self.ruled, 'attrs': {}}, lyr, 'draft')
            for x, y in (self.p2s(*p) for p in self.ruled):
                self.canvas.create_rectangle(x - 3, y - 3, x + 3, y + 3, fill='white', outline=lyr['color'], tags='draft')
            self.draw_sizes(self.ruled, self.ruler == 'polygon', False)

    def clear_measure(self):
        self.ruled = self.draft = None
        self.redraw()
        self.show_ruler()
        self.set_status()

    def copy_measure(self):
        if self.ruled:
            self.root.clipboard_clear()
            self.root.clipboard_append('\n'.join(self.totals(self.ruled, self.ruler == 'polygon')))
            self.set_status('Copied.')

    def save_measure(self):
        """Keep the measurement as a markup that always shows its own size."""
        if not self.ruled:
            return
        want = RULERS[self.ruler]
        lyr = next((l for l in self.schema['layers'] if l['name'] == want['name'] and l['geometry'] == want['geometry']), None)
        if not lyr:
            new = copy.deepcopy(self.schema)
            new['layers'].insert(0, dict(copy.deepcopy(want), id=sch.new_id()))
            self.schema = sch.normalise(new)
            self.refresh_palette()
            lyr = self.schema['layers'][0]
        self.keep_measure(lyr, SIZE)

    def save_measure_as(self):
        """Keep the shape as one of the feature types in the list."""
        types = [l for l in self.schema['layers'] if l['geometry'] == self.ruler and l['name'] != RULERS[self.ruler]['name']]
        if not self.ruled:
            return
        if not types:
            messagebox.showinfo(APP, 'The feature list has no %s types. Use Save instead.' % self.ruler, parent=self.root)
            return
        m = tk.Menu(self.root, tearoff=0)
        groups = {}
        for l in types:
            groups.setdefault(sch.group_of(l) or 'Other', []).append(l)
        for name, members in groups.items():
            into = tk.Menu(m, tearoff=0) if len(groups) > 1 else m
            for l in members:
                into.add_command(label=l['name'], command=lambda l=l: self.keep_measure(l))
            if into is not m:
                m.add_cascade(label=name, menu=into)
        b = self.ruler_needs[1]
        m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def keep_measure(self, lyr, label=None):
        pts, self.ruled = self.ruled, None
        self.add_feature(lyr, pts)
        new = self.features[-1]
        if label:
            new['attrs'][importer.LABEL] = label
        self.set_mode('select')
        self.selected = new['id']
        self.redraw()
        self.set_status('Saved as %s. Drag its corners to change it; Ctrl+Z takes it back.' % lyr['name'])

    def toggle_size(self):
        """Show the length or area of the selected markup on the map, or stop showing it."""
        f = self.pane_feature()
        lyr = self.layer(f['layer']) if f else None
        if not lyr or lyr['geometry'] not in ('line', 'polygon'):
            self.set_status('Select a line or an area first, then press Show Size.')
            return
        self.apply_attr_pane()
        self.checkpoint()
        own = str(f['attrs'].get(importer.LABEL, ''))
        on = SIZE not in own
        own = (own + ' ' + SIZE).strip() if on else ' '.join(own.replace(SIZE, '').split())
        if own:
            f['attrs'][importer.LABEL] = own
        else:
            f['attrs'].pop(importer.LABEL, None)
        self.attr_for = None
        self.redraw()
        self.set_status('Its size now shows on the map.' if on else 'Its size no longer shows on the map.')

    # ------------------------------------------------------------ geometry
    def snap(self, sx, sy, skip=None):
        """Screen point -> page point, snapped to a nearby existing vertex when snapping is on."""
        if self.snap_on.get():
            best, best_d = None, PICK_PX
            for f in self.features:
                if f['page'] != self.page_index or not self.shown(f):
                    continue
                for i, (x, y) in enumerate(f['pts']):
                    if skip and skip == (f['id'], i):
                        continue
                    px, py = self.p2s(x, y)
                    d = math.hypot(px - sx, py - sy)
                    if d < best_d:
                        best, best_d = (x, y), d
            if best:
                return best
        return self.s2p(sx, sy)

    def handles(self, f, lyr):
        """Grab points for a selected feature. A slope arrow has its centre (the point) and its head."""
        if lyr and lyr['geometry'] == 'slope' and len(f['pts']) == 2:
            cx, cy = sch.slope_anchor(f['pts'], lyr)
            (x0, y0), (x1, y1) = f['pts']
            ln = math.hypot(x1 - x0, y1 - y0) or 1.0
            reach = max(ln / 2, 18 / self.scale)    # keep the turn handle clear of the centre when zoomed out
            return [[cx, cy], [cx + (x1 - x0) / ln * reach, cy + (y1 - y0) / ln * reach]]
        return f['pts']

    def selected_feature(self):
        return next((f for f in self.features if f['id'] == self.selected), None)

    def pick(self, sx, sy):
        layers = {l['id']: l for l in self.schema['layers']}
        best, best_d = None, PICK_PX
        inside = []
        for f in self.features:
            if f['page'] != self.page_index or f['layer'] not in layers or not self.shown(f):
                continue
            geom = layers[f['layer']]['geometry']
            xy = [self.p2s(*p) for p in f['pts']]
            if geom == 'point':
                d = math.hypot(xy[0][0] - sx, xy[0][1] - sy) - 3
            else:
                segs = list(zip(xy, xy[1:]))
                if geom == 'polygon':
                    segs.append((xy[-1], xy[0]))
                    if point_in_polygon(sx, sy, xy):
                        inside.append((abs(export.ring_area([list(p) for p in xy])), f))
                d = min((dist_to_segment(sx, sy, a[0], a[1], b[0], b[1]) for a, b in segs), default=1e9)
            if d < best_d:
                best, best_d = f, d
        if best is None and inside:
            best = min(inside, key=lambda t: t[0])[1]
        return best

    def measure(self, pts, closed=False, page=None):
        """Length (m) and area (ha) of page points, or None when not georeferenced."""
        utm = [self.to_utm(self.page_index if page is None else page, x, y) for x, y in pts]
        if any(p is None for p in utm) or len(utm) < 2:
            return None
        length = export.line_length(utm + ([utm[0]] if closed else []))
        area = abs(export.ring_area([list(p) for p in utm])) / 10000 if closed and len(utm) >= 3 else 0
        return length, area

    def resize_slopes(self):
        """Bring every slope arrow to its feature type's fixed length, keeping spot and direction."""
        layers = {l['id']: l for l in self.schema['layers']}
        for f in self.features:
            lyr = layers.get(f['layer'])
            if lyr and lyr['geometry'] == 'slope' and len(f['pts']) >= 2:
                a, b = f['pts'][0], f['pts'][-1]
                new = sch.slope_points(sch.slope_anchor([a, b], lyr), (b[0] - a[0], b[1] - a[1]), lyr)
                if new:
                    f['pts'] = new

    # ---------------------------------------------------------------- undo
    def checkpoint(self):
        self.undo_stack.append(json.dumps(self.features))
        del self.undo_stack[:-100]
        self.redo_stack = []
        self.mark_dirty()

    def _restore(self, src, dst):
        if self.draft:
            self.draft = None
            self.redraw()
            return
        if not src:
            return
        dst.append(json.dumps(self.features))
        self.features = json.loads(src.pop())
        if not self.selected_feature():
            self.selected = None
        self.attr_for = None        # the pane must show the restored values
        self.mark_dirty()
        self.update_counts()
        self.redraw()

    def undo(self):
        self._restore(self.undo_stack, self.redo_stack)

    def redo(self):
        self._restore(self.redo_stack, self.undo_stack)

    # --------------------------------------------------------------- modes
    def set_mode(self, mode):
        if self.mode == 'measure':
            self.draft = self.ruled = None
        if mode != 'draw' and self.draft:
            self.finish_draft()
        self.mode = mode
        self.draft = None if mode != 'draw' else self.draft
        if mode != 'measure':
            for b in self.ruler_btns.values():
                b.config(bg=PANEL)
        self.show_ruler()
        self.pan_btn.config(bg=BTN_ON if mode == 'pan' else PANEL)
        self.select_btn.config(bg=BTN_ON if mode == 'select' else PANEL)
        self.text_btn.config(bg=BTN_ON if mode == 'text' else PANEL)
        if mode in ('select', 'draw'):
            self.show_tab('Edit')
        self.text_from = None
        if mode != 'draw':
            self.palette.selection_remove(self.palette.selection())
        if mode != 'select':
            self.selected = None
        for b in (self.pick_btn, self.many_btn):
            b.config(bg=BTN_ON if mode == 'pick' else PANEL)
        self.picked, self.pick_from = set(), None
        if mode == 'pick':
            self.pick_bar.place(relx=0.5, y=12, anchor='n')
        else:
            self.pick_bar.place_forget()
        self.drawn = None
        self.canvas.config(cursor={'pan': 'fleur', 'select': 'arrow', 'pick': 'arrow', 'text': 'xterm'}.get(mode, 'crosshair'))
        self.set_status()
        self.redraw()

    def set_space(self, down):
        if down != self.space:
            self.space = down
            self.canvas.config(cursor='fleur' if down else
                               {'pan': 'fleur', 'select': 'arrow', 'pick': 'arrow'}.get(self.mode, 'crosshair'))

    def ask_attrs(self, lyr, attrs, title=None):
        """Returns the attribute dict, or None if the user cancelled."""
        if not lyr['fields']:
            return dict(attrs)
        return AttrDialog(self.root, lyr, attrs, title).run()

    def add_feature(self, lyr, pts):
        """Add a drawn markup. Nothing is asked: its fields are in the Attributes pane to fill in."""
        self.checkpoint()
        feat = {'id': library.new_id(), 'layer': lyr['id'], 'page': self.page_index,
                'pts': [[float(x), float(y)] for x, y in pts],
                'attrs': {f['name']: f.get('default', '') for f in lyr['fields']},
                'values': dict(self.pvals), 'only': None}
        self.features.append(feat)
        self.draft = None
        self.drawn = feat['id']
        self.update_counts()
        self.redraw()

    def finish_draft(self, extra=None):
        lyr = self.pen()
        if not self.draft or not lyr:
            self.draft = None
            return
        pts = self.draft + ([list(extra)] if extra else [])
        clean = [pts[0]]
        for p in pts[1:]:
            a = self.p2s(*clean[-1])
            b = self.p2s(*p)
            if math.hypot(a[0] - b[0], a[1] - b[1]) > 1.5:
                clean.append(p)
        need = {'line': 2, 'polygon': 3, 'slope': 2}.get(lyr['geometry'], 1)
        self.draft = None
        if self.mode == 'measure':
            self.ruled = [[float(x), float(y)] for x, y in clean] if len(clean) >= need else None
            self.redraw()
            self.show_ruler()
            self.set_status()
        elif len(clean) >= need:
            if lyr['geometry'] == 'slope':
                # the drawn line only gives the spot and the direction; the arrow itself is a fixed size
                clean = sch.slope_points(sch.slope_anchor(clean[:2], lyr),
                                         (clean[1][0] - clean[0][0], clean[1][1] - clean[0][1]), lyr)
            self.add_feature(lyr, clean)
        else:
            self.redraw()

    # -------------------------------------------------------------- events
    def on_pan_start(self, e):
        self.pan_from = (e.x, e.y)

    def on_pan_move(self, e):
        if self.pan_from and self.doc:
            dx, dy = e.x - self.pan_from[0], e.y - self.pan_from[1]
            self.pan_from = (e.x, e.y)
            self.ox += dx
            self.oy += dy
            self.canvas.move('all', dx, dy)

    def on_pan_end(self, e):
        if self.pan_from:
            self.pan_from = None
            self.view_changed()

    def on_press(self, e):
        self.apply_attr_pane()      # keep anything just typed in the Attributes pane
        self.canvas.focus_set()
        if not self.doc:
            return
        self.mouse = (e.x, e.y)
        if self.space or self.mode == 'pan':
            self.on_pan_start(e)
            return
        if self.mode == 'gcp':
            self.add_gcp(e.x, e.y)
            return
        if self.mode == 'text':
            self.text_from = (e.x, e.y)
            return
        if self.mode == 'pick':
            self.pick_from = (e.x, e.y)
            return
        if self.mode == 'select':
            sel = self.selected_feature()
            if sel:
                lyr = self.layer(sel['layer'])
                near = None
                for i, p in enumerate(self.handles(sel, lyr)):
                    x, y = self.p2s(*p)
                    dist = math.hypot(x - e.x, y - e.y)
                    if abs(x - e.x) <= 7 and abs(y - e.y) <= 7 and (near is None or dist < near[0]):
                        near = (dist, i)
                if near:
                    self.drag_vertex = [sel['id'], near[1], False]
                    return
                if lyr and lyr['geometry'] in ('line', 'polygon'):
                    pts = sel['pts']
                    n = len(pts) if lyr['geometry'] == 'polygon' else len(pts) - 1
                    for i in range(n):
                        a, b = pts[i], pts[(i + 1) % len(pts)]
                        x, y = self.p2s((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                        if abs(x - e.x) <= 6 and abs(y - e.y) <= 6:
                            self.checkpoint()
                            pts.insert(i + 1, list(self.s2p(e.x, e.y)))
                            self.drag_vertex = [sel['id'], i + 1, True]
                            self.redraw()
                            return
            hit = self.pick(e.x, e.y)
            if hit and sel and hit['id'] == sel['id']:
                # pressing on the body of the selected markup: a drag from here moves all of it
                self.move_from = [e.x, e.y, [list(p) for p in sel['pts']], False]
                return
            self.selected = hit['id'] if hit else None
            self.redraw()
            if hit:
                self.move_from = [e.x, e.y, [list(p) for p in hit['pts']], False]
            return
        lyr = self.pen()
        if self.mode not in ('draw', 'measure') or not lyr:
            return
        if self.mode == 'measure' and self.ruled:         # a click starts the next one
            self.ruled = None
            self.show_ruler()
        p = list(self.snap(e.x, e.y))
        geom = lyr['geometry']
        if geom == 'point':
            self.add_feature(lyr, [p])
        elif geom == 'slope':
            if not self.draft:
                self.draft = [list(self.s2p(e.x, e.y))]
                self.press = (e.x, e.y)
            else:
                self.finish_draft(self.s2p(e.x, e.y))
        else:
            self.draft = (self.draft or []) + [p]
            self.draw_draft()
            self.show_measure()

    def on_drag(self, e):
        self.mouse = (e.x, e.y)
        if self.pan_from:
            self.on_pan_move(e)
        elif self.mode == 'text' and getattr(self, 'text_from', None):
            self.canvas.delete('draft')
            self.canvas.create_rectangle(self.text_from[0], self.text_from[1], e.x, e.y, outline=ACCENT,
                                         fill='#0b6bcb', stipple='gray25', tags='draft')
        elif self.mode == 'pick' and self.pick_from:
            self.canvas.delete('draft')
            self.canvas.create_rectangle(self.pick_from[0], self.pick_from[1], e.x, e.y, outline=ACCENT, width=2,
                                         dash=(5, 3), tags='draft')
        elif self.move_from and self.mode == 'select' and self.selected_feature():
            x0, y0, start, moved = self.move_from
            if moved or math.hypot(e.x - x0, e.y - y0) > 5:
                if not moved:
                    self.checkpoint()
                    self.move_from[3] = True
                dx, dy = (e.x - x0) / self.scale, (e.y - y0) / self.scale
                self.selected_feature()['pts'] = [[p[0] + dx, p[1] + dy] for p in start]
                self.redraw(fast=True)
        elif self.drag_vertex:
            fid, i, moved = self.drag_vertex
            f = self.selected_feature()
            if f and f['id'] == fid:
                if not moved:
                    self.checkpoint()
                    self.drag_vertex[2] = True
                lyr = self.layer(f['layer'])
                snap_ok = not (lyr and lyr['geometry'] == 'slope')
                if lyr and lyr['geometry'] == 'slope' and len(f['pts']) == 2:
                    mx, my = self.s2p(e.x, e.y)
                    (x0, y0), (x1, y1) = f['pts']
                    if i == 0:      # drag the centre: move the point, direction unchanged
                        f['pts'] = sch.slope_points((mx, my), (x1 - x0, y1 - y0), lyr) or f['pts']
                    else:           # drag the head: turn it about its point, length stays fixed
                        anchor = sch.slope_anchor(f['pts'], lyr)
                        new = sch.slope_points(anchor, (mx - anchor[0], my - anchor[1]), lyr)
                        if new:
                            f['pts'] = new
                    self.redraw(fast=True)
                    self.show_coords(e)
                    return
                f['pts'][i] = list(self.snap(e.x, e.y, skip=(fid, i)) if snap_ok else self.s2p(e.x, e.y))
                self.redraw(fast=True)
        elif self.draft:
            self.draw_draft()
        self.show_coords(e)

    def on_release(self, e):
        if self.pan_from:
            self.on_pan_end(e)
            return
        if self.mode == 'text' and getattr(self, 'text_from', None):
            self.copy_text(self.text_from, (e.x, e.y))
            self.text_from = None
            self.canvas.delete('draft')
            return
        if self.mode == 'pick' and self.pick_from:
            a, self.pick_from = self.pick_from, None
            self.canvas.delete('draft')
            if math.hypot(e.x - a[0], e.y - a[1]) > 5:
                self.pick_box(a, (e.x, e.y))
            else:
                hit = self.pick(e.x, e.y)
                if hit:
                    self.picked ^= {hit['id']}
            self.pick_changed()
            return
        if self.move_from:
            moved = self.move_from[3]
            self.move_from = None
            if moved:
                self.redraw()
            return
        if self.drag_vertex:
            self.drag_vertex = None
            self.redraw()
            return
        lyr = self.layer()
        if self.mode == 'draw' and lyr and lyr['geometry'] == 'slope' and self.draft and self.press:
            moved = math.hypot(e.x - self.press[0], e.y - self.press[1])
            self.press = None
            if moved > 8:   # press-drag-release draws the whole arrow in one go
                self.finish_draft(self.s2p(e.x, e.y))

    def copy_text(self, a, b):
        """Copy the PDF text inside a dragged box."""
        x0, y0 = self.s2p(min(a[0], b[0]), min(a[1], b[1]))
        x1, y1 = self.s2p(max(a[0], b[0]), max(a[1], b[1]))
        if x1 - x0 < 1 or y1 - y0 < 1:
            return
        try:
            text = self.doc.text_in(self.page_index, (x0, y0, x1, y1)).strip()
        except Exception:
            text = ''
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.set_status('Copied %d characters.' % len(text))
        else:
            self.set_status('No text there. (Scanned maps have pictures of text, not text.)')
        self.root.after(2500, self.set_status)

    def on_double(self, e):
        lyr = self.layer()
        if self.mode == 'draw' and lyr and lyr['geometry'] in ('point', 'slope'):
            self.on_press(e)     # two quick clicks are two clicks, not a "finish"
        elif self.mode in ('draw', 'measure') and self.draft:
            self.finish_draft()
        elif self.mode == 'measure':
            pass
        elif self.mode == 'pick':
            pass                 # the first click already chose it
        elif self.mode != 'select':
            self.on_press(e)
        elif self.mode == 'select':
            self.edit_selected()

    def on_right(self, e):
        if self.mode in ('draw', 'measure') and self.draft:
            lyr = self.pen()
            if lyr and lyr['geometry'] in ('line', 'polygon'):
                self.finish_draft()
            else:
                self.draft = None
                self.redraw()
        elif self.mode == 'select':
            f = self.selected_feature()
            lyr = self.layer(f['layer']) if f else None
            if f and lyr and lyr['geometry'] in ('line', 'polygon'):
                need = 3 if lyr['geometry'] == 'polygon' else 2
                for i, p in enumerate(f['pts']):
                    x, y = self.p2s(*p)
                    if abs(x - e.x) <= 7 and abs(y - e.y) <= 7 and len(f['pts']) > need:
                        self.checkpoint()
                        del f['pts'][i]
                        self.redraw()
                        return

    def on_motion(self, e):
        self.mouse = (e.x, e.y)
        if self.draft:
            self.draw_draft()
            self.show_measure()
        self.show_coords(e)

    def show_coords(self, e):
        if not self.doc:
            return
        x, y = self.s2p(e.x, e.y)
        en = self.to_utm(self.page_index, x, y)
        if en:
            g = geo.pick_georef(self.page_georefs(), x, y)
            view = g.metres_per_point() / self.scale * 96 / 0.0254      # ground metres per screen metre
            self.coords.config(text='1:{:,.0f}     E {:,.1f}   N {:,.1f}   UTM {}N  '.format(
                round(view, -1 if view < 2000 else -2), en[0], en[1], self.effective_zone()))
        else:
            self.coords.config(text='not georeferenced  ')

    def show_measure(self):
        if self.mode == 'measure' and not self.draft:
            self.show_ruler()
        lyr = self.pen()
        if not lyr or not self.draft or lyr['geometry'] not in ('line', 'polygon'):
            return
        pts = self.draft + [list(self.s2p(*self.mouse))]
        said = self.totals(pts, lyr['geometry'] == 'polygon')
        if said:
            self.set_status('%s  —  %s   (double-click or Enter to finish)' % (lyr['name'].upper(), '   '.join(said)))

    def on_escape(self):
        if self.draft:
            self.draft = None
            self.redraw()
            self.set_status()
        elif self.mode == 'measure' and self.ruled:
            self.clear_measure()
        elif self.mode in ('draw', 'gcp', 'pick', 'measure'):
            self.set_mode('pan')
        elif self.selected:
            self.selected = None
            self.redraw()

    def on_enter(self):
        if self.mode in ('draw', 'measure') and self.draft:
            self.finish_draft()
            self.set_status()
        elif self.mode == 'select':
            self.edit_selected()

    def on_backspace(self):
        if self.draft:
            self.draft.pop()
            if not self.draft:
                self.draft = None
            self.redraw()

    def edit_selected(self):
        f = self.selected_feature()
        lyr = self.layer(f['layer']) if f else None
        if not f or not lyr:
            return
        if not lyr['fields']:
            self.set_status('%s has no custom fields to edit.' % lyr['name'])
            return
        attrs = self.ask_attrs(lyr, f['attrs'], 'Edit ' + lyr['name'])
        if attrs is not None and attrs != f['attrs']:
            self.checkpoint()
            f['attrs'] = attrs
            self.attr_for = None
            self.redraw()

    def delete_selected(self, f=None):
        f = f or self.selected_feature()
        if f:
            self.checkpoint()
            self.features.remove(f)
            self.selected = None
            self.update_counts()
            self.redraw()

    def add_gcp(self, sx, sy):
        px, py = self.s2p(sx, sy)
        existing = self.gcps.get(self.page_index, [])
        zone = self.effective_zone() or self.settings.get('last_zone') or 11
        dlg = GcpDialog(self.root, zone, zone_locked=bool(existing) and bool(self.zone))
        en = dlg.run(dlg.first)
        if en:
            self.zone = en[2]          # control points are typed in this zone
            self.settings['last_zone'] = en[2]
            self.gcps.setdefault(self.page_index, []).append([px, py, en[0], en[1]])
            self.view_force = True      # every markup on this page gets its position from the new fit
            self.mark_dirty()
        self.set_mode('pan')
        self.update_georef_banner()
        self.project_settings()

    # ---------------------------------------------------------------- help
    def make_default(self):
        """Windows only lets the person choose this, so open the page where it is done."""
        if sys.platform != 'win32':
            messagebox.showinfo(APP, 'This is set in Windows Settings.', parent=self.root)
            return
        if messagebox.askokcancel(APP, 'Windows Settings will open on GlyphPDF.\n\nClick .pdf there and choose GlyphPDF. From then on, '
                                  'double-clicking a PDF opens it here.', parent=self.root):
            try:
                os.startfile('ms-settings:defaultapps?registeredAppMachine=GlyphPDF')
            except OSError as exc:
                messagebox.showerror(APP, 'Settings could not be opened (%s). Look for "Default apps" in Windows Settings.' % exc, parent=self.root)

    def first_run(self):
        """A new person: what kind of work is this? Then the walkthrough."""
        if self.docs.tabs or self.doc:
            return
        name = StartDialog(self.root, self.schema['name']).run()
        if name and name != self.schema['name']:
            self.use_list(starters.build(name))
        self.start_tour()

    def start_tour(self):
        if self.tour:
            return
        self.set_view('map')

        def done():
            self.tour = None
            self.settings['tour_done'] = True
            self.write_settings()
        self.tour = tour.Tour(self, {'mark': '#ff8a1f', 'accent': ACCENT, 'text': TEXT, 'muted': MUTED}, semi, FONT,
                              make_button, done)

    def show_licences(self):
        try:
            with open(resource('THIRD_PARTY.txt'), encoding='utf-8') as handle:
                text = handle.read()
        except OSError:
            text = 'The licence notices are missing from this copy.'
        dlg = Dialog(self.root, 'Licences')
        box = tk.Text(dlg.body, width=96, height=26, bg='#ffffff', fg=TEXT, font=(MONO, 9), relief='flat', wrap='word')
        box.insert('1.0', text)
        box.config(state='disabled')
        box.pack()
        make_button(dlg.buttons, 'Close', dlg.cancel, True, padx=24).pack(side='right')
        dlg.run()

    def show_help(self):
        text = (
            'OPENING FILES\n'
            'Drop PDFs, KML, KMZ, shapefiles or pictures anywhere on the window. Each PDF gets a tab; right-click\n'
            'a tab to give it a window of its own.\n\n'
            'MARKING UP A MAP\n'
            '1.  Open PDF. If your list asks for a block, site or project name, enter it.\n'
            '2.  Click a feature in the list on the left, then draw it on the map.\n'
            '       Point: one click.     Line / polygon: click each corner; double-click or Enter to finish.\n'
            '       Slope arrow: draw a short line pointing downslope. It becomes one point at the\n'
            '       middle of the line, turned to that direction.\n'
            '       Names, numbers and notes go in the Attributes pane on the right, any time.\n'
            '3.  There is nothing to save: every change goes into the library straight away.\n'
            '4.  Share export makes one ZIP to send to the office.\n\n'
            'THE LIBRARY\n'
            'Markups are stored by their position on the ground, not on one PDF. Open any other map of\n'
            'the same place and they are already there. The box above the feature list chooses whether to\n'
            'show everything, only what was drawn on this map, or only the current block. Click the ● beside\n'
            'a feature type or group to hide it. Select a markup and press M to keep it on this map only.\n\n'
            'Inventory lists every markup by the PDF it was drawn on, to export, back up or delete in bulk.\n\n'
            'BRINGING SHAPES IN AND OUT\n'
            'Share › Save PDF makes a copy of the PDF with the markups in it, still georeferenced.\n'
            'Map › This Map Only hides markups that came from other maps.\n'
            'File › Import takes shapefiles, KML/KMZ and other GlyphPDF libraries. File › Export makes the\n'
            'office ZIP (GeoPackage, shapefiles, KMZ) or a KMZ on its own.\n\n'
            'MOVING AROUND\n'
            'Mouse wheel zooms at the cursor. Middle button or Space + drag pans in any tool. PgUp/PgDn\n'
            'change page. Copy text: drag a box around text on the PDF.\n\n'
            'CHANGING A MARKUP\n'
            'Edit tab › Select, then click it. The Attributes pane on the right shows its feature type,\n'
            'attributes, block and job values; change any of them there. Drag the markup to move it.\n\n'
            'FIXING THINGS\n'
            'Ctrl+Z undoes. Backspace removes the last point while drawing; Esc cancels. Select / edit:\n'
            'drag squares to move points, drag a small circle to add one, right-click a square to remove\n'
            'it. Enter edits attributes, Del deletes.')
        dlg = Dialog(self.root, 'How to use GlyphPDF')
        tk.Label(dlg.body, text=text, bg=BG, fg='#2b3138', font=(FONT, 10), justify='left').pack()
        make_button(dlg.buttons, 'Close', dlg.cancel, True, padx=24).pack(side='right')
        dlg.run()

    def show_about(self):
        dlg = Dialog(self.root, 'About GlyphPDF')
        p = dlg.body
        self.logo_big = self.logo(96)
        if self.logo_big:
            tk.Label(p, image=self.logo_big, bg=BG).pack(pady=(4, 10), padx=60)
        tk.Label(p, text='GlyphPDF', font=semi(22), bg=BG, fg=TEXT).pack()
        tk.Label(p, text='Version %s' % VERSION, font=semi(11), bg=BG, fg=ACCENT).pack(pady=(2, 2))
        tk.Label(p, text='PDF viewer, map markup and field mapping', font=(FONT, 10), bg=BG, fg=MUTED).pack(pady=(0, 14))
        tk.Frame(p, height=1, bg=LINE).pack(fill='x', pady=(0, 14))
        tk.Label(p, text=MAKER, font=semi(13), bg=BG, fg=TEXT).pack()
        tk.Label(p, text='Justin Fedick', font=(FONT, 10), bg=BG, fg='#3b424a').pack()
        link = tk.Label(p, text=SITE.split('//')[1], font=(FONT, 10, 'underline'), bg=BG, fg=ACCENT, cursor='hand2')
        link.pack(pady=(2, 14))
        link.bind('<Button-1>', lambda e: webbrowser.open(SITE))
        where = 'Installed' if updater.is_installed_copy() else ('Running from ' + os.path.dirname(
            os.path.abspath(sys.executable if getattr(sys, 'frozen', False) else __file__)))
        info = '%s\nLibrary: %s\nMarkups in library: %d' % (where, self.lib.path, len(self.lib.live()))
        tk.Label(p, text=info, font=(FONT, 9), bg=BG, fg=MUTED, justify='center', wraplength=420).pack()
        make_button(dlg.buttons, 'Close', dlg.cancel, True, padx=24).pack(side='right')
        make_button(dlg.buttons, 'Check for updates', lambda: (dlg.cancel(), self.check_updates(silent=False))).pack(
            side='right', padx=(0, 8))
        dlg.run()

def self_test(report):
    """Run by the build: are the parts that come as separate libraries inside the finished program?"""
    import io
    import pypdf
    import pagework
    root, said = tk.Tk(), []
    said.append('drop %s' % opening.listen(root, print, print, print))
    w = pypdf.PdfWriter()
    w.add_blank_page(100, 100)
    buf = io.BytesIO()
    w.write(buf)
    said.append('encrypt %s' % bool(pdfdoc.Doc('', 'a', data=pagework.protect(buf.getvalue(), 'a', 'b')).encrypted))
    root.destroy()
    with open(report, 'w') as handle:
        handle.write('\n'.join(said))


def main():
    if sys.argv[1:2] == ['--self-test']:
        return self_test(sys.argv[2])
    named = [a for a in sys.argv[1:] if os.path.isfile(a)]
    if named and '--new' not in sys.argv and all(a.lower().endswith('.pdf') for a in named):
        for a in list(named):
            if not instance.hand_over(os.path.join(own_folder(), 'open'), os.path.abspath(a)):
                break
            named.remove(a)                 # a window that was already up has taken it
        if not named:
            return
        sys.argv[1:] = named
    root = tk.Tk()
    resolve_fonts(root)
    Glyph(root)
    root.mainloop()


if __name__ == '__main__':
    main()
