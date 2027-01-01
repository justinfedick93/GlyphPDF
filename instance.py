"""Handing a file to a GlyphPDF window that is already open.

Done with small files in the person's own settings folder, so there is no open port for
anything else on the computer to talk to. A window refreshes `alive` while it runs; a new
start leaves a request and waits briefly for a window to take it or turn it down.
"""
import json
import os
import sys
import time

FRESH = 5.0                 # seconds since `alive` was touched for a window to count as running
WAIT = 4.0


def _touch(path):
    try:
        os.utime(path)
    except OSError:
        with open(path, 'w'):
            pass


def answer(folder, take):
    """Called often by a running window. `take(path)` returns True when it will open the file."""
    os.makedirs(folder, exist_ok=True)
    alive = os.path.join(folder, 'alive')
    try:
        old = time.time() - os.path.getmtime(alive) > 1.5
    except OSError:
        old = True
    if old:
        _touch(alive)
    for name in os.listdir(folder):
        if not name.endswith('.ask'):
            continue
        ask, mine = os.path.join(folder, name), os.path.join(folder, name[:-4] + '.taken')
        try:
            if time.time() - os.path.getmtime(ask) > WAIT + 2:          # whoever asked has given up
                os.remove(ask)
                continue
            os.rename(ask, mine)                                        # only one window can do this
            with open(mine, encoding='utf-8') as handle:
                path = json.load(handle)['path']
            yes = isinstance(path, str) and take(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        os.replace(mine, os.path.join(folder, name[:-4] + ('.yes' if yes else '.no')))


def hand_over(folder, path):
    """Offer a file to a running window. True when one has taken it."""
    try:
        if time.time() - os.path.getmtime(os.path.join(folder, 'alive')) > FRESH:
            return False
        if sys.platform == 'win32':
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)           # let that window come to the front
        stem = os.path.join(folder, '%d-%d' % (os.getpid(), time.time_ns()))
        with open(stem + '.new', 'w', encoding='utf-8') as handle:
            json.dump({'path': path}, handle)
        os.rename(stem + '.new', stem + '.ask')
    except OSError:
        return False
    end, taken = time.time() + WAIT, False
    while time.time() < end or taken:
        for ending, result in (('.yes', True), ('.no', False)):
            if os.path.exists(stem + ending):
                _forget(stem + ending)
                return result
        if not taken and not os.path.exists(stem + '.ask'):
            taken, end = True, time.time() + WAIT
        elif taken and time.time() > end:
            break
        time.sleep(0.05)
    _forget(stem + '.ask')
    return False


def _forget(path):
    try:
        os.remove(path)
    except OSError:
        pass
