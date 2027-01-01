"""Ground slope at a spot, from Canada's public lidar terrain model.

Source: High Resolution Digital Elevation Model Mosaic, Natural Resources Canada, bare-earth
terrain at 1 m (Open Government Licence - Canada). Only the few dozen metres around the spot
are fetched. The answer is a suggestion for the tech to confirm, never a survey.
"""
import io
import math
import struct
import urllib.error
import urllib.request

from PIL import Image

import geo

FILES = 'https://canelevation-dem.s3.ca-central-1.amazonaws.com/hrdem-mosaic-%s/%d_%d-mosaic-%s-dtm.tif'
CREDIT = 'Terrain: HRDEM Mosaic, Natural Resources Canada'
RADIUS = 12.5           # metres around the spot: about a 25 m slope shot
CANADA = geo.LambertConic(-95.0, 49.0, 49.0, 77.0)      # EPSG:3979
SQUARE = 500000         # each file covers 500 x 500 km
TIMEOUT = 30
_cache, _heads = {}, {}


class NoLidar(ValueError):
    pass


def fetch(url, start, length):
    """A piece of a published file. b'' when there is no such file."""
    req = urllib.request.Request(url, headers={'User-Agent': 'GlyphPDF', 'Range': 'bytes=%d-%d' % (start, start + length - 1)})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            if resp.status != 206:      # never pull a whole file, they are many gigabytes
                raise ValueError('The terrain files cannot be read in pieces right now. Try again later.')
            return resp.read(length)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404):
            return b''
        raise ValueError('The terrain service answered with an error (%d). Try again later.' % exc.code)
    except OSError:
        raise ValueError('The terrain service cannot be reached. This needs an internet connection.')


