"""Drive the document view in the real window: read, mark up, fill in, search, rearrange, save, recover."""
import os
import shutil
import tempfile
import threading
import time
import tkinter as tk
import types
import unittest

import pypdf

import maps
import test_document

import app as program
import docactions
import instance
import pdfdoc
import printing

paper = test_document.paper


class Viewer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        cls.env = {k: os.environ.get(k) for k in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME')}
        os.environ.update({k: cls.home for k in cls.env})
        cls.root = tk.Tk()
        program.resolve_fonts(cls.root)
        cls.root.geometry('1400x850+0+0')
        cls.said, cls.answers = [], {'askyesno': True, 'askyesnocancel': False}
        for name in ('showinfo', 'showwarning', 'showerror', 'askyesno', 'askyesnocancel'):
            setattr(program.messagebox, name, lambda t, m, _n=name, **k: (cls.said.append(m), cls.answers.get(_n))[1])
        program.Glyph.auto_check = lambda self, launching=False: None
        cls.app = program.Glyph(cls.root)
        cls.app.start_tour = lambda: None
        cls.app.ask_block = lambda: None
        cls.v = cls.app.docs

    @classmethod
    def tearDownClass(cls):
        cls.v.closed = True
        for job in cls.root.tk.splitlist(cls.root.tk.call('after', 'info')):
            cls.root.after_cancel(job)
        cls.root.destroy()
        shutil.rmtree(cls.home, True)
        for k, v in cls.env.items():
            if v is not None:
                os.environ[k] = v

    def setUp(self):
        self.answers.update(askyesno=True, askyesnocancel=False)
        self.addCleanup(self.close)

    def close(self):
        while self.v.tabs:
            self.assertTrue(self.v.close_tab())

    def path(self, name):
        return os.path.join(self.home, name)

    def pump(self, seconds=0.05):
        end = time.time() + seconds
        while True:
            self.root.update()
            if time.time() > end:
                break
            time.sleep(0.005)

    def drag(self, *pts, page=0, state=0):
        at = [types.SimpleNamespace(x=x, y=y, state=state, x_root=0, y_root=0) for x, y in (self.v.to_screen(page, *p) for p in pts)]
        self.v.on_press(at[0])
        for e in at[1:]:
            self.v.on_drag(e)
        self.v.on_release(at[-1])
        self.pump()

    def marks(self, page=0):
        d = self.v.tab.d
        return d.on_page(d.pages[page])

    def test_right_view_for_each(self):
        self.app.open_pdf(paper(self.path('plain.pdf')))
        self.assertEqual((self.app.view, self.v.tab.name), ('doc', 'plain.pdf'))
        self.app.open_pdf(maps.geopdf(self.path('map.pdf')))
        self.assertEqual((self.app.view, os.path.basename(self.app.pdf_path)), ('map', 'map.pdf'))
        self.app.switch_document()
        self.assertEqual((self.app.view, self.v.tab.name), ('doc', 'map.pdf'))
        self.assertEqual(self.app.view_for(self.path('map.pdf')), 'doc')        # remembered, because it was asked for
        self.app.switch_map()
        self.assertEqual(self.app.view, 'map')

    def test_mark_up_save_and_reopen(self):
        path = paper(self.path('marks.pdf'))
        self.app.open_pdf(path)
        self.pump(0.3)
        v = self.v
        self.assertEqual((v.current(), v.tab.y), (0, 0))
        self.assertTrue(v.tab.cache)
        self.drag((74, 88), (150, 88), (250, 90))
        self.assertIn('Page 1 secret1', v.words())
        v.copy()
        self.assertIn('secret1', self.root.clipboard_get())
        v.text_tool('highlight')
        self.assertEqual([m['kind'] for m in self.marks()], ['highlight'])
        v.set_mode('pen')
        self.drag((100, 200), (140, 230), (180, 200))
        v.set_mode('rect')
        self.drag((200, 200), (300, 260))
        v.set_mode('text')
        self.drag((100, 300), (300, 340))
        v.editor['widget'].insert('1.0', 'Typed here')
        v.set_mode('select')
        self.assertEqual([m['kind'] for m in self.marks()], ['highlight', 'pen', 'rect', 'text'])
        self.assertEqual(self.marks()[3]['text'], 'Typed here')
        box = list(self.marks()[3]['box'])
        self.drag((150, 310), (170, 330), (190, 350))
        self.assertAlmostEqual(self.marks()[3]['box'][0], box[0] + 40, 3)
        v.set_color('#1971c2')
        self.assertEqual(self.marks()[3]['color'], '#1971c2')
        v.undo()
        v.undo()
        self.assertEqual(self.marks()[3]['box'], box)
        v.undo(False)
        v.hold_stamp('APPROVED', '#2f9e44')
        self.drag((400, 500))
        self.assertEqual(self.marks()[4]['kind'], 'stamp')
        v.delete()                                                  # a stamp just placed is selected
        self.assertEqual(len(self.marks()), 4)
        self.assertTrue(v.tab.d.dirty and '●' in self.root.title())
        self.assertTrue(v.save())
        self.assertFalse(v.tab.d.dirty or '●' in self.root.title())
        self.close()
        self.assertEqual(len(pypdf.PdfReader(path).pages[0]['/Annots']), 4)
        self.app.open_pdf(path)
        self.assertEqual([m['kind'] for m in self.marks()], ['highlight', 'pen', 'rect', 'text'])
        self.assertFalse(v.tab.d.dirty)
        v.show_pane('Comments')
        self.assertEqual(len(v.note_to), 4)
        v.show_pane('Pages')

