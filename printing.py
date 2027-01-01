"""Printing on Windows: the usual print dialog, then each page drawn at the printer's resolution.

Pages go to the printer in strips, so a large map sheet prints at true size without
needing the whole sheet in memory.
"""
import ctypes
import sys

AVAILABLE = sys.platform == 'win32'
STRIP = 6_000_000           # pixels at a time
MAX_DPI = 300


class DOCINFO(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_int), ('lpszDocName', ctypes.c_wchar_p), ('lpszOutput', ctypes.c_wchar_p),
                ('lpszDatatype', ctypes.c_wchar_p), ('fwType', ctypes.c_uint32)]


class PRINTDLG(ctypes.Structure):
    _fields_ = [('lStructSize', ctypes.c_uint32), ('hwndOwner', ctypes.c_void_p), ('hDevMode', ctypes.c_void_p),
                ('hDevNames', ctypes.c_void_p), ('hDC', ctypes.c_void_p), ('Flags', ctypes.c_uint32), ('nFromPage', ctypes.c_uint16),
                ('nToPage', ctypes.c_uint16), ('nMinPage', ctypes.c_uint16), ('nMaxPage', ctypes.c_uint16), ('nCopies', ctypes.c_uint16),
                ('hInstance', ctypes.c_void_p), ('lCustData', ctypes.c_void_p), ('lpfnPrintHook', ctypes.c_void_p),
                ('lpfnSetupHook', ctypes.c_void_p), ('lpPrintTemplateName', ctypes.c_void_p), ('lpSetupTemplateName', ctypes.c_void_p),
                ('hPrintTemplate', ctypes.c_void_p), ('hSetupTemplate', ctypes.c_void_p)]


def place(page, paper, offset, printable, dpi, mode):
    """Where a page goes on the sheet.

    page       page size in points, already turned to suit the sheet
    paper      sheet size, offset = top left of its printable part, printable = that part's size, all in printer dots
    mode       'fit' (fill the printable area), 'shrink' (only ever smaller) or 'actual' (true size, for scaled maps)
    Returns (x, y, width, height) in printer dots from the printable corner.
    """
    w, h = page[0] * dpi[0] / 72, page[1] * dpi[1] / 72
    k = min(printable[0] / w, printable[1] / h)
    if mode == 'shrink':
        k = min(1.0, k)
    if mode != 'actual':
        w, h = w * k, h * k
        return round((printable[0] - w) / 2), round((printable[1] - h) / 2), round(w), round(h)
    return round((paper[0] - w) / 2 - offset[0]), round((paper[1] - h) / 2 - offset[1]), round(w), round(h)


def turned_to_suit(page, printable):
    """True when the page fits the sheet better on its side."""
    return (page[0] > page[1]) != (printable[0] > printable[1]) and abs(page[0] - page[1]) > 1


def strips(w, h, side, scale):
    """Cut a page into pieces across the sheet: [(box in page points, from, to)] with from/to as parts of the sheet height."""
    across, down = (h, w) if side else (w, h)
    rows = max(1, int(STRIP / max(1, across * scale)))
    n = max(1, int(-(-down * scale // rows)))
    out = []
    for s in range(n):
        a, b = down * s / n, down * (s + 1) / n
        out.append(((w - b, 0, w - a, h) if side else (0, a, w, b), s / n, (s + 1) / n))
    return out


def _gdi():
    g = ctypes.WinDLL('gdi32', use_last_error=True)
    g.GetDeviceCaps.argtypes = [ctypes.c_void_p, ctypes.c_int]
    for name in ('StartPage', 'EndPage', 'EndDoc', 'AbortDoc', 'DeleteDC'):
        getattr(g, name).argtypes = [ctypes.c_void_p]
    g.StartDocW.argtypes = [ctypes.c_void_p, ctypes.POINTER(DOCINFO)]
    g.CreateDCW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p]
    g.CreateDCW.restype = ctypes.c_void_p
    return g


def choose(owner, pages):
    """The Windows print dialog. Returns (device context, None or (first, last), copies to send ourselves), or None."""
    dlg = ctypes.WinDLL('comdlg32')
    d = PRINTDLG()
    d.lStructSize = ctypes.sizeof(d)
    d.hwndOwner = owner
    d.Flags = 0x100 | 0x4 | 0x40000                 # return a context, no "selection", the driver makes the copies
    last = min(pages, 65535)
    d.nFromPage, d.nToPage, d.nMinPage, d.nMaxPage, d.nCopies = 1, last, 1, last, 1
    if not dlg.PrintDlgW(ctypes.byref(d)):
        code = dlg.CommDlgExtendedError()
        if code:
            raise OSError('Windows could not open the print dialog (code %d). Is a printer installed?' % code)
        return None
    kernel = ctypes.WinDLL('kernel32')
    kernel.GlobalFree.argtypes = [ctypes.c_void_p]
    for handle in (d.hDevMode, d.hDevNames):
        if handle:
            kernel.GlobalFree(handle)
    return d.hDC, (d.nFromPage, d.nToPage) if d.Flags & 2 else None, max(1, d.nCopies)


def run(hdc, title, pages, mode='shrink', copies=1, output=None, progress=None):
    """Print `pages`: [(width, height, render)] with render(scale, box) -> RGB picture, sizes in points."""
    from PIL import Image, ImageWin
    g = _gdi()

    def cap(n):
        return g.GetDeviceCaps(hdc, n)
    dpi, printable, paper, offset = (cap(88), cap(90)), (cap(8), cap(10)), (cap(110), cap(111)), (cap(112), cap(113))
    info = DOCINFO(ctypes.sizeof(DOCINFO), title[:60], output, None, 0)
    if g.StartDocW(hdc, ctypes.byref(info)) <= 0:
        g.DeleteDC(hdc)
        raise OSError('The printer did not accept the job.')
    try:
        n = 0
        for _ in range(copies):
            for w, h, render in pages:
                if progress:
                    progress(n)
                n += 1
                side = turned_to_suit((w, h), printable)
                x, y, dw, dh = place((h, w) if side else (w, h), paper, offset, printable, dpi, mode)
                if g.StartPage(hdc) <= 0:
                    raise OSError('The printer stopped the job.')
                scale = min(dw / (h if side else w), MAX_DPI / 72)
                for box, a, b in strips(w, h, side, scale):
                    top, end = y + round(dh * a), y + round(dh * b)
                    if end < 0 or top > printable[1]:
                        continue
                    img = render(scale, box)
                    if side:
                        img = img.transpose(Image.Transpose.ROTATE_90)
                    ImageWin.Dib(img).draw(ImageWin.HDC(hdc), (x, top, x + dw, end))
                if g.EndPage(hdc) <= 0:
                    raise OSError('The printer stopped the job.')
        g.EndDoc(hdc)
    except BaseException:
        g.AbortDoc(hdc)
        raise
    finally:
        g.DeleteDC(hdc)


def printer(name):
    """A device context for a printer by name, without the dialog (used by the tests)."""
    return _gdi().CreateDCW('WINSPOOL', name, None, None)
