GLYPHPDF - PDF viewer and logging plan markup tool, with a shared shape library
Atlas Endeavour Projects / Justin Fedick
https://atlasendeavour.ca

BUILD
Double-click Build_EXE.cmd on Windows with Python 3 installed.
The result is dist\GlyphPDF.exe. Techs get the installer, GlyphPDF_Setup.exe (see below).
Install_Shell_Integration.cmd adds "Open with GlyphPDF" to the right-click menu
for PDFs (it does not change the default PDF program).

WHAT IT DOES
- Opens any PDF: zoom, pan, pages, copy text out of it.
- Marks up logging plan maps with your legend's feature types and symbols.
- Keeps every markup in a shape library by its position on the ground, so it
  shows on every georeferenced map that overlaps it.
- Imports shapefiles, KML/KMZ and other GlyphPDF libraries.
- Exports one ZIP for the office: a GeoPackage per attached database (exact field
  names), shapefiles, a KMZ, and the markups as a small library to merge.

THE SHAPE LIBRARY
One file, by default Documents\Glyph\Glyph Library.glyphlib. File > Library
opens another one or starts a new one (one per client, if you like). The
feature list lives in the library, so list and shapes travel together.

Built not to corrupt:
- Every change is saved within a couple of seconds; there is no Save step.
- A save writes a complete new file, checks it reads back, then swaps it in
  with one atomic rename. A crash or power cut leaves the old file or the new
  one, never half of each.
- The file carries a checksum. A damaged or half-synced copy is detected, not
  trusted.
- A backup is kept every few minutes in "<library name> backups" beside it
  (newest 40). If the library fails its check, the newest good backup opens
  automatically and the damaged file is set aside, not deleted.
  File > Library > Restore from a backup goes back by hand.
- Markups have their own ids and edit times, so two copies of a library merge
  cleanly: File > Import > GlyphPDF library. Newest edit wins, nothing doubles up.
Limit: it is one writer at a time. Two people saving to the same file in a
shared folder will overwrite each other; have each tech send an export and
merge them instead.

MARKUP INVENTORY
Inventory (toolbar, or Ctrl+I) lists everything in the library by the PDF it
was drawn on, or the file it was imported from, with the feature types under
each, the blocks, who drew them and when. Group by Block instead if you prefer.
Select rows, then:
- Delete selected: removes them from the library and every map. A backup of
  the library as it stood is kept first, so it can be undone.
- Export selected: the same office ZIP, for just those markups.
- Save selected as library: a small .glyphlib of just those, to archive or hand on.
- Back up whole library: a dated copy wherever you choose.
- Inventory to CSV: one row per markup (source PDF, type, block, attributes,
  position, who and when).
Each markup keeps the name of its PDF even if that PDF is later moved or deleted.

WHAT SHOWS ON A MAP
The box above the feature list: everything on this map / only what was drawn
on this map / only the current block. Click the dot beside a feature type or a
group heading to hide or show it. Select a markup and press M to keep it on
this map only. Deleting a markup removes it from the library, on every map.
A PDF with no georeferencing can still be marked up; those markups stay with
that PDF and are left out of exports (or add control points under
Setup menu > Georeferencing).

LAYOUT
Laid out like a desktop GIS, in a light theme: a ribbon with Map, Edit, Share
and Setup tabs, a Map markup panel on the left (feature types by group, each with
a checkbox to turn it off or on) and an Attributes pane on the right. The status bar shows the view scale and UTM
coordinates under the cursor.

PREFERENCES
Setup > Preferences, per computer: show the full attribute table for the
selected markup (off by default, so a tech sees only what they fill in),
snapping, updates, and the update address. "Update automatically" (on by default)
downloads new versions in the background and installs them when GlyphPDF closes;
with it off, GlyphPDF asks first. GlyphPDF checks every time it is launched, every
hour, every day, every week or never.
Help > About shows the version, where GlyphPDF is installed and which library is
in use.

CHANGING A MARKUP
Edit tab > Select, then click the markup.
- Attributes pane: shows only what the tech fills in for that feature (for
  example Slope % or FC number) and lets them change its feature type. A change
  applies on Enter or when they click away. Turn on "Show the full
  attribute table" under Setup > Preferences for the office view: block / CP / licence per markup,
  "Show on this map only", measurements and the PDF it came from.
- Move it: drag it.
- Reshape a line or polygon: drag a square to move a vertex, drag a small
  circle between two squares to add one, right-click a square to remove it.
