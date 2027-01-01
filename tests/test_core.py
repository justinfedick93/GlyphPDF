"""Everything that touches a tech's data, without opening a window. Run: python -m unittest discover -s tests"""
import math
import multiprocessing
import os
import shutil
import sqlite3
import tempfile
import unittest
import zipfile

import maps

import checks
import default_list
import export
import geo
import importer
import interchange
import library
import listbuild
import pdfdoc
import pdfsave
import schema as sch
import sourcedb
import starters
import symbols


def layer(name):
    return next(l for l in SCHEMA['layers'] if l['name'] == name)


SCHEMA = sch.default_schema()
PACKAGE = {'format': pdfsave.FORMAT, 'fp': 'abc', 'record': {}, 'library': '{}'}


def many_saves(path, k):
    lib = library.Library.open(path)
    lid = lib.schema['layers'][0]['id']
    for i in range(15):
        lib.put({'id': '%d-%d' % (k, i), 'layer': lid, 'space': 'geo', 'pts': [[k, i]], 'attrs': {}, 'values': {}})
        lib.save()


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def path(self, name):
        return os.path.join(self.dir, name)


class Maps(Folder):
    def test_position(self):
        """Page -> ground is right for every rotation and for a cropped page."""
        for turn in (0, 90, 180, 270):
            for crop in (None, (100, 80, 1100, 700)):
                d = pdfdoc.Doc(maps.geopdf(self.path('m.pdf'), turn, crop))
                ref = geo.read_page_georefs(d, 0)[0]
                x, y = pdfdoc.apply(d.matrix(0), 300, 400)
                e, n = geo.utm(maps.ZONE).fwd(*ref.to_lonlat(x, y))
                want = maps.ground(300, 400)
                self.assertLess(math.hypot(e - want[0], n - want[1]), 0.05, (turn, crop))
                back = ref.from_lonlat(*ref.to_lonlat(x, y))
                self.assertLess(math.hypot(back[0] - x, back[1] - y), 1e-3)
                d.close()

    def test_drawing_and_text(self):
        d = pdfdoc.Doc(maps.geopdf(self.path('m.pdf')))
        whole = d.render(0, 1.0, d.rect(0))
        self.assertEqual(whole.size, (1224, 792))
        self.assertLess(whole.resize((1, 1)).getpixel((0, 0))[0], 255)
        self.assertIn('TEST-01', d.text_in(0, (90, 80, 400, 110)))
        d.close()

    def test_bad_files(self):
        with open(self.path('x.pdf'), 'wb') as f:
            f.write(b'not a pdf')
        with self.assertRaises(ValueError):
            pdfdoc.Doc(self.path('x.pdf'))


