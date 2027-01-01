"""Ground slope at a spot, from bare-earth terrain models.

Looked up in this order:
1. the office's own GeoTIFF terrain files, when a folder is chosen in Preferences;
2. the High Resolution Digital Elevation Model Mosaic, Natural Resources Canada, 1 m or 2 m
   (Open Government Licence - Canada);
3. LidarBC, Province of British Columbia, 1 m (Open Government Licence - British Columbia).
Only the few dozen metres around the spot are read. The answer is a suggestion for the tech
to confirm, never a survey, and where there is no data there is no answer.
"""
import io
import json
import math
import os
import struct
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image

import geo

FEDERAL = 'https://canelevation-dem.s3.ca-central-1.amazonaws.com/hrdem-mosaic-%s/%d_%d-mosaic-%s-dtm.tif'
BC_INDEX = ('https://services6.arcgis.com/ubm4tcTYICKBpist/arcgis/rest/services/LiDAR_BC_S3_Public/FeatureServer/%d/query'
            '?geometry=%.6f,%.6f&geometryType=esriGeometryPoint&inSR=4326&outFields=year,projection,s3Url'
            '&returnGeometry=false&f=json')
BC_FILES = 'https://nrs.objectstore.gov.bc.ca/'
RADIUS = 12.5           # metres around the spot: about a 25 m slope shot
CANADA = geo.LambertConic(-95.0, 49.0, 49.0, 77.0)      # EPSG:3979
SQUARE = 500000         # each federal file covers 500 x 500 km
TIMEOUT = 30
ODD = 'That terrain file is in a form GlyphPDF cannot read.'
_cache, _files, _folders = {}, {}, {}


class NoLidar(ValueError):
    pass


def forget():
    for store in (_cache, _files, _folders):
        store.clear()


def fetch(url, start, length):
    """A piece of a published file. b'' when there is no such file."""
    req = urllib.request.Request(url, headers={'User-Agent': 'GlyphPDF', 'Range': 'bytes=%d-%d' % (start, start + length - 1)})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            if resp.status != 206:      # never pull a whole file, they can be many gigabytes
                raise ValueError('The terrain files cannot be read in pieces right now. Try again later.')
            return resp.read(length)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404, 416):
            return b''
        raise ValueError('The terrain service answered with an error (%d). Try again later.' % exc.code)
    except OSError:
        raise ValueError('The terrain service cannot be reached. This needs an internet connection.')


def fetch_json(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'GlyphPDF'}), timeout=TIMEOUT) as resp:
            return json.loads(resp.read(2 * 1024 * 1024).decode('utf-8'))
    except (OSError, ValueError):
        raise ValueError('The LidarBC index cannot be reached. Try again later.')


def read_local(path, start, length):
    try:
        with open(path, 'rb') as handle:
            handle.seek(start)
            return handle.read(length)
    except FileNotFoundError:
        return b''


