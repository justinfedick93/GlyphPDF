# GlyphPDF

PDF viewer, map markup and field mapping, with a shared shape library.
[Atlas Endeavour Projects](https://atlasendeavour.ca) / Justin Fedick.

- Opens any PDF; marks up georeferenced maps with ready-made or custom feature lists.
- Keeps every markup in a shape library by ground position, so it shows on every map that overlaps it.
- Imports shapefiles and KML/KMZ; exports GeoPackage, shapefiles and KMZ matched to your own geodatabase.
- Builds its feature list from your own geodatabase, GeoPackage or a spreadsheet template.
- Installs into Program Files and offers updates from this repository's releases.

## Download

Download `GlyphPDF_Setup.exe` from the [latest release](../../releases/latest) and run it. It installs into Program Files,
so Windows asks for administrator approval, then and at each update. GlyphPDF offers new versions when it starts.

## Releasing a new version

Raise `VERSION` near the top of `app.py` and commit to `main`. The workflow in
`.github/workflows/release.yml` builds `GlyphPDF.exe` and the installer `GlyphPDF_Setup.exe` on Windows, tests them and publishes a
release; installed copies offer it at their next start. Pull requests are built and tested but not published.

To build by hand on Windows: `Build_EXE.cmd`. See `README.txt` for everything else.
