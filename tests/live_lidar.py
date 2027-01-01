"""Ask the real terrain service and compare with its own slope layer. Needs internet; not part of the unit tests."""
import math
import statistics
import sys

import maps  # noqa: F401  (sets the import path)
import geo
import lidar

SPOTS = {'North Shore': (-123.0800, 49.3700), 'Revelstoke': (-118.3850, 51.6320), 'Enderby': (-119.1300, 50.5500),
         'Shuswap': (-119.0600, 50.5300), 'Selkirks': (-118.3000, 51.0300)}


def theirs(lon, lat, layer):
    """The service's own value at one spot, averaged over the same circle, or None."""
    x, y = lidar.CANADA.fwd(lon, lat)
    url = lidar.request_url(x, y, lidar.RADIUS).replace('IDENTIFIER=dtm', 'IDENTIFIER=' + layer)
    try:
        cells = lidar.read_grid(lidar.fetch(url))
    except ValueError as exc:
        return str(exc)
    near = [z for cx, cy, z in cells if math.hypot(cx - x, cy - y) <= lidar.RADIUS]
    return '%.1f' % statistics.mean(near) if near else None


good = 0
for name, (lon, lat) in SPOTS.items():
    try:
        ours = lidar.slope_at(lon, lat)
    except lidar.NoLidar as exc:
        print('LIDAR %-12s %s' % (name, exc))
        continue
    except ValueError as exc:
        print('LIDAR %-12s failed: %s' % (name, exc))
        continue
    print('LIDAR %-12s %.1f%% (%.1f degrees) toward %.0f, misfit %.2f m | their slope layer, mean: %s, aspect: %s' % (
        name, ours['percent'], math.degrees(math.atan(ours['percent'] / 100)), ours['downhill'], ours['rough'],
        theirs(lon, lat, 'dtm-slope'), theirs(lon, lat, 'dtm-aspect')))
    good += 1
print('LIDAR', good, 'of', len(SPOTS), 'spots answered with a slope')
sys.exit(0 if good else 1)