- Slope arrow: drag the square to move the point, the round handle to turn it.
- Delete: the Delete key or the button in the pane. Ctrl+Z undoes any of this.
The change is saved to the library and shows on every map.

DRAWING
Click a feature in the list, then draw.
     Point            one click
     Slope Arrow      draw a short line pointing downslope. It is saved as ONE
                      POINT at the middle of the line, shown as an arrow the
                      size of the ones printed on the plan. Its angle is
                      0 = north, 90 = east, clockwise, from UTM grid north.
     Line / polygon   click each corner; double-click, Enter or right-click ends
The only question GlyphPDF asks is the block name, once per map. A markup just
drawn shows in the Attributes pane, where its own fields (Slope %, FC number...)
can be filled in then or later. The block name is stamped on every markup drawn
on the map; change it under Map Settings. Licence, CP and FDU are not asked and
export blank unless typed per markup in the full attribute table (Preferences).

BUILDING A FEATURE LIST
Setup > Feature list > Build or load a list. A list decides what a tech can draw
and, when it is built from a database, where each markup goes on export.
From a file geodatabase (.gdb folder) or a GeoPackage / zipped geodatabase:
  GlyphPDF reads the feature classes, fields, coded-value domains, subtypes and
  the values your data really uses. Each class is split into feature types by one
  field (it suggests which). Tick the classes, the values, and what the tech fills
  in; pick the field that takes the block name. "Only what the data uses" trims
  long domains. Names that match the built-in legend get its symbols. ArcGIS is
  not needed and the database is only read. Needs a version 10 or newer database.
From a spreadsheet:
  Save a blank spreadsheet template, fill it in with Excel, keep it as CSV, and
  load it. One row is one feature type. "Tech fills in" takes questions separated
  by ; with an optional type: Slope % [number]; Class [S1|S2|S3]. Save list >
  Spreadsheet writes the current list the same way, for editing in bulk.
Replace or add: adding a second database links types with the same name, so one
drawn markup exports to both. Slope points are linked whatever they are called.
Save list > Feature list for a tech makes the .gfl to send out.
The program itself comes with a plain logging plan list and no database.

DATABASES
With a database attached, each markup is written in that database's own feature
class, field names and domain codes. Change any line under Feature list > (pick
the type) > Database, for example
    HARVESTPOINT | Feature=Slope; Angle={azimuth}; Slope={SLOPE}
Every output table carries all the fields of the real feature class, in order, so
loading is an Append with matching names: add the .gpkg in ArcMap 10.2.2+ or
ArcGIS Pro and Append each table into the feature class of the same name. The
GeoPackage was checked with GDAL, not ArcGIS. Exports never show a database's own name:
they are Logging Plan 1, Logging Plan 2 and so on, in the order of the feature list. The shapefiles are the fallback;
their field names stop at 10 characters and the export README lists each one.

TWO VIEWS
A georeferenced PDF opens in the map view; any other PDF opens in the document view. The
Document and Map buttons at the top right switch, and GlyphPDF remembers the choice for
that file. Opening a PDF from Explorer adds a tab to a window that is already open.

OPENING FILES
Drop files anywhere on the window, use File > Open, click a recent file on the start
screen, or right-click a PDF in Explorer. PDFs open as tabs, maps and documents each in
their own view. Dropped KML, KMZ and .shp files go to the import window; pictures become a
new document. Ctrl+Tab goes to the next tab, Ctrl+W closes one, and right-clicking a tab
opens it in a window of its own. Closing a map loses nothing: markups are in the library.
Undo starts afresh each time a map tab is picked.

THE MARKUP LIST
Sort above the list orders it A to Z, by points, lines and areas, or most used first; or drag
a type or group up or down. Block and reserves stay at the bottom unless you move them. The order is also the
drawing order: among points, lines and areas alike, what is higher in the list is on top.

MEASURING ON THE MAP
Distance and Area on the Map tab. The total, each side and its bearing show while you click;
the same sizes show while drawing any line or area markup. When done, Save keeps it as a
Measured Distance or Measured Area whose label follows its shape, and Save As makes it any
type in the list, for example a road. Show Size on the Edit tab puts the size on any other
line or area. Lengths are in metres and areas in hectares unless Setup > Preferences says
otherwise; exports always use metres and hectares. Distances are along the map grid and flat:
slopes are not added.

