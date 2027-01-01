"""Ready-made feature lists for different kinds of work.

Each is a starting point to draw with straight away and to change in the Feature List
editor. All of them keep the same hidden job field; what it is called, and whether
GlyphPDF asks for it on a new map, belongs to the list.
"""
import hashlib

import schema as sch

NAME = ('NAME', 'Name', 'text', (), '{}')
NOTES = ('NOTES', 'Notes', 'text', (), '')
DATE = ('DATE', 'Date', 'text', (), '')
WHO = ('OBSERVER', 'Seen by', 'text', (), '')
STATUS = ('STATUS', 'Status', 'text', ('Open', 'In progress', 'Done'), '')

# (group, [(type name, geometry, colour, width, symbol, second colour, letter, size, fields)])
GENERAL = (
    ('Places', (
        ('Point of Interest', 'point', '#e03131', 1, 'circle', '#ffffff', '', 9, (NAME, NOTES)),
        ('Photo Spot', 'point', '#1971c2', 1, 'letter_circle', '#0b3d6b', 'P', 11, (('PHOTO_NO', 'Photo number', 'text', (), ''), NOTES)),
        ('Structure', 'point', '#343a40', 1, 'house', None, '', 12, (NAME, NOTES)),
        ('Hazard', 'point', '#ff6400', 1, 'warning', None, '', 12, (NAME, NOTES)),
        ('To Do', 'point', '#ffd43b', 1, 'letter_square', '#a87900', '!', 11, (NAME, STATUS, NOTES)))),
    ('Lines', (
        ('Route', 'line', '#1971c2', 1.8, 'solid', None, '', 9, (NAME, NOTES)),
        ('Proposed Route', 'line', '#1971c2', 1.5, 'dashed', None, '', 9, (NAME, NOTES)),
        ('Fence or Barrier', 'line', '#5f3dc4', 1.2, 'ticks', None, '', 9, (NOTES,)),
        ('Arrow', 'line', '#e03131', 1.5, 'arrow', None, '', 9, (NOTES,)),
        ('Direction', 'slope', '#212529', 1, 'slope', None, '', 14, (('VALUE', 'Value', 'text', (), '{}'),)))),
    ('Areas', (
        ('Boundary', 'polygon', '#212529', 2.2, 'outline', None, '', 9, (NAME, NOTES)),
        ('Area', 'polygon', '#2f9e44', 1.2, 'fill', '#8ce99a', '', 9, (NAME, NOTES)),
        ('Work Area', 'polygon', '#f08c00', 1.2, 'hatch', None, '', 9, (NAME, STATUS, NOTES)),
        ('Keep Out', 'polygon', '#e03131', 1.6, 'hatch', None, '', 9, (NAME, NOTES)))))

SITE = (
    ('Inspection', (
        ('Issue', 'point', '#e03131', 1, 'letter_circle', '#7a1010', '!', 12, (
            ('ISSUE_NO', 'Issue number', 'text', (), '{}'), ('PRIORITY', 'Priority', 'text', ('High', 'Medium', 'Low'), ''), STATUS, NOTES)),
        ('Photo Spot', 'point', '#1971c2', 1, 'letter_circle', '#0b3d6b', 'P', 11, (('PHOTO_NO', 'Photo number', 'text', (), ''), NOTES)),
        ('Safety Hazard', 'point', '#ff6400', 1, 'warning', None, '', 12, (NAME, NOTES)),
        ('Test Location', 'point', '#2f9e44', 1, 'cross', None, '', 10, (('TEST_ID', 'Test ID', 'text', (), '{}'), ('RESULT', 'Result', 'text', ('Pass', 'Fail'), '')))),),
    ('Utilities', tuple((name, 'line', color, 1.6, kind, None, '', 9, (('SIZE', 'Size', 'text', (), ''), ('DEPTH_M', 'Depth (m)', 'number', (), ''), NOTES))
                        for name, color, kind in (('Water Line', '#1971c2', 'solid'), ('Sewer Line', '#2f9e44', 'solid'), ('Storm Drain', '#0ca678', 'dashed'),
                                                  ('Gas Line', '#f0b400', 'solid'), ('Electrical Line', '#e03131', 'solid'), ('Telecom Line', '#f76707', 'solid')))
     + (('Manhole or Valve', 'point', '#495057', 1, 'spoke_circle', None, '', 10, (('ASSET_ID', 'Asset ID', 'text', (), '{}'), NOTES)),)),
    ('Site', (
        ('Site Boundary', 'polygon', '#212529', 2.2, 'outline', None, '', 9, (NAME,)),
        ('Excavation', 'polygon', '#a0522d', 1.2, 'hatch', None, '', 9, (('DEPTH_M', 'Depth (m)', 'number', (), ''), NOTES)),
        ('Staging Area', 'polygon', '#1971c2', 1.2, 'fill', '#a5d8ff', '', 9, (NAME, NOTES)),
        ('Exclusion Zone', 'polygon', '#e03131', 1.6, 'hatch', None, '', 9, (NAME, NOTES)),
        ('Temporary Fence', 'line', '#5f3dc4', 1.2, 'ticks', None, '', 9, (NOTES,)),
        ('Haul Route', 'line', '#a0522d', 1.4, 'arrow', None, '', 9, (NOTES,)),
        ('Access Road', 'line', '#495057', 1, 'double_dashed', None, '', 9, (NAME, NOTES)))))

