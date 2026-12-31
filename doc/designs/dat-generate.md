# DAT Generation (`frit dat generate`)

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-27

--------------------------------------------------------------------------------

## Overview

This document describes `frit dat generate`, and an equivalent MCP tool, which write a DAT file from a directory or
archive of ROMs ([issue #25](https://github.com/Ferroin/frit/issues/25)). The DAT lists what is in a collection, so that
FRIT or another ROM manager can later verify that collection or organize files to match it.

By default, the command looks inside archives, hashes files as they are stored, lists each ROM that FRIT recognizes as
one game named after its file, and writes a single FDAT file. Options select another DAT format, other hashes, one DAT
per platform, the hashes of the archives themselves, or the canonical form of the data: without copier headers, and with
disc images and compressed 3DS files unpacked.

Most of what the default needs already exists: scanning, format detection, hashing, name filters and DAT writing. This
design connects these parts. It also adds two things that FRIT does not have: a way for a ROM format to state that data
it unpacks is exact, and support for DAT items that name a file without recording its data.

It extends [dat.md](dat.md), which describes the DAT model, matching and writing, and reuses rules of
[manage.md](manage.md) for running without a DAT.

## Glossary

[dat.md](dat.md) defines *view* and the kinds of match, such as `DERIVED` and `PARTIAL`. [manage.md](manage.md) defines
*item*, *entry* or *game*, *primary file*, *sheet*, *container* and *final fallback format*. This document also uses:

- **Raw fallback:** listing a file that no other format recognizes in the final fallback format, `unknown-raw`.
- **Autopatching:** applying patches that FRIT finds beside a ROM, which changes the data that is hashed.
- **Claim:** a ROM claims every file that it consists of, so that no other game is made from these files.
- **Set:** a ROM that is a whole folder or archive, such as an arcade game.
- **Stored form:** the files of a ROM as they are on disk or in an archive.
- **Canonical form:** the data of a ROM without a copier or emulator header, or unpacked from a disc image or a
  compressed 3DS file.
- **Withheld:** left out of the DAT because the file belongs to a sheet that failed.
- **Item without data:** an item that names a file, but has neither a size nor hashes. A **placeholder** is the text
  that stands for one in a Logiqx or ClrMamePro file.
- **Own sheet:** the sheet that a ROM was loaded from, such as the CUE file of a BIN/CUE disc.

## The Problem

FRIT can match files against DATs, organize them with DATs, and convert DATs between formats. It cannot make one. DATs
come from preservation groups, and cover what those groups catalog. A user whose files are not in such a DAT, such as
homebrew, translations, personal dumps or a hand-picked selection, has no DAT for them, and so:

- **cannot verify them later.** FRIT finds damaged or missing files by comparing a collection with a DAT. Without one, a
  file that changed on disk looks the same as one that did not.
- **cannot give another copy the same layout.** `frit manage` without a DAT uses the names that files already have. It
  cannot restore the names and grouping of an existing collection in a second, unsorted copy.
- **cannot hand the list to another tool.** Other ROM managers read DATs, not FRIT reports.

Other tools can make DATs, but igir's `dir2dat`, which the issue names as the model, works from files and folders and
does not detect ROM formats. Reading the source of [igir 5.8.1](https://github.com/emmercm/igir/tree/v5.8.1) showed
that:

- an archive always becomes one game, also when it holds unrelated ROMs;
- a folder with several loose files can become one game, so 500 ROMs in a `SNES` folder are listed as one game;
- if two folders each hold only a file called `game.bin`, one of the two files is left out without a message.

A DAT is also only useful if the files it was made from match it, and this does not follow from hashing every file.
FRIT compares the data that a ROM format presents, which is not always a file on disk. A CUE sheet can name a compressed
track, for example, whose decompressed data is what FRIT compares. A generator that hashes the wrong one of the two
writes an entry that FRIT cannot match.

A generated DAT has a limit that a published one does not. It records what was on disk when it was made, and FRIT cannot
tell a good dump from a bad one. It can show that files have not changed since then, but not that they were right to
begin with. Where a published DAT covers a collection, checking against that DAT first is the better choice. The user
guide says so.

## Goals

1. **Generate a DAT from a directory or archive.** Available as `frit dat generate` in the CLI and as a tool of the MCP
   server, with the same behavior except for the differences listed under "MCP tool".
2. **Every listed game matches its source.** In the CLI, each game matches in `dat match` as `DERIVED` or better if it
   is checked with the settings that the DAT was generated with. It also matches in `frit manage` wherever `manage`
   accepts that form of the data at all. The settings that matter are autopatching, excluded formats, raw fallback and
   matching hashes. With default settings on both sides, no other option is needed. `--archives files` is the exception:
   its DATs need the options that the summary prints. A game that cannot meet this goal is left out and reported.
3. **One game for each ROM.** Files that belong to one ROM, such as a CUE sheet and its tracks or an arcade set, stay
   together. Folders and archives do not group unrelated ROMs. No ROM is dropped because of its name: different ROMs
   with the same name are both listed, under different names. ROMs with the same name and the same data are listed once
   and counted. The same data under two names is listed twice.
4. **Usable in other ROM managers.** Every DAT format that FRIT can write is supported: `fdat`, which is the default,
   `logiqx-xml` and `clrmamepro-txt`. The hashes are selectable, and default to those that FRIT matches by: CRC32, MD5,
   SHA-1 and SHA-256.
5. **The user chooses what is hashed.** By default, the files inside archives, as they are stored. On request, the
   archives themselves, or the canonical form.
6. **Canonical data is only listed when it is exact.** The canonical form leaves out copier and emulator headers, and
   unpacks compressed 3DS files and disc images whose original data can be reconstructed completely. A ROM without an
   exact canonical form is listed as it is stored, and the summary says so.
7. **The same selection as `manage` without a DAT.** Name filters, excluded formats, autopatching and raw fallback work
   as they do there, and raw fallback is off unless requested. A filter by file extension is added.
8. **Problems do not stop the run, and are not hidden.** A file that cannot be read leaves out its whole game, and the
   DAT is still written. The summary lists what was left out, renamed, merged or listed in another form, and the exit
   status shows that the result is incomplete. If there is nothing to list, no DAT is written, and the command fails.
   With `--strict`, a DAT that could not hold all of the data is not written either. Broken links are logged as
   warnings, here and in every other command that scans folders.
9. **Sheets that cannot be reproduced are listed without data.** A CUE or GDI sheet that FRIT would have to make up is
   listed by name, without a size or hashes. FRIT reads, writes and matches such items in every DAT format it can write.
10. **One DAT, or one per platform.** Splitting puts ROMs without a known platform in a DAT called `Unknown`.

## Non-Goals

- **Other conversions to a canonical form**, such as the byte order of Nintendo 64 ROMs, decrypting 3DS files, or
  removing wrappers that are not copier or emulator headers, such as the CPR format of Amstrad cartridges.
- **Making up the contents of a CUE or GDI sheet** and recording its hashes.
- **Checking the contents of a sheet** that takes the place of an item without data. FRIT reports that the sheet was not
  verified.
- **Changing what `manage` accepts.** It keeps refusing a ROM with a header for an entry that lists the data without it.
- **Adding data that files do not hold**, such as regions, release dates or parents of clones.
- **Updating or merging existing DATs.** Each run writes new files.
- **Listing files that only accompany a ROM**, such as playlists, patches and the configuration overlays that
  [manage-aux.md](manage-aux.md) covers.
- **Generating fixdats**, which list what a collection lacks compared with a DAT. Issue
  [#26](https://github.com/Ferroin/frit/issues/26) and [fixdat.md](fixdat.md) cover them.

## Open Questions

None at present.

## Critical User Journeys (CUJs)

### CUJ 1: Catalog a collection and verify it later

- **Given**: a folder of ROMs, some in ZIP and 7z archives, and no DAT that covers them.
- **When**: the user runs `frit dat generate ~/roms roms.fdat`, and months later `frit dat report roms.fdat ~/roms`.
- **Then**: the first command writes one FDAT with a game for each recognized ROM. The report lists every unchanged ROM
  as a match. A ROM in one file that was damaged since then no longer matches by its data. A disc with a damaged track
  is listed as `PARTIAL`.

Two limits apply to the second command. FRIT can take the CRC32 of a file from the archive that holds it, so a DAT that
only records CRC32 does not reveal damage inside an archive unless `verify-container-hashes` is on. The ROM cache does
not notice damage that keeps the size, modification time and inode of a file. A full check needs that setting, and the
cache turned off.

### CUJ 2: Give an unsorted copy the same names

- **Given**: a DAT generated from a sorted collection, and a second copy of the files with other names.
- **When**: the user runs `frit manage --dat roms.fdat ~/unsorted ~/sorted`.
- **Then**: the files are written with the names from the DAT. These are the names of the first collection, except for
  ROMs that were renamed because of a clash. CUE sheets still load, because the DAT keeps the names that they refer to.

### CUJ 3: Make DATs for another ROM manager

- **Given**: a collection with several platforms.
- **When**: the user runs `frit dat generate --dat-format logiqx-xml --split-by-platform ~/roms ~/dats`.
- **Then**: `~/dats` holds one Logiqx file per platform, and one called `Unknown` for ROMs without a known platform.

### CUJ 4: Make a DAT for archives that must not change

- **Given**: a folder of ZIP archives that another tool has to find unchanged.
- **When**: the user runs `frit dat generate --archives files ~/zips zips.fdat`.
- **Then**: the DAT lists the hashes of each archive that holds at least one recognized ROM. The summary shows the
  options that `frit dat match` and `frit manage` need in order to match the DAT.

### CUJ 5: Compare disc images stored in different ways

- **Given**: a disc as a CHD file, and a DAT made with `--form canonical`.
- **When**: another user with the same disc as BIN/CUE runs `frit dat match`.
- **Then**: the tracks match by their data, and the match is `DERIVED`. The output says that the CUE sheet is present,
  but could not be verified. A GD-ROM is an exception: its DAT names a GDI sheet, so a copy that has a CUE sheet instead
  is only `PARTIAL`.

### CUJ 6: A collection with damaged files

- **Given**: a folder where one archive is damaged, and one CUE sheet names a track that is missing.
- **When**: the user generates a DAT.
- **Then**: the DAT is written without these two games. The summary lists both, with the reason and the tracks that were
  withheld, and the exit status is 15.

## Technical Plan (Architecture)

### Overview of a run

The work is done by a new module, `frit.frontend._common.generate`, which both frontends call. It has two passes: the
first finds ROMs, and the second hashes only those that the first one selected.

```text
 SOURCE
   |
   v
 1. Check options and output paths ---- problem ----> usage error, nothing is read
   |
   v
 2. Scan (shared with manage): detect, load, claim files ----> failed, skipped
   |      no hashing
   v
 3. Select: claims, failed sheets, name and extension filters ----> withheld, filtered
   |
   v
 4. Hash (second pass): reopen each ROM, hash its views,
   |      match the new entry against the ROM -------------> failed, changed, unmatched
   v
 5. Name: split by platform, merge duplicates, resolve clashes ----> renamed, duplicates
   |
   v
 6. Write: in-memory database -> existing DAT writers ----> format losses
   |
   v
 DAT file(s) + summary + exit status
```

Everything to the right of an arrow ends up in the summary.

**Why two passes.** A scan hashes ROMs before it knows which files belong together. In a test with a real PlayStation
disc of 65 MB, hashing during the scan read the BIN file twice, once by itself and once through its CUE sheet, whichever
of the two sorted first. A second pass hashes each file once, and does not hash what a filter leaves out. In return,
every selected ROM is opened twice.

**Solid archives are slow.** FRIT extracts each member of an archive by itself. In a solid 7z archive, this means
unpacking the members before it as well, so the time grows with the square of the number of members, whatever their
order. In a test with members of 1 MiB in one solid block, reading 20 of them took 1.0 s, 40 took 3.8 s and 80 took 14.5
s. This version accepts that cost, and the user guide names it. "Future Improvements" describes a remedy.

### Components

| Component | Status | Role |
| --- | --- | --- |
| `frit.frontend._common.generate` | New | Runs the passes above and returns a `GenerateSummary` |
| `frit.frontend._common.selection` | Changed | Offers its detection, tie and naming rules for use without `manage` |
| `frit.frontend._common.scan` | Changed | Warns about entries of a folder that it leaves out |
| Parsers of CUE, GDI, TOC and MDS sheets | Changed | Return the names in a sheet without opening the files |
| `frit.core.rom.base.ROM` | Changed | New property `canonical_data`, `None` by default |
| ROM formats with headers, compressed 3DS formats, disc image formats | Changed | Declare their canonical data |
| `frit.core.rom.hash` | Changed | Lets one block of code verify checksums recorded by archives |
| `frit.core.dat.base` | Changed | New `MemoryDatabase`, as the writers need a `ROMDatabase` |
| `frit.core.dat.match` | Changed | Rule for a ROM's own sheet; matches name missing and unverified files |
| Logiqx and ClrMamePro formats | Changed | Read placeholders, in the Python and the Rust parser, and write them |
| `frit dat match`, `frit dat convert` | Changed | Show the new lists; write placeholders |
| `frit dat generate`, MCP `dat_generate` | New | Command and tool |
| MCP jobs | Changed | Accept a summary other than that of `manage`, and a hashing phase |

### Finding ROMs

The scan is the one that `manage` uses without a DAT, so formats, excluded formats, autopatching and raw fallback behave
the same. Playlists are skipped, and patches and configuration overlays are not listed.

**Ties.** If several formats fit a file equally well, `manage` without a DAT asks which one to use, and a run without a
terminal reports an error. Most of these questions do not matter for a DAT. Formats that fail to load the file are left
out. If the others list the same files with the same sizes, views and canonical data, claim the same paths, and agree on
whether the ROM is a set, the first one by ID is used without asking. With `--split-by-platform`, the platform must also
be the same. Any other tie is handled as in the frontend's `manage`: the CLI asks, and MCP uses the first format.

**Failed sheets.** If a CUE sheet does not load, nothing claims its BIN files, and each would be listed as a game of its
own. FRIT recognizes a lone PlayStation BIN, so this happens without raw fallback too. After the scan, files with a
sheet extension (`.ccd`, `.cue`, `.gdi`, `.mds`, `.toc`) are therefore checked:

- **A sheet has failed** if no ROM uses it, or if it was only loaded in the final fallback format. A sheet whose format
  the user excluded has not failed, and is skipped.
- **The files that it names are withheld**, unless a loaded ROM uses them through another sheet. A leftover sheet beside
  a working one therefore does no harm. That a file is also a ROM of its own does not protect it, because this is the
  case that the rule exists for.
- **The names are read from the sheet**, without opening the files. MDS sheets hold them in a footer. For CCD sheets,
  they follow from the name of the sheet. The CD-TEXT files of a CUE sheet count as well.
- **If the sheet cannot be read or parsed**, the files in its folder that have its name are withheld, ignoring the
  extension and a trailing track number such as `(Track 2)`. This only applies to raw track data, and to unrecognized
  files with an extension that tracks, subchannel data or CD-TEXT can have. A damaged `game.toc` does therefore not
  withhold `game.nes`, `game.chd` or `game.txt`.
- **The summary** lists the sheet, and everything withheld for it, as one failed game.

This step runs before the filters. A failed sheet that a filter leaves out does not count as a failure, but its files
stay withheld.

**Files the scan leaves out.** When it lists a folder, the shared scanner silently drops everything that is neither a
file nor a folder. In a test, `manage` exited with status 0 and no message for a folder that held a broken link. The
scanner will log a warning for each broken link, link loop, and entry whose type the system does not report. This
applies to every command that scans folders, and does not change the exit status. Pipes, sockets and devices hold no
files to list, and are only logged at the `INFO` level. A file or folder that exists but cannot be read is different: it
is already reported as an error today, which leads to status 15.

### Filters

The name filters that `manage` offers without a DAT are applied to the name that a ROM has before any renaming.
`--filter-category-regex`, `--no-device` and `--only-device` need data from a DAT, so the CLI does not offer them, and
the MCP tool rejects them.

`--include-extensions` and `--exclude-extensions` each take a comma-separated list. Case is ignored, and the leading dot
is optional. The test uses the primary file of a ROM, without the extension of a single-file compression format: both
`game.nes` and `game.nes.gz` are `.nes`, and a CUE/BIN disc is `.cue`. The filters run after files are claimed, so
leaving out `.cue` leaves out the whole disc, and does not turn its tracks into games. A set that is a folder has no
extension. A set that is an archive, such as an arcade game, has that of the archive.

### What an entry lists

**Stored form, the default.** There is one item for each file of the ROM. Its size and hashes come from the view in
`ROM.match_views` that presents that file, because matching compares views. An item never describes a file that has no
view. If any file of a ROM has none, the whole game is left out and reported. The same applies to a ROM that refers to
files outside of its own folder tree, whose names would be paths of the local system.

Items are named as `manage` names files when it runs without a DAT:

- The primary file loses the extension of single-file compression, so `game.nes.gz` is listed as `game.nes`.
- Every other file keeps the name it is referred to by, also if FRIT hashes its decompressed data. A CUE sheet that
  names `track.bin.gz` gives an item called `track.bin.gz` with the hashes of the unpacked track.

The second rule is needed because the alternative breaks discs. A test listed such a track under both names, and ran
`manage` with each DAT. With `track.bin`, `manage` reported success, but the copied sheet still named `track.bin.gz` and
no longer loaded. With `track.bin.gz`, the copy loaded. Other ROM managers will not match this item, as they hash the
compressed file. The summary counts such items.

If autopatching applies a patch, only the patched data has a view, so that is what is listed. The summary counts patched
games. The MCP tool `dat_match` never applies patches, so these games do not match there. The guides for the CLI and
the MCP server say so.

**Canonical form, `--form canonical`.** A ROM format describes its canonical files through a new property:

```text
ROM.canonical_data -> CanonicalData | None        None by default

CanonicalData
  files   one CanonicalFile per file, in order
  sheets  extensions of sheets that would have to be made up, such as '.cue'

CanonicalFile
  view    one of the ROM's match_views, whose data MUST be exact
  ending  what follows the name of the ROM, such as '.sfc' or ' (Track 2).bin'
```

`None` means that the format makes no promise, and the ROM is listed in stored form and reported. The property is part
of the plugin API, so third-party formats can take part. A format MUST return `None` for an individual ROM whose data it
cannot reproduce exactly. A wrong promise is not caught by any check, because the wrong data still matches its source.
Each format that uses the property therefore needs a test against known original data.

| Kind of ROM | Canonical files |
| --- | --- |
| Copier or emulator header, including iNES and A78 | The data after the header |
| Famicom Disk System image with a fwNES header | The disk sides after the header, as an `.fds` file |
| iNES or NES 2.0 with a trainer | `None`: the 512 bytes of the trainer stay in the data after the header |
| Super Nintendo dump of a Game Doctor | `None`: the data is also rearranged |
| Wrapper or header that is not one of these, such as CPR or TVC | `None` |
| Compressed 3DS files: ZCCI, ZCXI, Z3DSX, ZCIA | The uncompressed CCI, CXI, 3DSX or CIA file |
| CD in a CHD | One BIN per track, and a `.cue` item without data. Subcode is not listed |
| GD-ROM in a CHD | One BIN per track, and a `.gdi` item without data |
| CD in a CHD with a stored pregap that extraction drops | `None` |
| CD+G or CD+EG in a CHD | One BIN per track, with sectors of 2,448 bytes for tracks with graphics, and a `.cue` item without data |
| CD+G or CD+EG in a CHD whose subcode is not stored in raw form | `None` |
| DVD in a CHD, and CSO/ZSO images | One ISO |
| GameCube and Wii images in RVZ, WIA or GCZ | One ISO |
| GameCube and Wii images in CISO, WBFS, NKit or NFS | `None`: blocks can be missing, or the size is guessed |
| ISO, BIN/CUE and other files that are already plain | `None`, but not reported, as the stored form is canonical |

The last row needs a distinction, so the summary only reports a ROM without canonical data if one of its views was
extracted, had a header removed, or was decompressed from the primary file. Track numbers have two digits if a disc has
ten or more tracks, as in Redump names. A disc with one track has no track number in its name.

**fwNES images gain a view.** FRIT does not offer the data after a fwNES header for matching today, although it does so
for other headers. The new view also lets these images match existing DATs that list the disks without the header, as
`DERIVED`. As for other headers, `manage` refuses such a match. The Virtual Console format with a `TNES` header also
holds a BIOS. It gets the same view but no canonical data, so it is listed in stored form and reported.

**CD+G and CD+EG discs keep their graphics.** The graphics are in subchannels R to W. An SBI file could not hold them,
as it only stores corrections to subchannel Q. Tracks with subcode are therefore listed as `CDG` tracks, whose BIN files
hold the 96 bytes of subcode after the 2,352 bytes of each sector. `frit rom convert` writes the same files. FRIT only
offers the audio of a CHD for matching today, so these images gain a view for each such track. The new views also let a
CHD match existing DATs that list `CDG` tracks. A DAT made this way does not match BIN files that only hold the audio. A
disc without graphics data is not recognized as CD+G at all, and is listed as an audio CD.

**Compressed 3DS files** already match by their uncompressed data. Metadata that the compressing program added is not
listed. Encrypted data stays encrypted.

**Archives as files, `--archives files`.** Archives are still opened to find out what they hold, but the archive itself
is hashed:

- An archive that holds at least one recognized ROM that passes the filters becomes one game, named after the archive,
  with one item. FRIT does not open an archive inside an archive, so one that only holds archives counts as having no
  recognized ROM.
- An archive that is split into several files is left out and reported, because one item cannot cover all of its files.
- Every other recognized ROM is listed as it is on disk. Loose ROMs are listed as usual, and `game.nes.gz` is hashed as
  a compressed file and keeps its full name.
- The platform is that of the ROMs inside, or `Unknown` if they differ. ROMs that the filters leave out count as well.
  Files that are only found through raw fallback do not, unless there are no others.
- FRIT only matches these entries if the container formats are excluded and raw fallback is on. The summary prints the
  options needed, such as `--exclude-container-formats zip,gzip --raw-fallback`. Several formats can fit one archive, as
  FRIT can have two readers for RAR files. Detection is therefore repeated until no container format accepts the
  archive, and all formats found this way are printed. A system with other readers installed can need another list.
- The source is scanned again with these options before anything is hashed, in the same way as by a check. An archive is
  listed as the second scan found it. Archives and loose ROMs whose files changed after the first scan are left out and
  reported, as is a loose ROM whose files or views differ between the scans. An example is a CUE sheet that names
  `track.bin.gz`. The user is only asked once about a format. There is no second scan if the source has no archives and
  compressed files.
- An archive is left out and reported if the second scan would apply a patch to it, or takes it for another ROM.
- `SOURCE` cannot be a folder in an archive, as that archive is not opened by a check.
- Combining this with `--form canonical` is a usage error, because one asks for files as they are on disk, and the other
  for data that is not.

### Hashing and checking

Each hashing task reopens its ROMs with the format and patches that the scan chose, through the ROM cache, so hashes
that the cache knows are reused. The state of each file is compared with the one recorded by the scan. A file that
changed in between counts as a read failure.

**Checksums from archives.** ZIP and other archives record checksums. FRIT normally uses a recorded checksum instead of
computing that one hash, and computes the others from the data. A DAT with only CRC32 could then list a damaged file as
good, and other DATs could combine the recorded CRC32 with hashes of damaged data. This command verifies recorded
checksums. It reads the data, unless the ROM cache holds a verified result for the unchanged file. If a recorded
checksum differs from that of the data, the file counts as damaged, and its game is left out and reported.

The setting that controls this applies to a whole process, and the MCP server shares its workers between requests, so
changing it there would affect unrelated work. A new context manager overrides it for one block of code. The block MUST
enclose the cache lookup, loading, hashing and storing. The setting is part of the cache key, and is read when the
lookup is prepared, so with a lookup outside of the block, checksums that were never verified could reach the DAT.
Verified and unverified results are stored separately, so later commands that trust recorded checksums do not reuse
these hashes.

The cache does not notice a change that keeps the size, modification time and inode of a file, as described in
[disk-cache.md](disk-cache.md). This is accepted here, as in other commands.

**Only the selected hashes are computed.** The same values are written to the DAT, and decide whether two ROMs are
identical. No other hash is computed for this.

**How goal 2 is met.** Every item is built from a view, which is what matching compares, and tests write, reload and
match DATs from end to end.

Each entry is also matched before it is accepted. The task builds the entry with only the hashes that the output format
can store, and matches the ROM against it with the matching code of `dat match`. This uses hashes that are already in
memory, so it reads no more data. An entry that is not at least `DERIVED` is left out and reported. The check mainly
finds errors of the generator. It matters most with `--archives files`, where ROMs are detected again with other
settings. It cannot find wrong hashes that come from a wrong view, and it shares any bug of the matching code. The
database of the one entry has the data of the ROM itself, so the search for the full dump of a trimmed ROM (see
[trim-detection.md](trim-detection.md#the-padding-search)) never runs for it.

**Hash selection.** `--hashes` has the syntax of `--match-hashes` and the same default. Logiqx and ClrMamePro can only
store CRC32, MD5, SHA-1 and SHA-256. A selection of which the format can store nothing is a usage error. If only a part
can be stored, or none of the hashes is one that FRIT matches by default, a warning says so before the scan.

### Names, duplicates and splitting

Entries are named after the ROM, as `manage` does. Names are compared as `manage` compares paths, ignoring case and
Unicode composition, so that `Game` and `game` clash. For ROMs with the same name:

1. If they have the same number of files, and the sizes and all selected hashes of these files are equal, they are
   identical. One entry is written, with the file names of the first path in sorted order. The summary lists the other
   paths as duplicates.
2. Otherwise, every ROM in the group is renamed, until all names are unique:
   1. ROMs from the same folder use their full file names, such as `game.nes` and `game.sfc`.
   2. The closest folder or archive is added, as in `game - a`.
   3. Folders further up are added, one at a time, as in `game - x - a`.
   4. If names still clash, for example because paths only differ in case, a number is added in the order of the sorted
      paths, as in `game - a - 2`.

**Renamed games with one file.** `manage` writes a game with one file without a folder, under the name of the item. In a
test with two games `game - a` and `game - b` that both held `game.nes`, it wrote one, skipped the other, and exited
with status 0. From the second step on, the item therefore gets the same addition as its game, before the extension:
`game - a.nes`. A copy made with the DAT then has another name than the original file. The items of sets, and of games
with several files, keep their names, because `manage` gives such games a folder, and sheets refer to their files by
name.

**Files with the same name.** The only files of two games can have the same name although their games do not. In
canonical form, `game.nds` and a `game.srl` with a SuperCard header are both listed with a file `game.nds`, and
`a/game.nds`, `a/game.srl` and `b/game.nds` have this problem in stored form too. Such games are renamed as if their own
names were the same. For games from the same folder, only the number helps, as in `game.srl - 2` with the file
`game - 2.nds`.

**Merging with only CRC32.** If CRC32 is the only selected hash, different ROMs with the same name, size and CRC32 are
merged into one entry. A warning before the scan says so, and that selecting another hash as well avoids it. The warning
does not depend on whether anything is merged, and does not change the exit status. The help text of `--hashes` says the
same.

The names of entries depend only on the paths, the data and the selected hashes, not on the order of the scan. The
summary lists every rename. Adding a file that clashes can still rename an entry in the next DAT.

With `--split-by-platform`, names only have to be unique within each DAT. A game is not renamed because of a game for
another platform. The same ROM can therefore have different names in a split and an unsplit DAT.

### Output

```text
frit dat generate [OPTIONS] SOURCE [OUTPUT]

  --dat-format FORMAT             fdat (default), logiqx-xml or clrmamepro-txt
  --hashes [+|-]HASH[,...]        hashes to record
  --form stored|canonical         default: stored
  --archives contents|files       default: contents
  --split-by-platform             one DAT per platform
  --name, --description, --version, --date, --author, --homepage, --url, --comment, --category
                                  values for the header
  --include-extensions, --exclude-extensions EXT[,...]
  --flags, --strict               as for `frit dat convert`
  --autopatch, --raw-fallback, --exclude-rom-formats, --exclude-patch-formats, --exclude-container-formats
                                  as for `frit manage`
  the name filters of `frit manage`, except for those that need a DAT
  --progress                      as for other commands with progress bars
```

| `OUTPUT` | One DAT | Split |
| --- | --- | --- |
| Not given | A file in the current folder, named after the DAT | Files in the current folder |
| Existing folder | A file in it, named after the DAT | Files in it |
| Path that does not exist | That file | A new folder with that name |
| Existing file | Error | Error |

- If no name is given, the name and description are both `frit-dat-generate-D`, where `D` is the local start time, such
  as `2026-12-27T14-38-00`. If only a name is given, the description is the same. Other header fields are only written
  if they are given. The Logiqx DTD requires a version, but only oxyromon was found to reject DATs without one, so the
  user guide tells its users to give one.
- The description of each game is its name. The Logiqx DTD requires it, and oxyromon rejects DATs without it.
- When splitting, a hyphen and the platform are added to the name and description of each DAT. File names follow the
  existing rules for DAT files, which replace characters such as the `/` in `Sega Mega Drive / Genesis`.
- The format is never guessed from the extension of `OUTPUT`.
- An existing file is never replaced. A fixed output path is checked before the scan. The names of split files depend on
  the platforms found, so they are checked once the scan has found them, before any hashing.
- Split output is published once all files are complete. If an error occurs, the files published so far are removed. A
  process that is killed at that moment can leave some of them.
- A file name that is not valid UTF-8 can become the name of a game. The ClrMamePro writer fails on such names today,
  which would only happen after all hashing is done. It will replace the characters that it cannot write, and report
  this as a loss, as the Logiqx writer does.
- The DAT may be written inside `SOURCE`, because the scan is over by then. The DAT of an earlier run is ignored as an
  unrecognized file, but `--raw-fallback` would list it. The help text says so.
- `manage` uses the name of a DAT as a folder by default, so each DAT with a new timestamp starts a new folder. The help
  of `--name` explains this.

**Summary.** It starts with what is missing from the DAT, then gives the counts, followed by these fields. Paths come
with the phase and reason of a failure. As in `manage`, the lists are not shortened.

| Field | Contents | Leads to status 15 |
| --- | --- | --- |
| `errors` | Paths that could not be scanned, read or loaded, and that belong to no game in `left_out` | Yes |
| `left_out` | Games that were found but not listed, with the reason and the withheld files | Yes |
| `skipped` | Number of files that no format recognized, or that a filter left out, by reason | No |
| `duplicates`, `renamed`, `patched` | Merged paths, renamed games, and games with applied patches | No |
| `stored_instead` | ROMs without an exact canonical form | No |
| `decoded_names` | Items with the name of a compressed file and the hashes of its unpacked data | No |
| `refused_names` | Games that `manage` may skip because of a name | No |
| `without_data` | Games that have an item without data | No |
| `reports` | The files written, and the data that their format could not hold | No |
| `settings`, `match_options` | Effective settings, and the options that a check of the DAT needs | No |
| `warnings` | Texts of the warnings of this run | No |
| `stopped` | Why the run ended early, or `null` | No: no DAT was written |

**Names that `manage` may refuse.** `manage` changes most names that a target cannot store, but skips a game if a file
has to keep its name, such as a track that a sheet refers to. A track named `NUL.bin` cannot be stored on Windows, for
example. The names in each game are checked with the existing portable rules of `manage`, which cover every system and
need no target folder. This also finds names that lead out of the target folder, and single names that are too long. The
length of whole paths depends on the target, and is not checked. These games are still listed, as `dat match` matches
them. A warning after the scan gives their number, and the summary lists each one with the reason.

| Exit status | Meaning |
| --- | --- |
| 0 | Every ROM that was found and passed the filters is listed, or merged with an identical one. Warnings do not change this |
| 1 (`BAD_ARGUMENTS`) | Options that cannot be combined, an output that exists or could not be written, or a lost worker process |
| 3 (`AUTODETECTION_FAILED`) | There was nothing to list, and no DAT was written |
| 10 (`NOT_SUPPORTED`) | With `--strict`, the format could not hold all of the data, and no DAT was written |
| 15 (`PARTIAL_FAILURE`) | The DAT was written, but at least one game was left out or one file could not be read |

Status 15 always means that a DAT was written. This differs from `manage`, which also uses it for a run that ended
early. Files that no format recognizes do not change the exit status, because most collections hold readme files and
images. If nothing is listed because everything failed, the status is 3, and the failures are listed.

### MCP tool

`dat_generate` takes the same options. It differs from the CLI in these points:

- It works on a folder of the server, so it is only offered if `mcp.local-files` is on.
- It runs as a job, with `wait`, `job_status` and `job_cancel` as for `manage`. Jobs learn to hold a summary other than
  that of `manage`, and get a phase for hashing. Only one job runs at a time, so this tool and `manage` block each
  other.
- The output path is required. The current folder of a server means nothing to its client.
- Of several formats that fit a file equally well, the first by ID is used without asking.
- Filters that need a DAT are rejected with an error. The CLI does not offer them.
- Warnings, such as the one about CRC32, are returned with the summary, as the client does not see the log of the
  server.

A run can be cancelled between ROMs, also between those of one archive. Nothing has been written by then, as the DAT is
written last. Hashing one file cannot be interrupted, so cancelling a job, reloading the configuration and stopping the
server wait for the files that are being hashed. For a disc image of many gigabytes, this can take minutes. This version
accepts that, and the MCP guide says so.

### Items without data

A canonical disc from a CHD has no CUE sheet to hash. The DAT lists it by name, without claiming anything about its
contents. FRIT holds such an item in one form: a `rom` item with status `good`, no size and no hashes. Placeholders only
exist in files:

| Format | Written as |
| --- | --- |
| FDAT | `size` and `hashes` left out |
| Logiqx, ClrMamePro | A size of `-`, and each hash that the DAT records as `x`, repeated to the length of that hash |

Which items this covers differs between reading, matching and writing:

| Step | Items |
| --- | --- |
| Reading | Placeholders with any file name become items without data |
| Matching | The new rule below only applies to sheets: `.ccd`, `.cue`, `.gdi`, `.mds` and `.toc` |
| Writing | `.cue` and `.gdi` items without data become placeholders. Others are written without a size and hashes, as today |

**Reading.** The Logiqx and ClrMamePro readers accept two forms. In both, every hash given is made of `x` with the right
length. The size is either `-`, or `0` with at least one such hash. The second form is known from existing DATs, but
none of about 5,700 published DATs that were searched has it. FRIT reads its `x` values as real hashes today, so these
items never match. An empty file with real hashes, or with none, stays an empty file. Anything else is handled as it is
today: a size of `-` next to a real hash remains an error, and a size of `0` next to a real hash keeps all of its
values. The Python and Rust parsers follow the same rule. It does not apply to MAME `-listxml` or DOSCenter files, which
share some of the code. DATs that an older version cached are read again.

**Matching.** A CHD already matches an entry with such an item as `DERIVED`, because FRIT knows that a disc image cannot
reproduce a sheet. The new rule is for a ROM that has a sheet of its own. The item stays required, but no longer counts
as missing if all of these hold:

- it is an item without data, with status `good`,
- the ROM has a sheet of its own with the same extension,
- that sheet matched no other item, and
- at least one other file matched by its data.

The match is then `DERIVED` at most. One sheet covers one item. A sheet with real hashes that differ is still `PARTIAL`.
`manage` already accepts these games, and its rules do not change.

**Reporting.** `DERIVED` alone does not show that a sheet was not checked. Matches gain two lists of item names, which
`dat match` prints. `missing` holds required files that the ROM does not have, or has with other data. `unverified`
holds files that FRIT could not check:

| Case | Match | `missing` | `unverified` |
| --- | --- | --- | --- |
| BIN/CUE, and an entry with a `.cue` item without data | `DERIVED` | Empty | The sheet |
| Tracks without a sheet, and the same entry | `PARTIAL` | The sheet and any other track | Empty |
| BIN/CUE, and an entry with another real hash for the sheet | `PARTIAL` | The sheet | Empty |
| CHD, and an entry with a `.cue` item with or without data | `DERIVED` | Empty | The sheet |
| BIN/CUE with a damaged track, and an entry with real hashes | `PARTIAL` | The track | Empty |
| An item with status `nodump`, or a sample, that did not match | Not affected | Not listed | Not listed |
| A match only by name or identifier | Not affected | Empty | Empty |

**Effects on existing files.** Any DAT that lists a sheet without size and hashes, or with the `0` form, is affected: a
matching BIN/CUE changes from `PARTIAL` to `DERIVED`. `dat convert` uses the same writers, so it writes placeholders
too, and turns the `0` form of `.cue` and `.gdi` items into the `-` form. An entry in which no item has data is left
out, as today.

**Compatibility.** FRIT versions before this change reject a whole Logiqx or ClrMamePro file that contains a placeholder
with the size `-`, while they load the `0` form, and an FDAT. FRIT still writes `-`, because it says that the size is
unknown, while `0` looks like an empty file. In a test with a one-track disc, igir, RomVault and oxyromon all loaded a
file with `-`, but none of them accepted the original CUE sheet. igir did not write the BIN/CUE at all, although it wrote
the CHD. RomVault and oxyromon found the BIN file. oxyromon also matches the CHD, unless its `--as-is` option is given.
RomVault does not, as it only compares the checksums of the CHD itself. The `0` form was not checked for them. The
summary says when a DAT contains placeholders. The FDAT specification stays at version 1.0, with a dated note that an
item of any status may lack size and hashes, and that this means its data is not recorded.

**ClrMamePro handles neither form cleanly.** It treats a size of `0` as a valid file with a length of zero, and reports
a size of `-` as a schema validation error. Both results are considered acceptable. There is no clean way to represent
an item whose size and hashes are not known in these formats, and most other ROM managers handle such items in the way
that this design uses. Only DATs that contain placeholders are affected. The user guide describes this behavior for
users who load such DATs in ClrMamePro.

### Release stages

Each stage can be released by itself. Options appear with the stage that implements them.

| Stage | PR | Contents |
| --- | --- | --- |
| 1 | 1, 2 | The CLI command with stored form, all formats, hashes, filters, names and splitting; scan warnings; the ClrMamePro fix for names that are not valid UTF-8 |
| 2 | 3 | The MCP tool |
| 3 | 4 | `--archives files` |
| 4 | 5 | `--form canonical` for copier and emulator headers and compressed 3DS files, with the plugin API |
| 5 | 6, 7 | Canonical disc images, and items without data: reading and matching are merged before writing |

Between stages 4 and 5, `--form canonical` lists disc images in stored form and reports each of them. Its help text says
that disc images are not covered yet, because the same command writes a different DAT after stage 5.

## Alternatives Considered

### What is listed

#### Group files as igir does

- **Pros**: It matches the tool that the issue names. Each archive is one game, and so is a folder with several loose
  files.
- **Cons**: It merges unrelated ROMs, and can drop one of two files with the same name.
- **Reason for rejection**: Rejected by author: it silently loses files.

#### Build items from the files that `manage` copies

- **Pros**: It needs the least new code, as `manage` already describes these files.
- **Cons**: FRIT matches views, and some views differ from the files on disk, such as those of compressed or decoded
  tracks. Entries made from the files could not match their source.
- **Reason for rejection**: It breaks goal 2: entries made from the files on disk could not match their source.

#### Canonical form as the default

- **Pros**: Hashes would not depend on copier headers or on how a disc image is stored.
- **Cons**: `manage` refuses a ROM with a header for an entry that lists the data without it. The default DAT could then
  not organize its own source.
- **Reason for rejection**: Rejected by author: the default has to work with `manage`.

#### More conversions, such as the byte order of Nintendo 64 ROMs

- **Pros**: More ROMs would have a canonical form.
- **Cons**: Each conversion needs its own definition and tests, and FRIT does not match these ROMs in another byte
  order.
- **Reason for rejection**: Rejected by author: out of scope for this version.

#### `manage --convert` instead of canonical disc images

- **Pros**: Converting a collection to BIN/CUE first, and then generating from the result, gives real CUE sheets. No
  items without data are needed.
- **Cons**: It takes an extra step, and enough space for the converted collection.
- **Reason for rejection**: Not a replacement for the option, because it needs space for a second copy of the
  collection. The user guide describes it as the way to do this until stage 5 is released.

### How exact data is recognized

#### A flag on each view

- **Pros**: A smaller change to the plugin API.
- **Cons**: A flag cannot say what the files are called, or which sheet is missing. The generator would have to guess
  both.
- **Reason for rejection**: Rejected by author: the generator would have to guess the names of files and which sheet is
  missing.

#### A table of safe formats in the generator

- **Pros**: No change to the plugin API.
- **Cons**: Formats of third-party plugins could not take part, and the table would be far from the code that it
  describes.
- **Reason for rejection**: Rejected by author: third-party formats could not take part.

### Hashing archives

#### Excluding container formats and turning on raw fallback, without an option

- **Pros**: No new behavior is needed.
- **Cons**: It also lists every readme and image, and gives archives no platform.
- **Reason for rejection**: Rejected by author: the DAT would list every unrelated file, and would have no platforms.

#### Listing only archives

- **Pros**: Each entry of the DAT would be an archive.
- **Cons**: Loose ROMs in the same folder would be missing from the DAT.
- **Reason for rejection**: Rejected by author: the DAT would not cover the whole source.

#### Opening single compressed files such as `.gz`

- **Pros**: `game.nes.gz` and `game.nes` would give the same entry.
- **Cons**: The option would treat two kinds of compressed file differently, and the DAT would not describe the file on
  disk.
- **Reason for rejection**: Rejected by author: the option promises hashes of the files as they are on disk.

### Hashing and names

#### Hashing during the scan

- **Pros**: Every ROM is opened once, which helps with solid archives.
- **Cons**: The tracks of BIN/CUE discs were hashed twice in a test, and ROMs that a filter leaves out are hashed for
  nothing.
- **Reason for rejection**: Rejected by author: the tracks of discs are hashed twice, and ROMs that a filter leaves out
  are hashed for nothing. The cost for solid archives was measured later, and is accepted for this version.

#### Extracting all ROMs of an archive in one pass

- **Pros**: The time for a solid archive would grow with its size, and not with the square of the number of members.
- **Cons**: It needs a new interface for all container formats, temporary space for the extracted files, and limits for
  that space.
- **Reason for rejection**: Rejected by author for this version: the cost is documented instead. See "Future
  Improvements".

#### Always computing SHA-256 for duplicates and names

- **Pros**: Different ROMs would never be merged, and names would not depend on `--hashes`.
- **Cons**: It computes a hash that the user did not ask for.
- **Reason for rejection**: Rejected by author: the selected hashes are used, with a warning if CRC32 is the only one.

#### Never changing the names of items

- **Pros**: The DAT would always hold the original file names.
- **Cons**: `manage` writes a game with one file under the name of its item. In a test, it skipped one of two games that
  held different files with the same name, and exited with status 0.
- **Reason for rejection**: Rejected by author: it breaks the use of the DAT with `manage`, for the same case in which
  igir loses files.

#### Ending the names that still clash with digits of a hash

- **Pros**: A name would not change if another file with the same name is added.
- **Cons**: Folder names are only not enough if paths differ in case or Unicode form. The rule needs several steps for
  this case, and makes names depend on `--hashes`.
- **Reason for rejection**: A number in the order of the sorted paths is simpler, and does not depend on the order of
  the scan either.

#### Names such as `game (a)` for ROMs that clash

- **Pros**: A common style for ROM names.
- **Cons**: FRIT reads some words in parentheses as a region or release type: `(a)` as Australia, `(b)` as Brazil, and
  `(Beta)` as a beta release.
- **Reason for rejection**: Rejected by author: a folder name could change how an entry is filtered.

### Sheets without data

#### Leaving the sheet out of the entry

- **Pros**: No placeholders, and no change to parsers or matching rules. In a test, an entry with only the tracks
  matched, and `manage` kept the sheet with them.
- **Cons**: In the same test, a disc without its sheet was accepted as well, and nothing reported that the sheet is
  missing.
- **Reason for rejection**: Rejected by author: a missing sheet has to be noticed.

#### Listing them as `nodump`

- **Pros**: Matching would not have to change, as such items are never required.
- **Cons**: If a CUE sheet is really missing, nothing reports it. In a test, `manage` wrote a disc without its sheet and
  gave no warning.
- **Reason for rejection**: Rejected by author: it hides missing files.

#### Recording the hashes of a sheet that FRIT makes up

- **Pros**: Every item would have data, and older FRIT versions could read the DAT.
- **Cons**: Its text would differ from the original sheet. Other tools would report the original as wrong.
- **Reason for rejection**: Rejected by author: a correct original sheet would be reported as wrong.

#### Writing placeholders with a size of `0`

- **Pros**: Older FRIT versions load the file, and existing DATs use this form.
- **Cons**: It looks like an empty file. A reader has to look at the hashes to tell the two apart.
- **Reason for rejection**: Rejected by author: `-` says clearly that the size is unknown, while ClrMamePro takes a size
  of `0` for a real empty file. That ClrMamePro reports `-` as an error is accepted. Both forms are read.

#### A new version of the FDAT format

- **Pros**: It could mark such items explicitly.
- **Cons**: Version 1.0 already allows an item without size and hashes, and readers of 1.0 load it.
- **Reason for rejection**: Rejected by author: version 1.0 can already express it, and only needs a clarified
  specification.

### Output and errors

#### Logiqx XML as the default format

- **Pros**: Most other ROM managers read it.
- **Cons**: It stores only four kinds of hashes, and placeholders in it break older FRIT versions.
- **Reason for rejection**: Rejected by author: FDAT keeps every kind of hash and needs no placeholders. The user guide
  says which format to use for other tools.

#### Requiring an output path

- **Pros**: `dat convert` and `manage` require one, and no file appears where the user did not expect it.
- **Cons**: The shortest form of the command would only give an error.
- **Reason for rejection**: Rejected by author: a default output makes the shortest form of the command useful, and an
  existing file is never replaced.

#### Stopping at the first file that cannot be read

- **Pros**: A DAT would never be incomplete.
- **Cons**: One unreadable file would block the DAT of a whole collection.
- **Reason for rejection**: Rejected by author: the DAT is written, and the failure is reported.

#### Counting broken links as errors

- **Pros**: Scripts could detect them from the exit status.
- **Cons**: `manage` and `dat report` would return 15 for folders where they return 0 today.
- **Reason for rejection**: Rejected by author: scripts that use the existing commands would see failures for folders
  that work today.

#### A `--verify` option that matches the finished DAT

- **Pros**: It would check the written file, and not only each entry in memory.
- **Cons**: It reads the collection again, and `dat match` and `dat report` already do this.
- **Reason for rejection**: Rejected by author: `dat match` names missing and unverified files instead.

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Memory:** hashes and names of all entries are held until the DAT is written, and the FDAT writer builds the whole
  file in memory. A run with 100,000 entries of one file each and the default hashes MUST stay below 1 GiB in the main
  process. This is a target, not a measurement, and is checked before PR 2 is merged.
- **Speed:** in contents mode, a file outside of an archive SHOULD be read in full only once. A task
  hashes up to 8 ROMs, or fewer if they are larger than 64 MiB together, so that a run can be cancelled between large
  ROMs. The cost of solid archives is given under "Overview of a run".
- **Concurrency:** workers and reader threads follow `concurrency.workers` and `concurrency.readers`. All new code MUST
  be thread safe, as the MCP server runs jobs beside other requests.
- **Safety:** source files MUST only be read. Existing files MUST NOT be replaced. A run that fails or is cancelled MUST
  NOT leave output behind, unless the process is killed while it publishes several files.
- **Privacy:** a DAT MUST NOT hold an absolute path of the local system. The summary does.
- **Rollback:** stages 1 to 4 do not change how existing DATs are read, or any exit status of existing commands. Stage 1
  adds warnings to commands that scan folders, and changes ClrMamePro output for names that are not valid UTF-8. Stage 4
  lets fwNES images match by their data without the header. Stage 5 lets CD+G images in CHD files match by tracks with
  graphics, changes how existing DATs match, and raises cache
  revisions, so an older version of FRIT reads the affected DATs again after a downgrade.

## Risks & Mitigations

| Risk | How it is handled |
| --- | --- |
| A format promises exact canonical data that is not exact. No check finds this, as the wrong data matches its source | Formats opt in, and each one is tested against known data ("What an entry lists") |
| A damaged collection is cataloged as good | A DAT only records what was there. The user guide recommends checking against a published DAT first |
| Checksums or cached hashes do not reflect the data | Recorded checksums are verified. The known limit of the ROM cache is accepted ("Hashing and checking") |
| Different ROMs are merged with only CRC32 | Warning before the scan, and the summary lists merged paths |
| Another tool, or an older FRIT version, rejects placeholders | Accepted: there is no clean way to represent these items. Only canonical disc images have them, and the summary says so ("Items without data") |
| Existing DATs match differently after stage 5 | Only sheets without data are affected, and only from `PARTIAL` to `DERIVED`. Release note |
| Large solid archives take very long | Accepted and documented for this version. The hashes are kept in the ROM cache |
| A job that hashes a very large file cannot be stopped at once | Accepted and documented for this version ("MCP tool") |
| An archive, patch or sheet is made to exhaust memory, disk space or time | The existing limits for containers, patches and sheets apply. No new decompression code is added. Names in a sheet are only compared with files of the scan, and never opened because of the sheet |
| A file name in the source leads out of a target folder when `manage` uses the DAT | `manage` refuses such paths. The generator does not list files outside of the folder of their ROM, and reports names that `manage` refuses |
| File names hold characters that break a DAT format or a terminal | The existing writers escape or replace them, and report the change |
| An MCP client reads or writes files of the server | The tool is only offered with `mcp.local-files`. It never replaces a file. As with `manage`, it can create files wherever the server may write |

## Additional Resources

- [dat.md](dat.md), [manage.md](manage.md), [manage-aux.md](manage-aux.md), [fdat.md](fdat.md) and
  [disk-cache.md](disk-cache.md)
- [FDAT 1.0 specification](../specs/fdat/v1.0.md)
- [Issue #25](https://github.com/Ferroin/frit/issues/25)
- [igir 5.8.1](https://github.com/emmercm/igir/tree/v5.8.1) and [RomVault](https://github.com/RomVault/RVWorld) (default
  branch on 2026-12-27), whose source was read for the statements about them. igir 5.8.1, RomVault 3.7.6 and
  [oxyromon 0.26.0](https://github.com/alucryd/oxyromon) were then run on Logiqx output of PR 2, and found all ROMs

## Future Improvements

- **More canonical formats:** each needs only the `canonical_data` property and a test. Candidates are ISZ, ECM, NRG and
  MDS images.
- **Reading solid archives once:** a new interface of the container formats could extract all members that a task needs
  in one pass, into temporary files with a limit on their size.
- **Cancelling inside a file:** the hashing code of the core could check for a cancelled run between blocks.
- **Fixdats:** [issue #26](https://github.com/Ferroin/frit/issues/26) can reuse `MemoryDatabase` and the output rules.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

The work is split into pull requests that follow the release stages. Each one includes its tests and documentation, and
passes every check that the root `AGENTS.md` requires. New Python files get the `GPL-3.0-or-later` header, and the
copyright years of changed files are updated. Files that several pull requests change are listed in each of them.

### PR 1: Groundwork in the core and the scanner (stage 1)

Items 1 and 2 form one commit, which comes before the others. Item 7, with its tests and documentation, is a commit of
its own, as it does not depend on this feature. Every other commit contains the tests and documentation from items 8 and
9 that belong to it.

#### 1. `packages/frit-core/frit/core/dat/formats/clrmamepro.py` (Modify)

- **Type / Scope:** bug fix, `fix(dat): write ClrMamePro DATs with names that are not valid UTF-8`.
- **Proposed Changes:** replace characters that UTF-8 cannot encode with U+FFFD before a value is written, and record a
  `CHANGED_VALUE` loss for it, as the Logiqx writer does.
- **Why:** the writer fails after all hashing is done if a single file name is not valid UTF-8.

#### 2. `tests/core/dat/formats/test_clrmamepro.py` and `doc/user/dat-conversion.md` (Modify)

- **Type / Scope:** test and documentation of the fix.
- **Proposed Changes:** write an entry whose name holds a lone surrogate, read it back, and check the name and the loss.
  Name the replacement among the differences between formats.
- **Why:** the document lists what each format changes.

#### 3. `packages/frit-core/frit/core/dat/base.py` (Modify)

- **Type / Scope:** public API.
- **Proposed Changes:** add `MemoryDatabase(ROMDatabase)`, built from entries, a `DatabaseMetadata` and a fallback name.
  It is immutable, and is exported in `__all__`.
- **Why:** the DAT writers and the matching check both need a `ROMDatabase`. The only one in memory is in the tests.

#### 4. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Type / Scope:** public API.
- **Proposed Changes:** add the context manager `verify_recorded_hashes(enabled=True)`, which sets a context variable.
  `get_verify_recorded_hashes()` returns that value if it is set, and the process-wide one otherwise. The three places
  that read the module variable directly call this function instead.
- **Why:** the hashing pass has to verify checksums without affecting other requests of the same worker process.

#### 5. `packages/frit-core/frit/core/rom/optical/sheet.py` (Create)

- **Type / Scope:** new module.
- **Proposed Changes:** `referenced_names(file: FileObjectInfo) -> tuple[str, ...]` returns the names of the files that
  a sheet refers to, without opening them. CUE sheets, including their CD-TEXT files, and GDI and TOC sheets go through
  their existing parsers, with the size limit and encodings of `_load_sheet()`. MDS files go through `mds.py`, with the
  limit of that module. For CCD files, the names are the stem of the sheet with the extensions `.img` and `.sub`. It
  raises `InvalidFormat` if a CUE, GDI, TOC or MDS file cannot be parsed. This includes files with null bytes, and cases
  where a parser raises `NotImplementedError`.
- **Why:** the files of a sheet that does not load have to be withheld, also those after the first missing one.

#### 6. `packages/frit-core/frit/core/rom/optical/cue.py`, `gdi.py`, `toc.py`, `mds.py` (Modify)

- **Type / Scope:** internal parsers.
- **Proposed Changes:** each gets a function that returns only the file names of a sheet. The first three build on their
  `_parse()`. The one in `mds.py` reads the names from the footer, and replaces a name such as `*.mdf` with the stem of
  the sheet. `MDSDescriptor` cannot be used, as it needs the data files.
- **Why:** the new module must not use private functions of other modules.

#### 7. `packages/frit-frontend-common/frit/frontend/_common/scan.py` (Modify)

- **Type / Scope:** shared scanner.
- **Proposed Changes:** when `scan_path()` lists a folder, an entry that is neither a folder nor a file is examined
  again. A broken link, a link loop or a failed `stat()` is logged as a warning with its path and reason. Pipes, sockets
  and devices are logged at the `INFO` level. The children that are returned do not change.
- **Why:** these entries are dropped silently today, in every command that scans folders.

#### 8. Tests for items 3 to 7 (Modify and Create)

- **Type / Scope:** `tests/core/dat/test_base.py`, `tests/core/rom/test_hash.py`, `tests/frontend/_common/test_scan.py`
  (Modify), `tests/core/rom/optical/test_sheet.py` (Create), `tests/core/dat/conftest.py` (Modify).
- **Proposed Changes:**
  - `conftest.py` uses `MemoryDatabase` for its `memory_database` fixture, and `test_base.py` uses it in place of its
    own class.
  - The hash override is tested with nested blocks, with threads, and with a ZIP member whose recorded CRC32 is wrong.
  - Sheets are tested with missing files, invalid text, null bytes, UTF-8 and Latin-1 text, CD-TEXT files, and more than
    one file in a sheet. MDS sheets are tested with an explicit name and with a wildcard.
  - Scans are tested with a broken link, a link loop and a named pipe, using the helpers of `tests/helpers.py`.
- **Why:** each change has behavior that a later pull request relies on.

#### 9. Documentation of the groundwork (Modify)

- **Type / Scope:** `doc/user/cli/README.md`, `doc/user/cli/manage.md`, `doc/user/mcp/README.md`, `doc/DEVELOPERS.md`.
- **Proposed Changes:** say that commands that scan folders warn about broken links, and that this does not change the
  exit status. Name `MemoryDatabase` and `verify_recorded_hashes()` in the overview for developers.
- **Why:** the warnings are visible to users of existing commands.

### PR 2: The CLI command (stage 1)

#### 1. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Type / Scope:** shared selection.
- **Proposed Changes:**
  - Move the scan of `select_by_detection()` to a new function `detect_roms()`, which returns the ROMs, the reason for
    each skipped path, and the errors. `select_by_detection()` calls it, and its results do not change.
  - Rename `_FoundROM` to `FoundROM`, as another module now uses it. Add the name of the primary file without the
    extension of its compression, and a description of each view: name, role, derivations, size, part and path.
  - `detect_roms()` takes `tie_key`. If it is set, tied formats go through the existing `_resolve_tie()`, with
    another function in place of `_equivalence()`. It compares the name and size of each file; the name, role,
    derivations, size and path of each view; `canonical_data`, once PR 5 adds it; the claims; whether the ROM is a set;
    and, with `split`, the platform. Format IDs and the names of parts are not compared. A tie that remains uses
    `ScanResult.tied` and `choose_format`, as today.
  - Add `file_views(views, files)`, which pairs each file with the view that presents it, by part or path, or with `None`.
- **Why:** `manage` and `dat generate` have to find, group and name ROMs in the same way.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/entry_names.py` (Create)

- **Type / Scope:** new module without access to files.
- **Proposed Changes:** `name_entries()` takes, for each game, its name, the path below the source with archives as
  folders, the full name of its primary file, whether it is a set, and the names, sizes and hashes of its files. It
  returns the final names of games and items, the duplicates and the renames, following "Names, duplicates and
  splitting". Names are compared with `path_key()`.
- **Why:** the rules have many special cases, which can then be tested without ROMs.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/generate.py` (Create)

- **Type / Scope:** new module, the core of the feature.

- **Proposed Changes:**

  ```text
  GenerateOptions      source, output, dat_format, flags, strict, hashes, form, archives, split, header,
                       include_extensions, exclude_extensions, entry_filter, autopatch, raw_fallback, exclusions
  GenerateUsageError   options that cannot be used together
  GenerateFrontend     scanning(), hashing(total), writing(total), warn(message): implemented by each frontend
  GenerateSummary      the fields listed under "Output", as plain data in `data`
  check_options()      everything that can fail before the scan
  run_generate()       the six steps of "Overview of a run", with the parameters of run_manage():
                       options, config, frontend, executor, cancelled, shared
  ```

  - `run_generate()` follows `run_manage()` in three points: `stopped` is `cancelled` or `worker-lost`, set from the
    same exceptions; `shared` limits the number of waiting tasks to that of the worker processes, and otherwise to four
    times as many; and `scanning()` yields the function that chooses between tied formats. A full disk raises an
    `OSError`.
  - `hashing(total)` counts ROMs, and `writing(total)` counts DAT files. Both yield an observer.
  - *Failed sheets:* after the scan, every file with a sheet extension that no ROM uses, or that was loaded as
    `unknown-raw`, goes through `referenced_names()`. Files of excluded formats are left out first. Named files are
    withheld unless a ROM that is not `unknown-raw`, and that was loaded from another sheet, claims them. If the names
    cannot be read, the rule for files with the same name applies to ROMs whose format presents a track with raw
    sectors, and to `unknown-raw`.
  - *Hashing:* a task takes a batch of up to 8 ROMs, or fewer if they are larger than 64 MiB together. A
    `verify_recorded_hashes()` block encloses everything that it does with the ROM cache: creating `LoadSettings`, the
    lookup, loading, hashing and storing. `_cached_hashes()` in `write.py` already does this for one view, and is
    extended to all views of a ROM. The task checks the recorded file states before and after, builds the entry, and
    matches it with a `MemoryDatabase` of that one entry and `MatchKind.DERIVED` as the minimum. It checks for a
    cancelled run between ROMs.
  - Checksums recorded for a member of an archive, as `member_digests()` returns them, are compared with hashes of its
    data from the same read. A difference is an error of that ROM.
  - Errors of one ROM do not end its task. They are returned with the path, the phase and a text.
  - The start time is taken once, in `run_generate()`, through a function that tests can replace.
  - The options `archives` and `form` are added by PR 4 and PR 5.

- **Why:** the behavior has to be the same in both frontends.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/write.py`, `output_path.py` (Modify)

- **Type / Scope:** shared loading of scanned ROMs, and shared rules for names.
- **Proposed Changes:** rename `_load_source()` and `_check_unchanged()` to `load_source()` and `check_unchanged()`. Let
  `load_source()` take the excluded patch and container formats and the patch limits, instead of a whole `WriteOptions`.
  In `output_path.py`, add a function that calls `member_paths()` for a game with `portable_rules()`, and returns the
  text of `UnsafePath`, or `None`.
- **Why:** the hashing pass reopens a ROM as `manage` does, with the format and patches that the scan chose. The warning
  about names must follow the rules of `manage`, but there is no target folder to test.

#### 5. `packages/frit-frontend-cli/frit/frontend/cli/dat/generate.py` (Create)

- **Type / Scope:** new Click command.
- **Proposed Changes:** the options and arguments of "Output", with `ArchivePath` as the type of `SOURCE`, as `manage`
  only accepts folders. `progress_option()` and `show_progress()`, a `GenerateFrontend` with progress bars for the scan
  and the hashing, the summary through `emit_output()`, and the exit statuses under "Output". It calls
  `dat_filter_options()` without the category filter and the `device` kind, and with help texts that speak of ROMs
  instead of DAT entries. Options of later stages are not listed. The docstring explains the limit of generated DATs,
  the choice of a format for other tools, and `--name`.
- **Why:** it is the command that the issue asks for.

#### 6. `packages/frit-frontend-cli/frit/frontend/cli/dat/__init__.py`, `dat/util.py`, `dat/convert.py`, `util.py` (Modify)

- **Type / Scope:** command registration and shared options.
- **Proposed Changes:**
  - `dat/__init__.py`: register `generate`.
  - `dat/convert.py` and `dat/util.py`: move `_write_options()`, `_log_losses()` and the `--flags` and `--strict`
    options to `dat/util.py`. The name of the argument in the errors of `_write_options()` becomes a parameter.
    `dat_filter_options()` gets parameters for the filters to leave out and for the help texts. `dat convert` keeps all
    of its filters.
  - `util.py`: `match_hashes_option()` becomes a use of a more general function that also provides `--hashes`, with its
    own help text and the CRC32 warning.
- **Why:** options with the same meaning should have the same syntax, checks and help.

#### 7. Tests of the command (Create and Modify)

- **Type / Scope:** `tests/frontend/_common/test_entry_names.py`, `tests/frontend/_common/test_generate.py`,
  `tests/frontend/cli/dat/test_generate.py` (Create); `tests/frontend/_common/test_selection.py`,
  `tests/frontend/_common/test_write.py`, `tests/frontend/_common/test_output_path.py`,
  `tests/frontend/_common/test_manage.py`, `tests/frontend/cli/test_util.py` (Modify).
- **Proposed Changes:**
  - *Names:* every clash of the design, with the input in different orders, and duplicates with only CRC32 selected. For
    two folders that each hold another `game.nes`, `manage` writes both files.
  - *Round trip:* for each ROM fixture and each writable DAT format, generate, load the DAT, match the source, and run
    `manage` into an empty folder. Every fixture that `manage` cannot match is listed in the test with its reason.
  - *Source:* a folder, and an archive given as the source.
  - *Checksums:* a ZIP file with a wrong recorded CRC32, with an empty ROM cache and with one that an ordinary command
    filled. In both runs, the game is left out and reported.
  - *Items:* a compressed track that keeps its name, and whose disc still loads after `manage`; a patched ROM; a disc
    with an SBI file; an arcade set as a folder and as an archive.
  - *Failed sheets:* a sheet with a missing track, with and without raw fallback; a leftover sheet beside a working one
    that names the same BIN; a lone PlayStation BIN named by a failed sheet; an excluded sheet format; a damaged
    `game.toc` beside `game.nes` and `game.chd`; and a sheet that a filter leaves out.
  - *Failures:* a damaged archive, a file that changes between the passes, a full disk, a lost worker process, a loss
    with `--strict`, cancellation in each step, and an existing output file, each with its exit status.
  - *Names that `manage` refuses:* a CUE sheet with a track named `NUL.bin` is listed with a warning, and `manage` with
    `--portable-names` skips it. A loose `NUL.bin` gives no warning, as `manage` renames it.
  - *Filters:* `.cue` left out, `game.nes.gz`, sets, and names that are renamed later.
  - *Output:* every row of the table of output paths, split names with `/`, and the default name with a fixed time.
- **Why:** the round trip is the test of goal 2.

#### 8. Documentation of the command (Create and Modify)

- **Type / Scope:** `doc/user/cli/dat-generate.md` (Create); `doc/user/cli/README.md`, `doc/user/dat-conversion.md`,
  `doc/user/cli/manage.md`, `doc/user/CONFIG.md`, `doc/designs/dat.md`, `doc/designs/manage.md`, `README.md` (Modify).
- **Proposed Changes:**
  - The new guide covers the journeys above, the choice of a format, what a generated DAT proves, how to check one in
    full, and the time that solid archives take.
  - `README.md` and the CLI README list the command. `CONFIG.md` names it where it lists the commands that an option
    applies to.
  - `manage.md` in `doc/designs/` links here from its non-goal of generating a DAT. `dat.md` links here for writing.
- **Why:** the repository requires documentation in the same commit as the behavior.

### PR 3: The MCP tool (stage 2)

#### 1. `packages/frit-frontend-mcp/frit/frontend/mcp/_jobs.py` (Modify)

- **Type / Scope:** job state.
- **Proposed Changes:** add a protocol `JobSummary` with `data` and `stopped`, which is a `StopReason` or `None`, and
  use it in place of `ManageSummary`. Add `JobPhase.HASH`. `begin_writing()` becomes `begin(phase, total)`, and the
  progress of all finished phases is added up.
- **Why:** jobs only know the summary and the two phases of `manage`.

#### 2. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/generate.py` (Create)

- **Type / Scope:** new tool `dat_generate`.
- **Proposed Changes:** the arguments of the CLI in the style of `manage`, a required `output_path`, `wait`, and the
  description for AI clients. The code of `tools/manage.py` that starts and waits for a job moves to `tools/_job.py`
  (Create), which both tools use. The progress message gets a text for hashing.
- **Why:** generating takes longer than a client waits for a call.

#### 3. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`, `tools/__init__.py`, `_dispatch.py`, `server.py` (Modify)

- **Type / Scope:** registration.
- **Proposed Changes:** use the shared job code, and add `dat_generate` to `TOOL_NAMES`, `LOCAL_ONLY_TOOLS` and
  `create_job_tools()`. Replace `ManageSummary` with `JobSummary` in the job type of `_dispatch.py`. Make the
  descriptions of `job_status` and `job_cancel` name both tools.
- **Why:** a tool is only offered if it is registered, and must be hidden if local files are off.

#### 4. Tests and documentation of the tool (Create and Modify)

- **Type / Scope:** `tests/frontend/mcp/tools/test_generate.py` (Create); `tests/frontend/mcp/test_jobs.py`,
  `tests/frontend/mcp/test_server.py`, `tests/frontend/mcp/tools/test_manage.py` (Modify);
  `packages/frit-frontend-mcp/AGENTS.md`, `doc/user/mcp/README.md` (Modify).
- **Proposed Changes:** test the result, progress over three phases, cancelling in each, the refusal while another job
  runs, rejected filters, and the setting for local files. `AGENTS.md` names the tool beside `manage` as one that works
  on whole folders. The README says that `dat_match` does not match patched games, and that hashing one large file
  cannot be interrupted.
- **Why:** the tool shares its job slot and its status with `manage`.

### PR 4: Hashing archives themselves (stage 3)

#### 1. `packages/frit-frontend-common/frit/frontend/_common/generate.py` (Modify)

- **Type / Scope:** `archives='files'`.
- **Proposed Changes:** group the ROMs found by their archive on disk, and make one entry per archive. Collect the IDs
  of all container formats that accept the files on disk. Scan the source again with these formats excluded and raw
  fallback on, as a check with the options in `match_options` would, and use what it finds for the entries. A loose ROM
  whose files or views differ from those of the first scan goes to `left_out`, as does an archive in several files.
  Refuse `form='canonical'`.
- **Why:** the check of an entry must use the settings that the summary tells the user to use.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Type / Scope:** `FoundROM`.
- **Proposed Changes:** record the archive or compressed file on disk, the other files of an archive in several files,
  and the IDs of all container formats that accept the file on disk. To find these, detection is repeated with the
  formats found so far excluded, until none accepts it. The RAR readers record the files of a split archive as
  dependencies, as other formats do, in a commit of its own.
- **Why:** this way, the work is done by the tasks of the scan.

#### 3. The CLI command, the MCP tool, tests and documentation (Modify)

- **Type / Scope:** `packages/frit-frontend-cli/frit/frontend/cli/dat/generate.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/generate.py`, `tests/frontend/_common/test_generate.py`,
  `tests/frontend/_common/test_selection.py`, `tests/frontend/cli/dat/test_generate.py`,
  `tests/frontend/mcp/tools/test_generate.py`, `doc/user/cli/dat-generate.md`, `doc/user/mcp/README.md`.
- **Proposed Changes:** add `--archives` and `archives`. Test an archive that only holds archives, an archive in several
  files, one with two platforms, one without ROMs, a RAR archive with both readers installed, loose ROMs, `game.nes.gz`,
  a CUE sheet that names a `.gz` file, an arcade set, and an archive as the source. Run `dat match` and `manage` with
  the options from the summary.
- **Why:** this mode only works with extra options, so the tests must prove that the printed ones are enough.

### PR 5: Canonical form for ROMs with headers and compressed 3DS files (stage 4)

#### 1. `packages/frit-core/frit/core/rom/base.py`, `rom/__init__.py`, `plugin.py` (Modify)

- **Type / Scope:** plugin API.
- **Proposed Changes:** add the frozen dataclasses `CanonicalFile` and `CanonicalData`, and the property
  `ROM.canonical_data`, which returns `None`. Export the classes from `frit.core.rom`. Raise the minor number of
  `PLUGIN_API_VERSION`, from `(1, 3)` to `(1, 4)`.
- **Why:** formats declare which data is exact.

#### 2. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Type / Scope:** `HeaderROM`.
- **Proposed Changes:** add the class argument `canonical_extension`, `None` by default, to `_HeaderROMMeta` and to
  `HeaderROM.__init_subclass__()`. If it is set, `canonical_data` returns the view without the header, with that ending.
  It returns `None` if the header is empty.
- **Why:** removing a header is the same for these formats, but each one has to opt in.

#### 3. Header formats in `packages/frit-core/frit/core/formats/` (Modify)

- **Type / Scope:** one class argument for each format, from the extension that the format without a header uses. FRIT
  has no such format for `Atari8BitCAR` and `PCjrCartridge`. Their extensions are chosen here: both are common for plain
  dumps.

  | File | Classes | Extension |
  | --- | --- | --- |
  | `atari/lynx.py` | `AtariLynxHeadered`, `AtariLynxLNX2` | `.lyx` |
  | `atari/a8bit.py` | `Atari8BitCAR` | `.rom` |
  | `atari/a5200.py` | `Atari5200CAR` | `.a52` |
  | `atari/a7800.py` | `Atari7800Headered` | `.bin` |
  | `atari/st.py` | `AtariSTCartSTC` | `.img` |
  | `bandai/sufami_turbo.py` | `SufamiTurboHeadered` | `.st` |
  | `ibm/pcjr.py` | `PCjrCartridge` | `.bin` |
  | `nec/pce.py` | `PCEngineHeadered` | `.pce` |
  | `nec/pce.py` | `SuperGrafxHeadered` | `.sgx` |
  | `nintendo/satellaview.py` | `SatellaviewSWC` | `.bs` |
  | `nintendo/snes.py` | `SNESHeadered` | `.sfc` |
  | `nintendo/nes.py` | `iNES`, `NES2`, `TNES` | `.nes` |
  | `nintendo/ds.py` | `NintendoDSSuperCard`, `NintendoDSiSuperCard`, `NintendoDSiDigitalSuperCard` | `.nds`, `.dsi`, `.dsi` |

- **Proposed Changes:** besides the argument, the iNES and NES 2.0 classes return `None` if the header says that there
  is a trainer, because its 512 bytes stay in the data after the header.

- **Not declared:** `SNESGameDoctor`, whose data is rearranged and not only stripped; `TVGamesComputer`, whose header is
  part of a program file; `gx4000.py` (CPR); and `GameBoyGBX` in `gameboy.py`, which has a footer.

- **Why:** a format without a declaration is listed in stored form and reported, and not listed with wrong hashes.

#### 4. `packages/frit-core/frit/core/formats/nintendo/fds.py`, `formats/__init__.py` (Modify)

- **Type / Scope:** a new view for `FDSFWNES` and `FDSQDTNES`, and canonical data for the first.
- **Proposed Changes:** if the disk sides do not start at the beginning of the file, `match_views` also offers the data
  from there on, as `DERIVED` with the derivation `HEADER_REMOVED`. `FDSFWNES` returns this view as canonical data with
  the ending `.fds`. In `formats/__init__.py`, the module gets a plugin class of its own, as `microsoft/dos.py` has,
  whose `rom_info_cache_action()` returns `REFRESH_ALL` for the two formats for updates across this change.
- **Why:** these formats are not based on `HeaderROM`, so nothing offers the data without the header. The view also
  makes the summary report `FDSQDTNES`, which is listed in stored form.

#### 5. `packages/frit-core/frit/core/formats/nintendo/n3ds.py` (Modify)

- **Type / Scope:** `Nintendo3DSZCCI`, `Nintendo3DSZCXI`, `Nintendo3DSZ3DSX` and `Nintendo3DSZCIA`.
- **Proposed Changes:** they return the existing view of their `data` part as canonical data, with the endings `.cci`,
  `.cxi`, `.3dsx` and `.cia`. The bundles (`.bcci`, `.bcxi`) are not declared.
- **Why:** the decompressed data is the whole original file, and the reader checks its size against the header.

#### 6. `packages/frit-frontend-common/frit/frontend/_common/generate.py` (Modify)

- **Type / Scope:** `form='canonical'`.
- **Proposed Changes:** build items from `canonical_data` if there is any. Otherwise use the stored form, and add the
  ROM to `stored_instead` if it has a view that was extracted or had a header removed, or if its only file has a view
  that was decompressed.
- **Why:** goal 6.

#### 7. The CLI command, the MCP tool, tests and documentation (Modify)

- **Type / Scope:** `packages/frit-frontend-cli/frit/frontend/cli/dat/generate.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/generate.py`, `tests/core/rom/test_base.py`,
  `tests/core/rom/test_flat.py`, `tests/core/test_plugin.py`, the test module of each format in items 3 to 5,
  `tests/frontend/_common/test_plugins.py`, `doc/formats/rom/nintendo.md`,
  `tests/frontend/_common/test_generate.py`, `tests/frontend/cli/dat/test_generate.py`,
  `tests/frontend/mcp/tools/test_generate.py`, `doc/PLUGIN_DEVELOPMENT.md`, `doc/user/cli/dat-generate.md`,
  `doc/user/mcp/README.md`.
- **Proposed Changes:**
  - Each format is tested with a synthetic body and a header in front of it: the canonical data must be that body. A
    trainer, a Game Doctor file, a CPR file and a `TNES` disk image must give stored form. The 3DS formats are tested by
    compressing a synthetic file with the existing conversion.
  - A test checks each extension against that of the format without a header, where FRIT has one.
  - An FDS image with a fwNES header matches a DAT that lists the disk without it, as `DERIVED`.
  - `test_plugins.py` builds the message that names the version of the plugin API from the constant.
  - `dat match` must match the entry, and `manage` must skip it for the header, as documented.
  - The help says that disc images are not covered yet. `doc/PLUGIN_DEVELOPMENT.md` describes the property, the promise
    that it makes, and that no check finds a wrong one.
- **Why:** the hashes are only useful if the promise of each format is true.

### PR 6: Reading and matching items without data (stage 5)

#### 1. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Type / Scope:** matching rules.
- **Proposed Changes:**
  - Move `SHEET_EXTENSIONS` and `_own_sheet()` here from `assembly.py`, the latter as `own_sheet()`.
  - `entry_kind()` gets the optional argument `sheet`, the extension of the ROM's own sheet if that sheet matched no
    item. One missing item without size and hashes, with status `good` and that extension, then limits the match to
    `DERIVED`. At least one other file still has to match by its data. Without the argument, results do not change.
  - `DatabaseMatch` gets `missing` and `unverified`, tuples of item names, which are part of its `info`. The table under
    "Items without data" gives their contents.
- **Why:** `dat match` calls these games `PARTIAL` today, and does not name the files.

#### 2. `packages/frit-core/frit/core/dat/base.py`, `assembly.py`, `retroachievements/database.py`, `formats/ra_json.py` (Modify)

- **Type / Scope:** callers of the above.
- **Proposed Changes:** `base.py` works out the sheet, passes it to `entry_kind()`, and fills the new fields.
  `assembly.py` imports the moved names and still exports `SHEET_EXTENSIONS`, which `output_path.py`, `selection.py`
  and a test import from it. Its rules do not change. The other two keep the new fields when they add
  details.
- **Why:** `assembly.py` must keep treating the sheet as unmatched, or `manage` would rename the tracks and not the
  sheet.

#### 3. `packages/frit-core/frit/core/dat/formats/_logiqx.py`, `logiqx.py`, `_clrmamepro.py`, `clrmamepro.py` (Modify)

- **Type / Scope:** readers.
- **Proposed Changes:** a shared helper recognizes a size of `-`, or a size of `0` with at least one hash, where all
  given hashes are `x` of the right length, and turns it into an item without size and hashes. The Logiqx and ClrMamePro
  formats turn it on. MAME, openMSX and DOSCenter do not, and their results do not change.
- **Why:** the parsers are shared, but the rule only applies to two formats.

#### 4. `packages/frit-native-dat/src/lib.rs` (Modify)

- **Type / Scope:** Rust XML parser.
- **Proposed Changes:** for the root element `datafile`, apply the same rule as the Python reader, after all attributes
  of the item are read, as the size can come before the hashes. For `mame`, and for any other unusual size, the parser
  still reports the file as unsupported, as it does today.
- **Why:** an unsupported value makes FRIT read the whole file again with the slower Python parser. A single
  placeholder would cause this for the whole DAT that contains it.

#### 5. `packages/frit-core/frit/core/dat/diskcache.py` (Modify)

- **Type / Scope:** cache revisions.
- **Proposed Changes:** raise `clrmamepro-txt` to 3 and `logiqx-xml` to 2, with a comment on the reason.
- **Why:** files read by an older version may be cached with other results.

#### 6. CLI and MCP output (Modify)

- **Type / Scope:** `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py`, `dat/report.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`.
- **Proposed Changes:** `dat match` prints the two lists through the `info` of a match, and the help and the tool
  description explain them. The MCP tools `dat_report`, `lr_report` and `ra_report` use the same `info`, so they gain
  the lists as well, and their descriptions say so. The columns of `dat report` do not change, but its help says that a
  sheet may be unverified.
- **Why:** `DERIVED` alone does not tell the user what was not checked.

#### 7. Tests, specification and documentation (Modify)

- **Type / Scope:** `tests/core/dat/test_match.py`, `test_assembly.py`, `test_base.py`, `test_diskcache.py`,
  `formats/test_logiqx.py`, `formats/test_clrmamepro.py`, `formats/test_mame_listxml.py`, `formats/test_doscenter.py`,
  `formats/test_fdat.py`, `formats/test_xml_acceleration.py`, `tests/native/dat/test_dat.py`,
  `tests/frontend/_common/test_manage.py`, `tests/frontend/cli/dat/test_match.py`, `tests/frontend/mcp/test_tools.py`,
  `tests/data/reports/mcp-dat.json`, `mcp-lr.json` and `mcp-ra.json`; `doc/specs/fdat/v1.0.md`,
  `doc/formats/dat/fdat.md`, `logiqx.md`, `clrmamepro.md`, `doc/formats/README.md`, `doc/designs/dat.md`,
  `doc/designs/manage.md`, `doc/user/cli/README.md`, `doc/user/mcp/README.md`.
- **Proposed Changes:**
  - Match a DAT with a placeholder against a CHD, a BIN/CUE with the same and with other track names, tracks without a
    sheet, a CCD image, and a CUE sheet with other real hashes. Each case has the match and lists of the table in the
    design. Run `manage` on each, and load what it wrote.
  - With and without the native parser: both sizes are read as placeholders, with the attributes in any order. A size of
    `-` with a real hash fails, a size of `0` with a real hash keeps its values, and an empty file with real hashes, or
    with none, keeps its size of 0.
  - The specification says that an item of any status may lack `size` and `hashes`, which means that its data is not
    recorded. It gets a dated note under "Revised".
  - `doc/designs/manage.md` no longer says that `dat match` calls these games `PARTIAL`.
- **Why:** this pull request changes the results of existing DATs.

### PR 7: Canonical disc images and writing items without data (stage 5)

#### 1. `packages/frit-core/frit/core/rom/optical/base.py` (Modify)

- **Type / Scope:** `DiscSource` and `OpticalROM`.
- **Proposed Changes:**
  - `DiscSource` gets `exact`, `False` by default, and `sheet`, the extension of the sheet that is missing, or `None`.
  - `OpticalROM.canonical_data` uses an exact source: one `.iso` for a source without a sheet, and otherwise one BIN per
    track with the endings of the design.
  - `OpticalROM` gets the class attribute `_CANONICAL_IMAGE`, `False` by default. If it is true, the `data` part is an
    exact `.iso`. This is for formats without a `DiscSource`.
  - `load_chd()` sets `exact` unless a stored pregap was dropped, and `sheet` to `.cue`, or to `.gdi` for a GD-ROM.
- **Why:** most disc formats load through these two classes, so few of them need code of their own.

#### 2. `packages/frit-core/frit/core/rom/optical/chd/cd.py`, `block.py` (Modify)

- **Type / Scope:** facts that the loaders need.
- **Proposed Changes:** `CHDCD` tells whether all stored pregaps are exposed. `block_disc_source()` takes `exact`.
- **Why:** only the CHD reader knows what it dropped, and `block_disc_source()` is also used by formats that do not opt
  in.

#### 3. Disc formats in `packages/frit-core/frit/core/formats/` (Modify)

- **Type / Scope:** declarations.

  | File | Classes | Declared through |
  | --- | --- | --- |
  | `sony/_ciso.py` | CSO and ZSO of PlayStation 2 and PSP | `block_disc_source(exact=True)` |
  | `sony/ps2.py`, `sony/psp.py` | `PlayStation2CHD`, `PSPCHD` | `DiscSource(exact=True)` |
  | `media/_common.py` | `BDVideoCHD`, `DVDVideoCHD`, `SACDCHD`, `UMDVideoCHD` | `DiscSource(exact=True)` in `load_dvd_chd()`, which only these call |
  | `media/cd.py` | `AudioCDCHD`, and the CHD classes of video, photo and enhanced CDs | `DiscSource` in `_load_cd_chd()`, with the same test for pregaps as `load_chd()` |
  | `media/cd.py` | `CDGCHD`, `CDEGCHD` | The same, with the views of item 4, and only if the subcode of every track that has any is `RW_RAW` |
  | `fallback/disc.py` | `GenericCHD` with a CD, GD-ROM or DVD | `DiscSource`, or its own `canonical_data` for a DVD |
  | `nintendo/gamecube.py` | `GameCubeRVZ`, `GameCubeWIA`, `GameCubeGCZ` | `_CANONICAL_IMAGE` |
  | `nintendo/wii.py` | `WiiRVZ`, `WiiWIA`, `WiiGCZ` | `_CANONICAL_IMAGE` |
  | All that call `load_chd()` | CD and GD-ROM images in CHD | `load_chd()`, no change to the file |

- **Not declared:** CISO, WBFS, NKit, NFS and TGC images of GameCube and Wii; ISZ, ECM, CBN, NRG, MDS, CCD, CDI and PBP
  images; Atari Jaguar CD images in CHD, which do not load through `load_chd()`; and CHD files with a hard disk,
  laserdisc or raw data.

- **Why:** each declaration is a promise about data, so the list is explicit.

#### 4. `packages/frit-core/frit/core/formats/media/cd.py`, `_plugin/chd.py` (Modify)

- **Type / Scope:** views of the tracks with graphics, for `CDGCHD` and `CDEGCHD`.
- **Proposed Changes:** for each track with `RW_RAW` subcode, `match_views` also offers the stream that
  `_graphics_track()` builds for conversions, including the stored pregap, as `DERIVED` with the derivation `EXTRACTED`.
  Existing views do not change. `canonical_data` lists these views, and those of the audio for tracks without subcode.
  `rom_info_cache_action()` returns `REFRESH_ALL` for the two formats, for updates across this change.
- **Why:** canonical data has to be one of the views, and the existing ones leave out the graphics.

#### 5. `packages/frit-core/frit/core/dat/formats/logiqx.py`, `clrmamepro.py` (Modify)

- **Type / Scope:** writers.
- **Proposed Changes:** a `rom` item with status `good`, the extension `.cue` or `.gdi`, and neither size nor hashes is
  written with a size of `-`. Each of CRC32, MD5, SHA-1 and SHA-256 that any item of the DAT records is written as `x`,
  repeated to the length of that hash. The FDAT writer does not change.
- **Why:** `dat convert` and `dat generate` share the writers.

#### 6. `packages/frit-frontend-common/frit/frontend/_common/generate.py` (Modify)

- **Type / Scope:** canonical disc images.
- **Proposed Changes:** add an item without data for each sheet that `canonical_data` names, and list the games that
  have one in `without_data`.
- **Why:** the user must know which games other tools may call incomplete.

#### 7. Tests and documentation (Modify)

- **Type / Scope:** `tests/core/rom/optical/test_base.py`, `test_loaders.py`, `tests/core/rom/optical/chd/` tests, the
  test module of each format in item 3, `tests/core/dat/formats/test_logiqx.py`, `test_clrmamepro.py`,
  `tests/core/dat/test_write.py`, `tests/frontend/_common/test_generate.py`, `tests/frontend/cli/dat/test_generate.py`,
  `tests/frontend/cli/dat/test_convert.py`, `tests/frontend/mcp/tools/test_dat_convert.py`; `doc/PLUGIN_DEVELOPMENT.md`,
  `doc/user/cli/dat-generate.md`, `doc/user/dat-conversion.md`, `doc/user/mcp/README.md`, `doc/formats/dat/logiqx.md`,
  `doc/formats/dat/clrmamepro.md`, `doc/formats/rom/` pages of the declared formats.
- **Proposed Changes:**
  - For each declared format, compress a known image, and compare the canonical data with the original. The PlayStation
    fixture `240pTestSuitePS1` exists as BIN/CUE and as CHD, and must give the same track hashes. All other images are
    synthetic, and are made by the tests from generated data.
  - A CHD with a dropped pregap, a CD+G CHD with `RW` subcode, and one image of each kind that is not declared, must
    give stored form.
  - The canonical data of CD+G and CD+EG images must equal the BIN files that `frit rom convert` writes for them, with
    the graphics intact. A disc in which only some tracks have subcode is tested as well.
  - Generate from a CHD, and match the BIN/CUE of the same disc, and the reverse.
  - The documentation names the first FRIT version that reads placeholders, and what other tools do with them.
- **Why:** a wrong promise is not found by matching a DAT against its own source.

### Verification Plan

- **Required checks:** all of those in the root `AGENTS.md`, for each commit: `pytest`, also with every other supported
  Python version and a free-threaded build, `bandit`, `ruff check`, `mypy`, `detect-secrets`, `rumdl`, `typos` and
  `reuse lint`. PR 6 also runs the checks for native code in `native/AGENTS.md`.
- **Coverage:** 100% is the goal for each new module, and the report explains any module below 90%.
- **Windows:** the test suite of each pull request is run on the Windows test system. File names, links and time stamps
  behave differently there.
- **ROM cache:** `rom_info_cache_action()` stays `KEEP`, as no change affects detection, hashes or reports, except for
  the two FDS formats in PR 5 and the CD+G and CD+EG images in PR 7. A test run with a cache from before the change
  confirms this for PR 1, PR 5 and PR 7.
- **By hand, with the local collection, before PR 2 is merged:**
  - Generate a DAT for a folder of each platform, and run `dat report` and `manage` with it. Every game must match in
    the report. `manage` must accept every game, except for those in `refused_names`.
  - Compare the time and the bytes read with `manage` without a DAT, for loose files, ZIP and solid 7z archives. The
    times for solid archives go into the user guide. For all others, generating SHOULD NOT take more than twice as long
    as the sum of the times for its scan and for reading each file once.
  - Generate a DAT with 100,000 small files, and check the memory limit.
- **By hand, with other tools:** before PR 2 is merged, load the Logiqx output in RomVault, igir and oxyromon. Before PR 7
  is merged, load DATs with placeholders in them. ClrMamePro is not tested.

--------------------------------------------------------------------------------

*Drafted with EGM.*
