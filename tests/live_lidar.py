"""Temporary: find the request style the terrain service accepts."""
import struct, sys, urllib.request, urllib.error
import maps, lidar
B = 'https://datacube.services.geo.ca/ows/elevation?'
C = 'urn:ogc:def:crs:EPSG::3979'
def go(name, url, headers=None, n=400):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=dict({'User-Agent': 'GlyphPDF'}, **(headers or {}))), timeout=40) as r:
            b = r.read(400000); print('PROBE', name, r.status, r.headers.get('Content-Type'), len(b), b[:n] if b[:1] in b'<{-' else b[:24]); return b
    except urllib.error.HTTPError as e:
        print('PROBE', name, 'HTTP', e.code, e.read(600)); return b''
    except Exception as e:
        print('PROBE', name, repr(e)); return b''
for spot, (lon, lat) in {'vancouver': (-123.08, 49.37), 'revelstoke': (-118.385, 51.632), 'enderby': (-119.13, 50.55)}.items():
    x, y = lidar.CANADA.fwd(lon, lat); x0, y0, x1, y1 = int(x) - 15, int(y) - 15, int(x) + 15, int(y) + 15
    print('PROBE ----', spot, x0, y0)
    base = 'SERVICE=WCS&VERSION=1.1.1&REQUEST=GetCoverage&FORMAT=image/geotiff&IDENTIFIER=dtm&BOUNDINGBOX=%d,%d,%d,%d,%s&GRIDBASECRS=%s' % (x0, y0, x1, y1, C, C)
    go('A offsets', B + base + '&GRIDOFFSETS=1,-1')
    go('B none', B + base)
    b = go('C full', B + base + '&GRIDOFFSETS=1.0,-1.0&GRIDORIGIN=%d.0,%d.0&Gridcs=urn:ogc:def:cs:OGC:0.0:Grid2dSquareCS&gridtype=urn:ogc:def:method:WCS:1.1:2dSimpleGrid' % (x0, y1))
    go('D wcs1.0', B + 'SERVICE=WCS&VERSION=1.0.0&REQUEST=GetCoverage&COVERAGE=dtm&CRS=EPSG:3979&BBOX=%d,%d,%d,%d&RESX=1&RESY=1&FORMAT=image/geotiff' % (x0, y0, x1, y1))
    for layer in ('dtm', 'dtm-slope'):
        go('F info ' + layer, B + 'SERVICE=WMS&VERSION=1.3.0&REQUEST=GetFeatureInfo&LAYERS=%s&QUERY_LAYERS=%s&STYLES=&CRS=EPSG:3979&BBOX=%d,%d,%d,%d&WIDTH=30&HEIGHT=30&I=15&J=15&INFO_FORMAT=text/plain&FORMAT=image/png' % (layer, layer, x0, y0, x1, y1))
    for res in ('1m', '2m'):
        col, row = int((x + 2500000) // 500000) + 1, int((y + 1000000) // 500000) + 1
        u = 'https://canelevation-dem.s3.ca-central-1.amazonaws.com/hrdem-mosaic-%s/%d_%d-mosaic-%s-dtm.tif' % (res, col, row, res)
        b = go('E cog ' + u[-26:], u, {'Range': 'bytes=0-4095'})
        if b[:4] == b'II+\x00':
            p = struct.unpack('<Q', b[8:16])[0]
            if p < 3000:
                n = struct.unpack('<Q', b[p:p + 8])[0]
                print('PROBE tags', [struct.unpack('<HHQQ', b[p + 8 + 20 * i:p + 28 + 20 * i]) for i in range(n)])
            else:
                print('PROBE ifd at', p)
sys.exit(0)
