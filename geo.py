"""Georeferencing for Glyph Plan.

Reads the georeferencing embedded in a GeoPDF (ISO 32000 "Measure" viewports, as
written by ArcMap, ArcGIS Pro, QGIS, GDAL and Avenza-ready exports) and converts
PDF page coordinates to NAD83 UTM. Pure Python: no PROJ/GDAL needed.

Page coordinates everywhere in this module are PyMuPDF page coordinates
(points, origin top-left, y down).
"""
import math
import re

GRS80_A = 6378137.0
GRS80_RF = 298.257222101


# --------------------------------------------------------------------------
# Projections
# --------------------------------------------------------------------------
class TransverseMercator:
    """Ellipsoidal Transverse Mercator (Krueger series), sub-millimetre in a UTM zone."""
    name = 'Transverse Mercator'

    def __init__(self, lon0, lat0=0.0, k0=0.9996, fe=500000.0, fn=0.0, a=GRS80_A, rf=GRS80_RF):
        self.lon0, self.lat0, self.k0, self.fe, self.fn = lon0, lat0, k0, fe, fn
        f = 1.0 / rf
        n = f / (2.0 - f)
        self.n = n
        self.A = a / (1 + n) * (1 + n * n / 4 + n ** 4 / 64)
        self.alpha = (n / 2 - 2 * n * n / 3 + 5 * n ** 3 / 16,
                      13 * n * n / 48 - 3 * n ** 3 / 5,
                      61 * n ** 3 / 240)
        self.beta = (n / 2 - 2 * n * n / 3 + 37 * n ** 3 / 96,
                     n * n / 48 + n ** 3 / 15,
                     17 * n ** 3 / 480)
        self.delta = (2 * n - 2 * n * n / 3 - 2 * n ** 3,
                      7 * n * n / 3 - 8 * n ** 3 / 5,
                      56 * n ** 3 / 15)
        self.c = 2 * math.sqrt(n) / (1 + n)
        self.xi0 = self._xi_eta(lon0, lat0)[0] if lat0 else 0.0
        self.m0 = self._series_n(self.xi0, 0.0) if lat0 else 0.0

    def _xi_eta(self, lon, lat):
        s = math.sin(math.radians(lat))
        t = math.sinh(math.atanh(s) - self.c * math.atanh(self.c * s))
        dl = math.radians(lon - self.lon0)
        return math.atan2(t, math.cos(dl)), math.atanh(math.sin(dl) / math.sqrt(1 + t * t))

    def _series_n(self, xi, eta):
        return xi + sum(a * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
                        for j, a in enumerate(self.alpha, 1))

    def fwd(self, lon, lat):
        xi, eta = self._xi_eta(lon, lat)
        e = eta + sum(a * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
                      for j, a in enumerate(self.alpha, 1))
        k = self.k0 * self.A
        return self.fe + k * e, self.fn + k * (self._series_n(xi, eta) - self.m0)

    def inv(self, x, y):
        k = self.k0 * self.A
        xi = (y - self.fn) / k + self.m0
        eta = (x - self.fe) / k
        xi_p = xi - sum(b * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
                        for j, b in enumerate(self.beta, 1))
        eta_p = eta - sum(b * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
                          for j, b in enumerate(self.beta, 1))
        chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
        lat = chi + sum(d * math.sin(2 * j * chi) for j, d in enumerate(self.delta, 1))
        lon = math.radians(self.lon0) + math.atan2(math.sinh(eta_p), math.cos(xi_p))
        return math.degrees(lon), math.degrees(lat)


