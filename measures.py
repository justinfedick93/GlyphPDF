"""Lengths and areas in the units chosen in Preferences. Exports always stay in metres and hectares."""
import math

FOOT = 0.3048
LENGTHS = {'m': ('Metres', 1.0, 'm'), 'km': ('Kilometres', 1000.0, 'km'), 'ft': ('Feet', FOOT, 'ft'), 'yd': ('Yards', 0.9144, 'yd'),
           'mi': ('Miles', 1609.344, 'mi')}
AREAS = {'ha': ('Hectares', 10000.0, 'ha'), 'm2': ('Square metres', 1.0, 'm²'), 'km2': ('Square kilometres', 1e6, 'km²'),
         'ac': ('Acres', 4046.8564224, 'ac'), 'ft2': ('Square feet', FOOT ** 2, 'sq ft')}


def chosen(settings):
    """(length unit, area unit) from the settings."""
    old = settings.get('units') == 'feet'               # 1.15.0 had one choice, in the document view
    a, b = settings.get('length_unit'), settings.get('area_unit')
    return a if a in LENGTHS else 'ft' if old else 'm', b if b in AREAS else 'ac' if old else 'ha'


def _number(v, small):
    """Enough decimals to be useful, never so many that it looks more exact than it is."""
    return '{:,.{}f}'.format(v, small + 1 if v < 1 else small if v < 100 or small == 2 else 0)


def length(metres, unit='m'):
    return _number(metres / LENGTHS[unit][1], 2 if unit in ('km', 'mi') else 1) + ' ' + LENGTHS[unit][2]


def area(hectares, unit='ha'):
    return _number(hectares * 10000 / AREAS[unit][1], 2 if unit in ('ha', 'ac', 'km2') else 1) + ' ' + AREAS[unit][2]


def on_paper(points, square, settings):
    """A size on the sheet, for a page without a scale. `square` is an area in square points, or None."""
    inches = chosen(settings)[0] in ('ft', 'yd', 'mi')
    if square is not None:
        return '%.2f sq in' % (square / 5184) if inches else '%.1f cm²' % (square * (2.54 / 72) ** 2)
    return '%.2f in' % (points / 72) if inches else '%.0f mm' % (points * 25.4 / 72)


def bearing(a, b):
    """Grid bearing between two UTM points, as it is written in the field: 045°."""
    return '%03d°' % (round(math.degrees(math.atan2(b[0] - a[0], b[1] - a[1]))) % 360)
