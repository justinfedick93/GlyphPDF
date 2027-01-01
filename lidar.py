"""Ground slope at a spot, from Canada's public lidar terrain model.

Source: High Resolution Digital Elevation Model Mosaic, Natural Resources Canada, bare-earth
terrain at 1 m (Open Government Licence - Canada). Only the few dozen metres around the spot
are fetched. The answer is a suggestion for the tech to confirm, never a survey.
"""
import io
import math
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image

import geo

SERVICE = 'https://datacube.services.geo.ca/ows/elevation'
CREDIT = 'Terrain: HRDEM Mosaic, Natural Resources Canada'
RADIUS = 12.5           # metres around the spot: about a 25 m slope shot
CANADA = geo.LambertConic(-95.0, 49.0, 49.0, 77.0)      # EPSG:3979
TIMEOUT = 30
_cache = {}


class NoLidar(ValueError):
    pass


def request_url(x, y, reach):
    x0, y0, x1, y1 = (math.floor(x - reach), math.floor(y - reach), math.ceil(x + reach), math.ceil(y + reach))
    crs = 'urn:ogc:def:crs:EPSG::3979'
    return SERVICE + '?' + urllib.parse.urlencode({
        'SERVICE': 'WCS', 'VERSION': '1.1.1', 'REQUEST': 'GetCoverage', 'FORMAT': 'image/geotiff', 'IDENTIFIER': 'dtm',
        'BOUNDINGBOX': '%d,%d,%d,%d,%s' % (x0, y0, x1, y1, crs), 'GRIDBASECRS': crs, 'GRIDCS': 'urn:ogc:def:cs:OGC:0.0:Grid2dSquareCS',
        'GRIDTYPE': 'urn:ogc:def:method:WCS:1.1:2dSimpleGrid', 'GRIDORIGIN': '%d,%d' % (x0, y1), 'GRIDOFFSETS': '1,-1'})


def fetch(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'GlyphPDF'})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.read(20 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        raise ValueError('The terrain service answered with an error (%d). Try again later.' % exc.code)
    except OSError:
        raise ValueError('The terrain service cannot be reached. This needs an internet connection.')


def read_grid(body):
    """Cells of the GeoTIFF in a WCS answer: [(x, y, elevation)] in EPSG:3979, empty cells left out."""
    at = min((i for i in (body.find(b'II*\x00'), body.find(b'MM\x00*')) if i >= 0), default=-1)
    if at < 0:
        raise ValueError('The terrain service sent something unexpected. Try again later.')
    img = Image.open(io.BytesIO(body[at:]))
    scale, tie = img.tag_v2.get(33550), img.tag_v2.get(33922)
    if not scale or not tie:
        raise ValueError('The terrain answer has no position.')
    w, h = img.size
    if w * h > 250000:
        raise ValueError('The terrain answer is larger than asked for.')
    try:
        empty = float(str(img.tag_v2.get(42113, '-32767')).strip('\x00 '))
    except ValueError:
        empty = -32767.0
    px = img.load()
    out = []
    for r in range(h):
        for c in range(w):
            z = float(px[c, r])
            if z == z and z != empty and -500 < z < 9000:
                out.append((tie[3] + (c + 0.5 - tie[0]) * scale[0], tie[4] - (r + 0.5 - tie[1]) * scale[1], z))
    return out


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
    cells = read_grid(get(request_url(x, y, RADIUS * 1.15 + 1)))
    utm = geo.utm(geo.utm_zone_for(lon))
    e0, n0 = utm.fwd(lon, lat)
    near = []
    for cx, cy, z in cells:             # the grid is turned against UTM north, so go through lon/lat
        e, n = utm.fwd(*CANADA.inv(cx, cy))
        if math.hypot(e - e0, n - n0) <= RADIUS:
            near.append((e - e0, n - n0, z))
    full = math.pi * RADIUS * RADIUS
    if len(near) < full * 0.6:
        raise NoLidar('There is no lidar here yet.' if not near else 'Lidar covers only part of this spot.')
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