class Albers:
    """Ellipsoidal Albers Equal Area Conic (e.g. BC Albers, EPSG:3005)."""
    name = 'Albers Equal Area'

    def __init__(self, lon0, lat0, sp1, sp2, fe=0.0, fn=0.0, a=GRS80_A, rf=GRS80_RF):
        self.lon0, self.fe, self.fn, self.a = lon0, fe, fn, a
        f = 1.0 / rf
        self.e2 = 2 * f - f * f
        self.e = math.sqrt(self.e2)
        p1, p2, p0 = (math.radians(v) for v in (sp1, sp2, lat0))
        m1, m2 = self._m(p1), self._m(p2)
        q1, q2, q0 = self._q(p1), self._q(p2), self._q(p0)
        self.n = (m1 * m1 - m2 * m2) / (q2 - q1) if abs(sp1 - sp2) > 1e-9 else math.sin(p1)
        self.C = m1 * m1 + self.n * q1
        self.rho0 = a * math.sqrt(self.C - self.n * q0) / self.n

    def _m(self, p):
        return math.cos(p) / math.sqrt(1 - self.e2 * math.sin(p) ** 2)

    def _q(self, p):
        s, e = math.sin(p), self.e
        return (1 - self.e2) * (s / (1 - self.e2 * s * s) - math.log((1 - e * s) / (1 + e * s)) / (2 * e))

    def fwd(self, lon, lat):
        rho = self.a * math.sqrt(self.C - self.n * self._q(math.radians(lat))) / self.n
        th = self.n * math.radians(lon - self.lon0)
        return self.fe + rho * math.sin(th), self.fn + self.rho0 - rho * math.cos(th)

    def inv(self, x, y):
        x -= self.fe
        y = self.rho0 - (y - self.fn)
        sign = 1 if self.n > 0 else -1
        rho = sign * math.hypot(x, y)
        th = math.atan2(sign * x, sign * y)
        q = (self.C - (rho * self.n / self.a) ** 2) / self.n
        e, e2 = self.e, self.e2
        p = math.asin(max(-1.0, min(1.0, q / 2)))
        for _ in range(12):
            s = math.sin(p)
            d = ((1 - e2 * s * s) ** 2 / (2 * math.cos(p))
                 * (q / (1 - e2) - s / (1 - e2 * s * s) + math.log((1 - e * s) / (1 + e * s)) / (2 * e)))
            p += d
            if abs(d) < 1e-13:
                break
        return self.lon0 + math.degrees(th / self.n), math.degrees(p)


class WebMercator:
    name = 'Web Mercator'

    def fwd(self, lon, lat):
        return (GRS80_A * math.radians(lon),
                GRS80_A * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))

    def inv(self, x, y):
        return math.degrees(x / GRS80_A), math.degrees(2 * math.atan(math.exp(y / GRS80_A)) - math.pi / 2)


def utm_zone_for(lon):
    return max(1, min(60, int(math.floor((lon + 180.0) / 6.0)) + 1))


def utm(zone):
    return TransverseMercator(lon0=zone * 6 - 183)


def utm_prj_wkt(zone):
    """Esri-style .prj text for NAD83 UTM (northern hemisphere)."""
    return ('PROJCS["NAD_1983_UTM_Zone_%dN",GEOGCS["GCS_North_American_1983",'
            'DATUM["D_North_American_1983",SPHEROID["GRS_1980",6378137.0,298.257222101]],'
            'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],'
            'PROJECTION["Transverse_Mercator"],PARAMETER["False_Easting",500000.0],'
            'PARAMETER["False_Northing",0.0],PARAMETER["Central_Meridian",%.1f],'
            'PARAMETER["Scale_Factor",0.9996],PARAMETER["Latitude_Of_Origin",0.0],'
            'UNIT["Meter",1.0]]' % (zone, zone * 6 - 183))


def utm_epsg(zone):
    return 26900 + zone


_CSRS_UTM = {3154: 7, 3155: 8, 3156: 9, 3157: 10, 2955: 11, 2956: 12, 2957: 13,
             3158: 14, 3159: 15, 3160: 16, 2958: 17, 2959: 18, 2960: 19, 2961: 20, 2962: 21}


def projection_from_epsg(code):
    if 26901 <= code <= 26923:
        return utm(code - 26900), 'NAD83 UTM zone %dN' % (code - 26900)
    if 32601 <= code <= 32660:
        return utm(code - 32600), 'WGS84 UTM zone %dN' % (code - 32600)
    if code in _CSRS_UTM:
        return utm(_CSRS_UTM[code]), 'NAD83(CSRS) UTM zone %dN' % _CSRS_UTM[code]
    if code in (3005, 3153):
        return Albers(-126.0, 45.0, 50.0, 58.5, 1000000.0, 0.0), 'BC Albers'
    if code in (3857, 900913, 102100, 102113):
        return WebMercator(), 'Web Mercator'
    return None, None


