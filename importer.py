"""Turning a file full of shapes into markups: sorting them into rows, guessing what each
row is, and filling in types, labels and values for the whole row at once.

Nothing here touches the window; the import dialog and the tests both drive it.
"""
import math
import re

import interchange
import schema as sch

LABEL = 'MAP_LABEL'         # a markup's own map label, kept with its attributes; wins over the type's usual one
NEW, SKIP, AUTO = '*new', '*skip', '*auto'
BLANK, NAME, FOLDER = '(leave blank)', 'Name', 'Folder'
USUAL, NONE = 'Usual label', 'No label'
MAX_ROWS = 80               # a field with more values than this is data, not a kind of thing
WORDS = {'rd': 'road', 'bdy': 'boundary', 'bndy': 'boundary', 'bound': 'boundary', 'outline': 'boundary', 'perimeter': 'boundary',
         'cutblock': 'block', 'blk': 'block', 'ldg': 'landing', 'prop': 'proposed', 'perm': 'permanent', 'temp': 'temporary',
         'exist': 'existing', 'ex': 'existing', 'crk': 'stream', 'creek': 'stream', 'culv': 'culvert', 'np': 'non productive',
         'fc': 'falling corner', 'wtr': 'wildlife tree reserve', 'wtra': 'wildlife tree reserve', 'wt': 'wildlife tree',
         'mfz': 'machine free zone', 'heli': 'heli', 'helipad': 'heli landing'}


def norm(text):
    return re.sub(r'[^a-z0-9]', '', str(text or '').lower())


def words(text):
    """The words of a name, with the usual field abbreviations spelled out and plurals dropped."""
    out = []
    for w in re.findall(r'[a-z]+|\d+', str(text or '').lower()):
        if len(w) > 2 and w.endswith('s') and not w.endswith('ss'):
            w = w[:-1]
        out += WORDS.get(w, w).split()
    return set(out)


def get(shape, key):
    """A file field by name, however it is capitalised."""
    attrs = shape.get('attrs') or {}
    if key in attrs:
        return attrs[key]
    low = key.lower()
    return next((v for k, v in attrs.items() if k.lower() == low), '')


def fields(shapes):
    """File fields that hold something, in the order they turn up."""
    out = {}
    for s in shapes:
        for k, v in (s.get('attrs') or {}).items():
            if str(v or '').strip() and k not in out:
                out[k] = True
    return list(out)


# ------------------------------------------------------------- rows
def look(shape):
    """What the shape looks like in the file, as one comparable value."""
    return '%s %s' % (shape.get('color') or 'no colour', shape.get('icon') or shape.get('width') or '')


def key_of(shape, by):
    if by == 'folder':
        return shape.get('folder') or ''
    if by == 'style':
        return look(shape)
    if by == 'name':
        return shape.get('name') or ''
    return str(get(shape, by[2:]) or '').strip()


def rows(shapes, by):
    """[{label, geometry, items: [shape index]}] with one row per value and kind of shape."""
    out = {}
    for i, s in enumerate(shapes):
        value = key_of(s, by)
        row = out.setdefault((value, s['geometry']), {'value': value, 'geometry': s['geometry'], 'items': []})
        row['items'].append(i)
    for row in out.values():
        row['label'] = row['value'].strip() or '(none)'
        if by == 'style':
            first = shapes[row['items'][0]]
            row['label'] = first.get('style') or first.get('color') or 'No colour'
    return sorted(out.values(), key=lambda r: (r['label'] == '(none)', r['label'].lower(), r['geometry']))


def ways(shapes):
    """Ways to sort this file that give a sensible number of rows: [(text, by)]."""
    tests = [('Folder', 'folder'), ('Colour and icon', 'style'), ('Name', 'name')]
    tests += [('Field: ' + f, 'f:' + f) for f in fields(shapes)]
    out = []
    for text, by in tests:
        n = len({key_of(s, by) for s in shapes})
        if by == 'folder' or 1 < n <= MAX_ROWS:
            out.append((text, by))
    return out