class SavePdf(Folder):
    def save(self, turn=0, **kw):
        src = maps.geopdf(self.path('a.pdf'), turn, **kw)
        items = [(layer('Falling Corner'), [[200, 220]], 'FC 1'), (layer('Slope Arrow'), [[300, 300], [314, 300]], '64%')]
        pdfsave.save_copy(src, self.path('b.pdf'), {0: items}, PACKAGE)
        return src, self.path('b.pdf')

    def test_georeferencing_survives(self):
        for turn in (0, 90, 180, 270):
            a, b = self.save(turn)
            with open(a, 'rb') as x, open(b, 'rb') as y:
                original = x.read()
                self.assertEqual(y.read()[:len(original)], original)
            A, B = pdfdoc.Doc(a), pdfdoc.Doc(b)
            (ga,), (gb,) = geo.read_page_georefs(A, 0), geo.read_page_georefs(B, 0)
            self.assertEqual((ga.affine, ga.bbox, ga.label), (gb.affine, gb.bbox, gb.label))
            r, g, bl = B.render(0, 1.0, B.rect(0)).getpixel((200, 220))
            self.assertTrue(g > 200 and bl < 90, (turn, r, g, bl))
            self.assertEqual(pdfsave.embedded(B), PACKAGE)
            self.assertTrue(B.without_ours())
            self.assertEqual(B.render(0, 1.0, B.rect(0)).tobytes(), A.render(0, 1.0, A.rect(0)).tobytes())
            A.close()
            B.close()

    def test_every_symbol_draws(self):
        src = maps.geopdf(self.path('a.pdf'))
        shape = {'point': [[200, 200]], 'slope': [[200, 200], [214, 200]], 'line': [[200, 200], [300, 260], [380, 210]],
                 'polygon': [[200, 200], [300, 200], [280, 300]]}
        done = pdfsave.save_copy(src, self.path('b.pdf'), {0: [(l, shape[l['geometry']], '1') for l in SCHEMA['layers']]}, PACKAGE)
        self.assertEqual(done, {'drawn': len(SCHEMA['layers']), 'failed': 0})

    def test_saving_again_replaces(self):
        _, b = self.save()
        pdfsave.save_copy(b, b, {0: [(layer('Den'), [[500, 500]], '')]}, PACKAGE)
        d = pdfdoc.Doc(b)
        self.assertEqual(sum(map(pdfdoc.is_ours, pdfdoc.content_streams(d.reader.pages[0]))), 2)
        self.assertEqual(len(d.reader.attachments[pdfsave.ATTACHMENT]), 1)
        d.close()

    def test_control_points_become_georeferencing(self):
        src = maps.geopdf(self.path('a.pdf'), 90, georef=False)
        ref = geo.manual_georef([[50, 50, 500000, 5600000], [700, 1100, 501300, 5597900]], 11)
        pdfsave.save_copy(src, self.path('b.pdf'), {0: [(layer('Den'), [[300, 300]], '')]}, PACKAGE, {0: (ref, 11)})
        d = pdfdoc.Doc(self.path('b.pdf'))
        got = geo.utm(11).fwd(*geo.read_page_georefs(d, 0)[0].to_lonlat(400, 500))
        want = geo.utm(11).fwd(*ref.to_lonlat(400, 500))
        self.assertLess(math.hypot(got[0] - want[0], got[1] - want[1]), 0.1)
        d.close()


class Libraries(Folder):
    def test_windows_share_one_library(self):
        p = self.path('L.glyphlib')
        library.Library(p).save()
        ctx = multiprocessing.get_context('spawn')
        jobs = [ctx.Process(target=many_saves, args=(p, k)) for k in range(4)]
        for j in jobs:
            j.start()
        for j in jobs:
            j.join()
        self.assertEqual([j.exitcode for j in jobs], [0] * 4)
        self.assertEqual(len(library.Library.open(p).live()), 60)

    def test_damaged_library_comes_back(self):
        p = self.path('L.glyphlib')
        lib = library.Library(p)
        lid = lib.schema['layers'][0]['id']
        for i in range(3):
            lib.put({'id': str(i), 'layer': lid, 'space': 'geo', 'pts': [[0, i]]})
            lib._last_backup = 0
            lib.save()
        with open(p, 'r+', encoding='utf-8') as f:
            f.truncate(200)
        again = library.Library.open(p)
        self.assertTrue(again.problem)
        self.assertGreaterEqual(len(again.live()), 2)


def features():
    """One of each geometry, in lon/lat."""
    u = geo.utm(maps.ZONE)
    out = []
    for i, (name, pts, attrs) in enumerate((
            ('Slope Arrow', [(403500, 5720500), (403514, 5720486)], {'SLOPE': '64'}),
            ('Falling Corner', [(403600, 5720500)], {'FC_NUM': '12'}),
            ('Classifiable Stream', [(403600, 5720600), (403700, 5720700)], {}),
            ('Block Boundary', [(403000, 5720000), (403200, 5720000), (403200, 5720100)], {}))):
        out.append({'id': str(i), 'layer': layer(name)['id'], 'page': None, 'pts': [list(u.inv(*p)) for p in pts],
                    'attrs': attrs, 'values': {'Block': 'T1'}})
    return out


