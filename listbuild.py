"""Build feature lists: from an office database, or from a spreadsheet template.

From a database, each feature class is split into feature types by one field (a
coded-value domain, subtypes, or the values found in the data), and every type
remembers which feature class and values it exports to.
"""
import copy
import csv
import io
import re

import schema as sch
import symbols

BLOCK_NAMES = ('planlabel', 'block', 'blockname', 'blockid', 'cutblock', 'cutblockid', 'blocknumber', 'blockno', 'blocknum')
ANGLE_NAMES = ('angle', 'rotation', 'azimuth', 'bearing', 'direction', 'aspect')
NOT_TYPES = ('licen', 'source', 'permit', 'fdu', 'used', 'consult', 'comment', 'mapsheet', 'label', 'colour', 'color')
PALETTE = ('#e6194b', '#2e7d32', '#1565c0', '#ef6c00', '#6a1b9a', '#00838f', '#ad1457', '#5d4037', '#558b2f',
           '#283593', '#c62828', '#00695c', '#f9a825', '#4527a0', '#37474f')
KINDS = {'point': ('circle', 'square', 'letter_circle', 'letter_square'),
         'line': ('solid', 'dashed', 'long_dash', 'double_dashed'),
         'polygon': ('hatch_fill', 'fill', 'hatch', 'dots'), 'slope': ('slope',)}


def plain(text):
    return re.sub(r'[^a-z0-9]', '', str(text).lower())


# --------------------------------------------------------------------------
# From a database
# --------------------------------------------------------------------------
def block_fields(source):
    """Fields that could hold the block name, best guess first. [] when none looks right."""
    found = {}
    for cls in source.classes.values():
        for f in cls['fields']:
            if f['type'] == 'text' and plain(f['name']) in BLOCK_NAMES:
                found[f['name'].lower()] = (f['name'], found.get(f['name'].lower(), ('', 0))[1] + 1)
    return [n for n, _ in sorted(found.values(), key=lambda x: (-x[1], BLOCK_NAMES.index(plain(x[0]))))]


def text_fields(source):
    """Every text field name in the database, for choosing the block field by hand."""
    return sorted({f['name'] for c in source.classes.values() for f in c['fields'] if f['type'] == 'text'}, key=str.lower)


def type_fields(source, name):
    """Fields that could split a class into feature types, best first, as (score, field name)."""
    cls = source.classes[name]
    out = []
    for f in cls['fields']:
        low = plain(f['name'])
        if f['name'] == cls['subtype_field']:
            out.append((100, f['name']))
            continue
        coded = len(source.domains.get(f.get('domain'), []))
        if f['type'] not in ('text', 'int') or (not coded and f['type'] != 'text') or low in BLOCK_NAMES:
            continue
        score = (6 if 'feature' in low and 'id' not in low and 'status' not in low else
                 5 if 'type' in low or 'kind' in low or 'category' in low else 4 if 'class' in low else
                 3 if 'system' in low or 'method' in low else 2 if 'status' in low else 0)
        if any(w in low for w in NOT_TYPES):
            score = 0
        if not coded and not score:
            continue
        if not coded:
            n = len(source.used(name, f['name']))
            if not 1 <= n <= 40:
                continue
            score -= 1.5
        out.append((score, f['name']))
    return sorted(out, key=lambda x: -x[0])


def values_of(source, name, field):
    """The values a field can take: [(code, label, times used in the data)]."""
    cls = source.classes[name]
    fld = next((f for f in cls['fields'] if f['name'] == field), None)
    if fld is None:
        return []
    used = dict(source.used(name, field))
    coded = cls['subtypes'] if field == cls['subtype_field'] else source.domains.get(fld.get('domain'), [])
    out = [(code, label or code, used.pop(code.strip(), 0)) for code, label in coded if str(code).strip()]
    return out + [(v, v, n) for v, n in list(used.items())[:60]]       # in the data but not in the domain


def suggest(source, name):
    """Starting choices for one class: {'use', 'field', 'values', 'ask'}."""
    best = type_fields(source, name)
    field = best[0][1] if best and best[0][0] > 0 else ''
    values = values_of(source, name, field) if field else []
    real = [v for v in values if v[2]] or values
    return {'use': bool(field and values), 'field': field, 'values': {v[0] for v in values if len(values) <= 30 or v in real},
            'ask': set()}


def _legend():
    return {plain(l['name']): l for l in sch.legend_schema()['layers']}


