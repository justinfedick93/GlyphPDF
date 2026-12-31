"""Bringing shapes in and out: KML/KMZ and shapefile import, KMZ export.

Everything here works in longitude/latitude, which is what the library stores.
"""
import io
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import shapefile  # pyshp

import geo

IMPORT_GROUP = 'Imported'


def _strip(tag):
    return tag.split('}')[-1]


# --------------------------------------------------------------------- KML
def _coords(text):
    out = []
    for chunk in (text or '').split():
        parts = chunk.split(',')
        if len(parts) >= 2:
            try:
                out.append([float(parts[0]), float(parts[1])])
            except ValueError:
                pass
    return out


def read_kml(path):
    """Shapes from a .kml or .kmz: list of {geometry, pts (lon/lat), name, folder, attrs}."""
    if path.lower().endswith('.kmz'):
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith('.kml')]
            if not names:
                raise ValueError('The KMZ contains no KML document.')
            main = 'doc.kml' if 'doc.kml' in names else names[0]
            data = zf.read(main)
    else:
        with open(path, 'rb') as handle:
            data = handle.read()
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError('The KML could not be read (%s).' % exc)
    shapes = []

    def walk(node, folder):
        for child in node:
            tag = _strip(child.tag)
            if tag in ('Document', 'Folder'):
                name = next((c.text for c in child if _strip(c.tag) == 'name' and c.text), folder)
                walk(child, name if tag == 'Folder' else folder)
            elif tag == 'Placemark':
                name = next((c.text for c in child if _strip(c.tag) == 'name' and c.text), '') or ''
                attrs = {}
                for d in child.iter():
                    if _strip(d.tag) in ('Data', 'SimpleData') and d.get('name'):
                        val = d.text if _strip(d.tag) == 'SimpleData' else next(
                            (v.text for v in d if _strip(v.tag) == 'value'), '')
                        attrs[d.get('name')] = (val or '').strip()
                for g in child.iter():
                    gt = _strip(g.tag)
                    if gt == 'Point':
                        pts = _coords(next((c.text for c in g if _strip(c.tag) == 'coordinates'), ''))
                        if pts:
                            shapes.append({'geometry': 'point', 'pts': pts[:1], 'name': name.strip(),
                                           'folder': folder, 'attrs': attrs})
                    elif gt == 'LineString':
                        pts = _coords(next((c.text for c in g if _strip(c.tag) == 'coordinates'), ''))
                        if len(pts) >= 2:
                            shapes.append({'geometry': 'line', 'pts': pts, 'name': name.strip(),
                                           'folder': folder, 'attrs': attrs})
                    elif gt == 'Polygon':
                        outer = next((o for o in g if _strip(o.tag) == 'outerBoundaryIs'), None)
                        text = next((c.text for c in outer.iter() if _strip(c.tag) == 'coordinates'), '') \
                            if outer is not None else ''
                        pts = _coords(text)
                        if len(pts) >= 4 and pts[0] == pts[-1]:
                            pts = pts[:-1]
                        if len(pts) >= 3:
                            shapes.append({'geometry': 'polygon', 'pts': pts, 'name': name.strip(),
                                           'folder': folder, 'attrs': attrs})
    walk(root if _strip(root.tag) != 'kml' else root, '')
    return shapes


def _kml_color(hex_color, alpha=255):
    c = hex_color.lstrip('#')
    return '%02x%s%s%s' % (alpha, c[4:6], c[2:4], c[0:2])      # KML is aabbggrr


