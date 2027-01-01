"""Made-up GeoPDFs and databases for the tests. No client material."""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pypdf
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject,
                           TextStringObject)

import geo

ZONE, E0, N0, METRES = 11, 403000.0, 5720000.0, 1.7638889      # 1:5,000


def geopdf(path, rotate=0, crop=None, georef=True, size=(1224, 792)):
    """A one-page PDF with a grid, some text and a UTM map frame inset 50 points."""
    w, h = size
    out = pypdf.PdfWriter()
    page = out.add_blank_page(w, h)
    n = NameObject
    font = out._add_object(DictionaryObject({n('/Type'): n('/Font'), n('/Subtype'): n('/Type1'), n('/BaseFont'): n('/Helvetica')}))
    page[n('/Resources')] = DictionaryObject({n('/Font'): DictionaryObject({n('/F1'): font})})
    draw = ['0.8 G 0.5 w'] + ['%d 0 m %d %d l S' % (x, x, h) for x in range(0, w, 60)] + ['0 %d m %d %d l S' % (y, w, y) for y in range(0, h, 60)]
    draw.append('BT /F1 14 Tf 100 %d Td (BLOCK TEST-01) Tj ET' % (h - 100))
    draw.append('3 0 0 3 7 7 cm')       # leave a changed matrix behind, as careless PDFs do
    s = DecodedStreamObject()
    s.set_data('\n'.join(draw).encode())
    page[n('/Contents')] = out._add_object(s)
    if georef:
        box = (50, 50, w - 50, h - 50)
        utm = geo.utm(ZONE)
        gpts = ArrayObject()
        for u, v in ((0, 0), (0, 1), (1, 1), (1, 0)):
            x, y = box[0] + u * (box[2] - box[0]), box[1] + v * (box[3] - box[1])
            lon, lat = utm.inv(E0 + x * METRES, N0 + y * METRES)
            gpts += [FloatObject('%.10f' % lat), FloatObject('%.10f' % lon)]
        unit = ArrayObject(NumberObject(k) for k in (0, 0, 0, 1, 1, 1, 1, 0))
        page[n('/VP')] = ArrayObject([DictionaryObject({
            n('/Type'): n('/Viewport'), n('/BBox'): ArrayObject(FloatObject(v) for v in box),
            n('/Measure'): DictionaryObject({
                n('/Type'): n('/Measure'), n('/Subtype'): n('/GEO'), n('/LPTS'): unit, n('/GPTS'): gpts,
                n('/GCS'): DictionaryObject({n('/Type'): n('/PROJCS'), n('/WKT'): TextStringObject(geo.utm_prj_wkt(ZONE))})})})])
    if rotate:
        page[n('/Rotate')] = NumberObject(rotate)
    if crop:
        page[n('/CropBox')] = ArrayObject(FloatObject(v) for v in crop)
    with open(path, 'wb') as handle:
        out.write(handle)
    return path


def ground(x, y):
    """UTM position of a user-space point of geopdf()."""
    return E0 + x * METRES, N0 + y * METRES


def database(path):
    """A small office GeoPackage with coded values and some data."""
    import gpkg
    classes = [
        {'name': 'FIELDPOINT', 'geometry': 'point', 'fields': [
            {'name': 'Feature', 'type': 'text', 'length': 30}, {'name': 'Percent_', 'type': 'text', 'length': 10},
            {'name': 'Angle', 'type': 'double'}, {'name': 'Plan_Label', 'type': 'text', 'length': 30}],
         'rows': [([(403500.0, 5720500.0)], {'Feature': 'Slope', 'Percent_': '40', 'Angle': 90.0, 'Plan_Label': 'A1'}),
                  ([(403600.0, 5720500.0)], {'Feature': 'Den', 'Plan_Label': 'A1'})]}]
    gpkg.write(path, ZONE, classes)
    return path
