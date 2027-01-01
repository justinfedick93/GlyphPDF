"""Feature lists for GlyphPDF: the default logging-plan list plus helpers."""
import copy
import hashlib
import json
import re
import uuid

import symbols

FORMAT = 'glyph-plan-feature-list'
GEOMETRIES = ('point', 'slope', 'line', 'polygon')
GEOMETRY_LABELS = {'point': 'Point', 'slope': 'Slope point (drawn as a line)',
                   'line': 'Line', 'polygon': 'Polygon'}
ANCHORS = ('start', 'middle', 'end')
SLOPE_LENGTH = 14.0   # every slope arrow is drawn this long, in PDF points
RESERVED = ('FEATURE', 'PLAN_LABEL', 'BLOCK', 'AZIMUTH', 'LENGTH_M', 'AREA_HA')
PLAIN_PROJECT = [{'name': 'Block', 'label': 'Block name', 'block': True, 'ask': True, 'choices': []}]


def new_id():
    return uuid.uuid4().hex[:8]


def clean_field_name(name):
    name = re.sub(r'[^A-Za-z0-9_]', '_', (name or '').strip()).upper()[:10]
    if name and name[0].isdigit():
        name = ('F' + name)[:10]
    return name


def clean_file_name(name):
    name = re.sub(r'[^A-Za-z0-9_]+', '_', (name or '').strip()).strip('_')
    return name[:40] or 'FEATURES'


def layer(name, geometry, file, color, width=1.0, kind=None, color2=None, color3=None,
          text='', size=9.0, fields=None, anchor='start'):
    style = {'kind': kind or symbols.DEFAULT_KIND[geometry], 'color2': color2 or '#ffffff',
             'color3': color3 or color, 'text': text, 'size': size}
    return {'id': new_id(), 'name': name, 'geometry': geometry, 'file': file,
            'group': '', 'color': color, 'width': width, 'anchor': 'middle' if geometry == 'slope' else anchor,
            'style': style,
            'fields': fields or [], 'targets': {}}


def field(name, type_='text', choices=None, default='', label=None, show=''):
    return {'name': name, 'label': label or name, 'type': type_, 'choices': list(choices or []), 'labels': {},
            'default': default, 'show': show}


def _groups():
    table = (
        ('Field marks', 'Slope Arrow, Falling Corner, CMT, Den, Wildlife Tree, Nest, Blowdown, Rock, '
                        'Trappers Cabin, Slide, Swamp'),
        ('Roads and landings', 'Existing Road, Existing Road - Upgrade, Proposed Permanent Road, '
                               'Proposed Temporary Road, Existing Culvert, Proposed Culvert, '
                               'Proposed Permanent Landing, Proposed Temporary Landing, Existing Landing, '
                               'Proposed Heli Landing, Existing Heli Landing'),
        ('Streams', 'Classifiable Stream, NCD, Reach Break'),
        ('Harvest system', 'Roadside Harvest, Yarding Direction, Skid Direction, Deflection Line, '
                           'Existing Trail, Proposed Backspar Trail, Proposed Skid Trail, '
                           'Proposed Yarding Trail, Skid Bridge, Tail Tree, Tower Setting'),
        ('Terrain', 'Embankment, Gully, Ridge'),
        ('Harvest methods', 'Mechanical Fall, Hand Fall, Ground Skidding, Skidder Swing, Hoe Chuck, Grapple Yarding, '
                            'Cable Yarding, Heli Yarding, Partial Cut'),
        ('Block and reserves', 'Block Boundary, Non Productive, Other Reserve, Wildlife Tree Reserve, RMZ, '
                               'Machine Free Zone, Sensitive Soils, Steep Slopes, Caution Area'),
    )
    return {name.strip(): group for group, names in table for name in names.split(',')}


DEFAULT_GROUPS = _groups()
BOTTOM = 'Block and reserves'       # everything else on a plan sits on these, so they go last
METHODS = 'Harvest methods'