def projection_from_wkt(wkt):
    """Build a projection from WKT1 text. Returns (projection, label) or (None, None)."""
    if not wkt or 'PROJCS' not in wkt.upper():
        return None, None
    name = re.search(r'PROJCS\s*\[\s*"([^"]*)"', wkt, re.I)
    label = name.group(1).replace('_', ' ') if name else 'projected'
    kind = re.search(r'PROJECTION\s*\[\s*"([^"]*)"', wkt, re.I)
    kind = kind.group(1).lower().replace(' ', '_') if kind else ''
    params = {k.lower().replace(' ', '_'): float(v) for k, v in
              re.findall(r'PARAMETER\s*\[\s*"([^"]*)"\s*,\s*([-+0-9.eE]+)', wkt, re.I)}
    sph = re.search(r'SPHEROID\s*\[\s*"[^"]*"\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)', wkt, re.I)
    a, rf = (float(sph.group(1)), float(sph.group(2))) if sph else (GRS80_A, GRS80_RF)
    if rf == 0:
        rf = 1e12  # sphere
    units = re.findall(r'UNIT\s*\[\s*"[^"]*"\s*,\s*([-+0-9.eE]+)', wkt, re.I)
    unit = float(units[-1]) if units else 1.0  # linear unit comes last in PROJCS

    def p(*names, default=0.0):
        for nm in names:
            if nm in params:
                return params[nm]
        return default

    fe, fn = p('false_easting') * unit, p('false_northing') * unit
    lon0 = p('central_meridian', 'longitude_of_center', 'longitude_of_origin')
    lat0 = p('latitude_of_origin', 'latitude_of_center')
    if 'transverse_mercator' in kind or 'gauss_kruger' in kind:
        return TransverseMercator(lon0, lat0, p('scale_factor', default=1.0), fe, fn, a, rf), label
    if 'albers' in kind:
        return Albers(lon0, lat0, p('standard_parallel_1'), p('standard_parallel_2'), fe, fn, a, rf), label
    if 'mercator_auxiliary_sphere' in kind or 'pseudo_mercator' in kind or 'popular_visualisation' in kind:
        return WebMercator(), label
    return None, label


# --------------------------------------------------------------------------
# Affine fitting
# --------------------------------------------------------------------------
def _solve3(m, v):
    m = [row[:] + [v[i]] for i, row in enumerate(m)]
    for i in range(3):
        piv = max(range(i, 3), key=lambda r: abs(m[r][i]))
        if abs(m[piv][i]) < 1e-18:
            raise ValueError('Control points are collinear or too close together.')
        m[i], m[piv] = m[piv], m[i]
        for r in range(3):
            if r != i:
                f = m[r][i] / m[i][i]
                m[r] = [a - f * b for a, b in zip(m[r], m[i])]
    return [m[i][3] / m[i][i] for i in range(3)]


def fit_affine(src, dst):
    """Least-squares affine from src (x, y) to dst (X, Y).

    With exactly two points a similarity (scale + rotation + shift, y axis flipped,
    as on a north-up page) is fitted instead. Returns (a, b, c, d, e, f) where
    X = a*x + b*y + c and Y = d*x + e*y + f.
    """
    if len(src) != len(dst) or len(src) < 2:
        raise ValueError('At least two control points are needed.')
    if len(src) == 2:
        (x1, y1), (x2, y2) = src
        (X1, Y1), (X2, Y2) = dst
        # work with page y flipped so the page is a right-handed frame like the map
        dx, dy = x2 - x1, -(y2 - y1)
        den = dx * dx + dy * dy
        if den < 1e-12:
            raise ValueError('Control points are at the same place.')
        p = ((X2 - X1) * dx + (Y2 - Y1) * dy) / den
        q = ((Y2 - Y1) * dx - (X2 - X1) * dy) / den
        # X = p*x' - q*y' + tx ; Y = q*x' + p*y' + ty  with y' = -y
        a, b = p, q
        d, e = q, -p
        return (a, b, X1 - a * x1 - b * y1, d, e, Y1 - d * x1 - e * y1)
    # centre for numerical stability
    mx = sum(p[0] for p in src) / len(src)
    my = sum(p[1] for p in src) / len(src)
    mX = sum(p[0] for p in dst) / len(dst)
    mY = sum(p[1] for p in dst) / len(dst)
    rows = [(x - mx, y - my, 1.0) for x, y in src]
    ata = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
    out = []
    for k, mean in ((0, mX), (1, mY)):
        atb = [sum(r[i] * (dpt[k] - mean) for r, dpt in zip(rows, dst)) for i in range(3)]
        a, b, c = _solve3(ata, atb)
        out += [a, b, c - a * mx - b * my + mean]
    return tuple(out)