def best_way(shapes, schema, rules):
    """The way of sorting that recognises the most shapes, folders winning ties."""
    best = None
    for rank, (_, by) in enumerate(ways(shapes)):
        found = rows(shapes, by)
        known = sum(len(r['items']) for r in found if remembered(r, rules) or suggest(r['label'], r['geometry'], schema))
        plain = {'folder': len(found) > 1, 'style': len(found) > 1}.get(by, False)
        score = (known, plain, -rank)
        if best is None or score > best[0]:
            best = (score, by)
    return best[1] if best else 'folder'


# ------------------------------------------------------------- guessing
def allowed(geometry, shapes=()):
    """Feature type geometries a file shape can become, its own kind first."""
    if geometry == 'point':
        return ('point', 'slope')
    if geometry == 'line':
        return ('line', 'slope', 'polygon') if all(len(s['pts']) >= 3 for s in shapes) else ('line', 'slope')
    return ('polygon', 'line')


def suggest(label, geometry, schema):
    """The feature type a name most likely means, or None when it is not clear."""
    kinds = allowed(geometry)[:1] + (('slope',) if geometry in ('line', 'point') else ())
    layers = [l for l in schema['layers'] if l['geometry'] in kinds and l.get('group') != interchange.IMPORT_GROUP]
    key = norm(label)
    if not key:
        return None
    for l in schema['layers']:
        if l['geometry'] in kinds and norm(l['name']) == key:
            return l
    mine = words(label)
    same = [l for l in layers if words(l['name']) == mine]
    if len(same) == 1:
        return same[0]
    inside = sorted((l for l in layers if words(l['name']) and words(l['name']) <= mine),
                    key=lambda l: -len(words(l['name'])))
    if inside and (len(inside) == 1 or len(words(inside[0]['name'])) > len(words(inside[1]['name']))):
        return inside[0]
    part = [l for l in layers if mine and mine <= words(l['name']) and max(len(w) for w in mine) > 3]
    return part[0] if len(part) == 1 else None


def rule_key(row):
    return '%s|%s' % (row['geometry'], norm(row['label']))


def remembered(row, rules):
    return (rules or {}).get(rule_key(row)) if norm(row['label']) and row['label'] != '(none)' else None


def source_for(fld, shapes, usable, first_text):
    """Where a feature type's field is most likely to be found in the file."""
    wanted = {norm(fld['name']), norm(fld.get('label'))}
    for f in usable:
        if norm(f) in wanted or norm(f)[:10] == norm(fld['name'])[:10]:
            return '[%s]' % f
    if fld['type'] == 'number' and 'slope' in norm(fld['name'] + str(fld.get('label'))):
        for f in usable:
            if norm(f) in ('pct', 'percent', 'percentage', 'slopepct', 'slopepercent', 'pctslope', 'grade', 'gradient', 'slp'):
                return '[%s]' % f
    alone = len(shapes) == 1 and norm(shapes[0].get('name')) != norm(shapes[0].get('folder'))
    if first_text and (alone or len({s.get('name') for s in shapes}) > 1):
        show = (fld.get('show') or '').replace('{}', '').strip().lower()
        names = [s.get('name') or '' for s in shapes]
        if fld['type'] == 'number':
            good = sum(1 for n in names if re.fullmatch(r'\s*-?\d+(\.\d+)?\s*%?\s*', n))
        elif show:
            good = sum(1 for n in names if n.lower().startswith(show) or re.fullmatch(r'\s*\d+\w?\s*', n))
        else:
            good = len(names) if fld['name'] in ('NAME', 'ROAD_NO', 'LANDING_NO', 'STREAM_ID') else 0
        if good * 2 > len(names):
            return NAME
    return BLANK


def angle_field(usable):
    return next(('[%s]' % f for f in usable if norm(f) in
                 ('angle', 'azimuth', 'bearing', 'aspect', 'direction', 'heading', 'azi', 'az', 'rotation')), BLANK)


