"""Deploying updates.

The app looks for a small "manifest" file at an https address you control:

    {
      "version": "1.6.0",
      "url": "https://example.com/glyph/Glyph.exe",
      "sha256": "<sha-256 of that file>",
      "notes": "What changed",
      "feature_list": {"revision": 3, "url": "https://example.com/glyph/Logging_Plan.gfl"}
    }

When the manifest's version is newer than the running one, the user is offered
the update. The new program is downloaded, checked against the sha256 (a wrong
or incomplete download is never installed) and swapped in when the app closes.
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
    req = urllib.request.Request(url, headers={'User-Agent': 'Glyph-Updater', 'Cache-Control': 'no-cache'})
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def fetch_manifest(url):
    with _open(url) as resp:
        data = json.loads(resp.read(1024 * 1024).decode('utf-8'))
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
    fd, tmp = tempfile.mkstemp(prefix='glyph-update-', suffix='.download')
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


def install_on_exit(new_file):
    """Windows, packaged app only: swap the program after this process ends, then start it again.

    The old program is kept beside the new one as <name>.previous.exe so a bad
    release can be rolled back by hand.
    """
    exe = sys.executable
    folder, name = os.path.split(exe)
    previous = os.path.join(folder, os.path.splitext(name)[0] + '.previous.exe')
    script = os.path.join(tempfile.gettempdir(), 'glyph-update-%d.cmd' % os.getpid())
    lines = [
        '@echo off',
        'setlocal',
        'set "TRIES=0"',
        ':wait',
        'tasklist /FI "PID eq %d" 2>nul | find "%d" >nul' % (os.getpid(), os.getpid()),
        'if not errorlevel 1 (',
        '  set /a TRIES+=1',
        '  if %TRIES% GEQ 60 exit /b 1',
        '  timeout /t 1 /nobreak >nul',
        '  goto wait',
        ')',
        'copy /y "%s" "%s" >nul' % (exe, previous),
        'copy /y "%s" "%s" >nul' % (new_file, exe),
        'if errorlevel 1 (',
        '  copy /y "%s" "%s" >nul' % (previous, exe),
        '  exit /b 1',
        ')',
        'del "%s" >nul 2>&1' % new_file,
        'start "" "%s"' % exe,
        '(goto) 2>nul & del "%~f0"',
    ]
    with open(script, 'w', encoding='ascii', errors='replace') as handle:
        handle.write('\r\n'.join(lines) + '\r\n')
    flags = 0x08000000 | 0x00000008     # CREATE_NO_WINDOW | DETACHED_PROCESS
    subprocess.Popen(['cmd', '/c', script], creationflags=flags, close_fds=True)


# --------------------------------------------------------------------------
# Installing for the current user (Windows, packaged program only)
# --------------------------------------------------------------------------
def install_dir():
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'Programs', 'Glyph')


def installed_exe():
    return os.path.join(install_dir(), 'Glyph.exe')


def is_installed_copy():
    """True when this running program is the installed one."""
    try:
        return os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(os.path.abspath(installed_exe()))
    except (OSError, ValueError):
        return False


def install_for_user():
    """Copy the running program into the user's Programs folder and add shortcuts.

    No administrator rights are needed, and the folder stays writable, which is
    what lets later updates swap the program in place. Returns the installed path.
    """
    import shutil
    if not can_self_update():
        raise RuntimeError('Installing is only available in the packaged Windows program.')
    target = installed_exe()
    os.makedirs(install_dir(), exist_ok=True)
    if not is_installed_copy():
        shutil.copyfile(sys.executable, target)
    # Start Menu and Desktop shortcuts, through the Windows Script Host
    lines = ['$ws = New-Object -ComObject WScript.Shell',
             '$places = @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))',
             'foreach ($p in $places) {',
             '  $s = $ws.CreateShortcut((Join-Path $p "Glyph.lnk"))',
             '  $s.TargetPath = "%s"' % target,
             '  $s.WorkingDirectory = "%s"' % install_dir(),
             '  $s.Description = "Glyph - PDF viewer and logging plan markup"',
             '  $s.Save()',
             '}']
    try:
        subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', '\n'.join(lines)],
                       creationflags=0x08000000, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        pass
    try:        # "Open with Glyph" on PDFs, for this user only; the default PDF program is left alone
        import winreg
        command = '"%s" "%%1"' % target
        for key, value in ((r'Software\Classes\Applications\Glyph.exe\shell\open\command', command),
                           (r'Software\Classes\SystemFileAssociations\.pdf\shell\Glyph', 'Open with Glyph'),
                           (r'Software\Classes\SystemFileAssociations\.pdf\shell\Glyph\command', command)):
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:
                winreg.SetValueEx(handle, '', 0, winreg.REG_SZ, value)
    except Exception:
        pass
    return target


def launch(path):
    subprocess.Popen([path], close_fds=True, creationflags=0x00000008)
