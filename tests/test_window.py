"""Drive the real window: draw, fill in, check, save a PDF, walk through the tour."""
import json
import os
import shutil
import tempfile
import time
import tkinter as tk
import types
import unittest
import zipfile

import maps

HOME = tempfile.mkdtemp()
for key in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):
    os.environ[key] = HOME

import app as program
import pdfdoc
import pdfsave
import tour


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        program.resolve_fonts(cls.root)
        cls.root.geometry('1400x850+0+0')
        cls.said = []
        for name, answer in (('showinfo', None), ('showwarning', None), ('showerror', None), ('askyesno', False)):
            setattr(program.messagebox, name, lambda t, m, _a=answer, **k: (cls.said.append(m), _a)[1])
        program.Glyph.auto_check = lambda self, launching=False: None      # no network from these tests
        cls.app = program.Glyph(cls.root)
        cls.map = maps.geopdf(os.path.join(HOME, 'map.pdf'))
        cls.app.ask_block = lambda: None
        cls.app.open_pdf(cls.map)
        cls.app.set_map_values({'Block': 'T1'})
        cls.pump(0.5)

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()
        shutil.rmtree(HOME, True)

    @classmethod
    def pump(cls, seconds=0.05):
        end = time.time() + seconds
        while True:
            cls.root.update()
            if time.time() > end:
                return
            time.sleep(0.01)

    def draw(self, name, *pts):
        a = self.app
        lid = next(l['id'] for l in a.schema['layers'] if l['name'] == name)
        a.palette.selection_set(lid)
        self.pump()
        for p in pts:
            x, y = a.p2s(*p)
            e = types.SimpleNamespace(x=x, y=y)
            a.on_motion(e)
            a.on_press(e)
            a.on_release(e)
        self.pump()
        return a.features[-1]

    def test_1_draw_and_fill_in(self):
        f = self.draw('Slope Arrow', (400, 300), (420, 300))
        self.assertEqual(f['attrs']['SLOPE'], '')
        self.app.attr_vars['SLOPE'].set('47')
        self.app.apply_attr_pane()
        f = next(x for x in self.app.features if x['id'] == f['id'])
        self.assertEqual(f['attrs']['SLOPE'], '47')
        self.app.undo()
        self.assertEqual(next(x for x in self.app.features if x['id'] == f['id'])['attrs']['SLOPE'], '')

    def test_2_check_then_save_pdf(self):
        self.draw('Falling Corner', (500, 300))
        self.draw('Den', (520, 340))
        asked = []
        program.ReviewDialog.run = lambda dlg, focus=None: (asked.append([t for t, _ in dlg.found]), dlg.destroy(), True)[2]
        target = os.path.join(HOME, 'marked.pdf')
        program.filedialog.asksaveasfilename = lambda **k: target
        self.app.save_pdf()
        self.assertTrue(asked and any('no percent' in t for t in asked[0]), asked)
        d = pdfdoc.Doc(target)
        self.assertEqual(pdfsave.embedded(d)['fp'], self.app.fp)
        self.assertEqual(len(d.viewports(0)), 1)
        d.close()
        before = len(self.app.features)
        self.app.open_pdf(target)
        self.pump(0.3)
        self.assertEqual(len(self.app.features), before)
        self.app.save_pdf()                                            # over the copy that is open
        self.assertFalse([m for m in self.said if 'could not' in m.lower()], self.said)

    def test_3_this_map_only(self):
        rec = dict(self.app.lib.live()[0], id='elsewhere', doc='another')
        self.app.flush_view()
        self.app.lib.put(rec)
        self.app.load_view()
        n = len(self.app.features)
        self.app.toggle_this_map()
        self.assertEqual(len(self.app.features), n - 1)
        self.app.toggle_this_map()
        self.assertEqual(len(self.app.features), n)

    def drag(self, a, b):
        at = [types.SimpleNamespace(x=x, y=y) for x, y in (self.app.p2s(*a), self.app.p2s(*b))]
        self.app.on_press(at[0])
        self.app.on_drag(at[1])
        self.app.on_release(at[1])
        self.pump()

    def test_6_select_export(self):
        a = self.app
        one, two = self.draw('Den', (700, 500)), self.draw('Den', (740, 500))
        self.draw('Falling Corner', (900, 600))
        a.pick_export()
        self.assertEqual(a.mode, 'pick')
        self.drag((690, 490), (750, 510))
        self.assertEqual(a.picked, {one['id'], two['id']})
        self.drag((740, 500), (740, 500))                              # a click takes it out again
        self.assertEqual(a.picked, {one['id']})
        where = [list(p) for p in one['pts']]
        target = os.path.join(HOME, 'picked.zip')
        program.filedialog.asksaveasfilename = lambda **k: target
        program.ReviewDialog.run = lambda dlg, focus=None: (dlg.destroy(), True)[1]
        a.pick_zip()
        with zipfile.ZipFile(target) as z:
            sent = json.loads(json.loads(z.read(next(n for n in z.namelist() if n.endswith('.glyphlib'))))['payload'])
        self.assertEqual(set(sent['features']), {one['id']})
        target = os.path.join(HOME, 'picked.kmz')
        a.pick_kmz()
        self.assertTrue(os.path.exists(target))
        self.assertEqual([list(p) for p in next(f for f in a.features if f['id'] == one['id'])['pts']], where)
        a.on_escape()
        self.assertEqual((a.mode, a.picked), ('pan', set()))

    def test_7_import_and_change_many(self):
        a = self.app
        path = maps.kml(os.path.join(HOME, 'recce.kml'))
        program.filedialog.askopenfilename = lambda **k: path
        seen = []

        def answer(dlg, focus=None):
            dlg.update()
            row = next(i for i, (r, _) in enumerate(dlg.rows) if r['label'] == 'Cutblock outline')
            dlg.tree.selection_set(str(row))
            dlg.update()
            dlg.rows[row][1] = program.importer.choose(dlg.rows[row][0], next(
                l['id'] for l in a.schema['layers'] if l['name'] == 'Block Boundary'), dlg.shapes, a.schema)
            seen.append(len(dlg.rows))
            dlg.ok()
            return dlg.result
        program.ImportDialog.run = answer
        n = len(a.features)
        a.import_kml()
        self.assertEqual((seen, len(a.features) - n), ([5], 6), self.said[-1])
        a.import_kml()                                                  # the same file again adds nothing
        self.assertEqual(len(a.features) - n, 6, self.said[-1])
        a.pick_export()
        tape = next(f for f in a.features if a.layer(f['layer'])['name'] == 'Flagging')
        a.picked = {tape['id']}
        a.pick_same()
        trail = next(l for l in a.schema['layers'] if l['name'] == 'Existing Trail')
        program.ChangeDialog.run = lambda dlg, focus=None: (dlg.to.set('Existing Trail'), dlg.fill(), dlg.text.set('Tape'), dlg.ok(), dlg.result)[-1]
        a.pick_change()
        tape = next(f for f in a.features if f['id'] == tape['id'])
        self.assertEqual((tape['layer'], a.label_for(tape, trail)), (trail['id'], 'Tape'))
        a.undo()
        self.assertNotEqual(next(f for f in a.features if f['id'] == tape['id'])['layer'], trail['id'])
        a.set_mode('pan')

    def test_8_switch_lists(self):
        a = self.app
        before, drawn = a.schema, {f['id'] for f in a.features}
        names = {l['name'] for l in before['layers']}
        custom = dict(before, name='Our office')
        a.schema = custom
        a.use_list(program.starters.build('Field Survey'))
        self.assertEqual((a.schema['name'], a.job[0]), ('Field Survey', 'Survey name'))
        self.assertEqual({f['id'] for f in a.features}, drawn)                      # nothing drawn is lost
        self.assertIn('Wetland', {l['name'] for l in a.schema['layers']})
        self.assertIn('Survey', a.block_label.cget('text'))
        self.assertIn('Our office', a.own_lists())                                  # and the old list was set aside
        a.use_list_file(a.own_lists()['Our office'])
        self.assertEqual({l['name'] for l in a.schema['layers']}, names)
        self.assertEqual({f['id'] for f in a.features}, drawn)

    def test_4_walkthrough(self):
        a = self.app
        a.start_tour()
        for _ in range(len(tour.STEPS) - 1):
            self.pump()
            name = tour.STEPS[a.tour.at][1]
            if name:
                self.assertIsNotNone(a.tour.target(name), name)
                self.assertTrue(a.tour.edges[0].winfo_ismapped(), name)
            card = a.tour.card
            self.pump(0.5)
            self.assertIs(a.tour.card, card)                    # it stays put: a button must not vanish between press and release
            self.assertTrue(card.winfo_ismapped())
            button = [w for w in card.winfo_children()[-1].winfo_children() if w.winfo_class() in ('Button', 'Label') and w.cget('text') == 'Next'][0]
            button.event_generate('<Enter>')
            button.event_generate('<ButtonPress-1>', x=5, y=5)
            self.pump(0.3)
            button.event_generate('<ButtonRelease-1>', x=5, y=5)
            self.pump()
            self.assertIsNot(a.tour.card, card)
        a.tour.finish()
        self.assertIsNone(a.tour)
        self.assertTrue(a.settings['tour_done'])

    def test_4b_tour_keeps_out_of_the_way(self):
        a = self.app
        a.start_tour()
        a.tour.go(1)
        a.show_tab('Share')
        self.pump(0.5)
        self.assertEqual(a.tab, 'Share')                        # looking elsewhere is allowed
        self.assertFalse(a.tour.edges[0].winfo_ismapped())
        self.assertTrue(a.tour.card.winfo_ismapped())
        a.set_view('doc')
        self.pump(0.5)
        self.assertEqual(a.tab, a.view_last['doc'] if a.view != 'doc' else a.tab)
        self.assertFalse(a.tour.card.winfo_ismapped())
        a.set_view('map')
        a.show_tab('Map')
        self.pump(0.5)
        self.assertTrue(a.tour.card.winfo_ismapped() and a.tour.edges[0].winfo_ismapped())
        a.tour.finish()
        self.pump(0.3)

    def test_5_dialogs_open(self):
        shown = []
        program.Dialog.run = lambda dlg, focus=None: (dlg.update_idletasks(), shown.append(dlg.title()), dlg.cancel())[2]
        self.app.preferences()
        self.app.show_about()
        self.app.show_licences()
        self.app.edit_feature_list()
        self.app.project_settings()
        self.assertEqual(len(shown), 5, shown)


if __name__ == '__main__':
    unittest.main()
