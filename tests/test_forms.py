"""Drive the Edit Page and Forms tabs in the real window."""
import csv
import os
import types

import pypdf

import test_document
import test_viewer

import docforms
import formfields
import pagedit
from tkinter import filedialog

paper = test_document.paper
Base = test_viewer.Viewer


class Forms(Base):
    def click(self, x, y, page=0, double=False):
        self.drag((x, y), page=page)
        if double:
            sx, sy = self.v.to_screen(page, x, y)
            e = types.SimpleNamespace(x=sx, y=sy, state=0, x_root=0, y_root=0)
            self.v.on_double(e)
            self.v.on_release(e)
            self.pump()

    def type(self, text):
        w = self.v.editor['widget']
        w.delete(0, 'end')
        w.insert(0, text)
        self.v.place_editor()
        self.v.stop_editor()
        self.pump()

    def text(self, path, page=0):
        return pypdf.PdfReader(path).pages[page].extract_text()

    def item(self, words, page=0):
        return next(i for i in self.v.items(page) if words in i.get('text', ''))

    def test_edit_a_page(self):
        path, v = paper(self.path('edit.pdf')), self.v
        self.app.open_pdf(path)
        self.pump(0.2)
        v.set_mode('content')
        r = self.item('secret1')['rect']
        mid = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        self.click(*mid, double=True)
        self.assertIsNotNone(v.editor, self.said[-1:])
        self.type('Page 1 changed')
        self.assertTrue(v.tab.d.dirty)
        self.assertIn('changed', v.page_text(0))
        self.assertNotIn('secret1', v.page_text(0))
        v.undo()
        self.assertIn('secret1', v.page_text(0))
        v.undo(False)
        self.assertIn('changed', v.page_text(0))
        was = self.item('changed')['rect']
        self.drag((was[0] + 10, mid[1]), (was[0] + 40, mid[1] + 20), (was[0] + 70, mid[1] + 50))
        now = self.item('changed')['rect']
        self.assertAlmostEqual(now[0] - was[0], 60, delta=1)
        self.assertAlmostEqual(now[1] - was[1], 50, delta=1)
        self.assertIsNotNone(v.tab.item)                # still in hand
        v.item_scale(1.5)
        self.assertGreater(self.item('changed')['size'], 1.4 * 10)
        v.set_mode('newtext')
        self.click(100, 400)
        self.type('Brand new words')
        r = self.item('Brand new')['rect']
        self.assertTrue(abs(r[0] - 100) < 4 and r[1] < 402 < r[3] + 6, r)
        self.assertTrue(v.save())
        text = self.text(path)
        self.assertIn('Brand new words', text)
        self.assertIn('changed', text)
        self.assertNotIn('secret1', text)
        v.tab.item = (v.tab.d.pages[0].uid, self.item('Brand new'))
        v.set_mode('content')
        v.tab.item = (v.tab.d.pages[0].uid, self.item('Brand new'))
        v.delete()
        self.assertNotIn('Brand new', v.page_text(0))

    def test_header_watermark_and_turned_pages(self):
        path, v = paper(self.path('head.pdf'), turn=90), self.v
        self.app.open_pdf(path)
        v.k.HeaderDialog.run = lambda s: {'texts': {('bottom', 'right'): 'Page {page} of {pages}', ('top', 'left'): '{file}'}, 'size': 9.0, 'first': 1, 'pages': [0, 1, 3]}
        v.k.WatermarkDialog.run = lambda s: {'text': 'DRAFT', 'slant': True, 'pages': [1], 'alpha': 60, 'color': '#606060'}
        v.turn(90)                                      # the first page on top of the turn it already has
        v.header_footer()
        v.watermark()
        self.assertIn('Page 1 of 4', v.page_text(0))
        self.assertNotIn('of 4', v.page_text(2))
        self.assertIn('DRAFT', v.page_text(1))
        w, h = v.tab.d.size(v.tab.d.pages[0])
        r = self.item('Page 1 of 4')['rect']
        u, t = v.turn_point(v.tab.d.pages[0], r[2], r[3])
        u2, t2 = v.turn_point(v.tab.d.pages[0], r[0], r[1])
        self.assertTrue(w - 42 < max(u, u2) < w - 30 and h - 30 < max(t, t2) < h - 15, (u, t, u2, t2, w, h))
        v.undo()
        self.assertNotIn('DRAFT', v.page_text(1))
        v.undo()
        self.assertNotIn('of 4', v.page_text(0))

    def test_pictures_on_the_page(self):
        from PIL import Image
        path, v = paper(self.path('pic.pdf')), self.v
        self.app.open_pdf(path)
        self.pump(0.2)
        for name, color, size in (('a.png', 'red', (200, 100)), ('b.png', 'blue', (100, 100))):
            Image.new('RGB', size, color).save(self.path(name))
        old = filedialog.askopenfilename
        self.addCleanup(setattr, filedialog, 'askopenfilename', old)
        filedialog.askopenfilename = lambda **k: self.path('a.png')
        v.page_picture()
        self.click(300, 500)
        pic = next(i for i in v.items(0) if i['kind'] == pagedit.IMAGE)
        self.assertAlmostEqual((pic['rect'][0] + pic['rect'][2]) / 2, 300, delta=2)
        self.assertEqual(self.marks(), [])              # part of the page, not a comment
        red = v.render(v.tab, v.tab.d.pages[0], 1, (290, 490, 310, 510)).getpixel((10, 10))
        self.assertGreater(red[0], 200)
        v.tab.item = (v.tab.d.pages[0].uid, pic)
        r = pic['rect']
        self.drag((r[2], r[3]), (r[2] + 30, r[3] + 15), (r[2] + (r[2] - r[0]), r[3] + (r[3] - r[1])))
        big = next(i for i in v.items(0) if i['kind'] == pagedit.IMAGE)['rect']
        self.assertAlmostEqual(big[2] - big[0], 2 * (r[2] - r[0]), delta=4)
        filedialog.askopenfilename = lambda **k: self.path('b.png')
        v.swap_picture()
        new = next(i for i in v.items(0) if i['kind'] == pagedit.IMAGE)['rect']
        self.assertAlmostEqual(new[2] - new[0], new[3] - new[1], delta=1)
        self.assertGreater(v.render(v.tab, v.tab.d.pages[0], 1, (290, 540, 400, 560)).getpixel((20, 5))[2], 200)

    def test_make_and_fill_a_form(self):
        path, v = paper(self.path('form.pdf')), self.v
        self.app.open_pdf(path)
        self.pump(0.2)
        d = v.tab.d
        v.field_tool('field_text')
        self.drag((200, 300), (260, 310), (380, 322))
        v.field_tool('field_date')
        self.click(200, 360)
        v.field_tool('field_radio')
        self.click(100, 420)
        self.click(140, 420)
        v.k.FieldDialog.run = lambda s, focus=None: dict({k: s.f[k] for k in ('tip', 'on', 'required', 'locked', 'lines', 'border', 'free', 'limit', 'size', 'format', 'align')},
                                                         name='Crew', options=[['A', 'A'], ['B', 'Team B']], required=True)
        v.field_tool('field_choice')
        self.click(200, 460)
        v.field_tool('field_sign')
        self.click(200, 540)
        kinds = [w['kind'] for w in d.widgets(d.pages[0])]
        self.assertEqual(kinds, ['text', 'text', 'radio', 'radio', 'choice', 'sign'])
        radios = [w for w in d.widgets(d.pages[0]) if w['kind'] == 'radio']
        self.assertEqual(len({w['name'] for w in radios}), 1)
        self.assertEqual(len({w['on'] for w in radios}), 2)
        v.set_mode('fields')
        self.drag((210, 310), (230, 330), (260, 340))
        r = d.widgets(d.pages[0])[0]['rect']
        self.assertAlmostEqual(r[0], 250, delta=1)
        self.assertAlmostEqual(r[1], 330, delta=1)
        v.nudge(1, 0)
        self.assertAlmostEqual(d.widgets(d.pages[0])[0]['rect'][0], 251, delta=1)
        self.drag((r[2] + 1, r[3]), (r[2] + 20, r[3] + 5), (r[2] + 41, r[3] + 10))
        self.assertAlmostEqual(d.widgets(d.pages[0])[0]['rect'][2], r[2] + 41, delta=2)
        v.copy_field()
        self.assertEqual(len(d.widgets(d.pages[0])), 7)
        v.delete()
        self.assertEqual(len(d.widgets(d.pages[0])), 6)
        # fill it in
        v.set_mode('select')
        text = d.widgets(d.pages[0])[0]
        self.click(r[0] + 20, r[1] + 8)
        self.type('Northern crew')
        self.assertEqual(d.fields[text['name']], 'Northern crew')
        self.click(210, 360)
        self.type('next week')
        self.assertIn('not entered', self.said[-1])
        self.click(210, 360)
        self.type('2027-02-01')
        self.click(140, 420)
        self.assertEqual(v.missing(), ['Crew'])
        self.app.settings['signatures'] = [{'ink': [[[0, 0], [1, 1]], [[0, 1], [1, 0]]], 'ratio': 3}]
        self.click(250, 540)
        self.assertEqual([m['kind'] for m in self.marks()], ['sign'])
        # entries as a table, out and back
        table = self.path('entries.csv')
        old = filedialog.asksaveasfilename, filedialog.askopenfilename, filedialog.askdirectory
        self.addCleanup(lambda: [setattr(filedialog, n, f) for n, f in zip(('asksaveasfilename', 'askopenfilename', 'askdirectory'), old)])
        filedialog.asksaveasfilename = lambda **k: table
        v.save_entries()
        rows = list(csv.reader(open(table, encoding='utf-8-sig')))
        self.assertEqual(rows[1][rows[0].index(text['name'])], 'Northern crew')
        v.clear_form()
        self.assertEqual(d.value(text), '')
        rows[1][rows[0].index('Crew')] = 'team b'
        rows.append(['x' for _ in rows[0]])
        with open(table, 'w', newline='', encoding='utf-8') as f:
            csv.writer(f).writerows(rows)
        filedialog.askopenfilename = lambda **k: table
        v.load_entries()
        self.assertEqual((d.value(text), d.fields['Crew']), ('Northern crew', 'B'))
        self.assertEqual(v.missing(), [])
        out = self.path('many')
        os.makedirs(out, exist_ok=True)
        filedialog.askdirectory = lambda **k: out
        self.app.reveal = lambda p: None
        v.fill_many()
        made = sorted(os.listdir(out))
        self.assertEqual(len(made), 2)
        got = pypdf.PdfReader(os.path.join(out, made[0])).get_fields()
        self.assertEqual((got[text['name']]['/V'], got['Crew']['/V']), ('Northern crew', 'B'))
        flat = self.path('flat.pdf')
        filedialog.asksaveasfilename = lambda **k: flat
        v.flat_copy()
        self.assertFalse(pypdf.PdfReader(flat).get_fields())
        self.assertIn('Northern crew', self.text(flat))
        self.assertTrue(v.save())
        self.assertEqual(pypdf.PdfReader(path).get_fields()[text['name']]['/V'], 'Northern crew')
        # a field that is in the file can be changed
        v.set_mode('fields')
        r = d.widgets(d.pages[0])[0]['rect']
        self.click(r[0] + 5, r[1] + 5)
        v.field_settings()
        self.assertIn('already uses', self.said[-1])

    def test_new_document_and_recovery(self):
        v = self.v
        v.k.PaperDialog.run = lambda s: (612, 792)
        v.new_document()
        self.assertEqual((self.app.view, v.tab.name), ('doc', 'Untitled.pdf'))
        v.set_mode('newtext')
        self.click(72, 100)
        self.type('Hello there')
        v.field_tool('field_check')
        self.click(100, 200)
        target = self.path('hello.pdf')
        old = filedialog.asksaveasfilename
        self.addCleanup(setattr, filedialog, 'asksaveasfilename', old)
        filedialog.asksaveasfilename = lambda **k: target
        self.assertTrue(v.save())
        self.assertEqual(v.tab.name, 'hello.pdf')
        self.assertIn('Hello there', self.text(target))
        self.assertEqual(len(pypdf.PdfReader(target).get_fields()), 1)
        # unsaved edits, fields and blank pages come back after a crash
        v.field_tool('field_text')
        self.click(100, 300)
        v.change_page(0, {'op': 'line', 'n': self.item('Hello')['n'], 'text': 'Hello again'})
        v.insert_blank()
        v.keep_recovery()
        names = list(v.tab.d.field_names())
        tab = v.tab
        v.tabs.remove(tab)
        v.show(None)
        tab.d.close()
        self.app.open_pdf(target)
        self.assertIn('Bring them back', self.said[-1])
        self.assertEqual((len(v.tab.d.pages), list(v.tab.d.field_names())), (2, names))
        self.assertIn('Hello again', v.page_text(0))
        self.assertEqual(v.page_text(0).count('Hello'), 1)          # the edit saved earlier was not made twice
        v.undo()

    def test_recovery_after_saving_a_new_page_order(self):
        path, v = paper(self.path('order.pdf')), self.v
        self.app.open_pdf(path)
        d = v.tab.d
        d.checkpoint()
        d.reorder({d.pages[3].uid}, 0)
        self.assertTrue(v.save())
        d.checkpoint()
        d.turn({d.pages[0].uid}, 90)
        v.keep_recovery()
        tab = v.tab
        v.tabs.remove(tab)
        v.show(None)
        tab.d.close()
        self.app.open_pdf(path)
        self.assertEqual([v.page_text(i).split()[1] for i in range(4)], ['4', '1', '2', '3'])
        self.assertEqual(v.tab.d.pages[0].turn, 90)
        self.assertTrue(v.save())
        self.assertEqual([self.text(path, i).split()[1] for i in range(4)], ['4', '1', '2', '3'])

    def test_find_blanks(self):
        path, v = self.path('blanks.pdf'), self.v
        test_document.printed_form(path)
        self.app.open_pdf(path)
        v.find_blanks()
        self.assertGreater(len(v.tab.d.widgets(v.tab.d.pages[0])), 2, self.said[-1])
        self.assertEqual(v.mode, 'fields')
        v.undo()
        self.assertEqual(v.tab.d.widgets(v.tab.d.pages[0]), [])


for name in [n for n in dir(Base) if n.startswith('test_') and n not in Forms.__dict__]:
    setattr(Forms, name, None)                          # those run in their own file
del Base                     # or the loader would run those again from here