def fit_similarity(src, dst):
    """Least-squares scale + rotation + shift (page y flipped). Needs 2+ points.

    A map frame is a scaled, possibly rotated copy of its projection, so this is
    the right model when the projection is known; it averages out the rounding
    in the stored corner coordinates better than a full affine does.
    """
    n = len(src)
    mx = sum(p[0] for p in src) / n
    my = sum(p[1] for p in src) / n
    mX = sum(p[0] for p in dst) / n
    mY = sum(p[1] for p in dst) / n
    sp = sq = den = 0.0
    for (x, y), (X, Y) in zip(src, dst):
        dx, dy, dX, dY = x - mx, -(y - my), X - mX, Y - mY
        sp += dX * dx + dY * dy
        sq += dY * dx - dX * dy
        den += dx * dx + dy * dy
    if den < 1e-12:
        raise ValueError('Control points are at the same place.')
    p, q = sp / den, sq / den
    a, b, d, e = p, q, q, -p
    return (a, b, mX - a * mx - b * my, d, e, mY - d * mx - e * my)


def apply_affine(t, x, y):
    return t[0] * x + t[1] * y + t[2], t[3] * x + t[4] * y + t[5]


def rms(t, src, dst):
    if not src:
        return 0.0
    tot = 0.0
    for (x, y), (X, Y) in zip(src, dst):
        u, v = apply_affine(t, x, y)
        tot += (u - X) ** 2 + (v - Y) ** 2
    return math.sqrt(tot / len(src))


# --------------------------------------------------------------------------
# Georeference objects
# --------------------------------------------------------------------------
class Georef:
    """Maps page coordinates to the ground for one map frame."""

    def __init__(self, proj, affine, label, bbox=None, source='pdf', exact=True, residual=0.0):
        self.proj = proj          # projection the affine lands in
        self.affine = affine      # page (x, y) -> projected metres
        self.label = label
        self.bbox = bbox          # (x0, y0, x1, y1) in page coords, or None
        self.source = source      # 'pdf' or 'manual'
        self.exact = exact        # False when the PDF projection was not recognised
        self.residual = residual  # RMS misfit of the control points, metres

    def contains(self, x, y):
        if not self.bbox:
            return True
        x0, y0, x1, y1 = self.bbox
        return x0 <= x <= x1 and y0 <= y <= y1

    def area(self):
        if not self.bbox:
            return 0.0
        return abs((self.bbox[2] - self.bbox[0]) * (self.bbox[3] - self.bbox[1]))

    def to_lonlat(self, x, y):
        return self.proj.inv(*apply_affine(self.affine, x, y))

    def from_lonlat(self, lon, lat):
        """Geographic position -> page coordinates (the inverse of to_lonlat)."""
        X, Y = self.proj.fwd(lon, lat)
        a, b, c, d, e, f = self.affine
        det = a * e - b * d
        if abs(det) < 1e-18:
            raise ValueError('degenerate georeference')
        X -= c
        Y -= f
        return (e * X - b * Y) / det, (a * Y - d * X) / det

    def lonlat_box(self, rect=None):
        """(min lon, min lat, max lon, max lat) of the frame, or of `rect` = (x0, y0, x1, y1) on the page."""
        x0, y0, x1, y1 = rect or self.bbox
        pts = [self.to_lonlat(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1),
                                                  ((x0 + x1) / 2, y0), ((x0 + x1) / 2, y1))]
        return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))

    def default_zone(self):
        if self.bbox:
            cx, cy = (self.bbox[0] + self.bbox[2]) / 2, (self.bbox[1] + self.bbox[3]) / 2
        else:
            cx, cy = 0.0, 0.0
        if isinstance(self.proj, TransverseMercator) and _is_utm(self.proj):
            return int(round((self.proj.lon0 + 183) / 6))
        return utm_zone_for(self.to_lonlat(cx, cy)[0])

    def to_utm(self, x, y, zone):
        px, py = apply_affine(self.affine, x, y)
        if isinstance(self.proj, TransverseMercator) and _is_utm(self.proj) \
                and abs(self.proj.lon0 - (zone * 6 - 183)) < 1e-9:
            return px, py
        return utm(zone).fwd(*self.proj.inv(px, py))

    def metres_per_point(self):
        t = self.affine
        return (math.hypot(t[0], t[3]) + math.hypot(t[1], t[4])) / 2


def _is_utm(tm):
    return (abs(tm.k0 - 0.9996) < 1e-9 and abs(tm.fe - 500000) < 1e-6
            and abs(tm.fn) < 1e-6 and abs(tm.lat0) < 1e-12)