def _title(name):
    """HARVESTPOINT -> Harvestpoint, CutblockStream -> Cutblock Stream, CB_STREAM -> Cb Stream."""
    words = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', str(name).replace('_', ' ')).split()
    return ' '.join(w if w[:1].isupper() and not w.isupper() else w.capitalize() for w in words)


def _ask_field(fld, source, taken):
    name = sch.clean_field_name(fld['name'])
    if name in sch.RESERVED or not name:
        name = ('F_' + name)[:10]
    base, k = name, 2
    while name in taken:
        name, k = '%s%d' % (base[:9], k), k + 1
    coded = source.domains.get(fld.get('domain'), [])
    out = sch.field(name, 'number' if fld['type'] in ('int', 'double') and not coded else 'text',
                    choices=[c for c, _ in coded], label=fld.get('label') or fld['name'])
    out['labels'] = {c: n for c, n in coded if n and n != c}
    if 'slope' in plain(fld['name']) and out['type'] == 'number':
        out['show'] = '{}%'
    return out


def build(source, choices, block='', slopes=True, db_name=None):
    """Turn the choices into a feature list with this database attached.

    `choices` is {class: {'use','field','values','ask'}}; `block` is the field that
    receives the block name; `slopes` draws point types called "slope" as slope arrows.
    """
    db_name = re.sub(r'[:|]', ' ', db_name or source.name).strip() or 'Database'
    legend, layers, names, n = _legend(), [], set(), 0
    for cname, cls in source.classes.items():
        pick = choices.get(cname)
        if not pick or not pick['use']:
            continue
        by_name = {f['name']: f for f in cls['fields']}
        if pick['field']:
            kinds = [(code, label) for code, label, _ in values_of(source, cname, pick['field']) if code in pick['values']]
        else:
            kinds = [('', _title(cname))]
        status = 'status' in plain(pick['field'])
        made = []
        for code, label in kinds:
            name = '%s - %s' % (_title(cname), label) if status else str(label)
            geometry = cls['geometry']
            if slopes and geometry == 'point' and 'slope' in (plain(label), plain(code)):
                geometry, name = 'slope', 'Slope Arrow'     # one type, whatever a database calls it
            made.append((name.strip()[:60], code, geometry))
        has_slope = any(g == 'slope' for _, _, g in made)
        for name, code, geometry in made:
            if name.lower() in names:
                name = '%s (%s)' % (name, _title(cname))
            base, k = name, 2
            while name.lower() in names:
                name, k = '%s %d' % (base, k), k + 1
            names.add(name.lower())
            file = sch.clean_file_name(cname) if geometry != 'slope' else sch.clean_file_name(cname + '_SLOPE')
            match = legend.get(plain(name)) or legend.get(plain(name.split(' (')[0]))
            if geometry == 'slope':
                match = legend.get('slopearrow')
            if match and match['geometry'] == geometry:
                lyr = sch.layer(name, geometry, file, match['color'], match['width'])
                lyr['style'] = dict(match['style'])
            else:
                kind = KINDS[geometry][(n // len(PALETTE)) % len(KINDS[geometry])] if geometry != 'point' else 'letter_circle'
                color = PALETTE[n % len(PALETTE)]
                lyr = sch.layer(name, geometry, file, color, 1.3, kind, color2='#ffffff' if geometry == 'point' else color,
                                text=re.sub(r'[^A-Za-z0-9]', '', label_start(name))[:1].upper(), size=10.5)
                n += 1
            lyr['group'] = (_title(cls['path']) if cls['path'] else _title(cname))[:40]
            fixed, fields = {}, []
            if pick['field']:
                fixed[pick['field']] = code
            wanted = [f for f in cls['fields'] if f['name'] in pick['ask'] and f['name'] != pick['field']]
            if geometry == 'slope':
                angle = next((f for f in cls['fields'] if plain(f['name']) in ANGLE_NAMES and f['type'] != 'date'), None)
                if angle:
                    fixed[angle['name']] = '{azimuth}'
                    wanted = [f for f in wanted if f is not angle]
                percent = next((f for f in cls['fields'] if plain(f['name']) in ('slope', 'slopepct', 'slopepercent')), None)
                if percent and percent not in wanted and percent['name'] != pick['field']:
                    wanted.insert(0, percent)
            elif has_slope:
                wanted = [f for f in wanted if plain(f['name']) not in ('slope', 'slopepct', 'slopepercent')]
            for f in wanted:
                if block and f['name'].lower() == block.lower():
                    continue
                ask = _ask_field(f, source, {x['name'] for x in fields})
                if geometry == 'slope' and not fields and not ask['choices']:
                    # the first thing asked about a slope is its percent, often kept in a general field
                    ask = sch.field('SLOPE', 'number', label='Slope %', show='{}%')
                fields.append(ask)
                fixed[f['name']] = '{%s}' % ask['name']
            lyr['fields'] = fields
            lyr['targets'] = {db_name: {'file': cname, 'fixed': fixed}}
            layers.append(lyr)
    project = {f['name']: '{Block}' for c in source.classes.values() for f in c['fields']
               if block and f['name'].lower() == block.lower()}
    database = {'name': db_name, 'project': project,
                'classes': {c: {'geometry': v['geometry'], 'fields': v['fields']} for c, v in source.classes.items()
                            if (choices.get(c) or {}).get('use')}}
    return sch.normalise({'format': sch.FORMAT, 'version': 4, 'name': db_name, 'layers': layers,
                          'project_fields': copy.deepcopy(sch.PLAIN_PROJECT), 'databases': [database]})


def label_start(name):
    return name.split(' - ')[-1]


def combine(current, extra):
    """Add `extra` to `current`. A type both have (same name, same geometry) gains the new database
    instead of being doubled. Returns (schema, added, linked)."""
    out, extra = copy.deepcopy(current), copy.deepcopy(extra)
    mine, theirs = sch.block_field(out), sch.block_field(extra)

    def block(text):
        return text.replace('{%s}' % theirs, '{%s}' % mine)
    for d in extra.get('databases') or []:
        d['project'] = {k: block(v) for k, v in d['project'].items()}
    have = {d['name'] for d in extra.get('databases') or []}
    out['databases'] = [d for d in out.get('databases') or [] if d['name'] not in have] + (extra.get('databases') or [])
    known = {p['name'] for p in out['project_fields']}
    out['project_fields'] += [dict(p, block=False) for p in extra['project_fields']
                              if p['name'] not in known and not p['block']]
    for lyr in out['layers']:           # a database read again replaces its old mapping
        for name in have:
            lyr['targets'].pop(name, None)
    by_name = {(plain(l['name']), l['geometry']): l for l in out['layers']}
    names, ids = {l['name'].lower() for l in out['layers']}, {l['id'] for l in out['layers']}
    files = {l['file'].lower(): l['geometry'] for l in out['layers']}
    added = linked = 0
    for lyr in extra['layers']:
        for t in lyr['targets'].values():
            t['fixed'] = {k: block(v) for k, v in t['fixed'].items()}
        match = by_name.get((plain(lyr['name']), lyr['geometry'])) or (
            next((l for l in out['layers'] if l['geometry'] == 'slope'), None) if lyr['geometry'] == 'slope' else None)
        if match:
            rename = {}
            for f in lyr['fields']:     # the same question is asked once, whatever each database calls it
                twin = next((m for m in match['fields'] if m['name'] == f['name'] or plain(m['label']) == plain(f['label'])
                             or (lyr['geometry'] == 'slope' and 'slope' in plain(m['label']) and 'slope' in plain(f['label']))), None)
                if twin:
                    rename['{%s}' % f['name']] = '{%s}' % twin['name']
                else:
                    match['fields'].append(f)
            for db, t in lyr['targets'].items():
                match['targets'][db] = {'file': t['file'], 'fixed': {k: rename.get(v, v) for k, v in t['fixed'].items()}}
            linked += 1
            continue
        if lyr['name'].lower() in names:
            lyr['name'] = '%s (%s)' % (lyr['name'], extra['name'])
        if lyr['id'] in ids:
            lyr['id'] = sch.new_id()
        if files.get(lyr['file'].lower(), lyr['geometry']) != lyr['geometry']:
            lyr['file'] = sch.clean_file_name('%s_%s' % (lyr['file'], lyr['geometry']))
        files.setdefault(lyr['file'].lower(), lyr['geometry'])
        names.add(lyr['name'].lower())
        out['layers'].append(lyr)
        added += 1
    return sch.normalise(out), added, linked


# --------------------------------------------------------------------------
# Spreadsheet template (CSV: opens in Excel, no extra software)
# --------------------------------------------------------------------------
COLUMNS = ('Group', 'Feature name', 'Drawn as', 'Symbol', 'Colour', 'Second colour', 'Hatch colour', 'Letter', 'Line width',
           'Symbol size', 'Shapefile', 'Tech fills in')
DRAWN = {'point': 'Point', 'slope': 'Slope arrow', 'line': 'Line', 'polygon': 'Polygon'}
EXAMPLES = (
    ('Field marks', 'Slope Arrow', 'Slope arrow', '', '#000000', '', '', '', '0.7', '14', 'SLOPE', 'Slope % [number]'),
    ('Field marks', 'Corner', 'Point', 'Square', '#4ce600', '', '', '', '1', '8', 'FIELD_POINT', 'Corner number'),
    ('Field marks', 'Hazard', 'Point', 'Circle with a letter', '#c62828', '#ffffff', '', 'H', '1', '10.5', 'FIELD_POINT',
     'Hazard type [Tree|Slide|Other]; Comment'),
    ('Roads', 'Proposed Road', 'Line', 'Double dashed (road)', '#ff0000', '', '', '', '1', '', 'ROADS', 'Road name'),
    ('Areas', 'Boundary', 'Polygon', 'Outline only', '#000000', '', '', '', '2', '', 'AREAS', ''),
    ('Areas', 'Reserve', 'Polygon', 'Fill with diagonal hatch', '#2e7d32', '#c8e6c9', '#2e7d32', '', '1', '', 'AREAS', ''))


def _ask_text(fields):
    out = []
    for f in fields:
        extra = '|'.join(f['choices']) if f['choices'] else 'number' if f['type'] == 'number' else ''
        out.append(f['label'] + (' [%s]' % extra if extra else ''))
    return '; '.join(out)


def write_template(path, schema=None):
    """The current list as a spreadsheet, or a short example to start from."""
    with open(path, 'w', encoding='utf-8-sig', newline='') as handle:
        out = csv.writer(handle)
        dbs = [d['name'] for d in (schema or {}).get('databases') or []]
        out.writerow(COLUMNS + tuple(dbs))
        if schema is None:
            out.writerows(EXAMPLES)
            return
        for lyr in schema['layers']:
            st = symbols.style_of(lyr)
            row = [sch.group_of(lyr), lyr['name'], DRAWN[lyr['geometry']], dict(symbols.KINDS[lyr['geometry']])[st['kind']],
                   lyr['color'], st['color2'], st['color3'], st['text'], '%g' % lyr['width'], '%g' % float(st['size']), lyr['file'],
                   _ask_text(lyr['fields'])]
            row += [sch.describe_target(lyr['targets'][d]) if d in lyr['targets'] else '' for d in dbs]
            out.writerow(row)


def _colour(text):
    text = text.strip().lower()
    named = {'black': '#000000', 'white': '#ffffff', 'red': '#ff0000', 'green': '#2e7d32', 'blue': '#1565c0',
             'yellow': '#ffeb3b', 'orange': '#ef6c00', 'purple': '#6a1b9a', 'brown': '#5d4037', 'grey': '#757575',
             'gray': '#757575', 'pink': '#ec407a'}
    if text in named:
        return named[text]
    if re.fullmatch(r'#?[0-9a-f]{6}', text):
        return '#' + text.lstrip('#')
    return None


def read_template(path, current=None):
    """Read a filled-in template. Returns (schema, notes). Raises ValueError naming the row that is wrong.

    Columns may be in any order and only Feature name and Drawn as are required. A column
    named after a database in the `current` list holds its FEATURECLASS | Field=value text.
    """
    with open(path, 'rb') as handle:
        raw = handle.read(4 * 1024 * 1024)
    if raw[:2] == b'PK':
        raise ValueError('That is an Excel workbook. In Excel use File > Save As > "CSV UTF-8", then open the .csv.')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp1252', 'replace')
    first = text.split('\n', 1)[0]
    delimiter = max(',;\t', key=first.count)
    rows = list(csv.reader(io.StringIO(text, newline=''), delimiter=delimiter))
    head = [plain(c) for c in rows[0]] if rows else []
    at = {plain(c): head.index(plain(c)) for c in COLUMNS if plain(c) in head}
    if 'colour' not in at and 'color' in head:
        at['colour'] = head.index('color')
    if 'featurename' not in at or 'drawnas' not in at:
        raise ValueError('The first row needs at least the columns "Feature name" and "Drawn as".')
    dbs = {plain(d['name']): d for d in (current or {}).get('databases') or []}
    db_at = {i: dbs[c] for i, c in enumerate(head) if c in dbs}
    drawn = {'point': 'point', 'slopearrow': 'slope', 'slope': 'slope', 'slopepoint': 'slope', 'line': 'line',
             'polyline': 'line', 'polygon': 'polygon', 'area': 'polygon'}
    layers, problems, notes, old = [], [], [], {l['name'].lower(): l for l in (current or {}).get('layers', [])}
    for number, row in enumerate(rows[1:], 2):
        def cell(name):
            i = at.get(plain(name))
            return row[i].strip() if i is not None and i < len(row) else ''
        name = cell('Feature name')
        if not name:
            if any(c.strip() for c in row):
                problems.append('Row %d has no feature name.' % number)
            continue
        geometry = drawn.get(plain(cell('Drawn as')))
        if not geometry:
            problems.append('Row %d (%s): "Drawn as" must be Point, Slope arrow, Line or Polygon.' % (number, name))
            continue
        kind = None
        if cell('Symbol'):
            kind = next((k for k, lab in symbols.KINDS[geometry] if plain(cell('Symbol')) in (plain(lab), plain(k))), None)
            if kind is None:
                notes.append('Row %d (%s): symbol "%s" is not known for a %s, so the usual one is used.' % (
                    number, name, cell('Symbol'), DRAWN[geometry].lower()))
        colour = _colour(cell('Colour')) or PALETTE[len(layers) % len(PALETTE)]
        if cell('Colour') and not _colour(cell('Colour')):
            notes.append('Row %d (%s): colour "%s" was not understood. Use a name or #RRGGBB.' % (number, name, cell('Colour')))
        fields, taken = [], set()
        for part in cell('Tech fills in').split(';'):
            m = re.fullmatch(r'\s*(.*?)\s*(?:\[(.*)\])?\s*', part, re.S)
            label, extra = m.group(1), (m.group(2) or '').strip()
            if not label:
                continue
            key = sch.clean_field_name(label).rstrip('_') or 'VALUE'
            key = ('F_' + key)[:10] if key in sch.RESERVED else key
            base, k = key, 2
            while key in taken:
                key, k = '%s%d' % (base[:9], k), k + 1
            taken.add(key)
            f = sch.field(key, 'number' if plain(extra) == 'number' else 'text', label=label,
                          choices=[c.strip() for c in extra.split('|') if c.strip()] if plain(extra) != 'number' else None,
                          show='{}%' if geometry == 'slope' and '%' in label else '')
            fields.append(f)
        before = old.get(name.lower())
        if before:          # an edited copy of this list: keep field names, so mappings and drawn values still fit
            same = {plain(f['label']): f for f in before['fields']}
            for f in fields:
                twin = same.get(plain(f['label']))
                if twin:
                    f.update(name=twin['name'], labels=twin['labels'], default=twin['default'], show=twin['show'])
        lyr = sch.layer(name, geometry, sch.clean_file_name(cell('Shapefile') or cell('Group') or name), colour,
                        kind=kind, color2=_colour(cell('Second colour')),
                        color3=_colour(cell('Hatch colour')), text=cell('Letter')[:2], fields=fields)
        for key, column in (('width', 'Line width'), ('size', 'Symbol size')):
            try:
                value = float(cell(column).replace(',', '.'))
            except ValueError:
                value = None
                if cell(column):
                    notes.append('Row %d (%s): "%s" is not a number.' % (number, name, column))
            if value and key == 'width':
                lyr['width'] = value
            elif value:
                lyr['style']['size'] = value
        lyr['group'] = cell('Group')[:40]
        if before and before['geometry'] == geometry:
            lyr['id'] = before['id']
        for i, d in db_at.items():
            if i < len(row) and row[i].strip():
                target, err = sch.parse_target(row[i], d)
                if err:
                    problems.append('Row %d (%s): %s' % (number, name, err))
                elif target:
                    lyr['targets'][d['name']] = sch.keep_codes(target, ((before or {}).get('targets') or {}).get(d['name']))
        layers.append(lyr)
    if problems:
        raise ValueError('\n'.join(problems[:8]) + ('\n…and %d more.' % (len(problems) - 8) if len(problems) > 8 else ''))
    out = {'format': sch.FORMAT, 'version': 4, 'name': (current or {}).get('name') if db_at else 'Feature list',
           'layers': layers, 'databases': (current or {}).get('databases') if db_at else [],
           'project_fields': (current or {}).get('project_fields') if db_at else copy.deepcopy(sch.PLAIN_PROJECT)}
    out = sch.normalise(out)
    wrong = sch.validate(out)
    if wrong:
        raise ValueError('\n'.join(wrong[:8]))
    return out, notes
