"""A small GeoPackage writer (standard library only).

Shapefiles cut field names to 10 characters; a GeoPackage keeps the exact
feature class and field names of the target geodatabase, so the result can be
appended straight in. Written to the OGC GeoPackage 1.2 layout: the required
metadata tables plus one feature table per class, geometry stored as
GeoPackage binary (header + little-endian WKB).
"""
import datetime
import os
import sqlite3
import struct

import geo

SQL_TYPE = {'text': 'TEXT', 'int': 'INTEGER', 'double': 'DOUBLE', 'date': 'DATETIME'}
GEOM_NAME = {'point': 'POINT', 'line': 'LINESTRING', 'polygon': 'POLYGON'}

_WGS84 = ('GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
          'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]')


def _utm_wkt(zone):
    return ('PROJCS["NAD83 / UTM zone %dN",GEOGCS["NAD83",DATUM["North_American_Datum_1983",'
            'SPHEROID["GRS 1980",6378137,298.257222101]],PRIMEM["Greenwich",0],'
            'UNIT["degree",0.0174532925199433]],PROJECTION["Transverse_Mercator"],'
            'PARAMETER["latitude_of_origin",0],PARAMETER["central_meridian",%d],'
            'PARAMETER["scale_factor",0.9996],PARAMETER["false_easting",500000],'
            'PARAMETER["false_northing",0],UNIT["metre",1],AXIS["Easting",EAST],AXIS["Northing",NORTH],'
            'AUTHORITY["EPSG","%d"]]' % (zone, zone * 6 - 183, geo.utm_epsg(zone)))


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _wkb(kind, coords):
    if kind == 'point':
        return struct.pack('<BIdd', 1, 1, coords[0][0], coords[0][1])
    flat = b''.join(struct.pack('<dd', x, y) for x, y in coords)
    if kind == 'line':
        return struct.pack('<BII', 1, 2, len(coords)) + flat
    return struct.pack('<BIII', 1, 3, 1, len(coords)) + flat      # one ring


def _blob(kind, coords, srs_id):
    """GeoPackage geometry: 'GP', version, flags, srs id, [envelope], WKB."""
    wkb = _wkb(kind, coords)
    if kind == 'point':
        return b'GP' + struct.pack('<BBi', 0, 0x01, srs_id) + wkb
    xs, ys = [c[0] for c in coords], [c[1] for c in coords]
    return b'GP' + struct.pack('<BBi4d', 0, 0x03, srs_id, min(xs), max(xs), min(ys), max(ys)) + wkb


def write(path, zone, tables):
    """tables: list of dicts {name, geometry, fields:[{name,type,length?}], rows:[(coords, {field: value})]}.

    Polygon coords must already be a closed ring. Returns {table name: row count}.
    """
    if os.path.exists(path):
        os.remove(path)
    srs_id = geo.utm_epsg(zone)
    now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    db = sqlite3.connect(path)
    try:
        cur = db.cursor()
        cur.execute('PRAGMA application_id = 1196444487')      # 'GPKG'
        cur.execute('PRAGMA user_version = 10200')
        cur.executescript('''
            CREATE TABLE gpkg_spatial_ref_sys (
                srs_name TEXT NOT NULL, srs_id INTEGER NOT NULL PRIMARY KEY, organization TEXT NOT NULL,
                organization_coordsys_id INTEGER NOT NULL, definition TEXT NOT NULL, description TEXT);
            CREATE TABLE gpkg_contents (
                table_name TEXT NOT NULL PRIMARY KEY, data_type TEXT NOT NULL, identifier TEXT UNIQUE,
                description TEXT DEFAULT '', last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, srs_id INTEGER,
                CONSTRAINT fk_gc_r_srs_id FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id));
            CREATE TABLE gpkg_geometry_columns (
                table_name TEXT NOT NULL, column_name TEXT NOT NULL, geometry_type_name TEXT NOT NULL,
                srs_id INTEGER NOT NULL, z TINYINT NOT NULL, m TINYINT NOT NULL,
                CONSTRAINT pk_geom_cols PRIMARY KEY (table_name, column_name),
                CONSTRAINT uk_gc_table_name UNIQUE (table_name),
                CONSTRAINT fk_gc_tn FOREIGN KEY (table_name) REFERENCES gpkg_contents(table_name),
                CONSTRAINT fk_gc_srs FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys (srs_id));
        ''')
        cur.executemany('INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)', [
            ('Undefined cartesian SRS', -1, 'NONE', -1, 'undefined', 'undefined cartesian coordinate reference system'),
            ('Undefined geographic SRS', 0, 'NONE', 0, 'undefined', 'undefined geographic coordinate reference system'),
            ('WGS 84 geodetic', 4326, 'EPSG', 4326, _WGS84, 'longitude/latitude coordinates in decimal degrees on the WGS 84 spheroid'),
            ('NAD83 / UTM zone %dN' % zone, srs_id, 'EPSG', srs_id, _utm_wkt(zone), None)])
        counts = {}
        for t in tables:
            if not t['rows']:
                continue
            name, kind = t['name'], t['geometry']
            cols = ['fid INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL', 'geom %s' % GEOM_NAME[kind]]
            for f in t['fields']:
                typ = SQL_TYPE[f['type']]
                if f['type'] == 'text' and f.get('length'):
                    typ = 'TEXT(%d)' % f['length']
                cols.append('%s %s' % (_quote(f['name']), typ))
            cur.execute('CREATE TABLE %s (%s)' % (_quote(name), ', '.join(cols)))
            names = [f['name'] for f in t['fields']]
            sql = 'INSERT INTO %s (geom%s) VALUES (?%s)' % (
                _quote(name), ''.join(', ' + _quote(n) for n in names), ', ?' * len(names))
            xs, ys = [], []
            for coords, values in t['rows']:
                xs += [c[0] for c in coords]
                ys += [c[1] for c in coords]
                cur.execute(sql, [_blob(kind, coords, srs_id)] + [values.get(n) for n in names])
            cur.execute('INSERT INTO gpkg_contents (table_name, data_type, identifier, description, last_change, '
                        'min_x, min_y, max_x, max_y, srs_id) VALUES (?,?,?,?,?,?,?,?,?,?)',
                        (name, 'features', name, '', now, min(xs), min(ys), max(xs), max(ys), srs_id))
            cur.execute('INSERT INTO gpkg_geometry_columns VALUES (?,?,?,?,0,0)',
                        (name, 'geom', GEOM_NAME[kind], srs_id))
            counts[name] = len(t['rows'])
        db.commit()
    finally:
        db.close()
    return counts