def legend_schema():
    """The logging plan legend items, drawn with the legend's own symbology."""
    P, L, G = 'point', 'line', 'polygon'
    hp, hl, hg = 'HARVEST_POINT', 'HARVEST_LINE', 'HARVEST_POLYGON'
    K = '#000000'
    red, grn = '#ff7878', '#a0ff64'
    layers = [
        layer('Slope Arrow', 'slope', 'SLOPE_POINT', K, 1.0, 'slope', size=SLOPE_LENGTH,
              fields=[field('SLOPE_PCT', 'number')]),
        layer('Falling Corner', P, hp, '#55ff00', kind='square', color2='#2d8c00', size=7.5,
              fields=[field('FC_NUM', 'text')]),
        # polygons
        layer('Block Boundary', G, hg, K, 2.2, 'outline'),
        layer('Non Productive', G, hg, K, 0.7, 'hatch_fill', '#e1c81e', '#ffffff'),
        layer('Other Reserve', G, hg, K, 0.7, 'hatch_fill', '#dc9a64', '#7a1010'),
        layer('Wildlife Tree Reserve', G, hg, K, 1.0, 'hatch_fill', '#55ff00', '#7a1010'),
        layer('Hand Fall', G, hg, '#f0a01e', 1.2, 'hatch', None, '#f0a01e'),
        layer('Hoe Chuck', G, hg, '#aaaa14', 1.2, 'hatch', None, '#aaaa14'),
        layer('Sensitive Soils', G, hg, K, 1.6, 'hatch', None, '#2d2d2d'),
        layer('Caution Area', G, hg, K, 0.7, 'dots', None, K),
        layer('Machine Free Zone', G, hg, '#f014c8', 1.0, 'fill', '#ff6ee6'),
        layer('RMZ', G, hg, '#14aa8c', 1.6, 'hatch', None, '#14aa8c'),
        # roads
        layer('Existing Road', L, 'ROADS', '#00c83c', 1.0, 'double_dashed'),
        layer('Existing Road - Upgrade', L, 'ROADS', '#00c83c', 1.0, 'double_dashed_band', '#96f0c8'),
        layer('Proposed Permanent Road', L, 'ROADS', '#ff1e1e', 1.0, 'double_dashed'),
        layer('Proposed Temporary Road', L, 'ROADS', '#ff1e1e', 1.0, 'double_dashed_x'),
        layer('Existing Culvert', P, 'ROAD_POINT', '#ffb4b4', kind='culvert', color2=K, size=10.5,
              fields=[field('DIAM_MM', 'number', default='500')]),
        layer('Proposed Culvert', P, 'ROAD_POINT', '#ffff00', kind='culvert', color2='#1e78ff', size=10.5,
              fields=[field('DIAM_MM', 'number', default='500')]),
        layer('Proposed Permanent Landing', P, 'ROAD_POINT', red, kind='letter_square', color2='#c81e1e', text='P', size=11),
        layer('Proposed Temporary Landing', P, 'ROAD_POINT', red, kind='letter_square', color2='#c81e1e', text='T', size=11),
        layer('Existing Landing', P, 'ROAD_POINT', grn, kind='letter_square', color2='#2a8c14', text='E', size=11),
        layer('Proposed Heli Landing', P, 'ROAD_POINT', red, kind='letter_square', color2='#c81e1e', text='H', size=11),
        layer('Existing Heli Landing', P, 'ROAD_POINT', grn, kind='letter_square', color2='#2a8c14', text='H', size=11),
        # water
        layer('Classifiable Stream', L, 'CB_STREAM', '#0078ff', 1.1, 'solid'),
        layer('NCD', L, 'CB_STREAM', '#0078ff', 1.1, 'long_dash'),
        layer('Reach Break', P, 'STREAM_POINT', '#0a2878', kind='reach', size=12),
        layer('Swamp', P, hp, '#78c83c', kind='swamp', size=12),
        # harvest points
        layer('CMT', P, hp, '#00ff00', kind='asterisk', size=10),
        layer('Den', P, hp, '#c47a4a', kind='den', size=12),
        layer('Wildlife Tree', P, hp, '#5ab478', kind='burst', color2='#3c9660', size=12),
        layer('Nest', P, hp, '#aa7800', kind='circle', color2='#aa7800', size=11),
        layer('Blowdown', P, hp, '#f5f578', kind='star_circle', size=12),
        layer('Rock', P, hp, K, kind='hash', size=10),
        layer('Trappers Cabin', P, hp, K, kind='house', size=12),
        layer('Slide', P, hp, '#ff6400', kind='warning', size=12),
        layer('Skid Bridge', P, hp, K, kind='cross', size=9),
        layer('Tail Tree', P, hp, '#ffff00', kind='spoke_circle', size=10.5),
        layer('Tower Setting', P, hp, red, kind='letter_circle', color2=K, text='T', size=12),
        # harvest lines
        layer('Roadside Harvest', L, hl, '#50007a', 1.6, 'dashed'),
        layer('Yarding Direction', L, hl, '#ff0000', 1.2, 'arrow'),
        layer('Skid Direction', L, hl, '#c800ff', 1.2, 'arrow'),
        layer('Deflection Line', L, hl, '#444444', 0.8, 'solid'),
        layer('Existing Trail', L, hl, '#2a7800', 1.0, 'dashed'),
        layer('Proposed Backspar Trail', L, hl, '#7a2800', 1.3, 'dashed'),
        layer('Proposed Skid Trail', L, hl, '#ff0000', 1.0, 'dashed'),
        layer('Proposed Yarding Trail', L, hl, '#7a0000', 0.8, 'double_dashed'),
        layer('Embankment', L, hl, '#ff5a00', 1.0, 'ticks'),
        layer('Gully', L, hl, K, 1.3, 'gully'),
        layer('Ridge', L, hl, K, 1.5, 'ridge'),
    ]
    layers += _new_types()
    for lyr in layers:
        lyr['group'] = DEFAULT_GROUPS.get(lyr['name'], 'Other')
    order = list(dict.fromkeys(DEFAULT_GROUPS.values()))
    layers.sort(key=lambda l: order.index(l['group']) if l['group'] in order else len(order))
    return {'format': FORMAT, 'version': 3, 'name': 'Logging Plan', 'layers': layers}