class Terrain:
    """One published terrain file (a tiled BigTIFF), read a tile at a time."""

    def __init__(self, url, get):
        self.url, self.get, self.tiles = url, get, {}
        head = get(url, 0, 8192)
        self.exists = bool(head)
        if not self.exists:
            return
        if head[:4] != b'II+\x00':
            raise ValueError('The terrain files have changed format.')
        at = struct.unpack('<Q', head[8:16])[0]
        if at > 8000:
            head, base = get(url, at, 4096), at
        else:
            base = 0
        n = struct.unpack('<Q', head[at - base:at - base + 8])[0]
        tags = {}
        for i in range(min(n, 60)):
            p = at - base + 8 + 20 * i
            tag, kind, count = struct.unpack('<HHQ', head[p:p + 12])
            tags[tag] = (kind, count, head[p + 12:p + 20])

        def one(tag, default=None):
            if tag not in tags:
                return default
            return struct.unpack('<H' if tags[tag][0] == 3 else '<I' if tags[tag][0] == 4 else '<Q',
                                 tags[tag][2][:{3: 2, 4: 4}.get(tags[tag][0], 8)])[0]

        def many(tag):
            p = struct.unpack('<Q', tags[tag][2])[0] - base
            return struct.unpack('<%dd' % tags[tag][1], head[p:p + 8 * tags[tag][1]])
        if one(258) != 32 or one(339) != 3:
            raise ValueError('The terrain files have changed format.')
        self.w, self.h, self.tw, self.th = one(256), one(257), one(322), one(323)
        self.compression, self.predictor = one(259), one(317, 1)
        scale, tie = many(33550), many(33922)
        self.cell, self.left, self.top = scale[0], tie[3] - tie[0] * scale[0], tie[4] + tie[1] * scale[1]
        self.offsets, self.counts = (tags[324], struct.unpack('<Q', tags[324][2])[0]), (tags[325], struct.unpack('<Q', tags[325][2])[0])
        self.empty = -32767.0

    def _entry(self, table, i):
        size = {3: 2, 4: 4, 16: 8}[table[0][0]]
        raw = self.get(self.url, table[1] + i * size, size)
        return int.from_bytes(raw, 'little')

    def tile(self, col, row):
        """Pixels of one tile, or None where nothing was ever surveyed."""
        if (col, row) not in self.tiles:
            i = row * (-(-self.w // self.tw)) + col
            at, size = self._entry(self.offsets, i), self._entry(self.counts, i)
            px = None
            if at and size:
                if size > 8 * 1024 * 1024:
                    raise ValueError('The terrain files have changed format.')
                data = self.get(self.url, at, size)
                entries = [(256, 4, self.tw), (257, 4, self.th), (258, 3, 32), (259, 3, self.compression), (262, 3, 1),
                           (277, 3, 1), (317, 3, self.predictor), (322, 4, self.tw), (323, 4, self.th),
                           (324, 4, 8 + 2 + 12 * 12 + 4), (325, 4, len(data)), (339, 3, 3)]
                head = b'II*\x00' + struct.pack('<IH', 8, 12)       # wrap the tile as a small TIFF of its own
                for tag, kind, value in entries:
                    head += struct.pack('<HHI', tag, kind, 1) + (struct.pack('<HH', value, 0) if kind == 3 else struct.pack('<I', value))
                img = Image.open(io.BytesIO(head + struct.pack('<I', 0) + data))
                img.load()
                px = img.load()
            if len(self.tiles) > 12:
                self.tiles.clear()
            self.tiles[col, row] = px
        return self.tiles[col, row]

    def cells(self, x, y, reach):
        """[(x, y, elevation)] of every surveyed cell within a square around a spot."""
        out = []
        c0, c1 = int((x - reach - self.left) // self.cell), int((x + reach - self.left) // self.cell)
        r0, r1 = int((self.top - y - reach) // self.cell), int((self.top - y + reach) // self.cell)
        for r in range(max(0, r0), min(self.h - 1, r1) + 1):
            for c in range(max(0, c0), min(self.w - 1, c1) + 1):
                px = self.tile(c // self.tw, r // self.th)
                if px is None:
                    continue
                z = float(px[c % self.tw, r % self.th])
                if z == z and -500 < z < 9000:
                    out.append((self.left + (c + 0.5) * self.cell, self.top - (r + 0.5) * self.cell, z))
        return out


def cells_near(x, y, reach, get=fetch):
    """Terrain cells around a spot in EPSG:3979, from the 1 m files or else the 2 m ones: (cells, cell size)."""
    col, row = int((x + 2500000) // SQUARE) + 1, int((y + 1000000) // SQUARE) + 1
    for res in ('1m', '2m'):
        url = FILES % (res, col, row, res)
        if url not in _heads:
            _heads[url] = Terrain(url, get)
        if _heads[url].exists:
            cells = _heads[url].cells(x, y, reach)
            if cells:
                return cells, _heads[url].cell
    return [], 1.0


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


def slope_at(lon, lat, get=fetch):
    """{'percent', 'downhill' (azimuth, 0 = N), 'rough', 'a', 'b'} for the ground around one spot.

    a and b are the rise per metre east and north (NAD83 UTM), for slope_along().
    """
    key = (round(lon, 5), round(lat, 5))
    if key in _cache:
        return _cache[key]
    x, y = CANADA.fwd(lon, lat)
    cells, size = cells_near(x, y, RADIUS * 1.15 + 1, get)
    utm = geo.utm(geo.utm_zone_for(lon))
    e0, n0 = utm.fwd(lon, lat)
    near = []
    for cx, cy, z in cells:             # the grid is turned against UTM north, so go through lon/lat
        e, n = utm.fwd(*CANADA.inv(cx, cy))
        if math.hypot(e - e0, n - n0) <= RADIUS:
            near.append((e - e0, n - n0, z))
    full = math.pi * RADIUS * RADIUS / size ** 2
    if len(near) < full * 0.6:
        raise NoLidar('There is no lidar here yet.' if not near else 'Lidar covers only part of this spot.')
    if max(z for _, _, z in near) - min(z for _, _, z in near) < 0.01:
        raise NoLidar('There is no usable lidar here (water, or a gap filled in flat).')
    a, b, rough = fit_plane(near)
    out = {'percent': 100 * math.hypot(a, b), 'downhill': math.degrees(math.atan2(-a, -b)) % 360, 'rough': rough,
           'a': a, 'b': b}
    if len(_cache) > 500:
        _cache.clear()
    _cache[key] = out
    return out


def slope_along(found, azimuth):
    """Percent slope in one direction; negative is downhill."""
    t = math.radians(azimuth)
    return 100 * (found['a'] * math.sin(t) + found['b'] * math.cos(t))
