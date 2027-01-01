"""Read the structure of a file geodatabase or GeoPackage: feature classes, fields, domains, subtypes.

Used to build a feature list from an office database. Nothing is ever written to
the database. The file geodatabase reader is self-contained (version 10 and newer),
so the program does not need ArcGIS or GDAL.

open_source(path) returns a Source:
    name       database name
    classes    {class: {'geometry', 'fields': [{'name','type','length','domain','label'}],
                        'subtype_field', 'subtypes': [(code, name)], 'path': folder in the database}}
    domains    {domain: [(code, name), ...]}
    used(cls, field)  values really present in the data, most common first
"""
import collections
import os
import sqlite3
import struct
import tempfile
import xml.etree.ElementTree as ET
import zipfile

MAX_ROWS = 50000
SKIP = {'shape', 'shape_length', 'shape_area', 'objectid', 'fid', 'globalid', 'creationdate', 'creator',
        'editdate', 'editor', 'created_user', 'created_date', 'last_edited_user', 'last_edited_date'}
ESRI_TYPES = {'esriFieldTypeString': 'text', 'esriFieldTypeSmallInteger': 'int', 'esriFieldTypeInteger': 'int',
              'esriFieldTypeBigInteger': 'int', 'esriFieldTypeDouble': 'double', 'esriFieldTypeSingle': 'double',
              'esriFieldTypeDate': 'date', 'esriFieldTypeDateOnly': 'date'}
ESRI_GEOMETRY = {'esriGeometryPoint': 'point', 'esriGeometryPolyline': 'line', 'esriGeometryPolygon': 'polygon'}


# --------------------------------------------------------------------------
# File geodatabase tables
# --------------------------------------------------------------------------
class _Reader:
    def __init__(self, data, pos=0):
        self.d, self.p = data, pos

    def take(self, n):
        if n < 0 or self.p + n > len(self.d):
            raise ValueError('unexpected end of record')
        out = self.d[self.p:self.p + n]
        self.p += n
        return out

    def num(self, fmt):
        return struct.unpack('<' + fmt, self.take(struct.calcsize('<' + fmt)))[0]

    def varuint(self):
        out = shift = 0
        while True:
            b = self.take(1)[0]
            out |= (b & 0x7F) << shift
            if not b & 0x80:
                return out
            shift += 7


WIDTH = {0: 2, 1: 4, 2: 4, 3: 8, 5: 8, 10: 16, 11: 16, 13: 8, 14: 8, 15: 8, 16: 10}