class Exports(Folder):
    def to_utm(self, page, lon, lat):
        return geo.utm(maps.ZONE).fwd(lon, lat)

    def test_list_from_database_then_export(self):
        src = sourcedb.open_source(maps.database(self.path('Office.gpkg')))
        picks = {c: listbuild.suggest(src, c) for c in src.classes}
        picks['FIELDPOINT']['ask'] = {'Percent_'}
        self.assertEqual(listbuild.block_fields(src), ['Plan_Label'])
        built = listbuild.build(src, picks, 'Plan_Label')
        src.close()
        self.assertEqual(sch.validate(built), [])
        both, _, linked = listbuild.combine(SCHEMA, built)
        self.assertEqual(linked, 2)                     # Slope Arrow and Den are already in the list
        rows = export.export_zip(self.path('x.zip'), 'T1', '', both, features(), self.to_utm, maps.ZONE, {'Block': 'T1'}, 'T1', [])
        self.assertEqual(rows[1], 1)
        with zipfile.ZipFile(self.path('x.zip')) as z:
            name = next(n for n in z.namelist() if n.endswith('.gpkg'))
            self.assertNotIn('Office', ' '.join(z.namelist()))
            for n in z.namelist():
                if n.endswith(('.txt', '.gfl', '.glyphlib')):
                    self.assertNotIn('Office', z.read(n).decode('utf-8'), n)
            self.assertNotIn('Office', ' '.join(rows[0]))
            z.extract(name, self.dir)
        db = sqlite3.connect(self.path(name))
        self.assertEqual(db.execute('select Feature, Percent_, Angle, Plan_Label from FIELDPOINT').fetchall(),
                         [('Slope', '64', 135.0, 'T1')])
        db.close()

    def test_shapefile_and_kmz_come_back(self):
        export.export_zip(self.path('x.zip'), 'T1', '', SCHEMA, features(), self.to_utm, maps.ZONE, {'Block': 'T1'}, 'T1', [])
        with zipfile.ZipFile(self.path('x.zip')) as z:
            self.assertTrue([n for n in z.namelist() if n.endswith('.shp')])
            self.assertIsNone(z.testzip())
        n = interchange.write_kmz(self.path('x.kmz'), 'T1', SCHEMA['layers'], features(), lambda f, l: '')
        self.assertEqual(n, 4)

    def test_spreadsheet(self):
        listbuild.write_template(self.path('t.csv'), SCHEMA)
        back, notes = listbuild.read_template(self.path('t.csv'), SCHEMA)
        self.assertEqual((back['layers'], notes), (SCHEMA['layers'], []))
        listbuild.write_template(self.path('t.csv'))
        self.assertEqual(len(listbuild.read_template(self.path('t.csv'))[0]['layers']), len(listbuild.EXAMPLES))


class Starters(Folder):
    def test_every_list_draws_exports_and_round_trips(self):
        for name in starters.names():
            s = starters.build(name)
            self.assertEqual((s['name'], sch.validate(s), sch.normalise(s)), (name, [], s))
            self.assertEqual([l['id'] for l in s['layers']], [l['id'] for l in starters.build(name)['layers']])
            self.assertEqual(len({l['name'] for l in s['layers']}), len(s['layers']))
            for l in s['layers']:
                self.assertIn(l['style']['kind'], dict(symbols.KINDS[l['geometry']]))
                self.assertGreater(len(symbols.swatch(l, 30, 20, bg='#ffffff').getcolors(1000)), 1, l['name'])

    def test_the_job_is_called_what_the_list_says(self):
        words = {n: sch.job_field(starters.build(n)) for n in starters.names()}
        self.assertEqual(words['Logging Plan'], ('Block name', 'block', True))
        self.assertEqual(words['General Markup'], ('Project name', 'project', False))
        s = starters.build('Site Inspection')
        lyr = next(l for l in s['layers'] if l['name'] == 'Issue')
        feats = [{'id': 'a', 'page': 0, 'layer': lyr['id'], 'pts': [(500000, 5600000)], 'attrs': {'ISSUE_NO': '7'}, 'values': {'Block': 'Main St'}}]
        tables, _ = export.plain_tables(s, feats, lambda page, x, y: (x, y), '')
        self.assertEqual([f['name'] for f in tables[0]['fields']][:3], ['FEATURE', 'SITE', 'ISSUE_NO'])
        self.assertEqual(tables[0]['rows'][0][1]['SITE'], 'Main St')
        feats[0]['values'] = {}
        self.assertIn('No site name', [t for t, _ in checks.review(feats, s['layers'], 'Block', sch.job_field(s))])
        self.assertEqual(checks.review(feats, s['layers'], 'Block', ('Project name', 'project', False)), [])