def _new_types():
    """Types added to the logging plan list after its legend was drawn up. Hatch colours are all different."""
    hg = 'HARVEST_POLYGON'
    out = [layer(name, 'polygon', hg, color, 1.2, 'hatch', None, color) for name, color in (
        ('Mechanical Fall', '#2f9e44'), ('Ground Skidding', '#a0522d'), ('Skidder Swing', '#e8590c'), ('Grapple Yarding', '#1971c2'),
        ('Cable Yarding', '#e03131'), ('Heli Yarding', '#7048e8'), ('Partial Cut', '#0ca678'), ('Steep Slopes', '#5b6470'))]
    for lyr in out:
        lyr['id'] = hashlib.sha1(('Logging Plan|' + lyr['name']).encode('utf-8')).hexdigest()[:8]
    return out


def refine(schema, add=True):
    """A logging plan list brought up to date: harvest methods in their own group, the block and reserves last.

    Returns None when it is not that kind of list or already is. `add` puts in the newer types as well.
    """
    names = {l['name'] for l in schema['layers']}
    if not {'Hand Fall', 'Hoe Chuck', 'Block Boundary'} <= names or METHODS in groups(schema):
        return None
    out = copy.deepcopy(schema)
    for lyr in out['layers']:
        if lyr.get('group') in ('Block and reserves', 'Harvest system'):        # never a group the person made
            lyr['group'] = DEFAULT_GROUPS.get(lyr['name'], lyr['group'])
    if add:
        taken = {l['id'] for l in out['layers']}
        out['layers'] += [dict(l, group=DEFAULT_GROUPS[l['name']]) for l in _new_types() if l['name'] not in names and l['id'] not in taken]
    order = list(dict.fromkeys(DEFAULT_GROUPS.values()))
    own = [g for g in groups(out) if g not in order]
    order = order[:-1] + own + order[-1:]
    within = list(DEFAULT_GROUPS)
    was = {l['id']: i for i, l in enumerate(out['layers'])}
    out['layers'].sort(key=lambda l: (order.index(group_of(l)),
                                      within.index(l['name']) if group_of(l) in (METHODS, BOTTOM) and l['name'] in within else len(within), was[l['id']]))
    return normalise(out)


