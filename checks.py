"""Look over markups before they are sent: what is missing, doubled or oddly shaped.

Nothing is changed and nothing is blocked; the tech decides.
"""
import collections
import re


def _numbering(name, label):
    """Is this field a number that should be unique, like a falling corner or landing number?"""
    return bool(re.search(r'(^|[ _])(num|number|no|id)([ _.]|$)', (name + ' ' + label).lower()))


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _crosses_itself(ring):
    n = len(ring)
    if n < 4 or n > 1500:
        return False
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            c, d = ring[j], ring[(j + 1) % n]
            if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
                return True
    return False


def review(features, layers, block_field, job=('Block name', 'block', True)):
    """features: export features ({'id', 'layer', 'pts', 'attrs', 'values'}). Returns [(text, [feature ids])]."""
    types = {l['id']: l for l in layers}
    found = collections.OrderedDict()

    def add(text, fid):
        found.setdefault(text, []).append(fid)
    seen, numbers = {}, collections.OrderedDict()
    for f in features:
        lyr = types.get(f['layer'])
        if lyr is None:
            continue
        name, geom, pts = lyr['name'], lyr['geometry'], [tuple(p) for p in f['pts']]
        block = str((f.get('values') or {}).get(block_field, '')).strip()
        if not block and job[2]:
            add('No %s' % (job[0][:1].lower() + job[0][1:] if not job[0][:2].isupper() else job[0]), f['id'])
        if geom == 'slope' and lyr['fields'] and lyr['fields'][0]['type'] == 'number':
            raw = str(f['attrs'].get(lyr['fields'][0]['name'], '')).strip()
            try:
                value = float(raw.rstrip('%').strip()) if raw else None
            except ValueError:
                value = -1
            if value is None:
                add('%s with no percent' % name, f['id'])
            elif not 0 <= value <= 200:
                add('%s with an unlikely percent (%s)' % (name, raw), f['id'])
        elif geom == 'point':
            for fld in lyr['fields']:
                label = fld.get('label') or fld['name']
                if not _numbering(fld['name'], label):
                    continue
                value = str(f['attrs'].get(fld['name'], '')).strip()
                if value:
                    numbers.setdefault((name, label, block, value.lower()), (value, []))[1].append(f['id'])
                else:
                    add('%s with no %s' % (name, label), f['id'])
        elif geom == 'polygon' and _crosses_itself(pts[:-1] if len(pts) > 1 and pts[0] == pts[-1] else pts):
            add('%s whose outline crosses itself' % name, f['id'])
        key = (f['layer'], tuple((round(x, 7), round(y, 7)) for x, y in pts))
        if key in seen:
            add('%s drawn twice in the same place' % name, f['id'])
        seen[key] = f['id']
    for (name, label, block, _), (value, ids) in numbers.items():
        if len(ids) > 1:
            found['%s: %s %s is used %d times%s' % (name, label, value, len(ids), ' in ' + block if block else '')] = ids
    return list(found.items())