FIELD = (
    ('Observations', (
        ('Sample Site', 'point', '#1971c2', 1, 'cross', None, '', 10, (
            ('SAMPLE_ID', 'Sample ID', 'text', (), '{}'), ('TYPE', 'Sample type', 'text', ('Water', 'Soil', 'Vegetation', 'Other'), ''), DATE, NOTES)),
        ('Wildlife Sighting', 'point', '#2f9e44', 1, 'circle', '#14532d', '', 10, (
            ('SPECIES', 'Species', 'text', (), '{}'), ('HOW_MANY', 'How many', 'number', (), ''), DATE, WHO, NOTES)),
        ('Nest or Den', 'point', '#aa7800', 1, 'den', None, '', 12, (('SPECIES', 'Species', 'text', (), '{}'), ('ACTIVE', 'Active', 'text', ('Yes', 'No', 'Unknown'), ''), NOTES)),
        ('Invasive Plant', 'point', '#c2255c', 1, 'burst', '#7a1038', '', 11, (
            ('SPECIES', 'Species', 'text', (), '{}'), ('COVER_PCT', 'Cover (%)', 'number', (), ''), NOTES)),
        ('Photo Spot', 'point', '#495057', 1, 'letter_circle', '#212529', 'P', 11, (('PHOTO_NO', 'Photo number', 'text', (), ''), NOTES)),
        ('Transect', 'line', '#7048e8', 1.4, 'dashed', None, '', 9, (('TRANSECT_ID', 'Transect ID', 'text', (), ''), DATE, NOTES)))),
    ('Water', (
        ('Stream', 'line', '#0078ff', 1.4, 'solid', None, '', 9, (NAME, NOTES)),
        ('Ditch or Drain', 'line', '#0078ff', 1.1, 'long_dash', None, '', 9, (NOTES,)),
        ('Flow Direction', 'slope', '#0078ff', 1, 'slope', None, '', 14, (('NOTE', 'Note', 'text', (), '{}'),)),
        ('Culvert', 'point', '#ffb4b4', 1, 'culvert', '#000000', '', 10.5, (('DIAM_MM', 'Diameter (mm)', 'number', (), ''), NOTES)),
        ('Erosion', 'point', '#ff6400', 1, 'warning', None, '', 12, (NOTES,)),
        ('Wetland', 'polygon', '#0ca678', 1.2, 'hatch_fill', '#0ca678', '', 9, (NAME, NOTES)))),
    ('Areas', (
        ('Study Area', 'polygon', '#212529', 2.2, 'outline', None, '', 9, (NAME,)),
        ('Habitat', 'polygon', '#2f9e44', 1.2, 'fill', '#8ce99a', '', 9, (('TYPE', 'Habitat type', 'text', (), ''), NOTES)),
        ('Riparian Buffer', 'polygon', '#14aa8c', 1.6, 'hatch', None, '', 9, (('WIDTH_M', 'Width (m)', 'number', (), ''), NOTES)),
        ('Disturbance', 'polygon', '#a0522d', 1.2, 'dots', None, '', 9, (NOTES,)))))

