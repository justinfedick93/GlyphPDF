"""Handing a file to a GlyphPDF window that is already open.

Done with small files in the person's own settings folder, so there is no open port for
anything else on the computer to talk to. A window refreshes `alive` while it runs; a new
start leaves a request and waits briefly for a window to take it. Windows that cannot
(a question is open in them, say) leave it alone for the next one.
"""
import json
import os
import sys
import time

FRESH = 5.0                 # seconds since `alive` was touched for a window to count as running
WAIT = 1.3                  # how long a request stands before the new start opens its own window
_declined = set()


def _touch(path):
    try:
        os.utime(path)
    except OSError:
        with open(path, 'w'):
            pass


def answer(folder, willing, take):
    """Called often by a running window: takes the files it is `willing(path)` to open and passes them to `take(path)`."""
    os.makedirs(folder, exist_ok=True)
    alive = os.path.join(folder, 'alive')
    try:
        old = time.time() - os.path.getmtime(alive) > 1.5
    except OSError:
        old = True
    if old:
        _touch(alive)
    for name in os.listdir(folder):
        if not name.endswith('.ask') or name in _declined:
            continue
        ask, mine = os.path.join(folder, name), os.path.join(folder, name[:-4] + '.taken')
        try:
            if time.time() - os.path.getmtime(ask) > 30:        # left behind by a start that was cut short
                os.remove(ask)
                continue
            with open(ask, encoding='utf-8') as handle:
                path = json.load(handle)['path']
            if not isinstance(path, str) or not willing(path):
                _declined.add(name)
                continue
            os.rename(ask, mine)                                # only one window can do this, and not once it is withdrawn
        except (OSError, ValueError, KeyError, TypeError):
            continue
        take(path)


def hand_over(folder, path):
    """Offer a file to the running windows. True when one has taken it."""
    try:
        if time.time() - os.path.getmtime(os.path.join(folder, 'alive')) > FRESH:
            return False
        if sys.platform == 'win32':
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)   # let that window come to the front
        stem = os.path.join(folder, '%d-%d' % (os.getpid(), time.time_ns()))
        with open(stem + '.new', 'w', encoding='utf-8') as handle:
            json.dump({'path': path}, handle)
        os.rename(stem + '.new', stem + '.ask')
    except OSError:
        return False
    end = time.time() + WAIT
    while time.time() < end and not os.path.exists(stem + '.taken'):
        time.sleep(0.04)
    for _ in range(50):
        try:
            os.remove(stem + '.ask')                            # withdrawn: nobody can take it any more
            return False
        except FileNotFoundError:
            break                                               # somebody has
        except OSError:
            time.sleep(0.02)                                    # being read at this moment
    try:
        os.remove(stem + '.taken')
    except OSError:
        pass
    return True