THE DOCUMENT VIEW
- Read: tabs, continuous scrolling, thumbnails, bookmarks, search, links, full screen.
- Comment: highlight, underline, strikeout, notes, text boxes, pen, shapes, stamps,
  signatures (a picture of one, not a certificate) and pictures. They are saved as
  standard PDF comments, added to the end of the file, so the original is not rewritten.
- Edit Page tab: retype, move, delete or recolour text that is already on the page; add
  text and pictures; swap a picture; header, footer, page numbers and watermark. Text is
  edited a line at a time and does not flow on to the next line. If an edit would disturb
  anything else on the page, it is refused and the page stays as it was.
- Forms tab: make fields (text, date, tick box, option, drop-down, signature), or let Find
  Blanks turn the underlines and boxes of a printed form into fields. Move, resize, rename
  and duplicate them, and say which must be filled in.
- Fill in forms; save the entries as a table (.csv), fill in from one, or make one filled
  copy for each of its rows. Flat Copy makes the version to send.
- File > New blank document.
- Tools tab:
  Distance and Area measure the ground on a georeferenced page; on any other, the scale you
  set (or one printed on the page, or something whose length you know). Metres or feet.
  Compare lays two versions over each other, red for what went and blue for what came, and
  lists every change. Replace All changes words in the whole file. Find in Folder looks
  through every PDF in a folder.
  Black out: Mark or Mark Words, then Apply. The page becomes a picture with the rest of its
  words still searchable, so nothing is left under the black. GlyphPDF says if the same words
  are still elsewhere in the file, and will not save marks that were never applied without asking.
  Password saves a protected copy (AES-256); Unlock takes the protection off again, for
  whoever has the password for changing. Night colours, Snapshot, and comments as a table.
- Comments also include clouds, callouts, paths and outlines.
- Pages: rotate, delete, drag to reorder, insert, extract, split, combine (pictures too); export as images
  or text. Taking pages out or moving them rewrites the file; a removed page is really gone.
- Print, including at true size for scaled maps.
- Unsaved changes are kept aside every few seconds and offered back after a crash.
Protected PDFs can be read but not changed. Not included: reading or editing text in scans,
and certificate signatures (a signature here is a picture of one).
A new blank document cannot be recovered after a crash until it has been saved once.

FEATURE LISTS FOR DIFFERENT WORK
Click the list name at the top of the Map markup panel to switch: General Markup, Logging
Plan, Site Inspection, Field Survey, Land and Property, or your own. A list decides what can
be drawn and whether GlyphPDF asks for a block, site, survey or property name. Markups already
drawn always stay, and your own list is set aside in the same menu when you switch away.

IMPORTING KML, KMZ AND SHAPEFILES
Map > Import reads the file and lists what is in it, one row per folder, colour, name or
any field. Each row shows how it looks in the file and what it will become:
- a type from your feature list, with that type's symbol (guessed from the name when it is
  clear: "Prop Perm Rds" is Proposed Permanent Road);
- a new type that keeps the file's colour, width and fill;
- or nothing, with Don't import.
Select several rows (Ctrl, Shift or Ctrl+A) to set them together. The label on the map and
each detail can come from the name, the folder or a field, or be typed once for all. The
choices are remembered for the next file with the same row names. Only what you choose is
kept; other fields in the file are not. Shapes already in the library at the same spot are
not added again. Holes in areas, linked files and picture overlays are left out, and it says so.
With more than 1,500 markups in view, labels that would pile up are skipped until you zoom in.

CHANGING MANY AT ONCE
Edit > Select Many: click markups or drag a box. Same Type adds the rest of that type on the
map. Change sets the type, label, block or details of all of them; Ctrl+Z puts them back.

SELECT EXPORT
Share > Select Export sends only part of a map. Click markups to add or remove them, or
drag a box to add everything it touches, then Export ZIP or Export KMZ in the bar at the
top of the map. Esc or Done finishes.

SAVING MARKUPS INTO THE PDF
Share > Save PDF writes a copy with the visible markups drawn in, in the legend
symbols, on PDF layers named "GlyphPDF - <group>" that can be switched off. The
original is never changed. The copy stays a GeoPDF: its map frames are untouched,
and a page placed with control points gets its georeferencing written in. The
markups and their attributes also travel inside the file, so opening the copy in
GlyphPDF on another computer offers to add them to that library for editing and
export. Anyone with the PDF can read that data; office database mappings are left
out. Map > This Map Only hides markups that came from other maps, here and in the
saved copy.