class Terrain:
    """One elevation GeoTIFF on disk or on the web, read a tile or strip at a time."""
    SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 9: 4, 11: 4, 12: 8, 16: 8}
    CODES = {1: 'B', 3: 'H', 4: 'I', 9: 'i', 11: 'f', 12: 'd', 16: 'Q'}

    def __init__(self, place, get, proj=None):
        self.place, self.get, self.tiles, self.blocks, self.reads = place, get, {}, {}, 0
        head = get(place, 0, 16384)
        self.exists = len(head) >= 16
        if not self.exists:
            return
        self.end = {b'II': '<', b'MM': '>'}.get(head[:2])
        magic = struct.unpack(self.end + 'H', head[2:4])[0] if self.end else 0
        if magic not in (42, 43):
            raise ValueError(ODD)
        self.big = magic == 43
        at = struct.unpack(self.end + ('Q' if self.big else 'I'), head[8:16] if self.big else head[4:8])[0]
        width, count_code = (20, 'Q') if self.big else (12, 'H')
        lead = 8 if self.big else 2
        body = head[at:at + 6000] if at + 6000 < len(head) else get(place, at, 6000)
        n = struct.unpack(self.end + count_code, body[:lead])[0]
        self.tags = {}
        for i in range(min(n, 120)):
            e = body[lead + width * i:lead + width * (i + 1)]
            tag, kind = struct.unpack(self.end + 'HH', e[:4])
            count = struct.unpack(self.end + ('Q' if self.big else 'I'), e[4:12] if self.big else e[4:8])[0]
            self.tags[tag] = (kind, count, e[12:] if self.big else e[8:])
        self.w, self.h = self.value(256), self.value(257)
        self.bits, self.kind = self.value(258), self.value(339, 1)
        self.compression, self.predictor = self.value(259, 1), self.value(317, 1)
        if self.value(277, 1) != 1 or (self.bits, self.kind) not in ((32, 3), (16, 2), (16, 1)):
            raise ValueError(ODD)
        self.strips = 322 not in self.tags
        self.tw = self.w if self.strips else self.value(322)
        self.th = min(self.h, self.value(278, self.h)) if self.strips else self.value(323)
        self.offsets, self.counts = (273, 279) if self.strips else (324, 325)
        scale, tie = self.values(33550), self.values(33922)
        if not scale or not tie or self.offsets not in self.tags:
            raise ValueError(ODD)
        self.cell, self.down = scale[0], scale[1]
        self.left, self.top = tie[3] - tie[0] * scale[0], tie[4] + tie[1] * scale[1]
        try:
            self.empty = float(bytes(self.values(42113) or b'').decode('ascii', 'ignore').strip('\x00 '))
        except ValueError:
            self.empty = None
        keys = self.values(34735) or ()
        keys = {keys[i]: keys[i + 3] for i in range(4, len(keys) - 3, 4) if keys[i + 1] == 0}
        self.metres = 0.3048 if keys.get(4099) in (9002, 9003) else 1.0
        self.proj = proj
        if proj is None:
            try:
                self.proj = geo.projection_from_epsg(int(keys.get(3072, 0)))[0]
            except Exception:
                self.proj = None
            if self.proj is None:
                raise ValueError('The coordinate system of that terrain file is not one GlyphPDF knows.')

    def values(self, tag):
        """All values of a (small) tag."""
        if tag not in self.tags:
            return None
        kind, count, raw = self.tags[tag]
        size = self.SIZES.get(kind, 1) * count
        if size > 200000:
            raise ValueError(ODD)
        if size > len(raw):
            raw = self.get(self.place, struct.unpack(self.end + ('Q' if self.big else 'I'), raw)[0], size)
        if kind in (1, 2, 7):
            return raw[:size]
        return struct.unpack(self.end + '%d%s' % (count, self.CODES[kind]), raw[:size])

    def value(self, tag, default=None):
        if tag not in self.tags:
            if default is None:
                raise ValueError(ODD)
            return default
        return self.values(tag)[0]

    def entry(self, tag, i):
        """Number i of a long table, read in blocks because the tables run to megabytes."""
        kind, count, raw = self.tags[tag]
        size = self.SIZES[kind]
        if size * count <= len(raw):
            part, k = raw, i * size
        else:
            start = struct.unpack(self.end + ('Q' if self.big else 'I'), raw)[0]
            block = i * size // 4096
            if (tag, block) not in self.blocks:
                self.blocks[tag, block] = self.get(self.place, start + block * 4096, min(4096, size * count - block * 4096))
            part, k = self.blocks[tag, block], i * size - block * 4096
        return struct.unpack(self.end + self.CODES[kind], part[k:k + size])[0]

    def tile(self, col, row):
        """Pixels of one tile or strip, or None where nothing was ever surveyed."""
        if (col, row) not in self.tiles:
            i = row * (-(-self.w // self.tw)) + col
            at, size = self.entry(self.offsets, i), self.entry(self.counts, i)
            px = None
            if at and size:
                if size > 64 * 1024 * 1024:
                    raise ValueError(ODD)
                data = self.get(self.place, at, size)
                rows = min(self.th, self.h - row * self.th) if self.strips else self.th
                e = self.end                            # wrap it as a small TIFF of its own, for Pillow to decode
                entries = [(256, self.tw), (257, rows), (258, self.bits), (259, self.compression), (262, 1), (277, 1)]
                entries += [(273, None), (278, rows), (279, len(data))] if self.strips else []
                entries += [(317, self.predictor)]
                entries += [] if self.strips else [(322, self.tw), (323, self.th), (324, None), (325, len(data))]
                entries += [(339, self.kind)]
                body = 8 + 2 + 12 * len(entries) + 4
                head = (b'II' if e == '<' else b'MM') + struct.pack(e + 'HIH', 42, 8, len(entries))
                for tag, value in entries:
                    head += struct.pack(e + 'HHII', tag, 4, 1, body if value is None else value)
                try:
                    img = Image.open(io.BytesIO(head + struct.pack(e + 'I', 0) + data))
                    img.load()
                except Exception:
                    raise ValueError(ODD)
                px = img.load()
            if len(self.tiles) > 80:
                self.tiles.clear()
            self.tiles[col, row] = px
        return self.tiles[col, row]

    def covers(self, lon, lat):
        x, y = self.proj.fwd(lon, lat)
        return self.left <= x < self.left + self.w * self.cell and self.top - self.h * self.down < y <= self.top

    def cells(self, lon, lat, reach):
        """[(lon, lat, elevation)] of every surveyed cell within a square around a spot."""
        x, y = self.proj.fwd(lon, lat)
        out = []
        c0, c1 = int((x - reach - self.left) // self.cell), int((x + reach - self.left) // self.cell)
        r0, r1 = int((self.top - y - reach) // self.down), int((self.top - y + reach) // self.down)
        for r in range(max(0, r0), min(self.h - 1, r1) + 1):
            for c in range(max(0, c0), min(self.w - 1, c1) + 1):
                px = self.tile(c // self.tw, r // self.th)
                if px is None:
                    continue
                z = float(px[c % self.tw, r % self.th])
                if z == z and z != self.empty and -500 < z < 30000:
                    out.append(self.proj.inv(self.left + (c + 0.5) * self.cell, self.top - (r + 0.5) * self.down)
                               + (z * self.metres,))
        return out


def _open(place, get, proj=None):
    if place not in _files:
        if len(_files) > 400:
            _files.clear()
        _files[place] = Terrain(place, get, proj)
    return _files[place]


def own_files(folder):
    """Readable terrain files of a folder, newest list each time it changes: ([Terrain], number that cannot be read)."""
    try:
        names = sorted(n for n in os.listdir(folder) if n.lower().endswith(('.tif', '.tiff')))[:3000]
    except OSError:
        return [], 0
    key = (folder, len(names), names[-1] if names else '')
    if key not in _folders:
        good, bad = [], 0
        for n in names:
            try:
                t = Terrain(os.path.join(folder, n), read_local)
                if t.exists:
                    good.append(t)
                else:
                    bad += 1
            except (ValueError, struct.error, KeyError, IndexError, OSError):
                bad += 1
        _folders.clear()
        _folders[key] = (good, bad)
    return _folders[key]


def sources(lon, lat, folder, get, ask):
    """Terrain that may cover a spot, best first: (terrain, whose it is). Later ones are only looked up when needed."""
    for t in own_files(folder)[0] if folder else []:
        if t.covers(lon, lat):
            yield t, 'your terrain file ' + os.path.basename(t.place)
    x, y = CANADA.fwd(lon, lat)
    col, row = int((x + 2500000) // SQUARE) + 1, int((y + 1000000) // SQUARE) + 1
    for res in ('1m', '2m'):
        t = _open(FEDERAL % (res, col, row, res), get, CANADA)
        if t.exists:
            yield t, 'HRDEM Mosaic, Natural Resources Canada'
    found = []
    for layer in (5, 6):
        for f in ask(BC_INDEX % (layer, lon, lat)).get('features') or []:
            a = f.get('attributes') or {}
            url, zone = str(a.get('s3Url') or ''), str(a.get('projection') or '').lower().replace('utm', '').strip()
            if url.startswith(BC_FILES) and zone.isdigit() and 7 <= int(zone) <= 12:
                found.append((a.get('year') or 0, url, int(zone)))
    for year, url, zone in sorted(found, reverse=True)[:4]:
        t = _open(url, get, geo.utm(zone))
        if t.exists:
            yield t, 'LidarBC %s, Province of British Columbia' % (year or '')


def fit_plane(cells):
    """Least-squares z = a*x + b*y + c. Returns (a, b, typical misfit in metres)."""
    n = len(cells)
    mx, my, mz = (sum(c[i] for c in cells) / n for i in range(3))
    sxx = sxy = syy = sxz = syz = 0.0
    for x, y, z in cells:
        x, y, z = x - mx, y - my, z - mz
        sxx, sxy, syy, sxz, syz = sxx + x * x, sxy + x * y, syy + y * y, sxz + x * z, syz + y * z
    det = sxx * syy - sxy * sxy
    if det < 1e-9:
        raise NoLidar('There is too little lidar here.')
    a, b = (sxz * syy - syz * sxy) / det, (syz * sxx - sxz * sxy) / det
    off = math.sqrt(sum((z - mz - a * (x - mx) - b * (y - my)) ** 2 for x, y, z in cells) / n)
    return a, b, off


def slope_at(lon, lat, folder=None, get=fetch, ask=fetch_json):
    """{'percent', 'downhill' (azimuth, 0 = N), 'rough', 'a', 'b', 'source'} for the ground around one spot.

    a and b are the rise per metre east and north (NAD83 UTM), for slope_along().
    """
    key = (round(lon, 5), round(lat, 5), folder)
    if key in _cache:
        return _cache[key]
    utm = geo.utm(geo.utm_zone_for(lon))
    e0, n0 = utm.fwd(lon, lat)
    why, trouble = None, None
    search = sources(lon, lat, folder, get, ask)
    while True:
        try:
            t, credit = next(search)
            near = []
            for lo, la, z in t.cells(lon, lat, RADIUS * 1.15 + t.cell):     # grids are turned against UTM north
                e, n = utm.fwd(lo, la)
                if math.hypot(e - e0, n - n0) <= RADIUS:
                    near.append((e - e0, n - n0, z))
            if len(near) < 9 or len(near) < 0.6 * math.pi * RADIUS ** 2 / (t.cell * t.down):
                why = why or ('Lidar covers only part of this spot.' if near else None)
                continue
            if max(c[2] for c in near) - min(c[2] for c in near) < 0.01:
                why = 'The terrain here is filled in flat (water or a gap), so there is no slope to suggest.'
                continue
            a, b, rough = fit_plane(near)
            break
        except StopIteration:
            if trouble:
                raise ValueError(trouble)
            raise NoLidar(why or 'There is no public lidar here yet.' + ('' if folder else
                          ' If the office has its own, choose its folder in Preferences.'))
        except NoLidar:
            raise
        except (ValueError, struct.error, KeyError, IndexError) as exc:
            trouble = str(exc) if isinstance(exc, ValueError) else ODD
            if search.gi_frame is None:         # the lookup itself failed, there is nothing further to try
                raise ValueError(trouble)
    out = {'percent': 100 * math.hypot(a, b), 'downhill': math.degrees(math.atan2(-a, -b)) % 360, 'rough': rough,
           'a': a, 'b': b, 'source': credit}
    if len(_cache) > 500:
        _cache.clear()
    _cache[key] = out
    return out


def slope_along(found, azimuth):
    """Percent slope in one direction; negative is downhill."""
    t = math.radians(azimuth)
    return 100 * (found['a'] * math.sin(t) + found['b'] * math.cos(t))