def default_schema():
    """The built-in list: the legend's feature types and symbols, with no database attached."""
    try:
        import default_list
        base = normalise(default_list.load())
        return refine(base) or base
    except Exception:
        return normalise(legend_schema())


def _project_fields(raw):
    out, names = [], set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        name = re.sub(r'[^A-Za-z0-9_]', '_', str(item.get('name') or '').strip())[:64]
        if not name or name in names:
            continue
        names.add(name)
        out.append({'name': name, 'label': str(item.get('label') or name), 'block': bool(item.get('block')), 'ask': item.get('ask') is not False,
                    'choices': [str(c) for c in item.get('choices') or [] if str(c).strip()]})
    if out and not any(i['block'] for i in out):
        out[0]['block'] = True
    return out or copy.deepcopy(PLAIN_PROJECT)


def _databases(raw):
    out = []
    for d in raw if isinstance(raw, list) else []:
        if not isinstance(d, dict) or not str(d.get('name') or '').strip() or not isinstance(d.get('classes'), dict):
            continue
        classes = {}
        for cname, c in d['classes'].items():
            if not isinstance(c, dict) or c.get('geometry') not in ('point', 'line', 'polygon'):
                continue
            fields = []
            for f in c.get('fields') or []:
                if isinstance(f, dict) and f.get('name') and f.get('type') in ('text', 'int', 'double', 'date'):
                    item = {'name': str(f['name']), 'type': f['type']}
                    if f['type'] == 'text':
                        item['length'] = int(f.get('length') or 255)
                    if f.get('domain'):
                        item['domain'] = str(f['domain'])
                    fields.append(item)
            classes[str(cname)] = {'geometry': c['geometry'], 'fields': fields}
        project = {str(k): str(v) for k, v in (d.get('project') or {}).items()} if isinstance(d.get('project'), dict) else {}
        out.append({'name': str(d['name']).strip(), 'project': project, 'classes': classes})
    return out


def _targets(raw, databases):
    names = {d['name']: d for d in databases}
    out = {}
    for db, t in (raw.items() if isinstance(raw, dict) else []):
        if db in names and isinstance(t, dict) and t.get('file') in names[db]['classes']:
            fixed = t.get('fixed') if isinstance(t.get('fixed'), dict) else {}
            out[db] = {'file': t['file'], 'fixed': {str(k): str(v) for k, v in fixed.items()}}
    return out


