"""Measuring on the map in the real window, and the units it uses."""
import json
import os
import types
import unittest
import zipfile

import test_window

import app as program
import export
import importer
import measures
import symbols

Base = test_window.Window


class Units(unittest.TestCase):
    def test_words(self):
        self.assertEqual(measures.chosen({}), ('m', 'ha'))
        self.assertEqual(measures.chosen({'units': 'feet'}), ('ft', 'ac'))
        self.assertEqual(measures.chosen({'length_unit': 'nonsense', 'area_unit': 3}), ('m', 'ha'))
        for said, want in ((measures.length(1527.4), '1,527 m'), (measures.length(12.34), '12.3 m'), (measures.length(1527.4, 'km'), '1.53 km'),
                           (measures.length(100, 'ft'), '328 ft'), (measures.area(1.6129), '1.61 ha'), (measures.area(0.0123), '0.012 ha'),
                           (measures.area(1, 'ac'), '2.47 ac'), (measures.area(1, 'm2'), '10,000 m²')):
            self.assertEqual(said, want)
        self.assertEqual([measures.bearing((0, 0), p) for p in ((0, 5), (5, 0), (-5, 0), (5, 5), (-0.001, 9))], ['000°', '090°', '270°', '045°', '000°'])


class Notes(unittest.TestCase):
    def test_this_version_has_release_notes(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, 'CHANGES.md'), encoding='utf-8') as handle:
            part = handle.read().split('## %s\n' % program.VERSION)
        self.assertEqual(len(part), 2, 'CHANGES.md has nothing about %s' % program.VERSION)
        self.assertTrue(part[1].startswith('- '))


