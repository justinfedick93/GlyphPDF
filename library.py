"""The shape library: every markup, stored in real-world coordinates, in one file.

Design goals, in order: never lose work, never corrupt, stay readable.

* The file is plain JSON wrapped with a checksum, so a half-written or
  half-synced file is detected instead of being trusted.
* Saving writes a complete new file beside the old one, forces it to disk and
  then swaps it in with one atomic rename. A crash or power cut leaves either
  the old file or the new one, never a mixture.
* Before a save replaces the file, the previous good copy is kept in a
  "backups" folder (one every few minutes, the newest 40 kept). If the main
  file ever fails its check, the newest good backup is opened instead.
* Every feature has its own id and a modified time, and deletions are kept as
  tombstones, so two copies of a library can be merged without duplicates.
* Several windows can work in one library. Before writing, a window takes a
  short lock and brings in whatever the others saved since it last looked.
"""
import copy
import datetime
import getpass
import hashlib
import json
import os
import shutil
import time
import uuid

import schema as sch

FORMAT = 'glyph-library'
EXT = '.glyphlib'
BACKUP_EVERY = 300        # seconds between backup copies
BACKUP_KEEP = 40
LOCK_WAIT = 6.0           # seconds to wait for another window's save
LOCK_STALE = 30.0         # a lock this old was left by a crash


def new_id():
    return uuid.uuid4().hex


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _checksum(payload_text):
    return hashlib.sha256(payload_text.encode('utf-8')).hexdigest()


def fingerprint(path):
    """Identify a PDF by its content, so it is recognised after being moved or renamed."""
    h = hashlib.sha1()
    size = os.path.getsize(path)
    h.update(str(size).encode())
    with open(path, 'rb') as handle:
        h.update(handle.read(65536))
        if size > 131072:
            handle.seek(-65536, os.SEEK_END)
            h.update(handle.read(65536))
    return h.hexdigest()[:20]


def _read_file(path):
    """Parse and verify one library file. Raises ValueError when it cannot be trusted."""
    with open(path, 'r', encoding='utf-8') as handle:
        return parse(handle.read())


def parse(text):
    """The verified contents of a library given as text."""
    try:
        outer = json.loads(text)
    except ValueError:
        raise ValueError('the file is incomplete or damaged')
    if not isinstance(outer, dict) or outer.get('format') != FORMAT:
        raise ValueError('this is not a GlyphPDF library')
    payload = outer.get('payload')
    if not isinstance(payload, str) or _checksum(payload) != outer.get('checksum'):
        raise ValueError('the file failed its integrity check')
    data = json.loads(payload)
    if not isinstance(data, dict) or not isinstance(data.get('features'), dict):
        raise ValueError('the file has no feature table')
    return data


def _stamp(path):
    """Changes whenever the file is rewritten; None when it does not exist."""
    try:
        st = os.stat(path)
        return st.st_mtime_ns, st.st_size
    except FileNotFoundError:
        return None


def _patiently(job, tries=20):
    """Windows briefly refuses a file that another window is reading or replacing."""
    for left in range(tries - 1, -1, -1):
        try:
            return job()
        except PermissionError:
            if not left:
                raise
            time.sleep(0.05)


class _Lock:
    """One writer at a time, through a lock file beside the library."""

    def __init__(self, path):
        self.path = path + '.lock'

    def __enter__(self):
        end = time.time() + LOCK_WAIT
        while True:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except (FileExistsError, PermissionError):
                try:
                    if time.time() - os.stat(self.path).st_mtime > LOCK_STALE:
                        os.remove(self.path)
                        continue
                except OSError:
                    pass
                if time.time() > end:
                    raise OSError('another window is still saving this library')
                time.sleep(0.05)

    def __exit__(self, *exc):
        try:
            _patiently(lambda: os.remove(self.path))
        except OSError:
            pass


