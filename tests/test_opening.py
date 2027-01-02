"""Files dropped on the window, map tabs, recent files, and moving the settings folder."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from PIL import Image

import maps
import test_document
import test_window

import app as program
import opening

Base = test_window.Window


class Folder(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)

    def test_settings_move_once(self):
        with mock.patch.dict(os.environ, LOCALAPPDATA=self.home):
            old = os.path.join(program.before(), 'Glyph')
            os.makedirs(os.path.join(old, 'recovery'))
            open(os.path.join(old, 'settings.json'), 'w').write('{"a": 1}')
            new = program.own_folder()
            self.assertEqual(new, os.path.join(self.home, 'Atlas Endeavour Projects', 'GlyphPDF'))
            self.assertEqual(open(os.path.join(new, 'settings.json')).read(), '{"a": 1}')
            self.assertTrue(os.path.isdir(os.path.join(new, 'recovery')))
            self.assertFalse(os.path.exists(program.before()))
            self.assertEqual(program.own_folder(), new)

    def test_settings_in_use_stay_where_they_are(self):
        with mock.patch.dict(os.environ, LOCALAPPDATA=self.home):
            old = os.path.join(program.before(), 'Glyph')
            os.makedirs(old)
            with mock.patch.object(os, 'rename', side_effect=PermissionError):
                self.assertEqual(program.own_folder(), old)
            self.assertEqual(program.own_folder(), os.path.join(self.home, 'Atlas Endeavour Projects', 'GlyphPDF'))

    def test_a_new_computer(self):
        with mock.patch.dict(os.environ, LOCALAPPDATA=self.home):
            self.assertTrue(program.own_folder().startswith(self.home))
            self.assertEqual(os.listdir(self.home), [])


class Opening(Base):
    def path(self, name):
        return os.path.join(test_window.HOME, name)

    def names(self):
        return [os.path.basename(t['path']) for t in self.app.map_tabs]

    def only_first(self):
        for t in list(self.app.map_tabs):
            self.app.close_map(t['path'])
        self.app.open_map(self.map)
        self.pump()

    def test_dropping_is_on(self):
        self.assertTrue(self.app.can_drop)

    def test_map_tabs(self):
        a = self.app
        self.only_first()
        two = maps.geopdf(self.path('two.pdf'))
        self.draw('Den', (500, 400))
        n = len(a.features)
        a.zoom_by(2)
        where = a.scale, a.ox, a.oy
        a.take_files([two])
        self.pump()
        self.assertEqual((self.names(), os.path.basename(a.pdf_path)), (['map.pdf', 'two.pdf'], 'two.pdf'))
        a.next_map()
        self.pump()
        self.assertEqual(os.path.basename(a.pdf_path), 'map.pdf')
        self.assertEqual(len(a.features), n)                    # drawn before leaving the tab, still there
        self.assertEqual((a.scale, a.ox, a.oy), where)
        a.take_files([two])                                     # once more: its tab, not another one
        self.assertEqual(len(a.map_tabs), 2)
        a.close_map()
        self.pump()
        self.assertEqual((self.names(), os.path.basename(a.pdf_path)), (['map.pdf'], 'map.pdf'))
        a.close_map()
        self.pump()
        self.assertEqual((a.map_tabs, a.doc, a.features), ([], None, []))
        self.assertEqual(a.starts[0][0].winfo_manager(), 'place')
        a.set_mode('select')
        a.fit_page()
        a.undo()
        a.redraw()
        a.save()                                                # nothing falls over without a map
        a.open_map(self.map)
        self.pump()
        self.assertEqual(len(a.features), n)
        self.assertEqual(a.starts[0][0].winfo_manager(), '')

    def test_a_map_that_will_not_open(self):
        a = self.app
        self.only_first()
        bad = maps.geopdf(self.path('bad.pdf'))
        a.open_map(bad)
        a.next_map()
        open(bad, 'w').close()
        a.next_map()
        self.assertEqual(os.path.basename(a.pdf_path), 'map.pdf')
        a.close_map()
        self.assertEqual(os.path.basename(a.pdf_path), 'map.pdf')       # the other one is broken, so this stays
        a.close_map(bad)
        self.assertEqual(self.names(), ['map.pdf'])

    def test_what_is_dropped(self):
        a = self.app
        self.only_first()
        plain = test_document.paper(self.path('plain.pdf'))
        for n in ('a.png', 'b.jpg'):
            Image.new('RGB', (60, 40), 'red').save(self.path(n))
        a.take_files([plain])
        self.assertEqual((a.view, a.docs.tab.name), ('doc', 'plain.pdf'))
        a.take_files([self.path('a.png'), self.path('b.jpg')])
        self.assertEqual((a.docs.tab.name, len(a.docs.tab.d.pages)), ('a.pdf', 2))
        self.assertTrue(a.docs.tab.d.untitled)
        got = []
        with mock.patch.object(a, 'import_kml', got.append), mock.patch.object(a, 'import_shapefile', got.append):
            for n in ('x.kml', 'y.shp', 'y.dbf', 'z.docx'):
                open(self.path(n), 'w').close()
            a.take_files([self.path(n) for n in ('x.kml', 'y.shp', 'y.dbf', 'z.docx')])
        self.assertEqual([os.path.basename(p) for p in got], ['x.kml', 'y.shp'])
        self.assertIn('z.docx', self.said[-1])
        self.assertNotIn('y.dbf', self.said[-1])
        self.assertEqual(a.view, 'map')
        program.messagebox.askyesnocancel = lambda *x, **k: False
        while a.docs.tabs:
            a.docs.close_tab()

    def test_asks_before_closing_several_tabs(self):
        a = self.app
        self.only_first()
        asked, answer = [], [None]

        def run(dlg, focus=None):
            asked.append([w.cget('text') for w in dlg.body.winfo_children()][0])
            dlg.ok() if answer[0] else dlg.cancel()
            return dlg.result
        with mock.patch.object(program.Dialog, 'run', run):
            self.assertTrue(a.close_tabs())                     # one tab: no question
            a.open_document(test_document.paper(self.path('second.pdf')))
            self.assertFalse(a.close_tabs())
            self.assertEqual(asked, ['Close all 2 tabs?'])
            a.close_app()                                       # answered no: still here
            self.assertTrue(self.root.winfo_exists() and a.docs.tabs)
            answer[0] = True
            self.assertTrue(a.close_tabs())
            a.settings['ask_close'] = False
            n = len(asked)
            self.assertTrue(a.close_tabs())
            self.assertEqual(len(asked), n)
            a.settings.pop('ask_close')
            with mock.patch.object(opening, 'installing', lambda: True):
                self.assertTrue(a.close_tabs())
            self.assertEqual(len(asked), n)
        a.docs.close_tab()
        a.set_view('map')

    def test_recent(self):
        a = self.app
        self.only_first()
        gone = test_document.paper(self.path('gone.pdf'))
        a.open_pdf(gone)
        a.docs.close_tab()
        self.assertEqual(os.path.basename(a.recent_files()[0]), 'gone.pdf')
        m = program.tk.Menu(self.root, tearoff=0)
        a.fill_recent(m)
        self.assertIn('gone.pdf', m.entrycget(0, 'label'))
        os.remove(gone)
        with mock.patch.object(opening.messagebox, 'askyesno', lambda *x, **k: True):
            a.open_recent(gone)
        self.assertNotIn(gone, a.recent_files())
        a.forget_recent()
        self.assertEqual(a.recent_files(), [])
        a.set_view('map')


for name in [n for n in dir(Base) if n.startswith('test_') and n not in Opening.__dict__]:
    setattr(Opening, name, None)                        # those run in their own file
del Base