class Measure(Base):
    def at(self, p):
        x, y = self.app.p2s(*p)
        return types.SimpleNamespace(x=x, y=y, x_root=0, y_root=0)

    def rule(self, what, *pts):
        a = self.app
        a.start_measure(what)
        for p in pts:
            e = self.at(p)
            a.on_motion(e)
            a.on_press(e)
            a.on_release(e)

    def words(self):
        c = self.app.canvas
        return [c.itemcget(i, 'text') for i in c.find_withtag('draft') if c.type(i) == 'text']

    def metres(self, *pts):
        return export.line_length([self.app.to_utm(0, *p) for p in pts])

    def test_sizes_show_while_measuring(self):
        a = self.app
        p, q, r = (400, 300), (600, 300), (600, 420)
        self.rule('line', p, q)
        a.on_motion(self.at(r))
        words = self.words()
        self.assertIn(measures.length(self.metres(p, q, r)), words)
        self.assertTrue(any(w.startswith('This side ' + measures.length(self.metres(q, r))) and w.endswith('°') for w in words), words)
        a.on_press(self.at(r))
        a.on_double(self.at(r))
        self.assertEqual(len(a.ruled), 3)
        self.assertIn(measures.length(self.metres(p, q, r)), a.ruler_label.cget('text'))
        self.assertTrue(a.ruler_needs[0].winfo_manager())
        a.on_escape()
        self.assertIsNone(a.ruled)
        self.assertEqual((a.mode, self.words()), ('measure', []))
        a.on_escape()
        self.assertEqual((a.mode, a.ruler_bar.winfo_manager()), ('pan', ''))

    def test_sizes_show_while_drawing_a_markup(self):
        a = self.app
        lid = next(l['id'] for l in a.schema['layers'] if l['name'] == 'Block Boundary')
        a.palette.selection_set(lid)
        self.pump()
        for p in ((400, 300), (500, 300)):
            a.on_press(self.at(p))
        a.on_motion(self.at((500, 400)))
        m = a.measure([(400, 300), (500, 300), (500, 400)], True)
        self.assertIn(measures.area(m[1]), self.words())
        self.assertIn('Perimeter ' + measures.length(m[0]), self.words())
        a.on_escape()
        a.set_mode('pan')

    def test_save_shows_its_own_size(self):
        a = self.app
        before = len(a.features)
        self.rule('polygon', (400, 300), (500, 300), (500, 400))
        a.on_enter()
        a.save_measure()
        self.assertEqual(len(a.features), before + 1)
        f = a.selected_feature()
        lyr = a.layer(f['layer'])
        self.assertEqual((lyr['name'], lyr['group'], a.mode), ('Measured Area', 'Measurements', 'select'))
        first = a.label_for(f, lyr)
        self.assertEqual(first, measures.area(a.measure(f['pts'], True)[1]))
        self.assertIsInstance(first, symbols.OwnLabel)
        a.drag_vertex = [f['id'], 2, False]
        e = self.at((500, 500))
        a.on_drag(e)
        a.on_release(e)
        f = a.selected_feature()
        self.assertNotEqual(a.label_for(f, lyr), first)             # it measures itself again
        a.settings['area_unit'] = 'ac'
        self.assertTrue(a.label_for(f, lyr).endswith(' ac'))
        a.settings.pop('area_unit')
        # a second one uses the same type, and both are there when the map is opened again
        types_before = len(a.schema['layers'])
        self.rule('polygon', (700, 300), (760, 300), (760, 360))
        a.on_enter()
        a.save_measure()
        self.assertEqual(len(a.schema['layers']), types_before)
        ids = {x['id'] for x in a.features if x['layer'] == lyr['id']}
        a.save()
        a.open_pdf(self.map)
        self.pump(0.3)
        back = [x for x in a.features if x['id'] in ids]
        self.assertEqual(len(back), 2)
        self.assertTrue(all(a.label_for(x, a.layer(x['layer'])).endswith(' ha') for x in back))
        # and in what is sent
        target = os.path.join(test_window.HOME, 'measured.kmz')
        program.filedialog.asksaveasfilename = lambda **k: target
        program.ReviewDialog.run = lambda dlg, focus=None: (dlg.destroy(), True)[1]
        a.picked = set()
        a.pick_export()
        a.picked = ids
        a.pick_kmz()
        with zipfile.ZipFile(target) as z:
            kml = z.read(next(n for n in z.namelist() if n.endswith('.kml'))).decode('utf-8')
        self.assertIn('<name>%s</name>' % a.label_for(back[0], a.layer(back[0]['layer'])), kml)
        target = os.path.join(test_window.HOME, 'measured.zip')
        a.pick_export()
        a.picked = ids
        a.pick_zip()
        with zipfile.ZipFile(target) as z:
            self.assertTrue(any('MEASURED_AREA' in n for n in z.namelist()), z.namelist())
            self.assertTrue(json.loads(z.read(next(n for n in z.namelist() if n.endswith('.glyphlib')))))
        a.set_mode('pan')

    def test_save_as_a_type_and_show_size(self):
        a = self.app
        self.rule('line', (400, 500), (500, 520))
        a.on_enter()
        road = next(l for l in a.schema['layers'] if l['name'] == 'Existing Road')
        a.keep_measure(road)
        f = a.selected_feature()
        self.assertEqual((f['layer'], a.label_for(f, road)), (road['id'], ''))
        a.toggle_size()
        self.assertEqual(a.label_for(f, road), measures.length(self.metres((400, 500), (500, 520))))
        f['attrs'][importer.LABEL] = 'Spur {size}'
        self.assertTrue(a.label_for(f, road).startswith('Spur ') and a.label_for(f, road).endswith(' m'))
        a.attr_for = None
        a.toggle_size()
        self.assertEqual(a.label_for(a.selected_feature(), road), 'Spur')
        a.undo()
        a.undo()
        a.undo()
        self.assertFalse([x for x in a.features if x['id'] == f['id']])
        a.set_mode('pan')

    def test_preferences(self):
        a = self.app
        seen = []

        def run(dlg, focus=None):
            boxes = [w for f in dlg.body.winfo_children() for w in f.winfo_children() if w.winfo_class() == 'TCombobox']
            seen.append([w.get() for w in boxes])
            boxes[0].set('Feet')
            boxes[1].set('Acres')
            dlg.ok()
            return dlg.result
        old, program.Dialog.run = program.Dialog.run, run
        try:
            a.preferences()
        finally:
            program.Dialog.run = old
        self.assertEqual(seen[0][:2], ['Metres', 'Hectares'])
        self.assertEqual(measures.chosen(a.settings), ('ft', 'ac'))
        self.assertEqual(a.settings['update_url'], '')              # only an address someone changed is kept
        a.built_in_url = lambda: 'https://example.org/latest.json'
        self.assertEqual(a.update_url(), 'https://example.org/latest.json')
        a.settings['update_url'] = a.FIRST_URL                      # as saved by earlier versions
        self.assertEqual(a.update_url(), 'https://example.org/latest.json')
        a.settings['update_url'] = 'https://mine.example/latest.json'
        self.assertEqual(a.update_url(), 'https://mine.example/latest.json')
        a.settings['update_url'] = ''
        del a.built_in_url
        for k in ('length_unit', 'area_unit'):
            a.settings.pop(k)

    def test_no_real_size_without_georeferencing(self):
        a = self.app
        a.set_mode('pan')
        a.page_georefs, old = lambda *k: [], a.page_georefs
        try:
            a.start_measure('line')
        finally:
            a.page_georefs = old
        self.assertEqual(a.mode, 'pan')
        self.assertIn('not georeferenced', self.said[-1])


for name in [n for n in dir(Base) if n.startswith('test_') and n not in Measure.__dict__]:
    setattr(Measure, name, None)                        # those run in their own file
del Base