def choose(row, to, shapes, schema):
    """Settings for a row that becomes feature type `to` (an id, NEW, SKIP or AUTO)."""
    mine = [shapes[i] for i in row['items']]
    usable = fields(mine)
    out = {'to': to, 'fields': {}, 'label': USUAL, 'angle': angle_field(usable)}
    lyr = next((l for l in schema['layers'] if l['id'] == to), None)
    if lyr:
        for n, fld in enumerate(lyr['fields']):
            out['fields'][fld['name']] = source_for(fld, mine, usable, n == 0)
        if lyr['geometry'] in ('line', 'polygon'):
            out['label'] = NONE
    elif to == NEW:
        out['label'] = NAME if row['geometry'] == 'point' and any(s.get('name') for s in mine) else NONE
    return out


def start(row, shapes, schema, rules, matches):
    """The first guess for a row: what was chosen last time, what the file says, then its name."""
    rule = remembered(row, rules)
    if rule:
        kinds = allowed(row['geometry'], [shapes[i] for i in row['items']])
        lyr = next((l for l in schema['layers'] if l['name'] == rule.get('to') and l['geometry'] in kinds), None)
        to = lyr['id'] if lyr else rule.get('to') if rule.get('to') in (NEW, SKIP) else None
        if to:
            out = choose(row, to, shapes, schema)
            have = {'[%s]' % f for f in fields([shapes[i] for i in row['items']])}
            ok = lambda v: isinstance(v, str) and (not v.startswith('[') or v in have)
            out['fields'].update({k: v for k, v in (rule.get('fields') or {}).items() if k in out['fields'] and ok(v)})
            out.update({k: rule[k] for k in ('label', 'angle') if ok(rule.get(k))})
            return dict(out, why='last time')
    if all(matches[i][0] for i in row['items']):
        return dict(choose(row, AUTO, shapes, schema), why='from the file')
    lyr = suggest(row['label'], row['geometry'], schema)
    if lyr:
        return dict(choose(row, lyr['id'], shapes, schema), why='by name')
    return dict(choose(row, NEW, shapes, schema), why='')


# ------------------------------------------------------------- building
def value(shape, source):
    """What a source gives for one shape. Anything that is not a field, Name or Folder is typed text."""
    if source in (BLANK, USUAL, NONE, '', None):
        return ''
    if source == NAME:
        return str(shape.get('name') or '').strip()
    if source == FOLDER:
        return str(shape.get('folder') or '').strip()
    if source.startswith('[') and source.endswith(']'):
        return str(get(shape, source[1:-1]) or '').strip()
    return source.strip()


def fit(fld, text):
    """A file value as this field stores it: (value, True when it had to be dropped)."""
    text = str(text or '').strip()
    if not text:
        return '', False
    if fld['choices']:
        labels = fld.get('labels') or {}
        for c in fld['choices']:
            if norm(text) and norm(text) in (norm(c), norm(labels.get(c))):
                return c, False
        return '', True
    if fld['type'] == 'number':
        m = re.search(r'-?\d+(?:\.\d+)?', text.replace(',', ''))
        return (m.group(0), False) if m else ('', True)
    show = fld.get('show') or ''
    before, _, after = show.partition('{}')
    if before.strip() and text.lower().startswith(before.strip().lower()):
        text = text[len(before.strip()):].strip(' -#.') or text      # "FC 12" in a field shown as "FC {}"
    return text[:254], False


def new_type(row, shapes, name=None):
    """A feature type that looks the way these shapes look in the file."""
    first = shapes[row['items'][0]]
    color = first.get('color') or '#00b4d8'
    geom = row['geometry']
    lyr = sch.layer((name or row['label'] if row['label'] != '(none)' else 'Imported ' + geom)[:60], geom, 'IMPORTED_' + geom.upper(), color,
                    max(0.5, min(4.0, (first.get('width') or 2.0) / 2)) if geom != 'point' else 1.2,
                    kind='fill' if geom == 'polygon' and first.get('fill') else None, color2=first.get('fill') or color,
                    fields=[sch.field('NAME', label='Name', show='{}')])
    lyr['group'] = interchange.IMPORT_GROUP
    return lyr


