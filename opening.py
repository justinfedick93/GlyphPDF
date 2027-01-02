"""Ways into GlyphPDF: files dropped on the window, a tab for each open map, recent files and the
start screen. Mixed into the window (Glyph in app.py).
"""
import os
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox

import library

PICTURES = ('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tif', '.tiff')
WITH_SHAPES = ('.dbf', '.shx', '.prj', '.cpg', '.sbn', '.sbx', '.xml', '.qmd', '.qpj')         # the other files of a shapefile


def listen(root, entered, left, dropped):
    """Let files be dropped on a window. False when this computer cannot."""
    try:
        from tkinterdnd2 import TkinterDnD
        TkinterDnD._require(root)
        tcl = root.tk

        def bind(event, action):
            name = root.register(action)
            tcl.call('bind', root._w, event, name + (' %D' if event == '<<Drop>>' else ''))
        tcl.call('tkdnd::drop_target', 'register', root._w, ('DND_Files',))
        bind('<<DropEnter>>', lambda: (entered(), 'copy')[1])
        bind('<<DropPosition>>', lambda: 'copy')
        bind('<<DropLeave>>', lambda: (left(), 'copy')[1])
        bind('<<Drop>>', lambda *d: (left(), dropped(list(tcl.splitlist(d[0] if len(d) == 1 else d))), 'copy')[2])
        return True
    except Exception:               # no library for this system: opening from the menu still works
        return False


def installing():
    """True while GlyphPDF's installer runs. It closes the windows itself, so this is no time for a question."""
    if sys.platform != 'win32':
        return False
    import ctypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenMutexW.restype = ctypes.c_void_p
    handle = k.OpenMutexW(0x00100000, False, 'GlyphSetupRunning')
    if handle:
        k.CloseHandle(ctypes.c_void_p(handle))
    return bool(handle) or ctypes.get_last_error() == 5         # there, but started as administrator


def program():
    """The command that starts GlyphPDF."""
    return [sys.executable] if getattr(sys, 'frozen', False) else [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'app.py')]


def short(name):
    return name if len(name) < 32 else name[:29] + '…'


