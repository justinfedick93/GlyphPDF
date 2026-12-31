# Glyph

PDF viewer and logging plan markup tool with a shared shape library.
ATLAS Projects / Justin Fedick.

- Opens any PDF; marks up georeferenced logging plan maps with legend symbology.
- Keeps every markup in a shape library by ground position, so it shows on every map that overlaps it.
- Imports shapefiles and KML/KMZ; exports GeoPackage, shapefiles and KMZ matched to the office geodatabases.
- Installs itself per user and updates itself from this repository's releases.

## Download

Download `Glyph_Setup.exe` from the [latest release](../../releases/latest) and run it. It installs for the current user
(no administrator password) and Glyph keeps itself up to date from then on.

## Releasing a new version

Raise `VERSION` near the top of `app.py` and commit to `main`. The workflow in
`.github/workflows/release.yml` builds `Glyph.exe` and the installer `Glyph_Setup.exe` on Windows and publishes a release;
installed copies pick it up at their next start.

To build by hand on Windows: `Build_EXE.cmd`. See `README.txt` for everything else.
