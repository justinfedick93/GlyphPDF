"""Write version_info.txt, which gives GlyphPDF.exe its name and version in Windows.

Windows shows this name in the "Open with" list and in Task Manager.
"""
import os
import re

here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, 'app.py'), encoding='utf-8') as handle:
    version = re.search(r"^VERSION = '([^']+)'", handle.read(), re.M).group(1)
numbers = tuple(([int(n) for n in re.findall(r'\d+', version)] + [0, 0, 0, 0])[:4])
strings = [('CompanyName', 'Atlas Endeavour Projects'), ('FileDescription', 'GlyphPDF'), ('FileVersion', version),
           ('InternalName', 'GlyphPDF'), ('OriginalFilename', 'GlyphPDF.exe'), ('ProductName', 'GlyphPDF'),
           ('ProductVersion', version)]
text = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=%r, prodvers=%r, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [%s])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""" % (numbers, numbers, ', '.join('StringStruct(%r, %r)' % kv for kv in strings))
with open(os.path.join(here, 'version_info.txt'), 'w', encoding='utf-8') as handle:
    handle.write(text)
print('GlyphPDF', version)
