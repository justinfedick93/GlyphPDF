"""The Tools tab of the document view: measuring, comparing, replacing words, looking through a folder,
blacking out, passwords, night colours and snapshots. Mixed into DocView (docview.py); the work on
pages themselves is in pagework.py.
"""
import ctypes
import io
import os
import re
import sys
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import ImageOps

import annots
import docfile
import export
import geo
import pagedit
import pagework
import pdfdoc

PATHS = {'distance': 2, 'area': 3, 'polyline': 2, 'polygon': 3, 'calibrate': 2}        # drawn corner by corner: fewest corners
HINTS = {'distance': 'Click along what you want to measure. Double-click or press Enter to finish.',
         'area': 'Click each corner of the area. Double-click or press Enter to finish.',
         'polyline': 'Click each corner of the path. Double-click or press Enter to finish.',
         'polygon': 'Click each corner. Double-click or press Enter to close the shape.',
         'calibrate': 'Click both ends of something whose real length you know.',
         'cloud': 'Drag a cloud around what you want noticed.',
         'callout': 'Press on what you want to point at, drag to where the words go, then type.',
         'redact': 'Drag over what has to go, or click a word. Nothing is removed until you press Apply.   Esc when done.',
         'snap': 'Drag around the part to copy as a picture.'}
NIGHT = (-0.574, 1.43, 0.144, 0, 0.426, 0.43, 0.144, 0, 0.426, 1.43, -0.856, 0)        # turns colours round, so that inverting keeps their hue
FOOT = 0.3048


def shown(metres, hectares, units):
    """A measurement in words."""
    def number(v):
        return '{:,.{}f}'.format(v, 2 if v < 10 else 1 if v < 100 else 0)
    if hectares is not None:
        m2 = hectares * 10000
        if units == 'feet':
            acres = m2 / 4046.8564224
            return number(acres) + ' ac' if acres >= 0.25 else number(m2 / FOOT ** 2) + ' sq ft'
        return '{:,.2f} ha'.format(hectares) if hectares >= 0.1 else number(m2) + ' m²'
    if units == 'feet':
        return number(metres / FOOT) + ' ft' if metres < 1609.344 else '{:,.2f} mi'.format(metres / 1609.344)
    return '{:,.2f} km'.format(metres / 1000) if metres >= 1000 else number(metres) + ' m'


def on_paper(points, area, units):
    """The same for a page without a scale: its size on the sheet."""
    if area is not None:
        return '%.2f sq in' % (area / 5184) if units == 'feet' else '%.1f cm²' % (area * (2.54 / 72) ** 2)
    return '%.2f in' % (points / 72) if units == 'feet' else '%.0f mm' % (points * 25.4 / 72)


def copy_picture(img):
    """Put a picture on the Windows clipboard. False where that is not possible."""
    if sys.platform != 'win32':
        return False
    buf = io.BytesIO()
    img.convert('RGB').save(buf, 'BMP')
    data = buf.getvalue()[14:]
    u, k = ctypes.WinDLL('user32', use_last_error=True), ctypes.WinDLL('kernel32', use_last_error=True)
    k.GlobalAlloc.restype = k.GlobalLock.restype = u.SetClipboardData.restype = ctypes.c_void_p
    k.GlobalAlloc.argtypes = ctypes.c_uint, ctypes.c_size_t
    k.GlobalLock.argtypes = k.GlobalUnlock.argtypes = k.GlobalFree.argtypes = (ctypes.c_void_p,)
    u.SetClipboardData.argtypes = ctypes.c_uint, ctypes.c_void_p
    u.OpenClipboard.argtypes = (ctypes.c_void_p,)
    for _ in range(10):
        if u.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return False
    try:
        u.EmptyClipboard()
        block = k.GlobalAlloc(2, len(data))
        if not block:
            return False
        ctypes.memmove(k.GlobalLock(block), data, len(data))
        k.GlobalUnlock(block)
        if not u.SetClipboardData(8, block):
            k.GlobalFree(block)
            return False
        return True
    finally:
        u.CloseClipboard()