    def test_turned_pages_take_marks_in_the_right_place(self):
        self.app.open_pdf(paper(self.path('turn.pdf')))
        v = self.v
        for turn in (90, 90, 90):
            v.turn(turn)
            self.pump()
            page = v.tab.d.pages[0]
            for spot in ((100, 200), (500, 700)):
                sx, sy = v.to_screen(0, *spot)
                i, x, y = v.from_screen(sx, sy, 0)
                self.assertAlmostEqual(x, spot[0], 4)
                self.assertAlmostEqual(y, spot[1], 4)
            v.hold_stamp('DRAFT', '#868e96')
            self.drag((300, 400))
            m = self.marks()[-1]
            self.assertEqual((m['turn'] + page.turn) % 360, 0)      # upright as the page is seen
            w, h = m['box'][2] - m['box'][0], m['box'][3] - m['box'][1]
            self.assertEqual(w > h, page.turn == 180)

    def test_search(self):
        self.app.open_pdf(paper(self.path('find.pdf'), 30))
        v = self.v
        v.find_text.set('SECOND LINE')
        v.find_all()
        self.pump(0.4)
        self.assertEqual((len(v.tab.hits), v.tab.at), (30, 0))
        v.find_next(-1)
        self.assertEqual((v.tab.at, v.current()), (29, 29))
        v.clear_find()
        self.assertEqual(v.tab.hits, [])

    def test_form(self):
        path = paper(self.path('form.pdf'), 1, form=True)
        self.app.open_pdf(path)
        v = self.v
        self.pump(0.2)
        self.drag((100, 282))
        v.editor['widget'].delete(0, 'end')
        v.editor['widget'].insert(0, 'Justin')
        v.stop_editor()
        self.drag((78, 326))
        self.assertEqual(v.tab.d.fields, {'who': 'Justin', 'ok': '/On'})
        self.assertTrue(v.save())
        self.assertEqual(pypdf.PdfReader(path).get_fields()['who']['/V'], 'Justin')

    def test_pages(self):
        path = paper(self.path('pages.pdf'), 4)
        self.app.open_pdf(path)
        v, d = self.v, self.v.tab.d
        uid = [p.uid for p in d.pages]
        v.draw_thumbs()
        at = lambda i: types.SimpleNamespace(x=60, y=v.thumb_tops[i][0] + 20 - v.thumb.canvasy(0), state=0)
        v.thumb_press(at(0))
        v.thumb_drag(types.SimpleNamespace(x=60, y=v.thumb_tops[2][0] + 5 - v.thumb.canvasy(0), state=0))
        v.thumb_release(at(2))
        self.assertEqual([p.uid for p in d.pages], [uid[1], uid[0], uid[2], uid[3]])
        v.tab.picked = {uid[2], uid[3]}
        v.delete_pages()
        v.insert_blank()
        self.assertEqual(len(d.pages), 3)
        out = self.path('one.pdf')
        v.tab.picked = {uid[0]}
        program.filedialog.asksaveasfilename = lambda **k: out
        v.extract()
        self.assertIn('secret1', pypdf.PdfReader(out).pages[0].extract_text())
        self.assertTrue(v.save())
        self.assertEqual(len(pypdf.PdfReader(path).pages), 3)
        v.undo()
        v.undo()
        v.undo()
        self.assertEqual([p.uid for p in d.pages], uid)
        self.assertTrue(v.save())                                   # undone after saving: the saved file follows
        self.assertEqual(len(pypdf.PdfReader(path).pages), 4)

    def test_closing_asks(self):
        path = paper(self.path('ask.pdf'))
        self.app.open_pdf(path)
        self.v.hold_stamp('VOID', '#e03131')
        self.drag((300, 300))
        self.answers['askyesnocancel'] = None
        self.assertFalse(self.v.close_tab())
        self.answers['askyesnocancel'] = True
        self.assertTrue(self.v.close_tab())
        self.assertEqual(len(pypdf.PdfReader(path).pages[0]['/Annots']), 1)

    def test_recovery(self):
        path = paper(self.path('crash.pdf'))
        self.app.open_pdf(path)
        v = self.v
        v.hold_stamp('FINAL', '#2f9e44')
        self.drag((300, 300))
        v.keep_recovery()
        kept = v.recovery_path(v.tab)
        self.assertTrue(os.path.exists(kept))
        tab = v.tab                         # the program vanishes here
        v.tabs, v.tab = [], None
        tab.d.close()
        self.app.open_pdf(path)
        self.assertEqual([m['text'] for m in self.marks()], ['FINAL'])
        self.assertTrue(v.tab.d.dirty)
        self.assertTrue(v.save())
        self.assertFalse(os.path.exists(kept))

