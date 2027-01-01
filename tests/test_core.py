"""Everything that touches a tech's data, without opening a window. Run: python -m unittest discover -s tests"""
import io
import math
import multiprocessing
import os
import shutil
import sqlite3
import struct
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


def terrain(percent, downhill, lon, lat, hole=None):
    """A stand-in for the published files: one even slope, defined against UTM north. `hole(c, r)` marks empty cells."""
    utm = geo.utm(11)
    e0, n0 = utm.fwd(lon, lat)
    t = math.radians(downhill)
    col, row = (int((v + o) // lidar.SQUARE) + 1 for v, o in zip(lidar.CANADA.fwd(lon, lat), (2500000, 1000000)))
    left, top = -2500000 + (col - 1) * lidar.SQUARE, -1000000 + row * lidar.SQUARE
    wide = -(-lidar.SQUARE // 512)
    tags = [(256, 4, 1, lidar.SQUARE), (257, 4, 1, lidar.SQUARE), (258, 3, 1, 32), (259, 3, 1, 5), (317, 3, 1, 1),
            (322, 3, 1, 512), (323, 3, 1, 512), (324, 16, wide * wide, 10 ** 6), (325, 4, wide * wide, 10 ** 8),
            (339, 3, 1, 3), (33550, 12, 3, 600), (33922, 12, 6, 700)]
    head = bytearray(8192)
    head[0:24] = b'II+\x00\x08\x00\x00\x00' + struct.pack('<QQ', 16, len(tags))
    for i, tag in enumerate(tags):
        head[24 + 20 * i:44 + 20 * i] = struct.pack('<HHQQ', *tag)
    head[600:624] = struct.pack('<3d', 1, 1, 0)
    head[700:748] = struct.pack('<6d', 0, 0, 0, left, top, 0)
    blobs = {}
    px, py = lidar.CANADA.fwd(lon, lat)
    near = {int(top - py + d) // 512 * wide + int(px - left + e) // 512 for d in (-20, 20) for e in (-20, 20)}

    def blob(i):
        if i not in blobs:
            tc, tr = i % wide * 512, i // wide * 512
            img = Image.new('F', (512, 512), -32767.0)
            x, y = lidar.CANADA.fwd(lon, lat)
            for c in range(max(0, int(x - left) - 20 - tc), min(512, int(x - left) + 20 - tc)):
                for r in range(max(0, int(top - y) - 20 - tr), min(512, int(top - y) + 20 - tr)):
                    e, n = utm.fwd(*lidar.CANADA.inv(left + tc + c + 0.5, top - tr - r - 0.5))
                    if not hole or not hole(e - e0, n - n0):
                        img.putpixel((c, r), 900 - percent / 100 * ((e - e0) * math.sin(t) + (n - n0) * math.cos(t)))
            out = io.BytesIO()
            img.save(out, 'TIFF', compression='tiff_lzw', tiffinfo={278: 512})
            made = Image.open(io.BytesIO(out.getvalue()))
            at, size = made.tag_v2[273][0], made.tag_v2[279][0]
            blobs[i] = out.getvalue()[at:at + size]
        return blobs[i]

    def get(url, start, length):
        if '-1m/' not in url:
            return b''
        if start >= 10 ** 9:
            return blob((start - 10 ** 9) // 10 ** 7)[:length]
        if start >= 10 ** 8:
            first = (start - 10 ** 8) // 4
            return b''.join(struct.pack('<I', len(blob(i)) if i in near else 0) for i in range(first, first + length // 4))
        if start >= 10 ** 6:
            first = (start - 10 ** 6) // 8
            return b''.join(struct.pack('<Q', 10 ** 9 + i * 10 ** 7) for i in range(first, first + length // 8))
        return bytes(head[start:start + length])
    return get


def nothing(url):
    return {'features': []}


def own_terrain(path, epsg, left, top, height, cell=1.0, size=(300, 260), dtype='F', **save):
    """A GeoTIFF like an office would have. `height(x, y)` in its own coordinates."""
    img = Image.new(dtype, size)
    for c in range(size[0]):
        for r in range(size[1]):
            img.putpixel((c, r), height(left + (c + 0.5) * cell, top - (r + 0.5) * cell))
    tags = TiffImagePlugin.ImageFileDirectory_v2()
    tags[33550], tags[33922] = (cell, cell, 0.0), (0.0, 0.0, 0.0, float(left), float(top), 0.0)
    tags[34735] = (1, 1, 0, 2, 1024, 0, 1, 1, 3072, 0, 1, epsg)
    tags.tagtype[34735] = 3
    tags[42113] = '-9999'
    img.save(path, 'TIFF', tiffinfo=tags, **save)


class Lidar(Folder):
    HERE = (-118.385, 51.632)

    def setUp(self):
        super().setUp()
        lidar.forget()

    def test_slope_and_direction(self):
        for percent, down in ((64, 135), (30, 350), (12, 90)):
            lidar.forget()
            got = lidar.slope_at(*self.HERE, get=terrain(percent, down, *self.HERE), ask=nothing)
            self.assertAlmostEqual(got['percent'], percent, delta=0.1)
            self.assertLess(abs((got['downhill'] - down + 180) % 360 - 180), 0.2)
            self.assertAlmostEqual(lidar.slope_along(got, down), -percent, delta=0.1)

    def test_never_guesses_where_there_is_no_data(self):
        cases = [terrain(50, 90, *self.HERE, hole=lambda e, n: True), terrain(50, 90, *self.HERE, hole=lambda e, n: e > -4),
                 terrain(0, 90, *self.HERE), lambda url, start, length: b'']
        for get in cases:                               # empty, half empty, a gap filled in flat, no file at all
            lidar.forget()
            with self.assertRaises(lidar.NoLidar):
                lidar.slope_at(*self.HERE, get=get, ask=nothing)

    def test_own_files_come_first(self):
        none = lambda url, start, length: b''
        for k, (epsg, proj) in enumerate(((26911, geo.utm(11)), (3005, geo.projection_from_epsg(3005)[0]), (2955, geo.utm(11)))):
            for save in ({}, {'compression': 'tiff_lzw'}, {'compression': 'tiff_adobe_deflate'}):
                lidar.forget()
                folder = self.path('t%d%s' % (k, len(str(save))))
                os.makedirs(folder)
                x, y = proj.fwd(*self.HERE)
                left, top = int(x) - 150, int(y) + 130
                own_terrain(os.path.join(folder, 'dem.tif'), epsg, left, top, lambda ex, ny: 900 - 0.4 * (ex - x), **save)
                with open(os.path.join(folder, 'notes.tif'), 'wb') as f:
                    f.write(b'not terrain')
                self.assertEqual([len(lidar.own_files(folder)[0]), lidar.own_files(folder)[1]], [1, 1])
                got = lidar.slope_at(*self.HERE, folder=folder, get=none, ask=nothing)
                self.assertAlmostEqual(got['percent'], 40, delta=0.1)
                east = 90 + (0 if epsg != 3005 else got['downhill'] - 90)       # Albers north is turned a few degrees
                self.assertLess(abs(east - 90), 6)
                self.assertIn('dem.tif', got['source'])


if __name__ == '__main__':
    unittest.main()