class More:
    def start_more(self):
        self.night, self.route, self.at_mouse = bool(self.app.settings.get('night')), None, None
        self.frames = {}                    # (source, page) -> the map frames on it

    def more_ribbon(self, add_tab, group, rbtn):
        t = add_tab('Tools')
        g = group(t, 'Measure')
        self.buttons['distance'] = rbtn(g, 'ruler', 'Distance', lambda: self.measure_tool('distance'), True)
        self.buttons['area'] = rbtn(g, 'area', 'Area', lambda: self.measure_tool('area'))
        rbtn(g, 'scale', 'Scale', self.ask_scale)
        g = group(t, 'Check')
        rbtn(g, 'compare', 'Compare', self.compare_menu)
        rbtn(g, 'swap', 'Replace All', self.replace_all)
        rbtn(g, 'folder', 'Find in Folder', self.find_in_folder)
        g = group(t, 'Black out')
        self.buttons['redact'] = rbtn(g, 'redact', 'Mark', lambda: self.may_change() and self.set_mode('redact'))
        rbtn(g, 'find', 'Mark Words', self.mark_words)
        rbtn(g, 'check', 'Apply', self.apply_blackouts)
        g = group(t, 'Protect')
        rbtn(g, 'lock', 'Password', self.protect)
        rbtn(g, 'unlock', 'Unlock', self.unlock)
        g = group(t, 'View')
        self.night_btn = rbtn(g, 'moon', 'Night', self.toggle_night)
        self.buttons['snap'] = rbtn(g, 'snap', 'Snapshot', lambda: self.may_copy() and self.set_mode('snap'))
        g = group(t, 'Comments')
        rbtn(g, 'table', 'List as Table', self.comment_table)
        self.night_btn.config(bg=self.k.BTN_ON if self.night else self.k.PANEL)

    def shapes_menu(self):
        if self.may_change():
            self.drop_menu('More Shapes', [(text, lambda m=m: self.set_mode(m)) for text, m in (
                ('Cloud', 'cloud'), ('Callout (words with a pointer)', 'callout'), ('Path with corners', 'polyline'), ('Outline with corners', 'polygon'))])

    def status_hint(self):
        return HINTS.get(self.mode) or super().status_hint()

    def editing(self):
        return self.mode in PATHS or self.mode in ('callout', 'redact', 'snap') or super().editing()

    # ------------------------------------------------------------ night colours
    def toggle_night(self):
        self.night = not self.night
        self.app.settings['night'] = self.night
        self.night_btn.config(bg=self.k.BTN_ON if self.night else self.k.PANEL)
        self.ready = {}
        if self.tab:
            self.refresh()

    def for_screen(self, img):
        """A page picture as it is looked at. Files and prints never change."""
        return ImageOps.invert(img.convert('RGB')).convert('RGB', NIGHT) if self.night else img

    # ------------------------------------------------------------ shapes made corner by corner
    def tool_press(self, e, i, x, y):
        if self.mode in PATHS:
            self.press = None
            if not self.route:
                if not self.may_change():
                    return
                self.route = {'page': i, 'pts': []}
            if i != self.route['page']:
                return
            last = self.route['pts'][-1] if self.route['pts'] else None
            if last is None or abs(last[0] - x) + abs(last[1] - y) > 1.5 / self.scale():       # the second half of a double click adds nothing
                self.route['pts'].append([round(x, 2), round(y, 2)])
            if self.mode == 'calibrate' and len(self.route['pts']) == 2:
                self.finish_route()
                return
            self.at_mouse = [x, y]
            self.overlay()
        elif self.mode in ('callout', 'redact', 'snap'):
            if self.mode == 'snap' or self.may_change():
                self.draft = {'kind': self.mode, 'page': i, 'pts': [(x, y), (x, y)]}
        else:
            super().tool_press(e, i, x, y)

    def finish_route(self):
        """The last corner is in. True when there was something to finish."""
        r, self.route = self.route, None
        if not r:
            return False
        if len(r['pts']) < PATHS[self.mode]:
            self.status('That needs at least %d corners.' % PATHS[self.mode])
            self.overlay()
            return True
        i, page = r['page'], self.tab.d.pages[r['page']]
        if self.mode == 'calibrate':
            self.set_mode('select')
            self.know_length(i, r['pts'])
            return True
        kind = {'distance': 'polyline', 'area': 'polygon'}.get(self.mode, self.mode)
        mark = annots.new(kind, self.author(), color=self.ink, width=self.pen_width, pts=r['pts'], turn=(360 - page.turn) % 360)
        if self.mode in ('distance', 'area'):
            mark.update(measure=self.mode, width=min(self.pen_width, 1.5))
            self.remeasure(mark, i)
        self.tab.d.checkpoint()
        self.tab.d.on_page(page).append(mark)
        self.changed()
        if mark.get('label'):
            self.status('%s%s.' % (mark['label'], '' if self.scale_of(i, *mark['pts'][0]) else ' on paper. Press Scale to measure the real thing'))
        return True

    def tool_drag(self, e, d, i, x, y, far):
        if d['kind'] in ('callout', 'redact', 'snap'):
            d['pts'][1] = (x, y)
            self.overlay()
            return True
        return super().tool_drag(e, d, i, x, y, far)

    def tool_release(self, d, still):
        if d['kind'] not in ('callout', 'redact', 'snap'):
            return super().tool_release(d, still)
        i, page = d['page'], self.tab.d.pages[d['page']]
        (x0, y0), (x1, y1) = d['pts']
        box = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
        if d['kind'] == 'callout':
            if not still:
                u, v = self.turn_point(page, x1, y1)
                a, _ = self.turn_point(page, x0, y0)
                place = self.upright(page, u if u >= a else u - 150, v - 9, 150, 20)
                self.write(i, annots.new('text', self.author(), color=self.color['text'], size=self.text_size, box=place, border=True, fill='#ffffff',
                                         tip=[round(x0, 2), round(y0, 2)], turn=(360 - page.turn) % 360), True)
            self.overlay()
        elif d['kind'] == 'snap':
            self.overlay()
            if box[2] - box[0] > 2 and box[3] - box[1] > 2:
                self.snapshot(i, box)
        else:
            if still or box[2] - box[0] < 2 or box[3] - box[1] < 2:
                box = next((b[:4] for _, b in pagework.words_on(self.tab.d.doc(page), page.index) if b[0] - 1 <= x0 <= b[2] + 1 and b[1] - 1 <= y0 <= b[3] + 1), None)
            if box:
                self.tab.d.checkpoint()
                self.tab.d.on_page(page).append(annots.new('redact', self.author(), box=[round(v, 2) for v in box]))
                self.changed()
                self.status('Marked. Press Apply on the Tools tab to remove what is under the boxes.')
        return True

    def tool_motion(self, i, x, y):
        if self.route:
            if i == self.route['page']:
                self.at_mouse = [x, y]
                self.overlay()
                if self.mode in ('distance', 'area') and len(self.route['pts']) + 1 >= PATHS[self.mode]:
                    self.status(self.measured(i, self.route['pts'] + [self.at_mouse], self.mode) + '     Double-click or press Enter to finish.')
        elif self.editing() and not super().editing():
            self.canvas.config(cursor='crosshair')
        else:
            super().tool_motion(i, x, y)

    def tool_overlay(self, seen):
        super().tool_overlay(seen)
        r = self.route
        if r and r['page'] in seen:
            pts = r['pts'] + ([self.at_mouse] if self.at_mouse else [])
            flat = [v for p in pts + (pts[:1] if PATHS[self.mode] == 3 else []) for v in self.to_screen(r['page'], *p)]
            if len(flat) > 3:
                self.canvas.create_line(*flat, fill=self.ink, width=2, tags='over')
            for p in r['pts']:
                x, y = self.to_screen(r['page'], *p)
                self.canvas.create_rectangle(x - 3, y - 3, x + 3, y + 3, fill='white', outline=self.ink, tags='over')

    def tool_menu(self, m, i, x, y):
        if self.route:
            m.add_command(label='Finish', command=self.finish_route)
            m.add_command(label='Cancel', command=self.drop_route)
            return True
        return super().tool_menu(m, i, x, y)

    def drop_route(self):
        """Give up a shape half drawn. True when there was one."""
        had, self.route = self.route, None
        if had:
            self.overlay()
            self.status()
        return bool(had)

    # ------------------------------------------------------------ measuring
    def units(self):
        return 'feet' if self.app.settings.get('units') == 'feet' else 'metres'

    def measure_tool(self, mode):
        if not self.may_change():
            return
        i = self.current()
        page = self.tab.d.pages[i]
        if not self.ground(page) and not self.own_scale():
            n = pagework.printed_scale(self.page_text(i))
            if n and messagebox.askyesno(self.k.APP, 'This page says 1:%s. Measure at that scale?\n\nIt is right only if the page has the size it was drawn for.' % format(n, ','),
                                         parent=self.root):
                self.keep_scale(n * 0.0254 / 72)
        self.set_mode(mode)
        if self.ground(page):
            self.status('This page is georeferenced, so this measures the ground. ' + HINTS[mode])

    def ground(self, page):
        """The georeferenced map frames on a page."""
        key = page.src, page.index
        if key not in self.frames or self.frames[key][0] is not self.tab.d.sources[page.src]:
            try:
                found = geo.read_page_georefs(self.tab.d.sources[page.src], page.index)
            except Exception:
                found = []
            self.frames[key] = self.tab.d.sources[page.src], found
        return self.frames[key][1]

    def own_scale(self):
        """Metres per point, as set by hand for this file."""
        v = (self.app.settings.get('doc_scales') or {}).get(os.path.abspath(self.tab.d.path))
        return v if isinstance(v, (int, float)) and 0 < v < 1e7 else None

    def keep_scale(self, metres):
        scales = dict(self.app.settings.get('doc_scales') or {})
        scales.pop(os.path.abspath(self.tab.d.path), None)
        if metres:
            scales[os.path.abspath(self.tab.d.path)] = metres
        self.app.settings['doc_scales'] = dict(list(scales.items())[-200:])
        self.measure_again()

    def measure_again(self):
        """After the scale or units change, what was measured says so."""
        d, begun = self.tab.d, False
        for i, p in enumerate(d.pages):
            for m in d.on_page(p):
                if m.get('measure'):
                    if not begun:
                        d.checkpoint()
                        begun = True
                    self.remeasure(next(v for v in d.on_page(d.pages[i]) if v['id'] == m['id']), i)
        if begun:
            self.changed()

    def scale_of(self, i, x, y):
        """Where the real size comes from at a spot: a map frame, metres per point, or None."""
        frames = self.ground(self.tab.d.pages[i])
        return next((g for g in frames if g.contains(x, y)), None) or self.own_scale()

    def measured(self, i, pts, what):
        how, units, area = self.scale_of(i, *pts[0]), self.units(), what == 'area'
        if isinstance(how, geo.Georef):
            zone = how.default_zone()
            pts = [how.to_utm(x, y, zone) for x, y in pts]
            how = 1.0
        length, size = export.line_length(pts), abs(export.ring_area([list(p) for p in pts])) if area else None
        if how is None:
            return on_paper(length, size, units)
        return shown(length * how, size * how * how / 10000 if area else None, units)

    def remeasure(self, mark, i):
        if mark.get('measure') and not self.tab.d.locked:
            old, mark['label'] = mark.get('label'), self.measured(i, mark['pts'], mark['measure'])
            if mark.get('text') in ('', None, old):
                mark['text'] = mark['label']

    def ask_scale(self):
        if not self.tab:
            return
        i = self.current()
        got = self.k.ScaleDialog(self.root, self.own_scale(), pagework.printed_scale(self.page_text(i)), self.units(), bool(self.ground(self.tab.d.pages[i]))).run()
        if not got:
            return
        self.app.settings['units'] = got['units']
        if got['how'] == 'line':
            self.measure_again()
            if self.may_change():
                self.set_mode('calibrate')
        else:
            self.keep_scale(got['n'] * 0.0254 / 72 if got['n'] else None)
            self.status('Scale set to 1:%s for this file.' % format(round(got['n']), ',') if got['n'] else 'No scale: sizes are as they are on paper.')

    def know_length(self, i, pts):
        points = export.line_length(pts)
        real = self.k.LengthDialog(self.root, self.units()).run() if points > 1 else None
        if real:
            self.keep_scale(real / points)
            self.status('Scale set: about 1:%s.' % format(round(real / points * 72 / 0.0254), ','))

    # ------------------------------------------------------------ comparing
    def unused_name(self, stem):
        names, n = {t.name for t in self.tabs}, 1
        while ('%s.pdf' % stem if n == 1 else '%s %d.pdf' % (stem, n)) in names:
            n += 1
        return os.path.join(self.app.start_dir() or os.path.expanduser('~'), '%s.pdf' % stem if n == 1 else '%s %d.pdf' % (stem, n))

    def compare_menu(self):
        if not self.tab:
            return
        others = [t for t in self.tabs if t is not self.tab]
        self.drop_menu('Compare', [('With %s' % t.name, lambda t=t: self.compare_with(t.d)) for t in others] + ([None] if others else []) +
                       [('With an older version on this computer…', self.compare_file)])

    def compare_file(self):
        path = filedialog.askopenfilename(parent=self.root, initialdir=os.path.dirname(self.tab.d.path), title='The older version', filetypes=[('PDF files', '*.pdf')])
        if not path:
            return
        try:
            old = docfile.Document(path)
        except pdfdoc.NeedPassword:
            messagebox.showinfo(self.k.APP, 'That file needs a password. Open it in a tab first, then compare with the tab.', parent=self.root)
            return
        except Exception as exc:
            messagebox.showerror(self.k.APP, '%s could not be opened.\n\n%s' % (os.path.basename(path), exc), parent=self.root)
            return
        try:
            self.compare_with(old)
        finally:
            old.close()

    def compare_with(self, old):
        self.stop_editor()
        new, got = self.tab.d, []

        def progress(n, of):
            self.status('Comparing page %d of %d…' % (n, of))
            self.root.update_idletasks()
        if not self.attempt(lambda: got.append(pagework.compare(old, new, progress))):
            return
        data, notes, total = got[0]
        names = os.path.basename(old.path), os.path.basename(new.path)
        if not total:
            self.status('No differences.')
            messagebox.showinfo(self.k.APP, 'No differences were found between %s and %s.' % names, parent=self.root)
            return
        d = docfile.Document(self.unused_name('Comparison'), blank=data)
        for n, found in notes.items():
            for box, text in found:
                d.on_page(d.pages[n]).append(annots.new('rect', 'Compare', color='#f08c00', width=1.2, text=text, box=[round(v, 1) for v in box]))
        tab = self.new_tab(d, None)
        self.tabs.append(tab)
        self.pane = 'Comments'
        self.show(tab)
        self.go_page(min(notes))
        self.status('%d difference%s. Red is only in %s, blue is only in %s. Each one is listed on the left.' % (total, '' if total == 1 else 's', *names))

    # ------------------------------------------------------------ replacing words everywhere
    def replace_all(self):
        if not self.may_change():
            return
        got = self.k.ReplaceDialog(self.root, self.find_text.get()).run()
        if not got:
            return
        t, what = self.tab, re.compile(re.escape(got['find']), 0 if got['case'] else re.I)
        pages = [i for i in range(len(t.d.pages)) if what.search(self.page_text(i))]
        made, refused, stand_in = 0, [], None
        t.d.checkpoint()
        for count, i in enumerate(pages):
            self.status('Page %d of %d…' % (count + 1, len(pages)))
            self.root.update_idletasks()
            page = t.d.pages[i]
            at = 0
            while True:                     # one line at a time: each change can renumber what is on the page
                lines = [v for v in self.items(i) if v['kind'] == pagedit.TEXT]
                line = next((v for v in lines[at:] if what.search(v['text'])), None)
                if line is None:
                    break
                at = lines.index(line) + 1
                text, n = what.subn(lambda m: got['with'], line['text'])
                try:
                    op = {'op': 'line', 'n': line['n'], 'text': text} if text.strip() else {'op': 'remove', 'n': line['n']}
                    stand_in = t.d.edit(page, op) or stand_in
                    made += n
                    if not text.strip():
                        at -= 1
                except pagedit.Refused:
                    refused.append(i + 1)
            self.forget_picture(page)
        if not made:
            t.d.undo_stack.pop()
        t.item, t.text, t.hits, t.at = None, None, [], -1
        self.changed()
        said = '%d place%s changed.' % (made, '' if made == 1 else 's') if made else '"%s" was not found in text that can be changed.' % got['find']
        if refused:
            said += '\n\nLeft as it was, because changing it would have disturbed the page: page %s.' % ', '.join(map(str, sorted(set(refused))[:30]))
        if stand_in:
            said += '\n\n%s was used for letters the page\'s own font lacks.' % stand_in
        messagebox.showinfo(self.k.APP, said + ('\n\nWords split over two lines are not found. Ctrl+Z undoes it all.' if made else ''), parent=self.root)
        self.status()

    # ------------------------------------------------------------ a folder of files
    def find_in_folder(self):
        self.k.FolderSearch(self.root, self)

    def go_to_hit(self, path, page, what):
        self.app.open_document(path)
        if self.tab and os.path.normcase(os.path.abspath(self.tab.d.path)) == os.path.normcase(os.path.abspath(path)):
            self.go_page(page)
            self.show_pane('Find')
            self.find_text.set(what)
            self.find_all()

    # ------------------------------------------------------------ blacking out
    def marked_out(self):
        """[(page, how many)] still waiting to be blacked out."""
        d = self.tab.d
        return [(p, n) for p in d.pages for n in [sum(m['kind'] == 'redact' for m in d.on_page(p))] if n]

    def mark_words(self):
        if not self.may_change():
            return
        what = simpledialog.askstring(self.k.APP, 'Black out every place that says:', initialvalue=self.find_text.get(), parent=self.root)
        what = (what or '').strip()
        if not what:
            return
        t, made, pages = self.tab, 0, 0
        t.d.checkpoint()
        for i, p in enumerate(t.d.pages):
            tp, _ = self._tp(i)
            if tp is None or not tp.count_chars():
                continue
            search, here = tp.search(what, match_case=False, match_whole_word=False), 0
            try:
                while True:
                    got = search.get_next()
                    if not got:
                        break
                    for r in self.rects(i, *got):
                        t.d.on_page(p).append(annots.new('redact', self.author(), box=[round(v, 2) for v in r]))
                    here += 1
            finally:
                search.close()
            made, pages = made + here, pages + bool(here)
        if not made:
            t.d.undo_stack.pop()
            messagebox.showinfo(self.k.APP, '"%s" was not found. Words in scans cannot be found; drag over those yourself.' % what, parent=self.root)
            return
        self.changed()
        self.status('%d marked on %d page%s. Look them over, then press Apply.' % (made, pages, '' if pages == 1 else 's'))

    def apply_blackouts(self, ask=True):
        """Remove what is under the marks for good. True when nothing is left waiting."""
        if not self.may_change():
            return False
        t, waiting = self.tab, self.marked_out()
        if not waiting:
            self.status('Nothing is marked. Use Mark or Mark Words first.')
            return True
        total, maps = sum(n for _, n in waiting), [t.d.place(p.uid) + 1 for p, _ in waiting if self.ground(p)]
        many = len(waiting) > 1
        if ask and not messagebox.askyesno(self.k.APP, (
                'Black out %d place%s on %d page%s?\n\n%s a picture, so nothing can be found under the black. Words elsewhere on the page can still be '
                'searched, but text, comments and form fields there can no longer be changed.%s\n\nYou can undo this until you save.') % (
                    total, '' if total == 1 else 's', len(waiting), 's' if many else '', 'Those pages become' if many else 'That page becomes',
                    '\n\nPage %s is a map and will lose its georeferencing.' % ', '.join(map(str, maps)) if maps else ''), parent=self.root):
            return False
        keep, out = self.current(), []
        t.d.checkpoint()

        def go():
            for n, (p, _) in enumerate(waiting):
                self.status('Page %d of %d…' % (n + 1, len(waiting)))
                self.root.update_idletasks()
                filled = [w for w in t.d.widgets(p) if 'design' in w or w['name'] in t.d.fields]
                out.extend(pagework.phrases(pagework.black_out(t.d, p, self.filled_marks(t, filled))[1]))
        if not self.attempt(go):
            t.d.undo()
            return False
        t.selected = t.text = t.item = t.field = None
        t.hits, t.at = [], -1
        self.changed(pages=True)
        self.go_page(keep)
        left = pagework.left_behind(t.d, out)
        self.status('Blacked out. Save to make it permanent.')
        if left:
            messagebox.showwarning(self.k.APP, 'Blacked out, but the same words are still elsewhere in this file:\n\n%s%s\n\nMark those as well if they have to go.' % (
                '\n'.join('"%s" in %s' % (a[:50], b) for a, b in left[:12]), '\n…and %d more' % (len(left) - 12) if len(left) > 12 else ''), parent=self.root)
        return True

    def settle_blackouts(self):
        """Before anything is saved: marks that were never applied hide nothing. False means stop."""
        waiting = self.marked_out()
        if not waiting:
            return True
        n = sum(c for _, c in waiting)
        answer = messagebox.askyesnocancel(self.k.APP, '%d place%s marked for blacking out, but the words are still there.\n\nBlack them out now?\n\n'
                                           'No saves the file with everything readable.' % (n, ' is' if n == 1 else 's are'), parent=self.root)
        return False if answer is None else self.apply_blackouts(ask=False) if answer else True

    # ------------------------------------------------------------ passwords
    def protect(self):
        self.stop_editor()
        if not self.may_change() or not self.settle_blackouts():
            return
        got = self.k.PasswordDialog(self.root).run()
        path = got and self.ask_save(self.stem() + ' - protected.pdf')
        d = self.tab.d
        if path and self.attempt(lambda: docfile.write_checked(path, pagework.protect(d.build(), **got), len(d.pages), got['to_open'] or None)):
            self.status('Protected copy saved as %s. Keep the password safe: nobody can recover it.' % os.path.basename(path))

    def unlock(self):
        t = self.tab
        if not t:
            return
        source = t.d.sources[0]
        if not source.encrypted:
            self.status('This PDF is not protected.')
        elif not pagework.may_unlock(source):
            messagebox.showinfo(self.k.APP, 'This PDF was opened without the password for changing it, so its protection stays on.\n\n'
                                            'If you have that password, close the file and open it with that one.', parent=self.root)
        else:
            path = self.ask_save(self.stem() + ' - unlocked.pdf')
            if path and self.attempt(lambda: docfile.write_checked(path, pagework.unprotected(source), source.page_count)):
                self.app.open_document(path)

    # ------------------------------------------------------------ snapshot, comment list
    def snapshot(self, i, box):
        page = self.tab.d.pages[i]
        a, b = self.turn_point(page, box[0], box[1]), self.turn_point(page, box[2], box[3])
        box = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        s = max(200 / 72, self.scale())
        s = min(s, (30e6 / ((box[2] - box[0]) * (box[3] - box[1]))) ** 0.5)
        img = self.picture(self.tab, page, s, box)
        if copy_picture(img):
            self.status('Copied as a picture, %d × %d. Paste it where you need it.' % img.size)
            return
        path = filedialog.asksaveasfilename(parent=self.root, initialdir=os.path.dirname(self.tab.d.path), initialfile=self.stem() + ' - part.png', defaultextension='.png',
                                            filetypes=[('Picture', '*.png')])
        if path and self.attempt(lambda: img.save(path, dpi=(s * 72, s * 72))):
            self.status('Saved as a picture.')

    def comment_table(self):
        """Every comment as a row for a spreadsheet."""
        import csv
        if not self.tab:
            return
        d, rows = self.tab.d, []
        for i, p in enumerate(d.pages):
            for m in d.on_page(p):
                rows.append((i + 1, annots.NAMES[m['kind']], m.get('author') or '', str(m.get('when') or '')[:16].replace('T', ' '), m.get('text') or '', m.get('quote') or ''))
            rows += [(i + 1, n['kind'], n['author'], '', n['text'], '') for n in d.notes(p)]
        if not rows:
            self.status('There are no comments in this file.')
            return
        path = filedialog.asksaveasfilename(parent=self.root, initialdir=os.path.dirname(d.path), initialfile=self.stem() + ' comments.csv', defaultextension='.csv',
                                            filetypes=[('Table (opens in Excel)', '*.csv')])

        def go():
            with open(path, 'w', newline='', encoding='utf-8-sig') as handle:
                out = csv.writer(handle)
                out.writerow(('Page', 'Kind', 'Author', 'When', 'Comment', 'Marked text'))
                for r in rows:              # a leading = + - @ would be run as a formula
                    out.writerow([("'" + v if isinstance(v, str) and v[:1] and v[0] in '=+-@' else v) for v in r])
        if path and self.attempt(go):
            self.status('%d comments saved as a table.' % len(rows))


