"""Drive the Tools tab in the real window."""
import csv
import os
import shutil
import sys
import types
import unittest
from tkinter import filedialog, simpledialog

import pypdf
from PIL import Image

import maps
import test_document
import test_pagework
import test_viewer

import docmore
import measures
import pagework

paper = test_document.paper
Base = test_viewer.Viewer


class Tools(Base):
    def at(self, x, y, page=0):
        sx, sy = self.v.to_screen(page, x, y)
        return types.SimpleNamespace(x=sx, y=sy, state=0, x_root=0, y_root=0)

    def click(self, x, y, page=0):
        e = self.at(x, y, page)
        self.v.on_press(e)
        self.v.on_release(e)

    def double(self, x, y, page=0):
        self.click(x, y, page)
        e = self.at(x, y, page)
        self.v.on_double(e)
        self.v.on_release(e)
        self.pump()

    def swap(self, where, name, value):
        self.addCleanup(setattr, where, name, getattr(where, name))
        setattr(where, name, value)

    def test_measure_with_a_scale(self):
        path, v = paper(self.path('site.pdf')), self.v
        self.app.open_pdf(path)
        self.pump(0.2)
        v.measure_tool('distance')
        self.click(100, 200)
        v.on_motion(self.at(150, 200))
        self.double(172, 200)
        m = self.marks()[-1]
        self.assertEqual((m['kind'], m['label'], len(m['pts'])), ('polyline', '25 mm', 2))      # no scale: as it is on paper
        v.k.ScaleDialog.run = lambda s, focus=None: {'how': 'n', 'n': 5000}
        v.ask_scale()
        self.assertEqual(self.marks()[-1]['label'], '127 m')
        v.measure_tool('area')
        self.click(100, 300)
        self.click(172, 300)
        self.click(172, 372)
        self.click(100, 372)
        v.finish_route()
        self.assertEqual(self.marks()[-1]['label'], '1.61 ha')
        v.set_mode('select')
        v.tab.selected = (v.tab.d.pages[0].uid, m['id'])
        self.drag((172, 200), (200, 200), (244, 200))           # pull the end of the line: it measures itself again
        line = next(x for x in self.marks() if x['id'] == m['id'])
        self.assertEqual((line['label'], line['text']), ('254 m', '254 m'))
        v.k.ScaleDialog.run = lambda s, focus=None: {'how': 'line', 'n': None}
        self.app.settings.update(length_unit='ft', area_unit='ft2')
        v.k.LengthDialog.run = lambda s, focus=None: 72 * 0.3048
        v.ask_scale()
        self.click(300, 100)
        self.click(372, 100)
        self.pump()
        self.assertEqual(next(x for x in self.marks() if x['id'] == m['id'])['label'], '144 ft')
        self.assertTrue(v.save())
        a = [x.get_object() for x in pypdf.PdfReader(path).pages[0]['/Annots']]
        self.assertEqual({(x['/Subtype'], x['/Contents']) for x in a} & {('/PolyLine', '144 ft')}, {('/PolyLine', '144 ft')})
        v.close_tab()
        self.app.open_pdf(path)
        self.assertEqual({x['label'] for x in self.marks()}, {'144 ft', '5,184 sq ft'})
        for k in ('length_unit', 'area_unit'):
            self.app.settings.pop(k)

    def test_measure_the_ground(self):
        path, v = maps.geopdf(self.path('map.pdf')), self.v
        self.app.open_document(path)
        self.pump(0.2)
        v.measure_tool('distance')
        g = v.ground(v.tab.d.pages[0])[0]
        cx, cy = (g.bbox[0] + g.bbox[2]) / 2, (g.bbox[1] + g.bbox[3]) / 2
        said = v.measured(0, [[cx, cy], [cx + 100, cy]], 'distance')
        self.assertEqual(said, measures.length(100 * g.metres_per_point()))

    def test_shapes_and_callout(self):
        path, v = paper(self.path('shapes.pdf')), self.v
        self.app.open_pdf(path)
        self.pump(0.2)
        v.set_mode('cloud')
        self.drag((100, 200), (150, 250), (220, 280))
        v.set_mode('polygon')
        self.click(300, 200)
        self.click(360, 200)
        self.double(330, 260)
        v.set_mode('polyline')
        self.click(300, 300)
        v.escape()
        self.assertIsNone(v.route)
        v.set_mode('callout')
        self.drag((120, 400), (200, 440), (260, 470))
        v.editor['widget'].insert('1.0', 'Look here')
        v.stop_editor()
        self.assertEqual([m['kind'] for m in self.marks()], ['cloud', 'polygon', 'text'])
        tip = list(self.marks()[2]['tip'])
        m = self.marks()[2]
        v.set_mode('select')
        self.drag((m['box'][0] + 20, m['box'][1] + 8), (m['box'][0] + 40, m['box'][1] + 8), (m['box'][0] + 60, m['box'][1] + 8))
        self.assertAlmostEqual(self.marks()[2]['tip'][0], tip[0] + 40, delta=1)
        self.assertTrue(v.save())
        v.close_tab()
        self.app.open_pdf(path)
        self.assertEqual([m['kind'] for m in self.marks()], ['cloud', 'polygon', 'text'])

    def test_black_out(self):
        path, v = paper(self.path('secret.pdf')), self.v
        self.app.open_pdf(path)
        self.pump(0.2)
        self.swap(simpledialog, 'askstring', lambda *a, **k: 'secret1')
        v.mark_words()
        v.set_mode('redact')
        box = next(b for w, b in pagework.words_on(v.tab.d.doc(v.tab.d.pages[1]), 0 + 1) if w == 'secret2')
        self.click((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, page=1)
        self.assertEqual(sum(n for _, n in v.marked_out()), 2)
        self.answers['askyesnocancel'] = None
        self.assertFalse(v.save())                      # never quietly saved with the words still there
        self.assertIn('words are still there', self.said[-1])
        self.assertTrue(v.apply_blackouts())
        self.assertNotIn('secret1', v.page_text(0))
        self.assertIn('words here', v.page_text(0).replace('\r\n', ' '))
        v.undo()
        self.assertIn('secret1', v.page_text(0))
        v.undo(False)
        self.assertTrue(v.save())
        raw = test_pagework.everything(path)
        self.assertNotIn(b'secret1', raw)
        self.assertNotIn(b'secret2', raw)
        self.assertIn(b'secret3', raw)
        v.undo()
        self.assertNotIn('secret1', v.page_text(0))
        home = os.path.join(self.home, 'GlyphPDF')
        for base, _, names in os.walk(self.home):
            for n in names:
                if n.endswith('.base') or 'recovery' in base:
                    self.fail('a copy was left behind: %s' % n)
        self.assertTrue(home)

    def test_compare_two_tabs(self):
        old, new, v = paper(self.path('old.pdf')), paper(self.path('new.pdf')), self.v
        self.app.open_pdf(old)
        self.app.open_pdf(new)
        item = next(i for i in v.items(1) if 'secret2' in i.get('text', ''))
        v.change_page(1, {'op': 'line', 'n': item['n'], 'text': item['text'].replace('secret2', 'open')})
        v.compare_with(v.tabs[0].d)
        self.assertEqual((v.tab.name, v.current()), ('Comparison.pdf', 1))
        m = self.marks(1)
        self.assertEqual(len(m), 1)
        self.assertIn('now "open', m[0]['text'])
        v.close_tab()
        v.show(v.tabs[0])
        v.compare_with(v.tabs[0].d)
        self.assertIn('No differences', self.said[-1])

    def test_replace_everywhere(self):
        path, v = paper(self.path('swap.pdf')), self.v
        self.app.open_pdf(path)
        v.k.ReplaceDialog.run = lambda s, focus=None: {'find': 'words', 'with': 'things', 'case': True}
        v.replace_all()
        self.assertIn('4 places changed', self.said[-1])
        for i in range(4):
            self.assertIn('things here', v.page_text(i))
            self.assertNotIn('words', v.page_text(i))
        v.undo()
        self.assertIn('words here', v.page_text(3))

    def test_folder(self):
        folder = self.path('many files')
        os.makedirs(os.path.join(folder, 'inside'))
        self.addCleanup(shutil.rmtree, folder)
        paper(os.path.join(folder, 'one.pdf'))
        paper(os.path.join(folder, 'inside', 'two.pdf'), 2)
        open(os.path.join(folder, 'broken.pdf'), 'w').close()
        w = self.v.k.FolderSearch(self.root, self.v)
        w.folder.set(folder)
        w.what.set('SECRET2')
        w.start()
        self.pump(0.6)
        self.assertEqual((w.count, w.files, w.closed_files), (2, 2, 1))
        row = next(r for r, (p, i) in w.to.items() if p.endswith('two.pdf'))
        w.tree.selection_set(row)
        self.pump(0.5)
        w.destroy()
        self.assertEqual((self.v.tab.name, self.v.current()), ('two.pdf', 1))

    def test_password_and_back(self):
        path, v = paper(self.path('pw.pdf')), self.v
        self.app.open_pdf(path)
        v.k.PasswordDialog.run = lambda s, focus=None: {'to_open': 'a', 'to_change': 'b', 'printing': True, 'copying': True, 'changing': False}
        for name in ('locked.pdf', 'free.pdf'):
            if os.path.exists(self.path(name)):
                os.remove(self.path(name))
        self.swap(filedialog, 'asksaveasfilename', lambda **k: self.path('locked.pdf'))
        v.protect()
        self.swap(simpledialog, 'askstring', lambda *a, **k: 'a')
        self.app.open_pdf(self.path('locked.pdf'))
        self.assertTrue(v.tab.d.locked)
        v.unlock()
        self.assertIn('stays on', self.said[-1])
        v.close_tab()
        simpledialog.askstring = lambda *a, **k: 'b'
        self.app.open_pdf(self.path('locked.pdf'))
        filedialog.asksaveasfilename = lambda **k: self.path('free.pdf')
        v.unlock()
        self.assertEqual(v.tab.name, 'free.pdf')
        self.assertFalse(v.tab.d.locked)

    def test_night_snapshot_and_comment_table(self):
        path, v = paper(self.path('look.pdf')), self.v
        self.app.open_pdf(path)
        self.pump(0.2)
        v.toggle_night()
        self.pump(0.2)
        white = v.for_screen(Image.new('RGB', (1, 1), 'white')).getpixel((0, 0))
        red = v.for_screen(Image.new('RGB', (1, 1), '#a00000')).getpixel((0, 0))
        self.assertTrue(max(white) < 5 and red[0] > red[1] and red[0] > red[2], (white, red))
        box = (0, 0, 50, 50)
        self.assertEqual(v.picture(v.tab, v.tab.d.pages[0], 1, box).getpixel((3, 3)), (255, 255, 255))      # prints and files stay as they are
        v.toggle_night()
        out = self.path('part.png')
        self.swap(filedialog, 'asksaveasfilename', lambda **k: out)
        v.set_mode('snap')
        self.drag((60, 60), (100, 90), (260, 120))
        if sys.platform != 'win32':
            self.assertAlmostEqual(Image.open(out).width / Image.open(out).height, 200 / 60, delta=0.05)
        v.set_mode('rect')
        self.drag((100, 200), (150, 250), (200, 260))
        self.marks()[0]['text'] = '=1+1'
        out = self.path('comments.csv')
        filedialog.asksaveasfilename = lambda **k: out
        v.comment_table()
        rows = list(csv.reader(open(out, encoding='utf-8-sig')))
        self.assertEqual((rows[1][0], rows[1][1], rows[1][4]), ('1', 'Rectangle', "'=1+1"))

    def test_the_last_tool_comes_back(self):
        path, v = paper(self.path('tool.pdf')), self.v
        self.app.open_pdf(path)
        self.pump(0.2)
        v.set_mode('text')
        self.drag((100, 200), (150, 210), (260, 220))
        v.editor['widget'].insert('1.0', 'One')
        self.click(400, 500)                                    # ends the typing and nothing more
        self.assertEqual((v.mode, v.editor, len(self.marks())), ('text', None, 1))
        self.drag((100, 300), (150, 310), (260, 320))           # so a second box can follow at once
        v.editor['widget'].insert('1.0', 'Two')
        v.stop_editor()
        self.assertEqual(len(self.marks()), 2)
        v.set_mode('pen')
        v.set_color('#1971c2')
        v.size_box.set('3')
        v.set_size()
        v.next_field(None, 1)                                   # a detour
        self.assertEqual((v.mode, v.last_tool()), ('select', 'pen'))
        self.app.open_pdf(paper(self.path('tool2.pdf')))
        self.assertEqual(v.mode, 'pen')
        v.set_mode('redact')
        self.assertEqual(v.last_tool(), 'pen')                  # never comes back by itself
        v.ink, v.pen_width = '#e03131', 2.0                     # as after a restart
        v.recall_style()
        self.assertEqual((v.ink, v.pen_width), ('#1971c2', 3.0))
        self.app.settings['doc_style'] = {'ink': 'red;', 'pen': 'x', 'color': 7}
        v.recall_style()
        self.assertEqual((v.ink, v.pen_width), ('#1971c2', 3.0))
        self.app.settings['doc_tool'] = 'nonsense'
        self.assertEqual(v.last_tool(), 'select')
        v.ink, v.pen_width = '#e03131', 2.0
        v.keep_style()
        v.set_mode('select')

    @unittest.skipUnless(sys.platform == 'win32', 'the Windows clipboard')
    def test_windows_clipboard(self):
        from PIL import ImageGrab
        self.assertTrue(docmore.copy_picture(Image.new('RGB', (30, 20), '#123456')))
        got = ImageGrab.grabclipboard()
        self.assertEqual((got.size, got.convert('RGB').getpixel((5, 5))), ((30, 20), (0x12, 0x34, 0x56)))


for name in [n for n in dir(Base) if n.startswith('test_') and n not in Tools.__dict__]:
    setattr(Tools, name, None)                          # those run in their own file
del Base
