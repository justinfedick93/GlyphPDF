"""Ask the real terrain service and compare with its own slope layer. Needs internet; not part of the unit tests."""
import math
import re
import sys
import time
import urllib.request

import maps  # noqa: F401  (sets the import path)
import geo
import lidar

SPOTS = {'North Shore': (-123.0800, 49.3700), 'Revelstoke': (-118.3850, 51.6320), 'Enderby': (-119.1300, 50.5500),
         'Shuswap': (-119.0600, 50.5300), 'Selkirks': (-118.3000, 51.0300),
         'Kootenay BC': (-118.1000, 49.8500), 'Slocan BC': (-117.5000, 49.8500)}


def theirs(lon, lat, layer):
    """The service's own value for one cell, through its map service."""
    x, y = lidar.CANADA.fwd(lon, lat)
    url = ('https://datacube.services.geo.ca/ows/elevation?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetFeatureInfo&LAYERS=%s&QUERY_LAYERS=%s'
           '&STYLES=&CRS=EPSG:3979&BBOX=%d,%d,%d,%d&WIDTH=31&HEIGHT=31&I=15&J=15&INFO_FORMAT=text/plain&FORMAT=image/png') % (
               layer, layer, x - 15, y - 15, x + 16, y + 16)
    try:
        with urllib.request.urlopen(url, timeout=40) as resp:
            text = resp.read(5000).decode('utf-8', 'replace')
    except OSError as exc:
        return str(exc)
    return ' '.join(re.sub(r'<[^>]*>', ' ', text[text.rfind('</gml:MultiPolygon>'):]).split())[:80]


good = 0
for name, (lon, lat) in SPOTS.items():
    began = time.time()
    try:
        ours = lidar.slope_at(lon, lat)
    except lidar.NoLidar as exc:
        print('LIDAR %-12s %s | their elevation: %s' % (name, exc, theirs(lon, lat, 'dtm')))
        continue
    except ValueError as exc:
        print('LIDAR %-12s failed: %s' % (name, exc))
        continue
    print('LIDAR %-12s %.1f%% (%.1f degrees) toward %.0f, misfit %.2f m in %.1f s | their single-cell slope: %s, elevation: %s | %s' % (
        name, ours['percent'], math.degrees(math.atan(ours['percent'] / 100)), ours['downhill'], ours['rough'],
        time.time() - began, theirs(lon, lat, 'dtm-slope'), theirs(lon, lat, 'dtm'), ours['source']))
    good += 1
print('LIDAR', good, 'of', len(SPOTS), 'spots answered with a slope')
sys.exit(0 if good else 1)