def write_kmz(path, title, layers, features, label_for):
    """features: [{layer, pts (lon/lat), attrs, values}]. One folder per feature type."""
    by_layer = {}
    for f in features:
        by_layer.setdefault(f['layer'], []).append(f)
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2">',
           '<Document>', '<name>%s</name>' % escape(title)]
    for lyr in layers:
        if lyr['id'] not in by_layer:
            continue
        width = max(1.5, lyr['width'] * 2)
        out.append('<Style id="s%s"><LineStyle><color>%s</color><width>%.1f</width></LineStyle>'
                   '<PolyStyle><color>%s</color></PolyStyle>'
                   '<IconStyle><color>%s</color><scale>0.8</scale><Icon><href>'
                   'http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>'
                   '</Style>' % (lyr['id'], _kml_color(lyr['color']), width, _kml_color(lyr['color'], 70),
                                 _kml_color(lyr['color'])))
    count = 0
    for lyr in layers:
        feats = by_layer.get(lyr['id'])
        if not feats:
            continue
        out.append('<Folder><name>%s</name>' % escape(lyr['name']))
        for f in feats:
            pts = f['pts']
            geom = lyr['geometry']
            if geom == 'slope':
                if len(pts) < 2:
                    continue
                body = '<LineString><coordinates>%s</coordinates></LineString>' % ' '.join(
                    '%.8f,%.8f,0' % (p[0], p[1]) for p in pts[:2])
            elif geom == 'point':
                body = '<Point><coordinates>%.8f,%.8f,0</coordinates></Point>' % (pts[0][0], pts[0][1])
            elif geom == 'line':
                if len(pts) < 2:
                    continue
                body = '<LineString><tessellate>1</tessellate><coordinates>%s</coordinates></LineString>' % ' '.join(
                    '%.8f,%.8f,0' % (p[0], p[1]) for p in pts)
            else:
                if len(pts) < 3:
                    continue
                ring = pts + [pts[0]]
                body = ('<Polygon><tessellate>1</tessellate><outerBoundaryIs><LinearRing><coordinates>%s'
                        '</coordinates></LinearRing></outerBoundaryIs></Polygon>') % ' '.join(
                    '%.8f,%.8f,0' % (p[0], p[1]) for p in ring)
            name = label_for(f, lyr) or lyr['name']
            data = dict(f.get('values') or {})
            data.update({k: v for k, v in (f.get('attrs') or {}).items() if v != ''})
            ext = ''.join('<Data name="%s"><value>%s</value></Data>' % (escape(str(k)), escape(str(v)))
                          for k, v in data.items())
            out.append('<Placemark><name>%s</name><styleUrl>#s%s</styleUrl><ExtendedData>'
                       '<Data name="FEATURE"><value>%s</value></Data>%s</ExtendedData>%s</Placemark>'
                       % (escape(name), lyr['id'], escape(lyr['name']), ext, body))
            count += 1
        out.append('</Folder>')
    out += ['</Document>', '</kml>']
    part = path + '.part'
    with zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('doc.kml', '\n'.join(out))
    os.replace(part, path)
    return count


# --------------------------------------------------------------- shapefile
def read_shapefile(path):
    """Shapes from a shapefile: list of {geometry, pts (lon/lat), name, folder, attrs}, plus notes."""
    base = os.path.splitext(path)[0]
    prj = ''
    for ext in ('.prj', '.PRJ'):
        if os.path.exists(base + ext):
            with open(base + ext, 'r', encoding='utf-8', errors='replace') as handle:
                prj = handle.read()
            break
    proj, label = geo.projection_from_prj(prj)
    try:
        reader = shapefile.Reader(base)
    except Exception as exc:
        raise ValueError('The shapefile could not be read (%s).' % exc)
    fields = [f[0] if isinstance(f, (list, tuple)) else f.name for f in reader.fields][1:]
    shapes, holes, skipped = [], 0, 0
    folder = os.path.basename(base)

    def ll(pt):
        if proj is None:
            return [float(pt[0]), float(pt[1])]
        lon, lat = proj.inv(float(pt[0]), float(pt[1]))
        return [lon, lat]

    for sr in reader.iterShapeRecords():
        shp = sr.shape
        st = shp.shapeType
        attrs = {}
        for k, v in zip(fields, list(sr.record)):
            if v is None:
                continue
            if isinstance(v, bytes):
                v = v.decode('utf-8', 'replace')
            v = str(v).strip()
            if v:
                attrs[k] = v
        name = next((attrs[k] for k in fields if k.lower() in ('name', 'label', 'plan_label') and k in attrs), '')
        try:
            if st in (1, 11, 21):
                shapes.append({'geometry': 'point', 'pts': [ll(shp.points[0])], 'name': name, 'folder': folder, 'attrs': attrs})
            elif st in (8, 18, 28):
                for pt in shp.points:
                    shapes.append({'geometry': 'point', 'pts': [ll(pt)], 'name': name, 'folder': folder, 'attrs': attrs})
            elif st in (3, 13, 23, 5, 15, 25):
                parts = list(shp.parts) + [len(shp.points)]
                first = True
                for a, b in zip(parts, parts[1:]):
                    pts = [ll(p) for p in shp.points[a:b]]
                    if st in (3, 13, 23):
                        if len(pts) >= 2:
                            shapes.append({'geometry': 'line', 'pts': pts, 'name': name, 'folder': folder, 'attrs': attrs})
                    else:
                        if len(pts) >= 4 and pts[0] == pts[-1]:
                            pts = pts[:-1]
                        raw = [tuple(p) for p in shp.points[a:b]]
                        area = sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(raw, raw[1:]))
                        if area > 0 and not first:      # counter-clockwise ring in a shapefile is a hole
                            holes += 1
                            continue
                        if len(pts) >= 3:
                            shapes.append({'geometry': 'polygon', 'pts': pts, 'name': name, 'folder': folder, 'attrs': attrs})
                    first = False
            else:
                skipped += 1
        except (ValueError, ZeroDivisionError, OverflowError, IndexError):
            skipped += 1
    notes = ['Coordinate system: %s' % label]
    if holes:
        notes.append('%d polygon hole(s) were dropped; the library stores simple outlines.' % holes)
    if skipped:
        notes.append('%d shape(s) could not be read.' % skipped)
    return shapes, notes