    def test_protected_file_is_only_read(self):
        w = pypdf.PdfWriter(clone_from=paper(self.path('a.pdf'), 1))
        w.encrypt('', 'owner', algorithm='RC4-128', permissions_flag=0)
        w.write(self.path('locked.pdf'))
        self.app.open_pdf(self.path('locked.pdf'))
        v = self.v
        self.assertEqual((v.tab.d.locked, v.tab.d.can_print, v.tab.d.can_copy), (True, False, False))
        v.set_mode('pen')
        self.drag((100, 200), (140, 230))
        self.assertEqual(self.marks(), [])
        v.select_all()
        self.root.clipboard_clear()
        v.copy()
        self.assertRaises(tk.TclError, self.root.clipboard_get)

    def test_a_long_file_and_deep_zoom_stay_light(self):
        self.app.open_pdf(paper(self.path('long.pdf'), 600))
        v = self.v
        t = time.time()
        for _ in range(40):
            v.scroll(0, 900)
            self.pump(0)
        v.go_page(500)
        v.set_zoom(16)
        self.pump(0.3)
        self.assertLess(time.time() - t, 12)
        self.assertEqual(v.current(), 500)
        self.assertLess(sum(m.width * m.height for m in v.tab.cache.values()), 6e7)

    def test_handed_over_from_explorer(self):
        path, got = paper(self.path('sent.pdf')), []
        self.pump(0.6)
        t = threading.Thread(target=lambda: got.append(instance.hand_over(self.app.spool(), path)))
        t.start()
        while t.is_alive():
            self.pump(0.05)
        self.pump(0.1)
        self.assertEqual((got, self.v.tab and self.v.tab.name), ([True], 'sent.pdf'))
        self.assertEqual([n for n in os.listdir(self.app.spool()) if n != 'alive'], [])

    def test_one_window_saying_no_leaves_it_to_the_next(self):
        folder, got, took = self.path('spool'), [], []
        instance.answer(folder, None, None)
        t = threading.Thread(target=lambda: got.append(instance.hand_over(folder, 'x.pdf')))
        t.start()
        end = time.time() + 1
        while not took and time.time() < end:
            instance.answer(folder, lambda p: False, took.append)
            instance._declined.clear()                          # the next window has not seen it yet
            instance.answer(folder, lambda p: True, took.append)
        t.join()
        self.assertEqual((got, took), ([True], ['x.pdf']))
        t = threading.Thread(target=lambda: got.append(instance.hand_over(folder, 'y.pdf')))
        t.start()
        while t.is_alive():
            instance.answer(folder, lambda p: False, took.append)
        self.assertEqual((got, took), ([True, False], ['x.pdf']))

    def test_nobody_running(self):
        self.assertFalse(instance.hand_over(self.path('nowhere'), 'x.pdf'))


class Printing(unittest.TestCase):
    def test_places_and_strips(self):
        dpi, paper_, offset, area = (600, 600), (5100, 6600), (100, 100), (4900, 6400)
        self.assertEqual(printing.place((612, 792), paper_, offset, area, dpi, 'actual'), (-100, -100, 5100, 6600))
        x, y, w, h = printing.place((612, 792), paper_, offset, area, dpi, 'shrink')
        self.assertTrue(w <= 4900 and h <= 6400 and abs(w / h - 612 / 792) < 0.001)
        self.assertEqual(printing.place((72, 72), paper_, offset, area, dpi, 'shrink')[2:], (600, 600))
        parts = printing.strips(2592, 3456, False, 300 / 72)
        self.assertGreater(len(parts), 5)
        self.assertEqual((parts[0][0][1], parts[-1][0][3], parts[-1][2]), (0, 3456, 1))
        self.assertEqual([docactions.parse_pages(t, 9) for t in ('1-3, 7', '8-', '4')], [[0, 1, 2, 6], [7, 8], [3]])
        self.assertRaises(ValueError, docactions.parse_pages, '5-20', 9)

    @unittest.skipUnless(printing.AVAILABLE, 'Windows only')
    def test_through_windows(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        src, out = paper(os.path.join(folder, 'a.pdf'), 2), os.path.join(folder, 'printed.pdf')
        hdc = printing.printer('Microsoft Print to PDF')
        if not hdc:
            self.skipTest('no PDF printer on this computer')
        doc = pdfdoc.Doc(src)
        self.addCleanup(doc.close)
        printing.run(hdc, 'test', [doc.size(i) + (lambda s, b, n=i: doc.render(n, s, b),) for i in range(2)], output=out)
        for _ in range(100):
            if os.path.exists(out) and os.path.getsize(out) > 1000:
                break
            time.sleep(0.2)
        time.sleep(1)
        got = pdfdoc.Doc(out)
        self.addCleanup(got.close)
        self.assertEqual(got.page_count, 2)
        pic = got.render(0, 1, (60, 60, 320, 110)).convert('L')
        self.assertLess(pic.getextrema()[0], 120)           # the line of text is on the paper
        print('Printed through Microsoft Print to PDF.')


if __name__ == '__main__':
    unittest.main()