LAND = (
    ('Property', (
        ('Property Boundary', 'polygon', '#e03131', 2.2, 'outline', None, '', 9, (NAME, ('LOT', 'Lot or title', 'text', (), ''), NOTES)),
        ('Easement', 'polygon', '#7048e8', 1.2, 'hatch', None, '', 9, (NAME, NOTES)),
        ('Survey Pin', 'point', '#212529', 1, 'cross', None, '', 9, (('PIN_ID', 'Pin ID', 'text', (), '{}'), NOTES)),
        ('Fence', 'line', '#5f3dc4', 1.2, 'ticks', None, '', 9, (('CONDITION', 'Condition', 'text', ('Good', 'Needs repair', 'Down'), ''), NOTES)),
        ('Gate', 'point', '#5f3dc4', 1, 'letter_square', '#3b2387', 'G', 11, (NAME, NOTES)))),
    ('On the land', (
        ('Building', 'point', '#343a40', 1, 'house', None, '', 12, (NAME, NOTES)),
        ('Well', 'point', '#1971c2', 1, 'letter_circle', '#0b3d6b', 'W', 11, (NAME, ('DEPTH_M', 'Depth (m)', 'number', (), ''), NOTES)),
        ('Power Pole', 'point', '#f08c00', 1, 'spoke_circle', None, '', 10, (('POLE_NO', 'Pole number', 'text', (), ''), NOTES)),
        ('Pipe or Cable', 'line', '#f76707', 1.4, 'dashed', None, '', 9, (('CARRIES', 'Carries', 'text', ('Water', 'Power', 'Gas', 'Telecom', 'Other'), ''), NOTES)),
        ('Road', 'line', '#495057', 1, 'double_dashed', None, '', 9, (NAME, NOTES)),
        ('Trail', 'line', '#2a7800', 1.2, 'dashed', None, '', 9, (NAME, NOTES)),
        ('Stream', 'line', '#0078ff', 1.4, 'solid', None, '', 9, (NAME, NOTES)))),
    ('Land use', (
        ('Field or Pasture', 'polygon', '#f0b400', 1.2, 'fill', '#ffec99', '', 9, (NAME, ('CROP', 'Crop or use', 'text', (), ''), NOTES)),
        ('Woodlot', 'polygon', '#2f9e44', 1.2, 'fill', '#8ce99a', '', 9, (NAME, NOTES)),
        ('Water Body', 'polygon', '#0078ff', 1.2, 'fill', '#a5d8ff', '', 9, (NAME,)),
        ('No Spray', 'polygon', '#e03131', 1.4, 'hatch', None, '', 9, (NOTES,)))))

# (list name, what it is for, job field label, ask for it on a new map, types)
LISTS = (
    ('General Markup', 'Places, routes, areas and notes for any map', 'Project name', False, GENERAL),
    ('Logging Plan', 'Falling corners, slopes, roads, streams and harvest areas', 'Block name', True, None),
    ('Site Inspection', 'Issues, photos, utilities, excavation and exclusion zones', 'Site name', True, SITE),
    ('Field Survey', 'Samples, wildlife, plants, water and habitat', 'Survey name', True, FIELD),
    ('Land and Property', 'Boundaries, fences, buildings, wells and land use', 'Property name', True, LAND),
)


def names():
    return [row[0] for row in LISTS]


def build(name):
    """A starter list by name, always with the same ids so that two people's copies match."""
    _, _, label, ask, groups = next(row for row in LISTS if row[0] == name)
    if groups is None:
        return sch.default_schema()
    layers = []
    for group, types in groups:
        for tname, geom, color, width, kind, color2, text, size, fields in types:
            lyr = sch.layer(tname, geom, sch.clean_file_name('%s_%s' % (group, {'slope': 'direction'}.get(geom, geom))), color, width, kind=kind, color2=color2,
                            text=text, size=size, fields=[sch.field(n, t, c, label=lab, show=show) for n, lab, t, c, show in fields])
            lyr['id'] = hashlib.sha1(('%s|%s' % (name, tname)).encode('utf-8')).hexdigest()[:8]
            lyr['group'] = group
            layers.append(lyr)
    return sch.normalise({'format': sch.FORMAT, 'name': name, 'databases': [], 'layers': layers,
                          'project_fields': [{'name': 'Block', 'label': label, 'block': True, 'ask': ask, 'choices': []}]})