def manual_georef(points, zone):
    """points: list of (page_x, page_y, easting, northing) in NAD83 UTM `zone`."""
    src = [(p[0], p[1]) for p in points]
    dst = [(p[2], p[3]) for p in points]
    t = fit_affine(src, dst)
    return Georef(utm(zone), t, 'Manual control points, UTM %dN' % zone, None,
                  source='manual', exact=True, residual=rms(t, src, dst))


# --------------------------------------------------------------------------
# Minimal PDF object parser (enough to walk /VP -> /Measure -> /GCS)
# --------------------------------------------------------------------------
class _Ref(int):
    pass


_TOKEN = re.compile(rb'''
    (?P<ws>[\x00\t\n\x0c\r ]+|%[^\r\n]*)
  | (?P<ref>\d+\s+\d+\s+R\b)
  | (?P<num>[-+]?(?:\d+\.?\d*|\.\d+))
  | (?P<dopen><<) | (?P<dclose>>>)
  | (?P<aopen>\[) | (?P<aclose>\])
  | (?P<hex><[0-9A-Fa-f\s]*>)
  | (?P<name>/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*)
  | (?P<lit>\()
  | (?P<word>[A-Za-z]+)
''', re.X)


def _read_literal(data, pos):
    """pos is just after '('. Returns (bytes, new_pos)."""
    out = bytearray()
    depth = 1
    esc = {ord('n'): 10, ord('r'): 13, ord('t'): 9, ord('b'): 8, ord('f'): 12}
    while pos < len(data):
        ch = data[pos]
        if ch == 0x5C and pos + 1 < len(data):  # backslash
            nx = data[pos + 1]
            if nx in esc:
                out.append(esc[nx]); pos += 2
            elif 48 <= nx <= 55:
                m = re.match(rb'[0-7]{1,3}', data[pos + 1:pos + 4])
                out.append(int(m.group(), 8) & 255); pos += 1 + len(m.group())
            elif nx in (10, 13):
                pos += 2
                if nx == 13 and pos < len(data) and data[pos] == 10:
                    pos += 1
            else:
                out.append(nx); pos += 2
            continue
        if ch == 0x28:
            depth += 1
        elif ch == 0x29:
            depth -= 1
            if depth == 0:
                return bytes(out), pos + 1
        out.append(ch)
        pos += 1
    return bytes(out), pos


def _decode_text(raw):
    if raw.startswith(b'\xfe\xff'):
        return raw[2:].decode('utf-16-be', 'replace')
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('latin-1')


def parse_pdf_object(text):
    data = text.encode('latin-1', 'replace') if isinstance(text, str) else text
    pos = 0

    def value():
        nonlocal pos
        while True:
            m = _TOKEN.match(data, pos)
            if not m:
                raise ValueError('Cannot parse PDF object near byte %d' % pos)
            pos = m.end()
            kind = m.lastgroup
            if kind == 'ws':
                continue
            if kind == 'ref':
                return _Ref(int(m.group().split()[0]))
            if kind == 'num':
                s = m.group()
                return float(s) if b'.' in s else int(s)
            if kind == 'name':
                return '/' + m.group()[1:].decode('latin-1')
            if kind == 'hex':
                h = re.sub(rb'\s', b'', m.group()[1:-1])
                if len(h) % 2:
                    h += b'0'
                return _decode_text(bytes.fromhex(h.decode('ascii')))
            if kind == 'lit':
                raw, pos = _read_literal(data, pos)
                return _decode_text(raw)
            if kind == 'aopen':
                arr = []
                while True:
                    v = value()
                    if v is _END_ARR:
                        return arr
                    arr.append(v)
            if kind == 'dopen':
                d = {}
                while True:
                    k = value()
                    if k is _END_DICT:
                        return d
                    d[k[1:] if isinstance(k, str) and k.startswith('/') else k] = value()
            if kind == 'aclose':
                return _END_ARR
            if kind == 'dclose':
                return _END_DICT
            w = m.group()
            return {b'true': True, b'false': False}.get(w)

    return value()


_END_ARR, _END_DICT = object(), object()


def _resolver(doc):
    def res(v, depth=0):
        while isinstance(v, _Ref) and depth < 20:
            v = parse_pdf_object(doc.xref_object(int(v), compressed=True))
            depth += 1
        return v
    return res


def _name(v):
    return v[1:] if isinstance(v, str) and v.startswith('/') else v