CHECKING MARKUPS
Share Export and Save PDF first list what looks unfinished: slope arrows with no or
an unlikely percent, missing block names, missing or repeated corner and landing
numbers, outlines that cross themselves and markups drawn twice. Show on map jumps to
one. You can always send anyway. Share > Check Markups runs it at any time.

IMPORTING
Shapefile (needs its .prj; NAD83/WGS84 UTM, BC Albers or lon/lat), KML, KMZ.
Shapes are matched to feature types: a shapefile named after a feature class
with that database's coded values (e.g. HARVESTPOINT with Feature=FC) becomes
that type, values and block included; a KML folder or FEATURE field named
after a type does the same. Anything else lands in the "Imported" group.
Polygon holes are dropped.

FEATURE LISTS AND GROUPS
Feature list > edit > Save list to file (.gfl), ticking only the groups a tech
needs. They load it with Feature list > Load list from file (replace or add).

OPENING PDFS FROM WINDOWS
Right-click a PDF > Open with GlyphPDF (Windows 11: under "Show more options"), or
Open with > GlyphPDF. Each PDF opens in its own window. All windows share the one
library: each save brings in what the others saved, and a window picks up their
markups when you click back into it.

INSTALLING AND UPDATES
Installing: give a new tech GlyphPDF_Setup.exe from the newest GitHub release. It
is a normal installer wizard that installs into C:\Program Files\GlyphPDF for
everyone on the computer, so Windows asks for administrator approval. It adds
Start Menu and optional Desktop shortcuts and "Open with GlyphPDF" for PDFs, and
shows up in "Add or remove programs". Uninstalling never touches the shape
library in Documents.

Updates come from the GitHub repository's Releases. config.json points at
   https://github.com/justinfedick93/GlyphPDF/releases/latest/download/latest.json
Each installed copy checks that address as set in Preferences, downloads a newer
version's installer and refuses it unless its sha256 matches. When GlyphPDF closes
the installer runs: Windows asks for administrator approval and the program is
replaced. GlyphPDF opens again if you chose "Close and update now". If approval is refused, the current
version stays (it has to be started again by hand) and the update is offered
again next time.

To release a new version:
1. Change VERSION near the top of app.py to a higher number and commit it to
   the main branch (this can be done in GitHub's web editor).
2. GitHub builds GlyphPDF.exe and the installer on a Windows machine and publishes
   a release with GlyphPDF_Setup.exe and latest.json
   (.github/workflows/release.yml). Nothing is built if a release for that
   version already exists.
3. Every installed copy offers it at its next start.
To build and publish by hand instead: install Inno Setup, run Build_EXE.cmd,
then Make_Release.cmd, then attach dist\GlyphPDF_Setup.exe and dist\latest.json to a new GitHub release.

Windows may show a SmartScreen warning for an unsigned program the first time.
The release files are public, so office feature lists (.gfl) stay out of the
repository: send those to your techs directly.

FILES
app.py          the program             geo.py        GeoPDF reading + projections
library.py      the shape library       schema.py     feature lists
symbols.py      map symbology           export.py     GeoPackage / shapefile / ZIP
docview.py, docactions.py, docforms.py, docmore.py   the document view and its tools
opening.py      dropped files, map tabs, recent files, start screen
pagework.py     blacking out, comparing, pictures as pages, passwords
pagedit.py      changes to what is on a page
formfields.py   form fields: made, read, written, found on a printed page
docfile.py      pages, form entries, undo and saving of a document
annots.py       comments: drawing them, writing and reading them as PDF comments
printing.py     printing through Windows
instance.py     handing a file to a window that is already open
starters.py     the ready-made feature lists
importer.py     sorting and matching imported shapes
gpkg.py         GeoPackage writer       interchange.py  KML/KMZ + shapefile import
icons.py        toolbar icons           glyph.ico / glyph.png  application icon
updater.py      update check + install  make_release.py writes latest.json
installer.iss   Inno Setup script for GlyphPDF_Setup.exe
default_list.py  built-in feature list  listbuild.py  lists from a database or CSV
pdfdoc.py       opens, draws and reads PDFs     pdfsave.py   PDF copies with markups
checks.py       look-over before sending        tour.py      first-run walkthrough
THIRD_PARTY.txt licences
sourcedb.py     geodatabase / GeoPackage structure reader (read only)

TESTED
On Linux against TFL55_22-SW-01_LoggingPlanMap.pdf and both geodatabases.
GitHub's Windows build tests installing, updating and Open with GlyphPDF.
Not tested: loading the export into ArcGIS.
