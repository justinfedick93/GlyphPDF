"""Deploying updates.

The app looks for a small "manifest" file at an https address you control:

    {
      "version": "1.6.0",
      "url": "https://example.com/glyph/GlyphPDF_Setup.exe",
      "sha256": "<sha-256 of that file>",
      "notes": "What changed",
      "feature_list": {"revision": 3, "url": "https://example.com/glyph/Logging_Plan.gfl"}
    }

When the manifest's version is newer than the running one, the user is offered
the update. The new installer is downloaded, checked against the sha256 (a wrong
or incomplete download is never run) and started when the app closes. GlyphPDF
lives in Program Files, so Windows asks for administrator approval.
"feature_list" is optional and pushes a new feature list without a new program.

Nothing is contacted unless an update address has been set (config.json beside
the program, or Help > Update settings).
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

TIMEOUT = 8


def version_tuple(text):
    out = []
    for part in str(text).strip().lstrip('vV').split('.'):
        digits = ''.join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out + [0] * (3 - len(out)))


def is_newer(candidate, current):
    return version_tuple(candidate) > version_tuple(current)


def _open(url):
    if not str(url).lower().startswith('https://'):
        raise ValueError('Update addresses must start with https://')
    req = urllib.request.Request(url, headers={'User-Agent': 'GlyphPDF-Updater', 'Cache-Control': 'no-cache'})
    return urllib.request.urlopen(req, timeout=TIMEOUT)


NOT_PUBLISHED = 'No release has been published yet.'
EVERY = {'launch': None, 'hour': 3600, 'day': 86400, 'week': 7 * 86400}     # seconds between automatic checks


def check_due(every, last, now, launching):
    """Is an automatic check due? `last` is the time of the last one that got an answer."""
    wait = EVERY.get(every)
    if wait is None:
        return launching
    try:
        last = float(last or 0)
    except (TypeError, ValueError):
        last = 0
    return last > now or now - last >= wait     # a clock set back never blocks checking


def fetch_manifest(url):
    try:
        with _open(url) as resp:
            data = json.loads(resp.read(1024 * 1024).decode('utf-8'))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:             # the address answers, but there is no release there
            raise LookupError(NOT_PUBLISHED)
        raise
    if not isinstance(data, dict) or 'version' not in data:
        raise ValueError('The update file is not in the expected format.')
    return data


def fetch_json(url, limit=8 * 1024 * 1024):
    with _open(url) as resp:
        return json.loads(resp.read(limit).decode('utf-8'))


def download(url, sha256, progress=None):
    """Download to a temporary file and verify it. Returns the path."""
    if not sha256 or len(str(sha256)) != 64:
        raise ValueError('The update has no valid sha256, so it cannot be verified.')
    fd, tmp = tempfile.mkstemp(prefix='glyph-update-', suffix='.exe')
    digest = hashlib.sha256()
    try:
        with _open(url) as resp, os.fdopen(fd, 'wb') as out:
            total = int(resp.headers.get('Content-Length') or 0)
            done = 0
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if digest.hexdigest().lower() != str(sha256).lower():
            raise ValueError('The download did not match its checksum and was discarded.')
        return tmp
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def can_self_update():
    return bool(getattr(sys, 'frozen', False)) and sys.platform.startswith('win')


def is_installed_copy():
    """True when this running program was put here by GlyphPDF_Setup.exe (its uninstaller sits beside it)."""
    return can_self_update() and os.path.isfile(os.path.join(os.path.dirname(sys.executable), 'unins000.exe'))


def clean_environment(env=None):
    """The environment without PyInstaller's private variables.

    A one-file program passes these to whatever it starts. The updated GlyphPDF
    would then look for its files in the old copy's deleted temporary folder.
    """
    env = dict(os.environ if env is None else env)
    for key in list(env):
        if key.upper().startswith(('_PYI_', '_MEIPASS')):
            del env[key]
    env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    return env


def installer_command(setup, relaunch=True):
    """Progress window only, no questions; RELAUNCH is read by installer.iss."""
    return [setup, '/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/RELAUNCH=%d' % bool(relaunch)]


def run_installer(setup, sha256, relaunch=True):
    """Windows, packaged app only: start the downloaded installer as GlyphPDF closes.

    The installer asks for administrator approval, waits for GlyphPDF.exe to be
    released, replaces it and, with `relaunch`, starts GlyphPDF again. If approval is refused the
    installed version is left as it was.
    """
    digest = hashlib.sha256()           # it may have sat in the temp folder for hours
    with open(setup, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    if digest.hexdigest().lower() != str(sha256).lower():
        raise ValueError('The downloaded update has changed since it was checked, so it was not run.')
    if sys.platform.startswith('win'):
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)       # also inherited from the one-file program
    subprocess.Popen(installer_command(setup, relaunch), env=clean_environment(), cwd=os.path.dirname(setup), close_fds=True)