class Library:
    def __init__(self, path):
        self.path = path
        self.data = {'id': new_id(), 'name': os.path.splitext(os.path.basename(path))[0],
                     'schema': sch.default_schema(), 'features': {}, 'docs': {}, 'values': {},
                     'export_db': None, 'created': now()}
        self.dirty = False
        self.recovered_from = None      # set when a backup had to be used
        self.problem = None
        self._last_backup = 0.0
        self._seen = None               # stamp of the file as last read or written here
        self._base = {}                 # feature list and map records at that moment
        self.absorbed = False           # a sync changed something; the window should refresh

    # ------------------------------------------------------------ files
    @property
    def backup_dir(self):
        base = os.path.splitext(os.path.basename(self.path))[0]
        return os.path.join(os.path.dirname(self.path), base + ' backups')

    def backups(self):
        """Backup files, newest first."""
        try:
            paths = [os.path.join(self.backup_dir, n) for n in os.listdir(self.backup_dir) if n.endswith(EXT)]
            return sorted(paths, key=lambda p: (os.stat(p).st_mtime_ns, p), reverse=True)
        except OSError:
            return []

    @classmethod
    def open(cls, path):
        """Open a library, falling back to its newest good backup. Creates it if it does not exist."""
        lib = cls(path)
        if not os.path.exists(path):
            if not lib.backups():
                lib.dirty = True
                return lib
            lib.problem = 'the library file is missing'
        else:
            lib._seen = _stamp(path)
            try:
                lib._adopt(_patiently(lambda: _read_file(path)))
                lib._remember()
                return lib
            except (OSError, ValueError) as exc:
                lib.problem = str(exc)
                try:        # keep the damaged file for inspection, never overwrite it silently
                    shutil.copy2(path, path + '.damaged-' + time.strftime('%Y%m%d-%H%M%S'))
                except OSError:
                    pass
        for candidate in lib.backups():
            try:
                lib._adopt(_read_file(candidate))
                lib.recovered_from = candidate
                lib.dirty = True
                return lib
            except (OSError, ValueError):
                continue
        raise ValueError('%s could not be opened (%s) and no usable backup was found.'
                         % (os.path.basename(path), lib.problem))

    def _adopt(self, data):
        data.setdefault('docs', {})
        data.setdefault('values', {})
        data.setdefault('export_db', None)
        data.setdefault('id', new_id())
        data.setdefault('name', os.path.splitext(os.path.basename(self.path))[0])
        raw = data.get('schema')
        try:
            data['schema'] = sch.default_schema() if sch.is_old_builtin(raw) else sch.normalise(raw)
        except Exception:
            data['schema'] = sch.default_schema()
        self.data = data

    def save(self):
        """Atomic save with a rolling backup. Raises OSError when the disk refuses."""
        os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
        with _Lock(self.path):
            self.sync()
            payload = json.dumps(self.data, separators=(',', ':'), ensure_ascii=False)
            text = json.dumps({'format': FORMAT, 'version': 1, 'saved': now(),
                               'checksum': _checksum(payload), 'payload': payload}, ensure_ascii=False)
            tmp = '%s.%s.tmp' % (self.path, uuid.uuid4().hex[:8])
            try:
                with open(tmp, 'w', encoding='utf-8') as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
                _read_file(tmp)                      # prove what was written can be read back
                self._backup_current()
                _patiently(lambda: os.replace(tmp, self.path))
            finally:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
            self._seen = _stamp(self.path)
            self._remember()
        self.dirty = False

    def _backup_current(self):
        if not os.path.exists(self.path) or time.time() - self._last_backup < BACKUP_EVERY:
            return
        try:
            _read_file(self.path)               # only good copies are worth keeping
            os.makedirs(self.backup_dir, exist_ok=True)
            name = os.path.splitext(os.path.basename(self.path))[0]
            stamp = time.strftime('%Y-%m-%d %H%M%S')
            target = os.path.join(self.backup_dir, '%s %s%s' % (name, stamp, EXT))
            k = 1
            while os.path.exists(target):       # two backups in one second must not overwrite each other
                k += 1
                target = os.path.join(self.backup_dir, '%s %s-%d%s' % (name, stamp, k, EXT))
            shutil.copyfile(self.path, target)     # stamped with the time the backup was taken
            self._last_backup = time.time()
            for old in self.backups()[BACKUP_KEEP:]:
                os.remove(old)
        except (OSError, ValueError):
            pass

    # ------------------------------------------------- several windows
    def _remember(self):
        self._base = {'schema': copy.deepcopy(self.data['schema']), 'docs': copy.deepcopy(self.data['docs'])}

    def sync(self):
        """Bring in what another window saved. Newest edit of each markup wins. True if anything changed."""
        stamp = _stamp(self.path)
        if stamp is None or stamp == self._seen:
            return False
        try:
            data = _patiently(lambda: _read_file(self.path))
        except FileNotFoundError:
            return False
        except ValueError:          # damaged on disk: what is in memory is the good copy
            self._seen, self.dirty = stamp, True
            return False
        theirs = Library(self.path)
        theirs._adopt(data)
        was_dirty = self.dirty
        before = (self.data['schema'], self.data['features'], self.data['docs'])
        mine_schema, mine_docs = self.data['schema'], self.data['docs']
        base_docs = self._base.get('docs', {})
        docs = copy.deepcopy(theirs.data['docs'])
        for fp, d in mine_docs.items():         # a map record changed here outranks the one on disk
            if fp not in docs or d != base_docs.get(fp):
                docs[fp] = copy.deepcopy(d)
        merged = Library(self.path)
        merged.data = copy.deepcopy(self.data)
        if mine_schema == self._base.get('schema'):     # feature list untouched here: use the one on disk
            keep = merged.data
            merged.data = theirs.data
            other = Library(self.path)
            other.data = keep
        else:
            other = theirs
        merged.merge(other)
        for key in ('schema', 'features'):
            self.data[key] = merged.data[key]
        self.data['docs'] = docs
        self._seen = stamp
        self._base = {'schema': copy.deepcopy(theirs.data['schema']), 'docs': copy.deepcopy(theirs.data['docs'])}
        self.dirty = was_dirty
        changed = before != (self.data['schema'], self.data['features'], self.data['docs'])
        self.absorbed = self.absorbed or changed
        return changed

    # --------------------------------------------------------- contents
    @property
    def schema(self):
        return self.data['schema']

    @schema.setter
    def schema(self, value):
        self.data['schema'] = value
        self.dirty = True

    def live(self):
        return [r for r in self.data['features'].values() if not r.get('deleted')]

    def put(self, rec):
        """Add or replace one feature record."""
        rec.setdefault('id', new_id())
        rec.setdefault('created', now())
        rec['modified'] = now()
        rec.setdefault('by', _user())
        self.data['features'][rec['id']] = rec
        self.dirty = True
        return rec

    def delete(self, fid):
        rec = self.data['features'].get(fid)
        if rec and not rec.get('deleted'):
            # keep a tombstone so a merge does not bring the feature back
            self.data['features'][fid] = {'id': fid, 'deleted': True, 'modified': now(), 'layer': rec.get('layer')}
            self.dirty = True

    def doc(self, fp, name=None):
        d = self.data['docs'].setdefault(fp, {'name': name or '', 'values': {}, 'gcps': {}, 'zone': None})
        if name and d.get('name') != name:
            d['name'] = name
        return d

    def counts_by_layer(self):
        out = {}
        for r in self.live():
            out[r['layer']] = out.get(r['layer'], 0) + 1
        return out

    def remap_layers(self, id_map):
        for r in self.data['features'].values():
            if r.get('layer') in id_map:
                r['layer'] = id_map[r['layer']]
                self.dirty = True

    def merge(self, other, revive=False):
        """Bring in another copy of a library. Newest edit of each feature wins.

        Feature types are matched by id, then by name; types this library lacks
        are added. A markup deleted here after the other copy was made stays
        deleted, unless `revive` is set (restoring from an archive). Returns
        (added, updated, removed); self.held_back counts markups left deleted.
        """
        self.held_back = 0
        mine = {l['id'] for l in self.schema['layers']}
        by_name = {l['name'].lower(): l['id'] for l in self.schema['layers']}
        id_map = {}
        schema = copy.deepcopy(self.schema)
        for lyr in other.schema['layers']:
            if lyr['id'] in mine:
                continue
            if lyr['name'].lower() in by_name:
                id_map[lyr['id']] = by_name[lyr['name'].lower()]
            else:
                schema['layers'].append(copy.deepcopy(lyr))
                mine.add(lyr['id'])
                by_name[lyr['name'].lower()] = lyr['id']
        if len(schema['layers']) != len(self.schema['layers']):
            self.schema = sch.normalise(schema)
        added = updated = removed = 0
        for fid, theirs in other.data['features'].items():
            theirs = copy.deepcopy(theirs)
            theirs['layer'] = id_map.get(theirs.get('layer'), theirs.get('layer'))
            ours = self.data['features'].get(fid)
            if ours is None:
                if theirs.get('deleted'):
                    continue
                added += 1
            elif ours.get('deleted') and not theirs.get('deleted') and revive:
                theirs['modified'] = now()      # brought back on purpose: make that the newest word
                added += 1
            elif str(theirs.get('modified', '')) <= str(ours.get('modified', '')):
                if ours.get('deleted') and not theirs.get('deleted'):
                    self.held_back += 1
                continue
            elif theirs.get('deleted'):
                removed += 0 if ours.get('deleted') else 1
            else:
                updated += 1
            self.data['features'][fid] = theirs
            self.dirty = True
        for fp, d in other.data.get('docs', {}).items():
            self.data['docs'].setdefault(fp, copy.deepcopy(d))
        return added, updated, removed

    def subset(self, ids, name=None):
        """A stand-alone library holding only the given features (for sending to the office)."""
        out = Library(self.path)
        out.data = {'id': self.data['id'], 'name': name or self.data['name'], 'schema': copy.deepcopy(self.schema),
                    'features': {i: copy.deepcopy(self.data['features'][i]) for i in ids if i in self.data['features']},
                    'docs': {}, 'values': {}, 'export_db': None, 'created': now()}
        return out

    def to_text(self):
        payload = json.dumps(self.data, separators=(',', ':'), ensure_ascii=False)
        return json.dumps({'format': FORMAT, 'version': 1, 'saved': now(),
                           'checksum': _checksum(payload), 'payload': payload}, ensure_ascii=False)


def _user():
    try:
        return getpass.getuser()
    except Exception:
        return ''