def geometry(shape, kind, angle=''):
    """The shape's points as geometry `kind`, or None when it cannot be that."""
    pts = [list(p) for p in shape['pts']]
    have = shape['geometry']
    if kind == 'slope':
        if have == 'point':
            m = re.search(r'-?\d+(?:\.\d+)?', str(angle))
            if not m:
                return None
            ang = math.radians(float(m.group(0)))
            lon, lat = pts[0]
            d = 10.0 / 111320.0
            dx, dy = math.sin(ang) * d / max(0.1, math.cos(math.radians(lat))), math.cos(ang) * d
            return [[lon - dx, lat - dy], [lon + dx, lat + dy]]
        return [pts[0], pts[-1]] if pts[0] != pts[-1] else None
    if kind == 'polygon' and have == 'line':
        if pts[0] == pts[-1]:
            pts = pts[:-1]
        return pts if len(pts) >= 3 else None
    if kind == 'line' and have == 'polygon':
        return pts + [pts[0]]
    return pts if kind == have else None


def build(shapes, plan, schema, matches, block='', block_field='Block'):
    """Apply the choices.

    plan     [(row, settings)]
    Returns (records, new feature types, notes). Records lack a source; the caller adds it.
    """
    layers = {l['id']: l for l in schema['layers']}
    names = {(l['name'].lower(), l['geometry']): l for l in schema['layers']}
    taken = {l['name'].lower() for l in schema['layers']}
    records, added, lost, unplaced = [], [], 0, 0
    for row, s in plan:
        to = s['to']
        if to == SKIP:
            continue
        lyr = layers.get(to)
        if to == NEW:
            lyr = new_type(row, shapes)
            old = names.get((lyr['name'].lower(), lyr['geometry']))
            if old and old.get('group') == interchange.IMPORT_GROUP:
                lyr = old                   # brought in before: keep using that type and its look
            else:
                if lyr['name'].lower() in taken:
                    base, n = lyr['name'], 2
                    lyr['name'] = base + ' (imported)'
                    while lyr['name'].lower() in taken:
                        lyr['name'] = '%s (imported %d)' % (base, n)
                        n += 1
                added.append(lyr)
                taken.add(lyr['name'].lower())
                names[(lyr['name'].lower(), lyr['geometry'])] = lyr
        for i in row['items']:
            shp = shapes[i]
            values = {}
            if to == AUTO:
                target, attrs, values = matches[i]
                if target is None:
                    unplaced += 1
                    continue
                attrs, values = dict(attrs), dict(values)
                angle = value(shp, s['angle']) or '0'
            else:
                target, attrs, angle = lyr, {}, value(shp, s['angle'])
                for fld in target['fields']:
                    source = NAME if to == NEW else s['fields'].get(fld['name'], BLANK)
                    attrs[fld['name']], gone = fit(fld, value(shp, source))
                    lost += gone
            pts = geometry(shp, target['geometry'], angle)
            if pts is None:
                unplaced += 1
                continue
            if s['label'] != USUAL:
                attrs[LABEL] = value(shp, s['label'])[:60]
            if not values.get(block_field):
                b = value(shp, block)
                if b:
                    values[block_field] = b
            records.append({'layer': target['id'], 'space': 'geo', 'pts': pts, 'attrs': attrs, 'values': values,
                            'only': None, 'doc': None})
    notes = []
    if lost:
        notes.append('%d value%s did not fit the field and %s left blank.' % (lost, '' if lost == 1 else 's', 'was' if lost == 1 else 'were'))
    if unplaced:
        notes.append('%d shape%s could not become the chosen type (a slope point needs a direction).' % (unplaced, '' if unplaced == 1 else 's'))
    return records, added, notes


def rule(row, settings, schema):
    """A row's choice in a form that still makes sense for the next file."""
    lyr = next((l for l in schema['layers'] if l['id'] == settings['to']), None)
    return {'to': lyr['name'] if lyr else settings['to'], 'fields': dict(settings['fields']),
            'label': settings['label'], 'angle': settings['angle']}


def mark(rec):
    """Position of a markup, for spotting one that is already there."""
    return tuple((round(p[0], 7), round(p[1], 7)) for p in rec['pts'])
