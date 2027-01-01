"""Ask the real terrain service and compare with its own slope layer. Needs internet; not part of the unit tests."""
import statistics
import sys

import maps  # noqa: F401  (sets the import path)
import geo
import lidar

SPOTS = ((-118.3000, 51.0300), (-118.2200, 50.9900), (-119.0600, 50.5300), (-119.2500, 50.2700), (-123.0800, 49.3700))

good = 0
for lon, lat in SPOTS:
    try:
        ours = lidar.slope_at(lon, lat)
    except lidar.NoLidar as exc:
        print('%.4f, %.4f  %s' % (lon, lat, exc))
        continue
    x, y = lidar.CANADA.fwd(lon, lat)
    url = lidar.request_url(x, y, lidar.RADIUS)
    layers = {}
    for name in ('dtm-slope', 'dtm-aspect'):
        cells = lidar.read_grid(lidar.fetch(url.replace('IDENTIFIER=dtm', 'IDENTIFIER=' + name)))
        layers[name] = [z for cx, cy, z in cells if (cx - x) ** 2 + (cy - y) ** 2 <= lidar.RADIUS ** 2]
    theirs = statistics.median(layers['dtm-slope'])
    print('%.4f, %.4f  ours %.1f%% toward %.0f (misfit %.2f m)  their slope layer, median %.1f, aspect median %.0f' % (
        lon, lat, ours['percent'], ours['downhill'], ours['rough'], theirs, statistics.median(layers['dtm-aspect'])))
    good += 1
print(good, 'of', len(SPOTS), 'spots have lidar')
sys.exit(0 if good else 1)