def make_dialogs(k):
    """The dialogs of this tab."""
    def entry(parent, var, width=34, **more):
        return tk.Entry(parent, textvariable=var, font=(k.FONT, 10), width=width, relief='solid', bd=1, **more)

    def check(parent, text, var):
        return tk.Checkbutton(parent, text=text, variable=var, bg=k.BG, fg=k.TEXT, selectcolor='#ffffff', activebackground=k.BG, highlightthickness=0, font=(k.FONT, 10))

    def radio(parent, text, var, value):
        return tk.Radiobutton(parent, text=text, variable=var, value=value, bg=k.BG, fg=k.TEXT, selectcolor='#ffffff', activebackground=k.BG, highlightthickness=0,
                              font=(k.FONT, 10))

    class ScaleDialog(k.Dialog):
        """How big the real thing is."""

        def __init__(self, parent, now, printed, units, ground):
            super().__init__(parent, 'Scale')
            b = self.body
            n = round(now * 72 / 0.0254) if now else printed
            self.how, self.n, self.units = tk.StringVar(value='n' if n else 'line'), tk.StringVar(value=format(n, ',') if n else ''), tk.StringVar(value=units)
            if ground:
                self.label(b, 'This page is georeferenced, so measurements on the map use the ground itself.\nA scale set here is for the parts outside the map.',
                           fg=k.MUTED, justify='left').grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 10))
            radio(b, 'Scale   1 :', self.how, 'n').grid(row=1, column=0, sticky='w')
            self.box = entry(b, self.n, 12)
            self.box.grid(row=1, column=1, sticky='w', pady=3)
            self.box.bind('<Key>', lambda e: self.how.set('n'))
            radio(b, 'I will click on something whose length I know', self.how, 'line').grid(row=2, column=0, columnspan=2, sticky='w')
            radio(b, 'No scale, sizes on paper', self.how, 'none').grid(row=3, column=0, columnspan=2, sticky='w')
            self.label(b, 'Show').grid(row=4, column=0, sticky='w', pady=(12, 0))
            radio(b, 'Metres and hectares', self.units, 'metres').grid(row=5, column=0, columnspan=2, sticky='w')
            radio(b, 'Feet and acres', self.units, 'feet').grid(row=6, column=0, columnspan=2, sticky='w')
            self.ok_cancel('OK')

        def ok(self):
            n = None
            if self.how.get() == 'n':
                try:
                    n = float(re.sub(r'[ ,]', '', self.n.get()))
                    if not 0.01 <= n <= 1e8:
                        raise ValueError
                except ValueError:
                    messagebox.showinfo(k.APP, 'Type the scale as a number, for example 5000 for 1:5,000.', parent=self)
                    return
            self.result = {'how': self.how.get(), 'n': n, 'units': self.units.get()}
            self.destroy()

    class LengthDialog(k.Dialog):
        """The real length of the line just drawn: metres."""
        IN = {'metres': 1.0, 'kilometres': 1000.0, 'centimetres': 0.01, 'millimetres': 0.001, 'feet': FOOT, 'inches': 0.0254, 'miles': 1609.344}

        def __init__(self, parent, units):
            super().__init__(parent, 'Real length')
            self.length, self.unit = tk.StringVar(), tk.StringVar(value=units)
            self.label(self.body, 'How long is that in reality?', fg=k.TEXT).grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
            self.box = entry(self.body, self.length, 14)
            self.box.grid(row=1, column=0, padx=(0, 8))
            ttk.Combobox(self.body, textvariable=self.unit, values=list(self.IN), state='readonly', width=12, font=(k.FONT, 10)).grid(row=1, column=1)
            self.ok_cancel('OK')

        def run(self, focus=None):
            return super().run(focus or self.box)

        def ok(self):
            try:
                v = float(self.length.get().replace(',', '')) * self.IN[self.unit.get()]
                if not 0 < v < 1e9:
                    raise ValueError
            except ValueError:
                messagebox.showinfo(k.APP, 'Type the length as a number.', parent=self)
                return
            self.result = v
            self.destroy()

    class ReplaceDialog(k.Dialog):
        """Words to change in the whole file."""

        def __init__(self, parent, find):
            super().__init__(parent, 'Replace everywhere')
            self.a, self.b, self.case = tk.StringVar(value=find), tk.StringVar(), tk.BooleanVar(value=True)
            self.label(self.body, 'Find').grid(row=0, column=0, sticky='w', padx=(0, 14), pady=4)
            self.box = entry(self.body, self.a)
            self.box.grid(row=0, column=1)
            self.label(self.body, 'Put instead').grid(row=1, column=0, sticky='w', padx=(0, 14), pady=4)
            entry(self.body, self.b).grid(row=1, column=1)
            check(self.body, 'Capitals must match', self.case).grid(row=2, column=1, sticky='w')
            self.ok_cancel('Replace all')

        def run(self, focus=None):
            return super().run(focus or self.box)

        def ok(self):
            if not self.a.get().strip():
                messagebox.showinfo(k.APP, 'Type what to look for.', parent=self)
                return
            self.result = {'find': self.a.get(), 'with': self.b.get(), 'case': self.case.get()}
            self.destroy()

    class PasswordDialog(k.Dialog):
        """Passwords for a protected copy."""

        def __init__(self, parent):
            super().__init__(parent, 'Protect with a password')
            b = self.body
            self.v = [tk.StringVar() for _ in range(4)]
            self.opt = {n: tk.BooleanVar(value=n != 'changing') for n in ('printing', 'copying', 'changing')}
            self.label(b, 'A copy is saved with the password. Nobody can recover it if it is lost.', fg=k.MUTED, font=(k.FONT, 9)).grid(
                row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
            for n, text in enumerate(('Password to open it', 'Once more', 'Password to change it', 'Once more')):
                self.label(b, text).grid(row=n + 1, column=0, sticky='w', padx=(0, 14), pady=3)
                box = entry(b, self.v[n], 26, show='•')
                box.grid(row=n + 1, column=1, sticky='w')
                if not n:
                    self.box = box
            self.label(b, 'Either may be left empty. Without the second, others may:', fg=k.TEXT).grid(row=5, column=0, columnspan=2, sticky='w', pady=(10, 0))
            for n, (name, text) in enumerate((('printing', 'Print it'), ('copying', 'Copy text from it'), ('changing', 'Change it'))):
                check(b, text, self.opt[name]).grid(row=6 + n, column=0, columnspan=2, sticky='w')
            self.ok_cancel('Save a copy…')

        def run(self, focus=None):
            return super().run(focus or self.box)

        def ok(self):
            a, a2, b, b2 = (v.get() for v in self.v)
            wrong = 'Type at least one password.' if not a and not b else 'The two entries are not the same.' if a != a2 or b != b2 else \
                'Use two different passwords, or anyone who can open it can change it.' if a and a == b else None
            if wrong:
                messagebox.showinfo(k.APP, wrong, parent=self)
                return
            self.result = dict({n: v.get() for n, v in self.opt.items()}, to_open=a, to_change=b)
            self.destroy()

    class FolderSearch(tk.Toplevel):
        """Words in every PDF of a folder. Stays open beside the document."""

        def __init__(self, parent, view):
            super().__init__(parent)
            self.title('Find in a folder')
            self.configure(bg=k.BG, padx=14, pady=12)
            self.transient(parent)
            self.geometry('720x460')
            self.view, self.job, self.to = view, None, {}
            self.folder, self.what = tk.StringVar(value=view.app.start_dir() or ''), tk.StringVar(value=view.find_text.get())
            top = tk.Frame(self, bg=k.BG)
            top.pack(fill='x')
            top.columnconfigure(1, weight=1)
            for row, (text, var) in enumerate((('Words', self.what), ('Folder', self.folder))):
                tk.Label(top, text=text, bg=k.BG, fg=k.TEXT, font=(k.FONT, 10)).grid(row=row, column=0, sticky='w', padx=(0, 10))
                box = entry(top, var)
                box.grid(row=row, column=1, sticky='ew', pady=3)
                box.bind('<Return>', lambda e: self.start())
                if not row:
                    box.focus_set()
            k.make_button(top, 'Search', self.start, True).grid(row=0, column=2, padx=(8, 0), sticky='ew')
            k.make_button(top, 'Choose…', self.choose).grid(row=1, column=2, padx=(8, 0), sticky='ew')
            self.note = tk.Label(self, text='Looks in the folders inside it too.', bg=k.BG, fg=k.MUTED, font=(k.FONT, 9), anchor='w')
            self.note.pack(fill='x', pady=(6, 4))
            holder = tk.Frame(self, bg=k.BG)
            holder.pack(fill='both', expand=True)
            self.tree = ttk.Treeview(holder, show='tree', selectmode='browse')
            bar = ttk.Scrollbar(holder, orient='vertical', command=self.tree.yview)
            self.tree.config(yscrollcommand=bar.set)
            bar.pack(side='right', fill='y')
            self.tree.pack(side='left', fill='both', expand=True)
            self.tree.bind('<<TreeviewSelect>>', lambda e: self.go())
            self.bind('<Escape>', lambda e: self.destroy())

        def choose(self):
            folder = filedialog.askdirectory(parent=self, initialdir=self.folder.get())
            if folder:
                self.folder.set(folder)

        def start(self):
            if self.job:
                self.after_cancel(self.job)
                self.job = None
            self.tree.delete(*self.tree.get_children())
            self.to, self.count, self.files, self.closed_files = {}, 0, 0, 0
            what = ' '.join(self.what.get().lower().split())
            if not what or not os.path.isdir(self.folder.get()):
                self.note.config(text='Type the words, and choose a folder.')
                return
            self.found = self.look(self.folder.get(), what)
            self.step()

        def look(self, folder, what):
            """Goes one page at a time, so the window never stalls."""
            for base, folders, names in os.walk(folder):
                folders.sort()
                for name in sorted(names):
                    if not name.lower().endswith('.pdf'):
                        continue
                    path, head = os.path.join(base, name), None
                    self.note.config(text='Looking in %s…' % name)
                    try:
                        doc = pdfdoc.Doc(path)
                    except Exception:           # damaged, or needs a password
                        self.closed_files += 1
                        continue
                    self.files += 1
                    try:
                        for i in range(min(doc.page_count, 5000)):
                            text = ' '.join(doc.textpage(i).get_text_range().split())
                            low, at = text.lower(), -1
                            while True:
                                at = low.find(what, at + 1)
                                if at < 0 or self.count >= 2000:
                                    break
                                if head is None:
                                    head = self.tree.insert('', 'end', text=os.path.relpath(path, folder), open=True)
                                row = self.tree.insert(head, 'end', text='p. %d   …%s…' % (i + 1, text[max(0, at - 40):at + len(what) + 60]))
                                self.to[row] = path, i
                                self.count += 1
                            yield
                    except Exception:
                        self.closed_files += 1
                    finally:
                        doc.close()

        def step(self):
            self.job = None
            end = time.time() + 0.03
            try:
                while time.time() < end:
                    next(self.found)
                self.job = self.after(1, self.step)
            except StopIteration:
                self.note.config(text='%s in %d file%s.%s' % ('Found %d time%s' % (self.count, '' if self.count == 1 else 's') if self.count else 'Nothing found', self.files,
                                 '' if self.files == 1 else 's', '  %d could not be read (password or damage).' % self.closed_files if self.closed_files else ''))

        def go(self):
            pick = self.tree.selection()
            if pick and pick[0] in self.to:
                self.view.go_to_hit(*self.to[pick[0]], self.what.get().strip())

        def destroy(self):
            if self.job:
                self.after_cancel(self.job)
                self.job = None
            super().destroy()

    return {c.__name__: c for c in (ScaleDialog, LengthDialog, ReplaceDialog, PasswordDialog, FolderSearch)}
