"""Export for GlyphPDF: shapefiles, GeoPackages matching a geodatabase, and the share ZIP."""
import datetime
import json
import math
import os
import re
import tempfile
import zipfile

import shapefile  # pyshp

import geo
import gpkg
import schema as sch


def _anchor(pts, how):
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    if how == 'end':
        return x1, y1
    if how == 'middle':
        return (x0 + x1) / 2, (y0 + y1) / 2
    return x0, y0


def azimuth(e0, n0, e1, n1):
    """Grid azimuth in degrees, clockwise from north, 0-360."""
    return math.degrees(math.atan2(e1 - e0, n1 - n0)) % 360.0


def ring_area(ring):
    """Signed area; positive when counter-clockwise (y up)."""
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1])) / 2.0


def line_length(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def _number(text):
    try:
        return float(str(text).replace(',', '').replace('%', '').strip())
    except ValueError:
        return None


def _plain(value):
    """Numbers as a person would type them: 64, not 64.0."""
    if isinstance(value, float):
        return '%d' % value if value == int(value) else ('%.3f' % value).rstrip('0').rstrip('.')
    return '' if value is None else str(value)


def geometry_of(feature, lyr, to_utm):
    """UTM geometry of one feature: (kind, coords, measures) or None when it cannot be exported.

    kind is point / line / polygon; a polygon comes back as a closed clockwise ring.
    """
    pts = [to_utm(feature['page'], x, y) for x, y in feature['pts']]
    if not pts or any(p is None for p in pts):
        return None
    geom = lyr['geometry']
    measures = {}
    if geom == 'point':
        return 'point', [pts[0]], measures
    if geom == 'slope':
        if len(pts) < 2:
            return None
        measures['azimuth'] = round(azimuth(pts[0][0], pts[0][1], pts[-1][0], pts[-1][1]), 1) % 360.0
        return 'point', [_anchor(pts, 'middle')], measures
    if geom == 'line':
        if len(pts) < 2:
            return None
        measures['length_m'] = round(line_length(pts), 1)
        return 'line', [tuple(p) for p in pts], measures
    if len(pts) < 3:
        return None
    ring = [tuple(p) for p in pts]
    measures['area_ha'] = round(abs(ring_area(list(ring))) / 10000.0, 3)
    measures['length_m'] = round(line_length(ring + [ring[0]]), 1)
    if ring_area(list(ring)) > 0:      # outer rings run clockwise
        ring.reverse()
    ring.append(ring[0])
    return 'polygon', ring, measures


# --------------------------------------------------------------------------
# Shapefile writing
# --------------------------------------------------------------------------
def short_names(names):
    """Shapefile field names: 10 characters, unique. Returns {full name: short name}."""
    out, used = {}, set()
    for name in names:
        short = re.sub(r'[^A-Za-z0-9_]', '_', name)[:10]
        k = 1
        while short.upper() in used:
            k += 1
            short = '%s%d' % (re.sub(r'[^A-Za-z0-9_]', '_', name)[:10 - len(str(k))], k)
        used.add(short.upper())
        out[name] = short
    return out


def write_shapefile(base, kind, fields, rows, zone):
    """fields: [{name, type, length?}] with names already 10 characters or less."""
    shp_type = {'point': shapefile.POINT, 'line': shapefile.POLYLINE, 'polygon': shapefile.POLYGON}[kind]
    w = shapefile.Writer(base, shapeType=shp_type, encoding='utf-8')
    for f in fields:
        if f['type'] == 'int':
            w.field(f['name'], 'N', size=10, decimal=0)
        elif f['type'] == 'double':
            w.field(f['name'], 'N', size=18, decimal=f.get('decimal', 3))
        elif f['type'] == 'date':
            w.field(f['name'], 'D')
        else:
            w.field(f['name'], 'C', size=min(254, f.get('length') or 254))
    for coords, values in rows:
        if kind == 'point':
            w.point(*coords[0])
        elif kind == 'line':
            w.line([[list(p) for p in coords]])
        else:
            w.poly([[list(p) for p in coords]])
        rec = []
        for f in fields:
            v = values.get(f['name'])
            if f['type'] == 'date':
                v = datetime.date.fromisoformat(v[:10]) if v else None
            elif f['type'] == 'text':
                v = '' if v is None else str(v)
            rec.append(v)
        w.record(*rec)
    w.close()
    with open(base + '.prj', 'w', encoding='ascii') as handle:
        handle.write(geo.utm_prj_wkt(zone))
    with open(base + '.cpg', 'w', encoding='ascii') as handle:
        handle.write('UTF-8')


# --------------------------------------------------------------------------
# Plain lists (no database attached): one shapefile per shapefile name
# --------------------------------------------------------------------------
def job_columns(schema):
    """Columns that carry the job name: a logging plan's two, or one named after what the list calls it."""
    word = re.sub(r'[^A-Z0-9]+', '_', sch.job_field(schema)[1].upper()).strip('_')[:10]
    return ('PLAN_LABEL', 'BLOCK') if word in ('BLOCK', '') else (word,)


def plain_tables(schema, features, to_utm, block):
    block_key = next((p['name'] for p in schema.get('project_fields') or [] if p.get('block')), 'Block')
    job = job_columns(schema)
    layers = {l['id']: l for l in schema['layers']}
    groups = {}
    for lyr in schema['layers']:
        groups.setdefault(lyr['file'], []).append(lyr)
    tables, skipped = [], 0
    for fname, lyrs in groups.items():
        ids = {l['id'] for l in lyrs}
        feats = [f for f in features if f['layer'] in ids]
        if not feats:
            continue
        geom = lyrs[0]['geometry']
        fields = [{'name': n, 'type': 'text', 'length': 60} for n in ('FEATURE',) + job]
        if geom == 'slope':
            fields.append({'name': 'AZIMUTH', 'type': 'double', 'decimal': 1})
        for lyr in lyrs:
            for fld in lyr['fields']:
                existing = next((x for x in fields if x['name'] == fld['name']), None)
                if existing is None:
                    fields.append({'name': fld['name'], 'type': 'double' if fld['type'] == 'number' else 'text',
                                   'length': 254})
                elif fld['type'] == 'text':
                    existing['type'] = 'text'
        if geom == 'line':
            fields.append({'name': 'LENGTH_M', 'type': 'double', 'decimal': 1})
        if geom == 'polygon':
            fields.append({'name': 'AREA_HA', 'type': 'double'})
        rows, kind = [], {'slope': 'point'}.get(geom, geom)
        for f in feats:
            lyr = layers[f['layer']]
            g = geometry_of(f, lyr, to_utm)
            if g is None:
                skipped += 1
                continue
            blk = (f.get('values') or {}).get(block_key) or block or ''
            vals = {'FEATURE': lyr['name'], **{n: blk for n in job},
                    'AZIMUTH': g[2].get('azimuth'), 'LENGTH_M': g[2].get('length_m'),
                    'AREA_HA': g[2].get('area_ha')}
            for fld in fields[1 + len(job):]:
                if fld['name'] in ('AZIMUTH', 'LENGTH_M', 'AREA_HA'):
                    continue
                raw = f['attrs'].get(fld['name'], '')
                vals[fld['name']] = _number(raw) if fld['type'] == 'double' else str(raw or '')
            rows.append((g[1], vals))
        if rows:
            tables.append({'name': fname, 'geometry': kind, 'fields': fields, 'rows': rows})
    return tables, skipped


# --------------------------------------------------------------------------
# Database lists: every value lands in that geodatabase's own class and fields
# --------------------------------------------------------------------------
_TOKEN = re.compile(r'\{(\w+)\}')


def fill(template, context):
    """Fill {tokens}. A template that is only tokens and comes out empty is None (a null)."""
    missing = []

    def sub(m):
        v = context.get(m.group(1))
        if v is None or v == '':
            missing.append(m.group(1))
            return ''
        return _plain(v)
    out = _TOKEN.sub(sub, str(template))
    if missing and not _TOKEN.sub('', str(template)).strip(' _-/'):
        return None
    return out


def coerce(value, field):
    if value is None or value == '':
        return None
    if field['type'] == 'int':
        n = _number(value)
        return None if n is None else int(round(n))
    if field['type'] == 'double':
        return _number(value)
    if field['type'] == 'date':
        return str(value)[:10] + 'T00:00:00Z'
    return str(value)[:field.get('length') or 255]


def database_tables(schema, database, features, to_utm, values):
    """Rows for one geodatabase. Returns (tables, skipped, left_out) - left_out counts by feature type."""
    layers = {l['id']: l for l in schema['layers']}
    today = datetime.date.today()
    base = dict(values)
    base.update(year=today.year, today=today.isoformat())
    project = database.get('project', {})
    by_class, skipped, left_out = {}, 0, {}
    for f in features:
        lyr = layers.get(f['layer'])
        if lyr is None:
            continue
        target = (lyr.get('targets') or {}).get(database['name'])
        cls = database['classes'].get(target['file']) if target else None
        if cls is None:
            left_out[lyr['name']] = left_out.get(lyr['name'], 0) + 1
            continue
        g = geometry_of(f, lyr, to_utm)
        if g is None or g[0] != cls['geometry']:
            skipped += 1
            continue
        ctx = dict(base)
        ctx.update(f.get('values') or {})      # the block, CP, licence this markup was drawn under
        ctx.update(year=today.year, today=today.isoformat())
        ctx.update(g[2])
        if 'azimuth' in ctx:
            ctx['azimuth'] = int(round(ctx['azimuth'])) % 360
        for fld in lyr['fields']:
            raw = f['attrs'].get(fld['name'], '')
            ctx[fld['name']] = _number(raw) if fld['type'] == 'number' and raw != '' else raw
        row = {}
        fields = {fd['name']: fd for fd in cls['fields']}
        for name, template in list(project.items()) + list(target.get('fixed', {}).items()):
            if name in fields:
                row[name] = coerce(fill(template, ctx), fields[name])
        by_class.setdefault(target['file'], []).append((g[1], row))
    tables = [{'name': name, 'geometry': database['classes'][name]['geometry'],
               'fields': database['classes'][name]['fields'], 'rows': rows}
              for name, rows in by_class.items()]
    return tables, skipped, left_out


def _label(i, count):
    """What a database is called in an export. Its own name stays in the feature list."""
    return 'Logging Plan' if count == 1 else 'Logging Plan %d' % (i + 1)


def export_zip(zip_path, project_name, project_json, schema, features, to_utm, zone, values, block,
               notes, extra_files=()):
    """Bundle everything the office needs into one zip.

    Lists with databases attached get, per database, a GeoPackage with the exact
    feature class and field names plus shapefiles with shortened names.
    Returns (summary lines, total features written, skipped).
    """
    stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    lines = ['GlyphPDF export', '===============', '',
             'Project:  ' + project_name,
             'Block:    ' + (block or '(not set)'),
             'Exported: ' + stamp,
             'CRS:      NAD83 UTM zone %dN (EPSG:%d)' % (zone, geo.utm_epsg(zone)), '']
    lines += notes
    summary, total, skipped_all = [], 0, 0
    databases = schema.get('databases') or []
    with tempfile.TemporaryDirectory() as tmp:
        files = []      # (path on disk, path in zip)
        if databases:
            for i, d in enumerate(databases):
                label = _label(i, len(databases))
                tables, skipped, left_out = database_tables(schema, d, features, to_utm, values)
                skipped_all = max(skipped_all, skipped)
                folder = label.replace(' ', '_')
                os.makedirs(os.path.join(tmp, folder, 'shapefiles'))
                n = sum(len(t['rows']) for t in tables)
                total = max(total, n)
                lines += ['', label, '-' * len(label)]
                if tables:
                    gp_name = '%s_%s.gpkg' % (project_name, folder)
                    gpkg.write(os.path.join(tmp, folder, gp_name), zone, tables)
                    files.append((os.path.join(tmp, folder, gp_name), '%s/%s' % (folder, gp_name)))
                    lines.append('%s holds the feature classes below with the exact field names of the' % gp_name)
                    lines.append('geodatabase, so it can be appended straight in (field names match).')
                    lines.append('')
                renamed = []
                for t in sorted(tables, key=lambda t: t['name']):
                    lines.append('  %-22s %5d feature%s' % (t['name'], len(t['rows']), '' if len(t['rows']) == 1 else 's'))
                    short = short_names([f['name'] for f in t['fields']])
                    shp_fields = [dict(f, name=short[f['name']]) for f in t['fields']]
                    rows = [(c, {short[k]: v for k, v in vals.items()}) for c, vals in t['rows']]
                    base = os.path.join(tmp, folder, 'shapefiles', t['name'])
                    write_shapefile(base, t['geometry'], shp_fields, rows, zone)
                    for ext in ('.shp', '.shx', '.dbf', '.prj', '.cpg'):
                        files.append((base + ext, '%s/shapefiles/%s%s' % (folder, t['name'], ext)))
                    renamed += ['  %-22s %-18s -> %s' % (t['name'], k, v) for k, v in short.items() if k != v]
                if renamed:
                    lines += ['', 'The shapefiles are a fallback. Shapefile field names stop at 10 characters, so',
                              'these fields are shortened there (the GeoPackage has the full names):'] + renamed
                for name, cnt in sorted(left_out.items()):
                    lines.append('  ! %d x %s left out: this database has no feature class mapped for it.' % (cnt, name))
                if not tables:
                    lines.append('  (nothing drawn that belongs in this database)')
                summary.append('%s: %d feature%s in %d feature class%s' % (
                    label, n, '' if n == 1 else 's', len(tables), '' if len(tables) == 1 else 'es'))
            lines += ['', 'Angle on slope points: 0 = north, 90 = east, clockwise, whole degrees, from UTM grid north.']
        else:
            tables, skipped_all = plain_tables(schema, features, to_utm, block)
            lines += ['', 'Shapefiles', '----------']
            for t in sorted(tables, key=lambda t: t['name']):
                base = os.path.join(tmp, t['name'])
                write_shapefile(base, t['geometry'], t['fields'], t['rows'], zone)
                for ext in ('.shp', '.shx', '.dbf', '.prj', '.cpg'):
                    files.append((base + ext, t['name'] + ext))
                lines.append('%-24s %5d feature%s' % (t['name'] + '.shp', len(t['rows']), '' if len(t['rows']) == 1 else 's'))
            total = sum(len(t['rows']) for t in tables)
            summary.append('%d feature%s in %d shapefile%s' % (total, '' if total == 1 else 's', len(tables),
                                                              '' if len(tables) == 1 else 's'))
            lines += ['', 'Every shapefile has FEATURE (the feature type) and %s (the %s).' % (
                ' and '.join(job_columns(schema)), sch.job_field(schema)[0].lower()),
                      'Slope points have AZIMUTH: 0 = north, 90 = east, clockwise, from UTM grid north.',
                      'Lines have LENGTH_M and polygons AREA_HA, measured on the UTM grid.']
        if total == 0:
            raise ValueError('There is nothing to export yet. Draw some features first.')
        if skipped_all:
            lines += ['', '%d feature(s) were skipped (incomplete or off the georeferenced map).' % skipped_all]
        lines += ['', project_name + '.glyphlib holds the same markups for GlyphPDF: File > Import > GlyphPDF library merges',
                  'them into your own library without duplicating anything already there.']
        extra = {'README.txt': '\n'.join(lines) + '\n', project_name + '.glyphlib': project_json,
                 project_name + '_feature_list.gfl': json.dumps(sch.without_databases(schema), indent=1)}
        for name, text in extra.items():
            with open(os.path.join(tmp, name), 'w', encoding='utf-8') as handle:
                handle.write(text)
            files.append((os.path.join(tmp, name), name))
        files += [(disk, arc) for disk, arc in extra_files if os.path.exists(disk)]
        part = zip_path + '.part'
        with zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED) as zf:
            for disk, arc in files:
                zf.write(disk, project_name + '/' + arc)
        os.replace(part, zip_path)
    return summary, total, skipped_all