def normalise(schema):
    schema = upgrade(schema)
    """Fill in anything missing so older or hand-edited lists still load."""
    if not isinstance(schema, dict) or not isinstance(schema.get('layers'), list):
        raise ValueError('This is not a GlyphPDF feature list.')
    databases = _databases(schema.get('databases'))
    out = {'format': FORMAT, 'version': 4, 'name': str(schema.get('name') or 'Feature list'),
           'project_fields': _project_fields(schema.get('project_fields')), 'databases': databases, 'layers': []}
    try:
        out['revision'] = int(schema.get('revision') or 0)
    except (TypeError, ValueError):
        out['revision'] = 0
    seen = set()
    for raw in schema['layers']:
        if not isinstance(raw, dict) or not str(raw.get('name', '')).strip():
            continue
        geom = raw.get('geometry') if raw.get('geometry') in GEOMETRIES else 'point'
        lid = str(raw.get('id') or new_id())
        while lid in seen:
            lid = new_id()
        seen.add(lid)
        color = str(raw.get('color') or '#ff3030')
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
            color = '#ff3030'
        fields = []
        names = set()
        for f in raw.get('fields') or []:
            if not isinstance(f, dict):
                continue
            nm = clean_field_name(f.get('name'))
            if not nm or nm in names or nm in RESERVED:
                continue
            names.add(nm)
            choices = [str(c) for c in (f.get('choices') or []) if str(c).strip()]
            labels = f.get('labels') if isinstance(f.get('labels'), dict) else {}
            fields.append({'name': nm, 'label': str(f.get('label') or nm),
                           'type': 'number' if f.get('type') == 'number' else 'text', 'choices': choices,
                           'labels': {str(k): str(v) for k, v in labels.items() if str(k) in choices},
                           'default': str(f.get('default') or ''), 'show': str(f.get('show') or '')})
        try:
            width = max(0.25, min(8.0, float(raw.get('width') or 1)))
        except (TypeError, ValueError):
            width = 1.0
        lyr = {'id': lid, 'name': str(raw['name']).strip(), 'geometry': geom,
               'file': clean_file_name(raw.get('file') or raw['name']), 'color': color,
               'width': width, 'arrow': bool(raw.get('arrow')) and geom == 'line',
               # a slope point always sits at the centre of the line that was drawn
               'anchor': 'middle' if geom == 'slope' else 'start',
               'group': str(raw['group']).strip()[:40] if 'group' in raw
               else DEFAULT_GROUPS.get(str(raw['name']).strip(), ''),
               'style': raw.get('style') if isinstance(raw.get('style'), dict) else {},
               'fields': fields, 'targets': _targets(raw.get('targets'), databases)}
        st = symbols.style_of(lyr)
        for key in ('color2', 'color3'):
            if not re.fullmatch(r'#[0-9a-fA-F]{6}', str(st[key])):
                st[key] = color
        try:
            st['size'] = max(4.0, min(30.0, float(st['size'])))
        except (TypeError, ValueError):
            st['size'] = 9.0
        st['text'] = str(st['text'])[:2]
        if geom == 'slope' and st['size'] == 9.0:
            st['size'] = SLOPE_LENGTH   # lists saved before arrows had a fixed length
        lyr['style'] = {k: st[k] for k in ('kind', 'color2', 'color3', 'text', 'size')}
        del lyr['arrow']
        out['layers'].append(lyr)
    return out


def upgrade(raw):
    """Lists saved before symbology existed: give types the legend symbol of the same name."""
    if not isinstance(raw, dict) or raw.get('version', 1) >= 2 or not isinstance(raw.get('layers'), list):
        return raw
    legend = {l['name'].lower(): l for l in legend_schema()['layers']}
    for lyr in raw['layers']:
        if not isinstance(lyr, dict) or lyr.get('style'):
            continue
        match = legend.get(str(lyr.get('name', '')).lower())
        if match and match['geometry'] == lyr.get('geometry'):
            lyr['color'], lyr['width'] = match['color'], match['width']
            lyr['style'] = dict(match['style'])
            lyr.pop('arrow', None)
        else:
            lyr['width'] = 1.0
    return raw


def validate(schema):
    """Return a list of problems (empty when the list is fine)."""
    problems = []
    names = set()
    files = {}
    for lyr in schema['layers']:
        low = lyr['name'].lower()
        if low in names:
            problems.append('Two feature types are both named "%s".' % lyr['name'])
        names.add(low)
        key = lyr['file'].lower()
        kind = lyr['geometry']
        if key in files and files[key] != kind:
            problems.append('Shapefile "%s" mixes %s and %s features. A shapefile holds one geometry type.'
                            % (lyr['file'], files[key], kind))
        files.setdefault(key, kind)
    if not schema['layers']:
        problems.append('The feature list is empty.')
    return problems


def load(path):
    with open(path, 'r', encoding='utf-8') as handle:
        return normalise(json.load(handle))


def save(schema, path):
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(schema, handle, indent=1)


def merge_keep_used(new, old, used_ids):
    """Adopt `new`, but keep any old feature type that still has drawn features.

    Returns (schema, id_map) where id_map re-points features whose type matched
    a new type by name rather than id.
    """
    new = copy.deepcopy(new)
    ids = {l['id'] for l in new['layers']}
    by_name = {l['name'].lower(): l for l in new['layers']}
    id_map = {}
    for lyr in old['layers']:
        if lyr['id'] not in used_ids or lyr['id'] in ids:
            continue
        match = by_name.get(lyr['name'].lower())
        if match and match['geometry'] == lyr['geometry']:
            id_map[lyr['id']] = match['id']
        else:
            new['layers'].append(copy.deepcopy(lyr))
    return new, id_map