class Opening:
    def start_opening(self, look):
        """After the window is built. `look`: its colours and fonts."""
        self.look, self.map_tabs, self.starts = look, [], []        # map_tabs: [{'path', 'page', 'view'}]
        self.drop_note = tk.Label(self.root, text='Drop to open', bg=look.ACCENT, fg='#ffffff', font=look.semi(16), padx=30, pady=18)
        self.can_drop = listen(self.root, lambda: self.drop_note.place(relx=0.5, rely=0.5, anchor='center'), self.drop_note.place_forget,
                               lambda files: self.root.after(20, lambda: self.take_files(files)))
        for canvas, empty in ((self.canvas, lambda: not self.doc), (self.docs.canvas, lambda: not self.docs.tab)):
            self.starts.append((tk.Frame(canvas, bg=look.PANEL2, highlightthickness=1, highlightbackground=look.LINE, padx=30, pady=24), empty))
        self.show_start()

    # ------------------------------------------------------------ files from outside
    def take_files(self, paths):
        """Files dropped here or named when starting: each goes where its kind belongs."""
        if self.root.grab_current():            # a question is open: that comes first
            return
        self.come_forward()
        kind = lambda p: os.path.splitext(p)[1].lower()
        files = [os.path.abspath(p) for p in paths if os.path.isfile(p)]
        pdfs = [p for p in files if kind(p) == '.pdf']
        if len(pdfs) > 12 and not messagebox.askyesno(self.look.APP, 'Open all %d PDFs?' % len(pdfs), parent=self.root):
            pdfs = []
        for p in pdfs:
            self.open_pdf(p)
        pictures = [p for p in files if kind(p) in PICTURES]
        if pictures:
            self.docs.open_pictures(pictures)
        strange = [os.path.basename(p) for p in paths if os.path.isdir(p)]
        for p in files:
            k = kind(p)
            if k in ('.kml', '.kmz', '.shp', library.EXT, '.gfl'):
                self.set_view('map')
            if k in ('.kml', '.kmz'):
                self.import_kml(p)
            elif k == '.shp':
                self.import_shapefile(p)
            elif k == library.EXT:
                self.import_library(p)
            elif k == '.gplan':
                self.import_project(p)
            elif k == '.gfl':
                if messagebox.askyesno(self.look.APP, 'Use %s as the feature list?\n\nMarkups you already have stay as they are.' % os.path.basename(p), parent=self.root):
                    self.keep_list()
                    self.use_list_file(p)
            elif k != '.pdf' and k not in PICTURES and not (k in WITH_SHAPES and any(kind(q) == '.shp' for q in files)):
                strange.append(os.path.basename(p))
        if strange:
            messagebox.showinfo(self.look.APP, 'GlyphPDF cannot open:\n\n%s\n\nIt opens PDFs, pictures, KML, KMZ, shapefiles (.shp), GlyphPDF libraries and feature lists.'
                                % '\n'.join(strange[:12]), parent=self.root)

    # ------------------------------------------------------------ recent files
    def recent_files(self):
        return [p for p in self.settings.get('recent') or [] if isinstance(p, str)]

    def forget_recent(self, path=None):
        self.settings['recent'] = [p for p in self.recent_files() if path and p != path]
        self.write_settings()
        self.show_start()

    def open_recent(self, path):
        if os.path.isfile(path):
            self.open_pdf(path)
            return
        if messagebox.askyesno(self.look.APP, '%s is not there any more, or its drive is not connected.\n\n%s\n\nTake it off the list?' % (
                os.path.basename(path), os.path.dirname(path)), parent=self.root):
            self.forget_recent(path)

    def fill_recent(self, menu):
        menu.delete(0, 'end')
        files = self.recent_files()
        for p in files:
            menu.add_command(label='%s     %s' % (os.path.basename(p), os.path.dirname(p)), command=lambda v=p: self.open_recent(v))
        if files:
            menu.add_separator()
            menu.add_command(label='Clear this list', command=self.forget_recent)
        else:
            menu.add_command(label='Nothing yet', state='disabled')

    def show_start(self):
        """What an empty window shows: how to open something, and what was open lately."""
        k = self.look
        for frame, empty in self.starts:
            for w in frame.winfo_children():
                w.destroy()
            if not empty():
                frame.place_forget()
                continue
            k.make_button(frame, 'Open PDF…', self.open_pdf_dialog, True, padx=22).pack()
            tk.Label(frame, text='or drop files anywhere in this window' if self.can_drop else 'or press Ctrl+O', bg=k.PANEL2, fg=k.MUTED, font=(k.FONT, 10)).pack(pady=(8, 0))
            files = self.recent_files()[:8]
            if files:
                tk.Label(frame, text='Recent', bg=k.PANEL2, fg=k.TEXT, font=k.semi(11), anchor='w').pack(fill='x', pady=(20, 4))
            for p in files:
                row = tk.Frame(frame, bg=k.PANEL2, cursor='hand2')
                row.pack(fill='x')
                name = os.path.basename(p)
                folder = os.path.dirname(p)
                a = tk.Label(row, text=name if len(name) < 52 else name[:49] + '…', bg=k.PANEL2, fg=k.ACCENT, font=(k.FONT, 10), anchor='w')
                a.pack(side='left', pady=3)
                b = tk.Label(row, text=folder if len(folder) < 48 else '…' + folder[-46:], bg=k.PANEL2, fg=k.MUTED, font=(k.FONT, 9), anchor='e')
                b.pack(side='right', padx=(24, 0))
                for w in (row, a, b):
                    w.bind('<Button-1>', lambda e, v=p: self.root.after(1, lambda: self.open_recent(v)))
            frame.place(relx=0.5, rely=0.45, anchor='center')

    # ------------------------------------------------------------ closing with several tabs open
    def close_tabs(self):
        """Ask before several tabs go at once. True to go on closing."""
        n = len(self.map_tabs) + len(self.docs.tabs)
        if n < 2 or self.settings.get('ask_close') is False or installing():
            return True
        k = self.look
        dlg = k.Dialog(self.root, 'Close GlyphPDF')
        k_ask = tk.BooleanVar(value=True)
        tk.Label(dlg.body, text='Close all %d tabs?' % n, bg=k.BG, fg=k.TEXT, font=k.semi(13), anchor='w').pack(fill='x')
        unsaved = sum(t.d.dirty for t in self.docs.tabs)
        text = ('%d %s changes that are not saved. You will be asked about %s next.' % (
            unsaved, 'document has' if unsaved == 1 else 'documents have', 'it' if unsaved == 1 else 'each')) if unsaved else 'Everything in them is saved.'
        tk.Label(dlg.body, text=text, bg=k.BG, fg=k.MUTED, font=(k.FONT, 10), anchor='w').pack(fill='x', pady=(6, 12))
        tk.Checkbutton(dlg.body, text='Ask me every time', variable=k_ask, bg=k.BG, fg=k.TEXT, selectcolor='#ffffff', activebackground=k.BG, highlightthickness=0,
                       font=(k.FONT, 10)).pack(anchor='w')

        def ok():
            self.settings['ask_close'] = k_ask.get()
            dlg.result = True
            dlg.destroy()
        dlg.ok = ok
        dlg.bind('<Return>', lambda e: ok())
        dlg.ok_cancel('Close all')
        return bool(dlg.run())

    # ------------------------------------------------------------ a tab for each map
    def same(self, a, b):
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))

    def map_tab(self, path=None):
        path = path or self.pdf_path
        return next((t for t in self.map_tabs if path and self.same(t['path'], path)), None)

    def keep_place(self):
        """Remember where the map on show was, for when its tab is picked again."""
        t = self.map_tab() if self.doc else None
        if t:
            t.update(page=self.page_index, view=(self.scale, self.ox, self.oy))

    def map_opened(self, path):
        """A map has loaded. True when it is new here, False when it was one of the tabs (its page and zoom are back)."""
        t = self.map_tab(path)
        if not t:
            self.map_tabs.append({'path': path, 'page': 0, 'view': None})
        elif t['view']:
            if 0 < t['page'] < self.doc.page_count:
                self.go_page(t['page'] - self.page_index)
            self.scale, self.ox, self.oy = t['view']
            self.view_changed()
        self.draw_map_tabs()
        self.show_start()
        return not t

    def draw_map_tabs(self):
        k = self.look
        for w in self.map_strip.winfo_children():
            w.destroy()
        for t in self.map_tabs:
            on = bool(self.doc) and self.same(t['path'], self.pdf_path)
            bg = k.PANEL2 if on else k.PANEL
            f = tk.Frame(self.map_strip, bg=bg)
            f.pack(side='left', padx=(0, 1))
            lab = tk.Label(f, text=short(os.path.basename(t['path'])), bg=bg, fg=k.ACCENT if on else k.TEXT, font=k.semi(9) if on else (k.FONT, 9), padx=12, pady=6,
                           cursor='hand2')
            lab.pack(side='left')
            x = tk.Label(f, text='✕', bg=bg, fg=k.MUTED, font=(k.FONT, 8), padx=8, cursor='hand2')
            x.pack(side='left')
            lab.bind('<Button-1>', lambda e, p=t['path'], on=on: on or self.root.after(1, lambda: self.open_map(p)))
            x.bind('<Button-1>', lambda e, p=t['path']: self.root.after(1, lambda: self.close_map(p)))
            lab.bind('<Button-2>', lambda e, p=t['path']: self.root.after(1, lambda: self.close_map(p)))
            lab.bind('<Button-3>', lambda e, p=t['path']: self.tab_menu(e, p, lambda: self.close_map(p), ('Open in the document view', lambda: self.open_document(p))))
        if self.map_tabs:
            self.map_strip.pack(side='top', fill='x', before=self.canvas)
        else:
            self.map_strip.pack_forget()

    def tab_menu(self, e, path, close, other=None):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label='Open in a new window', command=lambda: self.new_window(path))
        if other:
            m.add_command(label=other[0], command=other[1])
        m.add_command(label='Show in its folder', command=lambda: self.reveal(path))
        m.add_separator()
        m.add_command(label='Close', command=close)
        m.tk_popup(e.x_root, e.y_root)

    def new_window(self, path):
        self.save()
        self.write_settings()
        try:            # the built program unpacks itself afresh for the new window
            subprocess.Popen(program() + [path, '--new'], env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1'), close_fds=True)
        except OSError as exc:
            messagebox.showerror(self.look.APP, 'A new window could not be started.\n\n%s' % exc, parent=self.root)

    def next_map(self, step=1):
        t = self.map_tab()
        if t and len(self.map_tabs) > 1:
            self.open_map(self.map_tabs[(self.map_tabs.index(t) + step) % len(self.map_tabs)]['path'])

    def close_map(self, path=None):
        """Close a map's tab. Everything drawn is in the library already."""
        t = self.map_tab(path)
        if not t:
            return
        i, showing = self.map_tabs.index(t), self.doc and self.same(t['path'], self.pdf_path)
        if showing:
            self.finish_draft()
            self.apply_attr_pane()
            if not self.save():
                return
        self.map_tabs.remove(t)
        if showing and self.map_tabs:
            before = self.pdf_path
            self.open_map(self.map_tabs[min(i, len(self.map_tabs) - 1)]['path'])
            if self.same(self.pdf_path, before):        # the next one would not open
                self.map_tabs.insert(i, t)
        elif showing:
            self.no_map()
        self.draw_map_tabs()
        self.show_start()

    def no_map(self):
        """Back to an empty map view."""
        self.set_mode('pan')
        self.doc.close()
        self.doc = self.pdf_path = self.base_cache = self.selected = self.fp = None
        self.features, self.view_sig, self.view_pts, self.undo_stack, self.redo_stack = [], {}, {}, [], []
        self.gcps, self.pdf_georefs, self.pvals, self.page_index = {}, {}, {}, 0
        self.canvas.delete('all')
        self.page_frame.pack_forget()
        self.update_georef_banner()
        self.refresh_attr_pane(force=True)
        self.refresh_palette()
        self.update_title()
        self.set_status()