# --------------------------------------------------------------------------
# Reading georeferencing out of a PDF page
# --------------------------------------------------------------------------
def read_page_georefs(doc, page):
    """Return a list of Georef objects, one per georeferenced map frame, largest first."""
    res = _resolver(doc)
    kind, raw = doc.xref_get_key(page.xref, 'VP')
    if kind in ('null', None) or not raw or raw == 'null':
        return []
    try:
        vps = res(parse_pdf_object(raw))
    except Exception:
        return []
    if isinstance(vps, dict):
        vps = [vps]
    mat = page.transformation_matrix  # PDF user space -> page coords
    out = []
    for vp in vps or []:
        try:
            vp = res(vp)
            meas = res(vp.get('Measure'))
            if not isinstance(meas, dict) or _name(res(meas.get('Subtype'))) != 'GEO':
                continue
            bbox = [float(v) for v in res(vp.get('BBox'))]
            gpts = [float(v) for v in res(meas.get('GPTS'))]
            lpts = res(meas.get('LPTS'))
            lpts = [float(v) for v in lpts] if lpts else [0, 0, 0, 1, 1, 1, 1, 0]
            n = min(len(gpts), len(lpts)) // 2
            if n < 3:
                continue
            page_pts, lonlat = [], []
            for i in range(n):
                lx, ly = lpts[2 * i], lpts[2 * i + 1]
                ux = bbox[0] * (1 - lx) + bbox[2] * lx
                uy = bbox[1] * (1 - ly) + bbox[3] * ly
                page_pts.append((ux * mat.a + uy * mat.c + mat.e, ux * mat.b + uy * mat.d + mat.f))
                lonlat.append((gpts[2 * i + 1], gpts[2 * i]))  # GPTS are lat, lon
            corners = [(bx * mat.a + by * mat.c + mat.e, bx * mat.b + by * mat.d + mat.f)
                       for bx, by in ((bbox[0], bbox[1]), (bbox[2], bbox[3]))]
            box = (min(c[0] for c in corners), min(c[1] for c in corners),
                   max(c[0] for c in corners), max(c[1] for c in corners))

            gcs = res(meas.get('GCS')) or {}
            proj = label = None
            epsg = res(gcs.get('EPSG')) if isinstance(gcs, dict) else None
            wkt = res(gcs.get('WKT')) if isinstance(gcs, dict) else None
            if isinstance(wkt, str):
                try:
                    proj, label = projection_from_wkt(wkt)
                except Exception:
                    proj = None
            if proj is None and isinstance(epsg, (int, float)):
                proj, lab2 = projection_from_epsg(int(epsg))
                label = lab2 or label
            exact = proj is not None
            if proj is None:
                zone = utm_zone_for(sum(p[0] for p in lonlat) / n)
                proj = utm(zone)
                label = (label or 'unrecognised projection') + ' (approximated in UTM %dN)' % zone
            dst = [proj.fwd(lo, la) for lo, la in lonlat]
            t = fit_affine(page_pts, dst)
            if exact:
                ts = fit_similarity(page_pts, dst)
                # keep the stricter model unless the frame really is skewed/stretched
                if rms(ts, page_pts, dst) < max(2.0, 4 * rms(t, page_pts, dst)) or \
                        rms(ts, page_pts, dst) < 0.002 * math.hypot(box[2] - box[0], box[3] - box[1]) * abs(ts[0] or 1):
                    t = ts
            out.append(Georef(proj, t, label, box, 'pdf', exact, rms(t, page_pts, dst)))
        except Exception:
            continue
    out.sort(key=lambda g: -g.area())
    return out


def pick_georef(georefs, x, y):
    """The frame that contains the point, else the largest frame."""
    for g in georefs:
        if g.contains(x, y):
            return g
    return georefs[0] if georefs else None


def projection_from_prj(wkt):
    """Projection for a shapefile .prj. Returns (projection or None for plain lon/lat, label).

    Raises ValueError for a projection this module cannot convert.
    """
    if not wkt or not wkt.strip():
        raise ValueError('The shapefile has no .prj file, so its coordinate system is unknown.')
    if 'PROJCS' not in wkt.upper():
        return None, 'geographic (longitude/latitude)'
    proj, label = projection_from_wkt(wkt)
    if proj is None:
        raise ValueError('Coordinate system "%s" is not supported. Re-project the data to NAD83 UTM, '
                         'BC Albers or longitude/latitude first.' % (label or 'unknown'))
    return proj, label