def slope_points(anchor_pt, direction, lyr):
    """The two stored points of a slope arrow: fixed length, pointing along `direction`.

    `anchor_pt` is where the slope point itself sits (start, middle or end of the
    arrow, as the feature type says). Returns None when there is no direction.
    """
    dx, dy = direction
    ln = (dx * dx + dy * dy) ** 0.5
    if ln < 1e-9:
        return None
    ux, uy = dx / ln, dy / ln
    length = float((lyr.get('style') or {}).get('size') or SLOPE_LENGTH)
    back = {'start': 0.0, 'middle': 0.5, 'end': 1.0}.get(lyr.get('anchor', 'start'), 0.0) * length
    x0, y0 = anchor_pt[0] - ux * back, anchor_pt[1] - uy * back
    return [[x0, y0], [x0 + ux * length, y0 + uy * length]]


def slope_anchor(pts, lyr):
    t = {'start': 0.0, 'middle': 0.5, 'end': 1.0}.get(lyr.get('anchor', 'start'), 0.0)
    return (pts[0][0] + (pts[-1][0] - pts[0][0]) * t, pts[0][1] + (pts[-1][1] - pts[0][1]) * t)


def group_of(lyr):
    return lyr.get('group') or 'Other'


def arrange(schema, how, counts=None):
    """A copy of the list in another order: 'name', 'kind' (points, lines, areas) or 'used' (most drawn first)."""
    out = copy.deepcopy(schema)
    rank = {n: i for i, n in enumerate(groups(schema))}
    kinds, counts = {'point': 0, 'slope': 0, 'line': 1, 'polygon': 2}, counts or {}
    totals = {}
    for l in out['layers']:
        totals[group_of(l)] = totals.get(group_of(l), 0) + counts.get(l['id'], 0)
    keys = {'name': lambda l: (group_of(l).lower() == BOTTOM.lower(), group_of(l).lower(), l['name'].lower()),
            'kind': lambda l: (rank[group_of(l)], kinds[l['geometry']], l['name'].lower()),
            'used': lambda l: (group_of(l).lower() == BOTTOM.lower(), -totals[group_of(l)], rank[group_of(l)], -counts.get(l['id'], 0), l['name'].lower())}
    out['layers'].sort(key=keys[how])
    return out


def move(schema, what, where, after=False):
    """A copy of the list with a type or group moved next to another.

    `what` and `where` are a type's id, or 'group:<name>'. A type dropped on a group or on a
    type in another group joins that group. Groups only move among groups.
    """
    out = copy.deepcopy(schema)
    order = groups(out)
    by = {l['id']: l for l in out['layers']}
    if what.startswith('group:'):
        name = what[6:]
        to = where[6:] if where.startswith('group:') else group_of(by[where])
        if name == to:
            return out
        order.remove(name)
        order.insert(order.index(to) + (1 if after else 0), name)
    else:
        lyr = by[what]
        if where == what:
            return out
        out['layers'].remove(lyr)
        if where.startswith('group:'):
            lyr['group'] = where[6:]
            at = next((i for i, l in enumerate(out['layers']) if group_of(l) == where[6:]), len(out['layers']))
        else:
            lyr['group'] = by[where].get('group', '')
            at = out['layers'].index(by[where]) + (1 if after else 0)
        out['layers'].insert(at, lyr)
    out['layers'].sort(key=lambda l: order.index(group_of(l)))
    return out


def sink(schema, name=None):
    """A copy with one group at the bottom of the list (the block and its reserves, which everything else sits on)."""
    out = copy.deepcopy(schema)
    out['layers'].sort(key=lambda l: group_of(l) == (name or BOTTOM))
    return out