class ListOrder(unittest.TestCase):
    def setUp(self):
        self.s = starters.build('Logging Plan')
        self.names = lambda s, g: [l['name'] for l in s['layers'] if sch.group_of(l) == g]

    def test_logging_plan(self):
        self.assertEqual(sch.groups(self.s)[-2:], ['Harvest methods', 'Block and reserves'])
        self.assertEqual(self.names(self.s, 'Harvest methods'), ['Mechanical Fall', 'Hand Fall', 'Ground Skidding', 'Skidder Swing', 'Hoe Chuck',
                                                                 'Grapple Yarding', 'Cable Yarding', 'Heli Yarding', 'Partial Cut'])
        self.assertIsNone(sch.refine(self.s))

    def test_an_office_list_is_regrouped_not_rewritten(self):
        old = sch.normalise(default_list.load())
        mine = dict(next(l for l in old['layers'] if l['name'] == 'Rock'), id='mine0001', name='Mine', group='Our own')
        old['layers'].append(mine)
        new = sch.refine(old, add=False)
        strip = lambda s: {l['id']: {k: v for k, v in l.items() if k != 'group'} for l in s['layers']}
        self.assertEqual(strip(new), strip(sch.normalise(old)))
        self.assertEqual((sch.groups(new)[-1], self.names(new, 'Our own')), ('Block and reserves', ['Mine']))

    def test_moving_and_sorting(self):
        ids = {l['name']: l['id'] for l in self.s['layers']}
        up = sch.move(self.s, 'group:Block and reserves', 'group:Field marks')
        self.assertEqual(sch.groups(up)[:2], ['Block and reserves', 'Field marks'])
        self.assertEqual(sch.groups(sch.sink(up)), sch.groups(self.s))
        joined = sch.move(self.s, ids['Swamp'], ids['NCD'], True)
        self.assertEqual(self.names(joined, 'Streams'), ['Classifiable Stream', 'NCD', 'Swamp', 'Reach Break'])
        for how in ('name', 'kind', 'used'):
            s = sch.arrange(self.s, how, {ids['Ridge']: 5})
            self.assertEqual(sorted(l['id'] for l in s['layers']), sorted(ids.values()))
        self.assertEqual(s['layers'][0]['name'], 'Ridge')
        self.assertEqual(sch.groups(sch.arrange(self.s, 'name'))[-1], 'Block and reserves')


