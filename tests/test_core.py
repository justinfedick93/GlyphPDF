"""Everything that touches a tech's data, without opening a window. Run: python -m unittest discover -s tests"""
import io
import math
import multiprocessing
import os
import shutil
import sqlite3
import tempfile
import unittest
import zipfile

import maps
from PIL import Image, TiffImagePlugin

import checks
import export
import geo
import interchange
import library
import lidar
import listbuild
import pdfdoc
import pdfsave
import schema as sch
import sourcedb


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


def tilted(percent, downhill, lon, lat):
    """A stand-in terrain service: one even slope, defined against UTM north."""
    utm = geo.utm(11)
    e0, n0 = utm.fwd(lon, lat)
    t = math.radians(downhill)

    def get(url):
        box = url.split('BOUNDINGBOX=')[1].split('&')[0].replace('%2C', ',').split(',')
        x0, y0, x1, y1 = (int(v) for v in box[:4])
        img = Image.new('F', (x1 - x0, y1 - y0))
        for r in range(img.height):
            for c in range(img.width):
                e, n = utm.fwd(*lidar.CANADA.inv(x0 + c + 0.5, y1 - r - 0.5))
                img.putpixel((c, r), 900 - percent / 100 * ((e - e0) * math.sin(t) + (n - n0) * math.cos(t)))
        tags = TiffImagePlugin.ImageFileDirectory_v2()
        tags[33550], tags[33922], tags[42113] = (1.0, 1.0, 0.0), (0.0, 0.0, 0.0, float(x0), float(y1), 0.0), '-32767'
        out = io.BytesIO()
        img.save(out, 'TIFF', tiffinfo=tags)
        return b'--wcs\r\n\r\n' + out.getvalue() + b'\r\n--wcs--'
    return get


class Lidar(unittest.TestCase):
    def test_slope_and_direction(self):
        for percent, down in ((64, 135), (30, 350), (12, 90)):
            lidar._cache.clear()
            got = lidar.slope_at(-118.385, 51.632, tilted(percent, down, -118.385, 51.632))
            self.assertAlmostEqual(got['percent'], percent, delta=0.1)
            self.assertLess(abs((got['downhill'] - down + 180) % 360 - 180), 0.2)
            self.assertAlmostEqual(lidar.slope_along(got, down), -percent, delta=0.1)


if __name__ == '__main__':
    unittest.main()