def groups(schema):
    """Group names in the order they first appear."""
    return list(dict.fromkeys(group_of(l) for l in schema['layers']))


def subset(schema, wanted, name=None):
    """A copy of the list holding only the chosen groups."""
    out = copy.deepcopy(schema)
    out['layers'] = [l for l in out['layers'] if group_of(l) in wanted]
    if name:
        out['name'] = name
    return out


def without_databases(schema):
    """The list without any office database setup."""
    return subset_used(schema, {l['id'] for l in schema['layers']})


def subset_used(schema, layer_ids):
    """Only the given feature types, without any office database mapping: for files that leave the office."""
    out = copy.deepcopy(schema)
    out['layers'] = [dict(l, targets={}) for l in out['layers'] if l['id'] in layer_ids]
    out['databases'] = []
    return out


def add_missing(current, extra):
    """Add the feature types of `extra` that `current` does not already have (matched by name)."""
    out = copy.deepcopy(current)
    have = {l['name'].lower() for l in out['layers']}
    ids = {l['id'] for l in out['layers']}
    added = 0
    for lyr in extra['layers']:
        if lyr['name'].lower() in have:
            continue
        lyr = copy.deepcopy(lyr)
        if lyr['id'] in ids:
            lyr['id'] = new_id()
        out['layers'].append(lyr)
        added += 1
    return out, added


def block_field(schema):
    """Name of the project field that holds the block name."""
    for item in schema.get('project_fields') or PLAIN_PROJECT:
        if item.get('block'):
            return item['name']
    return 'Block'


def job_field(schema):
    """(label, word, ask): what this list calls the job a map belongs to, e.g. ('Block name', 'block', True)."""
    item = next((i for i in schema.get('project_fields') or PLAIN_PROJECT if i.get('block')), PLAIN_PROJECT[0])
    label = item.get('label') or item['name']
    word = re.sub(r'\s+name$', '', label, flags=re.I)
    return label, word if word.isupper() else word.lower(), item.get('ask', True)


def is_old_builtin(raw):
    """True for the built-in list as saved by a version that had no database mappings."""
    return (isinstance(raw, dict) and raw.get('name') == 'Logging Plan'
            and not raw.get('databases') and raw.get('version', 1) < 4)


def adopt_builtin(old, features):
    """Move a project from an old built-in list to the current one, matching feature types by name."""
    used = {f['layer'] for f in features}
    new, id_map = merge_keep_used(default_schema(), normalise(copy.deepcopy(old)), used)
    for f in features:
        f['layer'] = id_map.get(f['layer'], f['layer'])
        if 'SLOPE_PCT' in f.get('attrs', {}):
            f['attrs'].setdefault('SLOPE', f['attrs'].pop('SLOPE_PCT'))
    return normalise(new)


def describe_target(target):
    """One line of text for the editor: CLASS | Field=value; Field=value"""
    return '%s | %s' % (target['file'], '; '.join('%s=%s' % kv for kv in target.get('fixed', {}).items()))


def parse_target(text, database):
    """Inverse of describe_target. Returns (target or None, error or None)."""
    text = text.strip()
    if not text:
        return None, None
    cls, _, rest = text.partition('|')
    cls = cls.strip()
    match = next((c for c in database['classes'] if c.lower() == cls.lower()), None)
    if not match:
        return None, '%s has no feature class "%s" in this list.' % (database['name'], cls)
    names = {f['name'].lower(): f['name'] for f in database['classes'][match]['fields']}
    fixed = {}
    for part in rest.split(';'):
        if not part.strip():
            continue
        key, eq, val = part.partition('=')
        if not eq or key.strip().lower() not in names:
            return None, '%s has no field "%s".' % (match, key.strip())
        fixed[names[key.strip().lower()]] = val.strip()
    return {'file': match, 'fixed': fixed}, None


def keep_codes(target, before):
    """Some databases have codes ending in a space. Editing a mapping as text must not trim them."""
    for name, value in target['fixed'].items():
        was = ((before or {}).get('fixed') or {}).get(name)
        if was is not None and was.strip() == value:
            target['fixed'][name] = was
    return target