class Importing(Folder):
    def plan(self, shapes, rules=None):
        by = importer.best_way(shapes, SCHEMA, rules or {})
        matches = [interchange.match_layer(s, SCHEMA) for s in shapes]
        return [(r, importer.start(r, shapes, SCHEMA, rules or {}, matches)) for r in importer.rows(shapes, by)], matches

    def test_reads_looks_and_tables(self):
        notes = []
        shapes = interchange.read_kml(maps.kml(self.path('a.kml')), notes)
        by = {s['folder']: s for s in shapes}
        self.assertEqual(by['Flagging']['color'], '#ff69b4')
        self.assertEqual(by['Falling Corners']['color'], '#ffe600')
        self.assertEqual((by['Cutblock outline']['color'], by['Cutblock outline']['fill']), ('#55ff00', '#55ff00'))
        self.assertEqual(by['Slopes']['attrs'], {'PCT': '47%', 'Azimuth': '90', 'BLOCK': 'K7'})
        self.assertIn('link', ' '.join(notes))

    def test_guesses_then_builds(self):
        shapes = interchange.read_kml(maps.kml(self.path('a.kml')))
        plan, matches = self.plan(shapes)
        names = {l['id']: l['name'] for l in SCHEMA['layers']}
        to = {r['label']: names.get(s['to'], s['to']) for r, s in plan}
        self.assertEqual(to, {'Falling Corners': 'Falling Corner', 'Slopes': 'Slope Arrow', 'Prop Perm Rds': 'Proposed Permanent Road',
                              'Cutblock outline': 'Block Boundary', 'Flagging': importer.NEW})
        for i, (row, s) in enumerate(plan):
            if row['label'] == 'Slopes':
                self.assertEqual((s['angle'], s['fields']), ('[Azimuth]', {'SLOPE': '[PCT]'}))
            if row['label'] == 'Cutblock outline':
                s['label'] = importer.NAME
        recs, added, notes = importer.build(shapes, plan, SCHEMA, matches, '[BLOCK]')
        self.assertEqual([l['name'] for l in added], ['Flagging'])
        self.assertEqual((added[0]['color'], added[0]['width']), ('#ff69b4', 2.0))
        got = {names.get(r['layer'], 'new'): r for r in recs}
        self.assertEqual(got['Falling Corner']['attrs']['FC_NUM'], '2')
        self.assertEqual(got['Proposed Permanent Road']['attrs']['ROAD_NO'], 'Spur 12')
        self.assertEqual(got['Block Boundary']['attrs'][importer.LABEL], 'K7')
        self.assertEqual((got['Slope Arrow']['attrs']['SLOPE'], got['Slope Arrow']['values']), ('47', {'Block': 'K7'}))
        (x0, y0), (x1, y1) = got['Slope Arrow']['pts']
        self.assertTrue(x1 > x0 and abs(y1 - y0) < 1e-9)                # azimuth 90 points east
        rules = {importer.rule_key(r): importer.rule(r, s, SCHEMA) for r, s in plan}
        self.assertEqual([(s['to'], s['fields'], s['label']) for _, s in self.plan(shapes, rules)[0]],
                         [(s['to'], s['fields'], s['label']) for _, s in plan])

    def test_names_people_type(self):
        for text, geom, want in (('FC', 'point', 'Falling Corner'), ('WTRA', 'polygon', 'Wildlife Tree Reserve'), ('Ex. Rds', 'line', 'Existing Road'),
                                 ('landing', 'point', None), ('Road', 'line', None), ('Notes', 'point', None), ('culverts - existing', 'point', 'Existing Culvert'),
                                 ('Boundary', 'polygon', 'Block Boundary'), ('Proposed Temp Road', 'line', 'Proposed Temporary Road'), ('', 'line', None)):
            got = importer.suggest(text, geom, SCHEMA)
            self.assertEqual(got and got['name'], want, text)

    def test_our_own_kmz_comes_back_whole(self):
        mine = features()
        mine[1]['attrs'] = dict(mine[1]['attrs'], MAP_LABEL='Look here')
        interchange.write_kmz(self.path('x.kmz'), 'T1', SCHEMA['layers'], mine, lambda f, l: '')
        shapes = interchange.read_kml(self.path('x.kmz'))
        plan, matches = self.plan(shapes)
        self.assertEqual({s['to'] for _, s in plan}, {importer.AUTO})
        recs, added, _ = importer.build(shapes, plan, SCHEMA, matches)
        self.assertEqual((sorted(r['layer'] for r in recs), added), (sorted(f['layer'] for f in mine), []))
        self.assertIn('Look here', [r['attrs'].get('MAP_LABEL') for r in recs])

    def test_label_spot_is_inside(self):
        x, y = symbols.inside_point([(0, 0), (30, 0), (30, 30), (20, 30), (20, 10), (10, 10), (10, 30), (0, 30)])
        self.assertTrue(0 < x < 30 and (y < 10 or x < 10 or x > 20), (x, y))


class Checks(unittest.TestCase):
    def test_finds_what_is_missing(self):
        good = features()
        self.assertEqual(checks.review(good, SCHEMA['layers'], 'Block'), [])
        bad = features() + [dict(features()[1], id='9', pts=[[-118, 51]]), dict(features()[2], id='8')]
        bad[0]['attrs'] = {'SLOPE': ''}
        bad[2]['values'] = {}
        a, b, c = bad[3]['pts']
        bad[3]['pts'] = [[0, 0], [1, 1], [1, 0], [0, 1]]
        text = ' / '.join(t for t, _ in checks.review(bad, SCHEMA['layers'], 'Block'))
        for part in ('no percent', 'No block name', 'used 2 times in T1', 'crosses itself', 'drawn twice'):
            self.assertIn(part, text)


if __name__ == '__main__':
    unittest.main()
