"""Write latest.json for a release.  Usage:  python make_release.py https://your.site/glyph/ "What changed"

Run after Build_EXE.cmd and Inno Setup. Upload dist/GlyphPDF_Setup.exe and dist/latest.json to that
address; every copy of GlyphPDF pointed at <address>latest.json then offers the update.
"""
import hashlib
import json
import os
import re
import sys

here = os.path.dirname(os.path.abspath(__file__))
base = (sys.argv[1] if len(sys.argv) > 1 else '').strip()
notes = sys.argv[2] if len(sys.argv) > 2 else ''
if not base.lower().startswith('https://'):
    sys.exit('Give the https address of the folder the files will be uploaded to.')
if not base.endswith('/'):
    base += '/'
exe = os.path.join(here, 'dist', 'GlyphPDF_Setup.exe')
if not os.path.isfile(exe):
    sys.exit('dist/GlyphPDF_Setup.exe not found. Build the installer first.')
with open(os.path.join(here, 'app.py'), encoding='utf-8') as handle:
    version = re.search(r"^VERSION = '([^']+)'", handle.read(), re.M).group(1)
digest = hashlib.sha256()
with open(exe, 'rb') as handle:
    for chunk in iter(lambda: handle.read(1 << 20), b''):
        digest.update(chunk)
manifest = {'version': version, 'url': base + 'GlyphPDF_Setup.exe', 'sha256': digest.hexdigest(), 'notes': notes}
gfl = os.path.join(here, 'dist', 'Logging_Plan.gfl')
if os.path.isfile(gfl):
    with open(gfl, encoding='utf-8') as handle:
        manifest['feature_list'] = {'revision': int(json.load(handle).get('revision') or 0),
                                    'url': base + 'Logging_Plan.gfl'}
out = os.path.join(here, 'dist', 'latest.json')
with open(out, 'w', encoding='utf-8') as handle:
    json.dump(manifest, handle, indent=1)
print('Version %s' % version)
print('Wrote %s' % out)
print('Upload GlyphPDF_Setup.exe and latest.json%s to %s' % (' and Logging_Plan.gfl' if 'feature_list' in manifest else '', base))