# ------------------------------------------------------- matching to types
def _norm(text):
    return re.sub(r'[^a-z0-9]', '', str(text or '').lower())


def _single_token(template):
    m = re.fullmatch(r'\{(\w+)\}', str(template).strip())
    return m.group(1) if m else None


def match_layer(shape, schema):
    """Work out which feature type an incoming shape is, and read its values back.

    Returns (layer or None, attrs, values). Tries, in order: a geodatabase mapping
    (class name + its coded values), a FEATURE attribute, then the KML folder or
    placemark name.
    """
    kinds = {'point': ('point', 'slope'), 'line': ('line',), 'polygon': ('polygon',)}[shape['geometry']]
    attrs = shape.get('attrs') or {}
    low = {k.lower(): v for k, v in attrs.items()}
    short = {k.lower()[:10]: v for k, v in attrs.items()}

    def get(field):
        f = field.lower()
        return low.get(f, short.get(f[:10]))

    best = None
    for db in schema.get('databases') or []:
        for lyr in schema['layers']:
            target = (lyr.get('targets') or {}).get(db['name'])
            if not target or lyr['geometry'] not in kinds:
                continue
            if _norm(target['file']) != _norm(shape.get('folder')):
                continue
            literals = {k: v for k, v in target['fixed'].items() if '{' not in v}
            if not literals or any(str(get(k) or '') != v for k, v in literals.items()):
                continue
            score = len(literals)
            if best is None or score > best[0]:
                best = (score, lyr, db, target)
    if best:
        _, lyr, db, target = best
        asked = {f['name'] for f in lyr['fields']}
        proj_names = {p['name'] for p in schema.get('project_fields') or []}
        out_attrs, values = {}, {}
        for field, template in target['fixed'].items():
            token = _single_token(template)
            if token in asked and get(field) not in (None, ''):
                out_attrs[token] = str(get(field))
        for field, template in (db.get('project') or {}).items():
            token = _single_token(template)
            if token in proj_names and get(field) not in (None, ''):
                values[token] = str(get(field))
        return lyr, out_attrs, values
    wanted = [_norm(get('feature')), _norm(shape.get('folder')), _norm(shape.get('name'))]
    by_name = kinds
    if shape['geometry'] == 'line' and len(shape['pts']) == 2:
        by_name = kinds + ('slope',)      # a slope arrow travels through KML as a two-point line
    for key in wanted:
        if not key:
            continue
        for lyr in schema['layers']:
            if lyr['geometry'] in by_name and _norm(lyr['name']) == key:
                out_attrs = {f['name']: str(get(f['name'])) for f in lyr['fields'] if get(f['name']) not in (None, '')}
                values = {}
                for p in schema.get('project_fields') or []:
                    v = get(p['name']) or (get('block') if p.get('block') else None)
                    if v:
                        values[p['name']] = str(v)
                return lyr, out_attrs, values
    return None, {}, {}