class _Table:
    """One .gdbtable file with its .gdbtablx offsets."""

    def __init__(self, stem):
        self.path = stem + '.gdbtable'
        with open(stem + '.gdbtablx', 'rb') as handle:
            index = handle.read()
        _, blocks, _, size = struct.unpack('<4i', index[:16])
        if size not in (4, 5, 6):
            raise ValueError('unsupported table index')
        body = index[16:16 + blocks * 1024 * size]
        self.offsets = [o for o in (int.from_bytes(body[i:i + size], 'little')
                                    for i in range(0, len(body) - size + 1, size)) if o]
        with open(self.path, 'rb') as handle:
            head = handle.read(40)
            start = struct.unpack('<Q', head[32:40])[0]
            handle.seek(start)
            length = struct.unpack('<i', handle.read(4))[0]
            self._fields(_Reader(handle.read(length)))

    def _fields(self, r):
        r.num('i')
        flags = r.num('I')
        self.utf8 = bool(flags & 0x100)
        has_z, has_m = bool(flags & (1 << 31)), bool(flags & (1 << 30))
        self.fields = []
        for _ in range(r.num('H')):
            name = r.take(r.num('B') * 2).decode('utf-16-le')
            r.take(r.num('B') * 2)
            kind, nullable = r.num('B'), True
            if kind == 4:
                r.num('i')
                flag = r.num('B')
                size = r.varuint()
                if flag & 4 and size:
                    r.take(size)
                nullable = bool(flag & 1)
            elif kind == 6:
                r.take(2)
                nullable = False
            elif kind == 7:
                r.take(1)
                nullable = bool(r.num('B') & 1)
                r.take(r.num('H'))
                g = r.num('B')
                m, z = bool(g & 2), bool(g & 4)
                r.take(8 * (3 + 2 * m + 2 * z + 1 + m + z + 4))
                r.take(16 * has_z + 16 * has_m)
                r.take(1)
                r.take(8 * r.num('I'))
            elif kind == 9:
                raise ValueError('raster columns are not supported')
            elif kind in (8, 10, 11, 12):
                r.take(1)
                nullable = bool(r.num('B') & 1)
            else:
                r.take(1)
                flag, size = r.num('B'), r.num('B')
                if flag & 4:
                    r.take(size)
                nullable = bool(flag & 1)
            self.fields.append((name, kind, nullable))

    def rows(self, wanted, limit=None):
        """Yield dicts holding only the wanted columns (text and whole numbers)."""
        wanted = set(wanted)
        nullable = [f for f in self.fields if f[2]]
        with open(self.path, 'rb') as handle:
            for n, offset in enumerate(self.offsets):
                if limit is not None and n >= limit:
                    return
                handle.seek(offset)
                head = handle.read(4)
                if len(head) < 4:
                    continue
                size = struct.unpack('<i', head)[0]
                if size <= 0:           # a deleted row
                    continue
                r = _Reader(handle.read(size))
                try:
                    yield self._row(r, wanted, nullable)
                except ValueError:
                    continue

    def _row(self, r, wanted, nullable):
        bits = r.take((len(nullable) + 7) // 8)
        out, k = {}, 0
        for name, kind, can_be_null in self.fields:
            if can_be_null:
                null = bits[k >> 3] >> (k & 7) & 1
                k += 1
                if null:
                    continue
            if kind == 6:
                continue
            raw = r.take(WIDTH[kind]) if kind in WIDTH else r.take(r.varuint())
            if name in wanted:
                if kind in (4, 12):
                    out[name] = raw.decode('utf-8' if self.utf8 or kind == 12 else 'utf-16-le', 'replace')
                elif kind in (0, 1, 13):
                    out[name] = int.from_bytes(raw, 'little', signed=True)
        return out


def _text(node, tag):
    return (node.findtext(tag) or '').strip()


class Source:
    def __init__(self, name):
        self.name = name
        self.classes, self.domains = {}, {}

    def used(self, cls, field):
        return []

    def close(self):
        pass


class FileGdb(Source):
    def __init__(self, folder, name=None):
        super().__init__(name or os.path.splitext(os.path.basename(os.path.normpath(folder)))[0])
        self.folder, self.tables, self._used = folder, {}, {}
        if not os.path.isfile(self._stem(1) + '.gdbtable'):
            if any(n.lower().endswith('.cdf') for n in os.listdir(folder)):
                raise ValueError('This geodatabase is compressed. Uncompress it in ArcGIS first.')
            raise ValueError('This folder is not a file geodatabase.')
        catalogue = _Table(self._stem(1))
        # the catalogue's row number is the table's file number
        for n, offset in enumerate(self._catalogue_offsets(), 1):
            if offset:
                row = self._one(catalogue, offset)
                if row.get('Name'):
                    self.tables[row['Name']] = n
        if 'GDB_Items' not in self.tables:
            raise ValueError('Only geodatabases made with ArcGIS 10 or newer can be read.')
        for row in _Table(self._stem(self.tables['GDB_Items'])).rows({'Name', 'Definition', 'Path'}):
            if row.get('Definition'):
                try:
                    self._item(row.get('Name', ''), row.get('Path', ''), ET.fromstring(row['Definition']))
                except ET.ParseError:
                    continue

    def _stem(self, n):
        return os.path.join(self.folder, 'a%08x' % n)

    def _catalogue_offsets(self):
        with open(self._stem(1) + '.gdbtablx', 'rb') as handle:
            index = handle.read()
        _, blocks, _, size = struct.unpack('<4i', index[:16])
        return [int.from_bytes(index[16 + i * size:16 + (i + 1) * size], 'little') for i in range(blocks * 1024)]

    @staticmethod
    def _one(table, offset):
        keep, table.offsets = table.offsets, [offset]
        try:
            return next(iter(table.rows({'Name'})), {})
        finally:
            table.offsets = keep

    def _item(self, name, path, root):
        tag = root.tag.split('}')[-1]
        if tag == 'GPCodedValueDomain2':
            self.domains[name] = [(cv.findtext('Code') or '', _text(cv, 'Name')) for cv in root.iter('CodedValue')]     # codes exactly as stored
        elif tag == 'DEFeatureClassInfo':
            geometry = ESRI_GEOMETRY.get(_text(root, 'ShapeType'))
            if not geometry:
                return
            fields = []
            for f in root.iter('GPFieldInfoEx'):
                fname, kind = _text(f, 'Name'), ESRI_TYPES.get(_text(f, 'FieldType'))
                if not kind or fname.lower() in SKIP:
                    continue
                item = {'name': fname, 'type': kind, 'label': _text(f, 'AliasName') or fname}
                if kind == 'text':
                    item['length'] = int(_text(f, 'Length') or 255)
                if _text(f, 'DomainName'):
                    item['domain'] = _text(f, 'DomainName')
                fields.append(item)
            subtypes = [(_text(s, 'SubtypeCode'), _text(s, 'SubtypeName')) for s in root.iter('Subtype')]
            parts = [p for p in path.split('\\') if p]
            self.classes[name] = {'geometry': geometry, 'fields': fields, 'subtypes': subtypes,
                                  'subtype_field': _text(root, 'SubtypeFieldName') if subtypes else '',
                                  'path': parts[0] if len(parts) > 1 else ''}

    def used(self, cls, field):
        if (cls, field) not in self._used:
            counts = collections.Counter()
            try:
                for row in _Table(self._stem(self.tables[cls])).rows({field}, MAX_ROWS):
                    value = str(row.get(field, '')).strip()
                    if value:
                        counts[value] += 1
            except (OSError, KeyError, ValueError, struct.error):
                pass
            self._used[cls, field] = counts.most_common()
        return self._used[cls, field]


class ZippedGdb(FileGdb):
    def __init__(self, path):
        self.tmp = tempfile.TemporaryDirectory(prefix='glyph-gdb-', ignore_cleanup_errors=True)
        try:
            with zipfile.ZipFile(path) as z:
                folder = next((os.path.dirname(n) for n in z.namelist()
                               if os.path.basename(n).lower() == 'a00000001.gdbtable'), None)
                if folder is None:
                    raise ValueError('There is no file geodatabase in that ZIP.')
                inside = os.path.join(self.tmp.name, 'db.gdb')
                os.makedirs(inside)
                for info in z.infolist():       # flat copies by name only, so no path in the ZIP is trusted
                    if os.path.dirname(info.filename) == folder and info.filename.lower().endswith(
                            ('.gdbtable', '.gdbtablx')):
                        with z.open(info) as src, open(os.path.join(inside, os.path.basename(info.filename)), 'wb') as out:
                            while True:
                                chunk = src.read(1 << 20)
                                if not chunk:
                                    break
                                out.write(chunk)
            stem = os.path.basename(folder) or os.path.basename(path)
            super().__init__(inside, stem.replace('.zip', '').replace('.gdb', ''))
        except Exception:
            self.tmp.cleanup()
            raise

    def close(self):
        self.tmp.cleanup()


# --------------------------------------------------------------------------
# GeoPackage
# --------------------------------------------------------------------------
class GeoPackage(Source):
    def __init__(self, path):
        super().__init__(os.path.splitext(os.path.basename(path))[0])
        self.db = sqlite3.connect('file:%s?mode=ro' % path.replace('\\', '/').replace('?', '%3f').replace('#', '%23'), uri=True)
        try:
            self._load()
        except sqlite3.Error:
            self.db.close()
            raise ValueError('That file is not a GeoPackage.')

    def _load(self):
        q = self.db.execute
        kinds = {'POINT': 'point', 'MULTIPOINT': 'point', 'LINESTRING': 'line', 'MULTILINESTRING': 'line',
                 'CURVE': 'line', 'MULTICURVE': 'line', 'POLYGON': 'polygon', 'MULTIPOLYGON': 'polygon',
                 'CURVEPOLYGON': 'polygon', 'MULTISURFACE': 'polygon', 'SURFACE': 'polygon'}
        linked = {}
        if q("select 1 from sqlite_master where name='gpkg_data_column_constraints'").fetchone():
            for name, value, text in q("select constraint_name, value, description from gpkg_data_column_constraints "
                                       "where constraint_type='enum'"):
                self.domains.setdefault(name, []).append((str(value), text or str(value)))
            for table, column, name in q('select table_name, column_name, constraint_name from gpkg_data_columns'):
                if name in self.domains:
                    linked[table, column] = name
        for table, column, kind in q('select table_name, column_name, geometry_type_name from gpkg_geometry_columns').fetchall():
            if str(kind).upper() not in kinds:
                continue
            fields = []
            for _, fname, ftype, _, _, key in q('pragma table_info("%s")' % table.replace('"', '""')):
                if key or fname == column or fname.lower() in SKIP:
                    continue
                up = (ftype or 'TEXT').upper()
                item = {'name': fname, 'label': fname,
                        'type': 'date' if up.startswith('DATE') else 'int' if 'INT' in up else
                        'double' if up.startswith(('DOUBLE', 'REAL', 'FLOAT')) else 'text'}
                if item['type'] == 'text':
                    digits = ''.join(c for c in up if c.isdigit())
                    item['length'] = int(digits or 255)
                if (table, fname) in linked:
                    item['domain'] = linked[table, fname]
                fields.append(item)
            self.classes[table] = {'geometry': kinds[str(kind).upper()], 'fields': fields, 'subtype_field': '',
                                   'subtypes': [], 'path': ''}

    def used(self, cls, field):
        esc = [s.replace('"', '""') for s in (field, cls)]
        try:
            return [(str(v), n) for v, n in self.db.execute(
                'select "%s", count(*) from "%s" group by 1 order by 2 desc limit 200' % tuple(esc))
                if v is not None and str(v).strip()]
        except sqlite3.Error:
            return []

    def close(self):
        self.db.close()


def open_source(path):
    """A .gdb folder (or any file inside it), a zipped .gdb, or a .gpkg. Raises ValueError when unreadable."""
    try:
        if os.path.isfile(path) and os.path.basename(os.path.dirname(path)).lower().endswith('.gdb'):
            path = os.path.dirname(path)
        if os.path.isdir(path):
            out = FileGdb(path)
        elif path.lower().endswith('.zip'):
            out = ZippedGdb(path)
        else:
            out = GeoPackage(path)
    except (struct.error, zipfile.BadZipFile, IndexError, KeyError, StopIteration) as exc:
        raise ValueError('That database could not be read (%s).' % (exc or exc.__class__.__name__))
    if not out.classes:
        out.close()
        raise ValueError('No point, line or polygon feature classes were found in that database.')
    return out
