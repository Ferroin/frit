# DAT Generation (`frit dat generate`)

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-27

--------------------------------------------------------------------------------

## Overview

This document describes `frit dat generate`, and an equivalent MCP tool, which write a DAT file from a directory or
archive of ROMs ([issue #25](https://github.com/Ferroin/frit/issues/25)). The DAT lists what is in a collection, so that
FRIT or another ROM manager can later verify that collection or organize files to match it.

By default, the command looks inside archives, hashes files as they are stored, lists each ROM that FRIT recognizes as
one game named after its file, and writes a single FDAT file. Options select another DAT format, other hashes, one DAT
per platform, the hashes of the archives themselves, or the canonical form of the data: without copier headers, and with
disc images unpacked.

Most of what the default needs already exists: scanning, format detection, hashing, name filters and DAT writing. This
design connects these parts. It also adds two things that FRIT does not have: a way for a ROM format to state that data
it unpacks is exact, and support for DAT items that name a file without recording its data.

It extends [dat.md](dat.md), which describes the DAT model, matching and writing, and reuses rules of
[manage.md](manage.md) for running without a DAT.

## The Problem

FRIT can match files against DATs, organize them with DATs, and convert DATs between formats. It cannot make one. DATs
come from preservation groups, and cover what those groups catalog. A user whose files are not in such a DAT, such as
homebrew, translations, personal dumps or a hand-picked selection, has no DAT for them, and so:

- **cannot verify them later.** FRIT finds damaged or missing files by comparing a collection with a DAT. Without one, a
  file that changed on disk looks the same as one that did not.
- **cannot give another copy the same layout.** `frit manage` without a DAT uses the names that files already have. It
  cannot restore the names and grouping of an existing collection in a second, unsorted copy.
- **cannot hand the list to another tool.** Other ROM managers read DATs, not FRIT reports.

Other tools can make DATs, but not in a way that suits FRIT. igir's `dir2dat`, which the issue names as the model, works
from files and folders and does not detect ROM formats. Reading the source of igir 5.8.1 showed that:

- an archive always becomes one game, also when it holds unrelated ROMs;
- a folder with several loose files can become one game, so 500 ROMs in a `SNES` folder are listed as one game;
- if two folders each hold only a file called `game.bin`, one of the two files is left out without a message.

A DAT is also only useful if the files it was made from match it, and this does not follow from hashing every file.
FRIT compares the data that a ROM format presents, which is not always a file on disk. A CUE sheet can name a compressed
track, for example, whose decompressed data is what FRIT compares. A generator that hashes the wrong one of the two
writes an entry that nothing can match, and the user finds out much later, when the DAT is needed.

A generated DAT has a limit that a published one does not. It records what was on disk when it was made, and FRIT cannot
tell a good dump from a bad one. It can show that files have not changed since then, but not that they were right to
begin with. Where a published DAT covers a collection, checking against that DAT first is the better choice, and the
documentation says so.

## Goals

1. **Generate a DAT from a directory or archive.** Available as `frit dat generate` in the CLI and as a tool of the MCP
   server, with the same behavior except where the two frontends already differ.
2. **Every listed game matches its source.** Checked with the same settings that the DAT was generated with, each game
   matches in `dat match` as `DERIVED` or better. It also matches in `frit manage` wherever `manage` accepts that form
   of the data at all. The settings that matter are autopatching, excluded formats, raw fallback and matching hashes.
   With default settings on both sides, no other option is needed. A game that cannot meet this is left out and
   reported.
3. **One game for each ROM.** Files that belong to one ROM, such as a CUE sheet and its tracks or an arcade set, stay
   together. Folders and archives do not group unrelated ROMs. No ROM is dropped because of its name: different ROMs
   with the same name are both listed under different names, and identical ones are listed once and counted.
4. **Usable in other ROM managers.** Every DAT format that FRIT can write is supported: `fdat`, which is the default,
   `logiqx-xml` and `clrmamepro-txt`. The hashes are selectable, and default to those that FRIT matches by: CRC32, MD5,
   SHA-1 and SHA-256.
5. **The user chooses what is hashed.** By default, the files inside archives, as they are stored. On request, the
   archives themselves, or the canonical form.
6. **Canonical data is only listed when it is exact.** The canonical form leaves out copier and emulator headers, and
   unpacks disc images whose original data can be reconstructed completely. A ROM without an exact canonical form is
   listed as it is stored, and the summary says so.
7. **The same selection as `manage` without a DAT.** Name filters, excluded formats, autopatching and raw fallback work
   as they do there, and raw fallback is off unless requested. A filter by file extension is added.
8. **Problems do not stop the run, and are not hidden.** A file that cannot be read leaves out its whole game, and the
   DAT is still written. The summary lists what was left out, renamed, merged or listed in another form, and the exit
   status shows that the result is incomplete. If there is nothing to list, no DAT is written, and the command fails.
   Broken links, and entries of a folder that cannot be examined, are logged as warnings, here and in every other
   command that scans folders. They do not change the exit status.
9. **Sheets that cannot be reproduced are listed honestly.** A CUE or GDI sheet that FRIT would have to make up is
   listed by name, without a size or hashes. FRIT reads, writes and matches such items in every DAT format it can write.
10. **One DAT, or one per platform.** Splitting puts ROMs without a known platform in a DAT called `Unknown`.

## Non-Goals

- **Other conversions to a canonical form**, such as the byte order of Nintendo 64 ROMs, or removing wrappers that are
  not copier or emulator headers, such as the CPR format of Amstrad cartridges.
- **Making up the contents of a CUE or GDI sheet** and recording its hashes.
- **Checking the contents of a sheet** that takes the place of an item without data. FRIT reports that the sheet was not
  verified.
- **Changing what `manage` accepts.** It keeps refusing a ROM with a header for an entry that lists the data without it.
- **Adding data that files do not hold**, such as regions, release dates or parents of clones.
- **Updating or merging existing DATs.** Each run writes new files, and never replaces one.
- **Listing files that only accompany a ROM**, such as playlists, patches and the configuration overlays that
  [manage-aux.md](manage-aux.md) covers.
- **Generating fixdats**, which list what a collection lacks compared with a DAT. Issue
  [#26](https://github.com/Ferroin/frit/issues/26) covers them.

## Open Questions

- **ClrMamePro and items without data:** whether ClrMamePro accepts a size of `-` and hashes made of the letter `x`.
  This needs a manual test, as its source is not public. It only affects the last release stage.

## Critical User Journeys (CUJs)

### CUJ 1: Catalog a collection and verify it later

- **Given**: a folder of ROMs, some in ZIP and 7z archives, and no DAT that covers them.
- **When**: the user runs `frit dat generate ~/roms roms.fdat`, and months later `frit dat report roms.fdat ~/roms`.
- **Then**: the first command writes one FDAT with a game for each recognized ROM. The report lists every unchanged ROM
  as a match. A ROM that was damaged since then does not match its entry.

### CUJ 2: Give an unsorted copy the same names

- **Given**: a DAT generated from a sorted collection, and a second copy of the files with other names.
- **When**: the user runs `frit manage --dat roms.fdat ~/unsorted ~/sorted`.
- **Then**: the files are written with the names from the first collection. CUE sheets still load, because the DAT keeps
  the names that they refer to.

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
  but could not be verified.

### CUJ 6: A collection with damaged files

- **Given**: a folder where one archive is damaged, and one CUE sheet names a track that is missing.
- **When**: the user generates a DAT.
- **Then**: the DAT is written without these two games. The summary lists both, with the reason and the tracks that were
  withheld, and the exit status is 15.

## Technical Plan (Architecture)

### Overview of a run

The work is done by a new module, `frit.frontend._common.generate`, which both frontends call. It has two passes: the
first finds ROMs, and the second hashes only those that will be listed.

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
every ROM is opened twice. That is slow for solid 7z archives, where reading one file can mean unpacking those before
it. To limit this, the ROMs of one archive are hashed by one task, in the order that the archive stores them.

### Components

| Component | Status | Role |
| --- | --- | --- |
| `frit.frontend._common.generate` | New | Runs the passes above and returns a `GenerateSummary` |
| `frit.frontend._common.selection` | Changed | Offers its detection, tie and naming rules for use without `manage` |
| `frit.frontend._common.scan` | Changed | Warns about entries of a folder that it leaves out |
| `frit.core.rom.base.ROM` | Changed | New property `canonical_data`, `None` by default |
| `frit.core.rom.hash` | Changed | Lets one block of code verify checksums recorded by archives |
| `frit.core.dat.base` | Changed | New `MemoryDatabase`, as the writers need a `ROMDatabase` |
| `frit.core.dat.match` | Changed | Own-sheet rule in `entry_kind()`; matches name missing and unverified files |
| Logiqx and ClrMamePro formats | Changed | Read and write placeholders |
| `frit dat generate`, MCP `dat_generate` | New | Command and tool |
| MCP jobs | Changed | Accept a summary other than that of `manage`, and a hashing phase |

### Finding ROMs

The scan is the one that `manage` uses without a DAT, so formats, excluded formats, autopatching and raw fallback behave
the same. Playlists are skipped, and patches and configuration overlays are not listed.

**Ties.** If several formats fit a file equally well, FRIT asks today, and a run without a terminal reports an error.
Most of these questions do not matter for a DAT. The first format by ID is used without asking if all of them list the
same files, with the same sizes and views, and claim the same paths. With `--split-by-platform`, the platform must also
be the same. Any other tie is handled as in the frontend's `manage`: the CLI asks, and MCP uses the first format.

**Failed sheets.** If a CUE sheet does not load, nothing claims its BIN files, and each would be listed as a game of its
own. FRIT recognizes a lone PlayStation BIN, so this happens without raw fallback too. After the scan, every file with a
sheet extension (`.ccd`, `.cue`, `.gdi`, `.mds`, `.toc`) that did not become part of a ROM is therefore handled as a
failed game:

- The names in the sheet are read without opening the files. These files are withheld from the DAT.
- If the sheet itself cannot be read or parsed, the files in its folder that have its name are withheld, ignoring the
  extension and a trailing track number such as `(Track 2)`.
- The sheet and everything withheld for it are listed in the summary as one failed game.

**Files the scan leaves out.** When it lists a folder, the shared scanner silently drops everything that is neither a
file nor a folder. In a test, `manage` exited with status 0 and no message for a folder that held a broken link. The
scanner will log a warning for each broken link, link loop, and entry that it cannot examine. This applies to every
command that scans folders, and does not change the exit status. Pipes, sockets and devices hold no files to list, and
are only logged at the `INFO` level.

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

The second rule looks wrong, but the alternative breaks discs. A test listed such a track under both names, and ran
`manage` with each DAT. With `track.bin`, `manage` reported success, but the copied sheet still named `track.bin.gz` and
no longer loaded. With `track.bin.gz`, the copy loaded. Other ROM managers will not match this item, as they hash the
compressed file. The summary counts such items.

If autopatching applies a patch, only the patched data has a view, so that is what is listed. The summary counts patched
games. The MCP tool `dat_match` never applies patches, so these games do not match there. The documentation of both
tools says so.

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
| iNES or NES 2.0 with a trainer | `None`: the 512 bytes of the trainer stay in the data after the header |
| Super Nintendo dump of a Game Doctor | `None`: the data is also rearranged |
| Wrapper or header that is not one of these, such as CPR or TVC | `None` |
| CD or GD-ROM in a CHD | One BIN per track, and a `.cue` or `.gdi` placeholder. Subcode is not listed |
| CD in a CHD with a stored pregap that extraction drops | `None` |
| DVD in a CHD, and CSO/ZSO images | One ISO |
| GameCube and Wii images in RVZ, WIA or GCZ | One ISO |
| GameCube and Wii images in CISO, WBFS, NKit or NFS | `None`: blocks can be missing, or the size is guessed |
| ISO, BIN/CUE and other files that are already plain | `None`, but not reported, as the stored form is canonical |

The last row needs a distinction, so the summary only reports a ROM without canonical data if it has a view that was
extracted, or that had a header removed. Track numbers have two digits if a disc has ten or more tracks, as in Redump
names. A disc with one track has no track number in its name.

**Archives as files, `--archives files`.** Archives are still opened to find out what they hold, but the archive itself
is hashed:

- An archive that holds at least one recognized ROM that passes the filters becomes one game, named after the archive,
  with one item. For nested archives, this is the outermost one.
- Everything else is listed as it is on disk. Loose ROMs are listed as usual, and `game.nes.gz` is hashed as a
  compressed file and keeps its full name.
- The platform is that of the ROMs inside, or `Unknown` if they differ.
- FRIT only matches these entries if the container formats are excluded and raw fallback is on. The summary prints the
  options needed, such as `--exclude-container-formats zip,gzip --raw-fallback`.
- Combining this with `--form canonical` is a usage error, because one asks for files as they are on disk, and the other
  for data that is not.

### Hashing and checking

Each hashing task reopens its ROMs with the format and patches that the scan chose, inside `cached_scan()`, so hashes
that the ROM cache knows are reused. The state of each file is compared with the one recorded by the scan. A file that
changed in between counts as a read failure.

**Checksums from archives.** ZIP and other archives record checksums, and FRIT normally trusts them without reading the
data. A DAT made that way could list a damaged file as good. This command always reads the data. The setting that
controls this applies to a whole process, and the MCP server shares its workers between requests, so changing it there
would affect unrelated work. A context manager in `frit.core.rom.hash` overrides it for the hashing pass only. The ROM
cache already stores verified and unverified results separately. Its key includes the setting, so later commands that
trust recorded checksums do not reuse these hashes.

**Only the selected hashes are computed.** The same values are written to the DAT, decide whether two ROMs are
identical, and provide the last resort for unique names. No other hash is computed for these purposes.

**Each entry is matched before it is accepted.** The task builds the entry with only the hashes that the output format
can store, and matches the ROM against it with the matching code of `dat match`. This uses hashes that are already in
memory, so it reads no more data. An entry that is not at least `DERIVED` is left out and reported. In archive mode, the
archive is matched as a file, with its container format excluded.

This check has limits. It cannot find wrong hashes that come from a wrong view, and it shares any bug of the matching
code. The tests therefore also write, reload and match DATs from end to end.

**Hash selection.** `--hashes` has the syntax of `--match-hashes` and the same default. Logiqx and ClrMamePro can only
store CRC32, MD5, SHA-1 and SHA-256. A selection of which the format can store nothing is a usage error. If only a part
can be stored, or none of the hashes is one that FRIT matches by default, a warning says so before the scan.

### Names, duplicates and splitting

Entries are named after the ROM, as `manage` does. Names are compared as `manage` compares paths, ignoring case and
Unicode composition, so that `Game` and `game` clash. For ROMs with the same name:

1. If they have the same number of files, and the sizes and all selected hashes of these files are equal, they are
   identical. One entry is written, and the summary lists the other paths as duplicates.
2. Otherwise, every ROM in the group is renamed, until all names are unique:
   1. ROMs from the same folder use their full file names, such as `game.nes` and `game.sfc`.
   2. The closest folder or archive is added, as in `game - a`.
   3. Folders further up are added, one at a time, as in `game - x - a`.
   4. The first eight digits of a hash of the first file are added. This is the first selected hash in the order
      SHA-256, SHA-1, MD5, CRC32, and then any others. If names still clash, more digits are added, then the hashes of
      the other files, and finally the sizes.

How reliable the first step is depends on the hashes that the user selects. With the default hashes, a false match is
not a practical concern. With only CRC32, two different ROMs with the same name, size and CRC32 are merged into one
entry. This is unlikely by accident, and the summary still lists the path that was merged. The DAT could not tell the
two apart anyway, as it would record the same values for both.

If CRC32 is the only selected hash, a warning is logged before the scan. It says that different ROMs with the same name,
size and CRC32 will be merged, and that selecting another hash as well avoids this. The warning does not depend on
whether anything is merged, and does not change the exit status. The MCP tool returns it with the summary, as its client
does not see the log of the server. The help text of `--hashes` says the same.

The result depends only on the paths, the data and the selected hashes, not on the order of the scan. The names of items
never change, and the summary lists every rename. Adding a file that clashes can still rename an entry in the next DAT.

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
  plus the options that manage has for autopatching, raw fallback, excluded formats and name filters
```

| `OUTPUT` | One DAT | Split |
| --- | --- | --- |
| Not given | A file in the current folder, named after the DAT | Files in the current folder |
| Existing folder | A file in it, named after the DAT | Files in it |
| Path that does not exist | That file | A new folder with that name |
| Existing file | Error | Error |

- If no name is given, the name and description are both `frit-dat-generate-D`, where `D` is the local start time, such
  as `2026-12-27T14-38-00`. If only a name is given, the description is the same. Other header fields are only written
  if they are given.
- When splitting, a hyphen and the platform are added to the name and description of each DAT. File names go through the
  existing `output_name()`, which replaces characters such as the `/` in `Sega Mega Drive / Genesis`.
- The format is never guessed from the extension of `OUTPUT`.
- An existing file is never replaced. A fixed output path is checked before the scan. The names of split files depend on
  the platforms found, so they are checked once the scan has found them, before any hashing.
- Split output is written with `convert_collection()`, which publishes all files or none.
- The DAT may be written inside `SOURCE`, because the scan is over by then. The DAT of an earlier run is ignored as an
  unrecognized file, but `--raw-fallback` would list it. The help text says so.
- `manage` uses the name of a DAT as a folder by default, so each DAT with a new timestamp starts a new folder. The help
  of `--name` explains this.

**Summary and exit status.** The summary starts with what is missing from the DAT, then gives the counts, the effective
settings, and the lists of games that were left out, renamed, merged, patched, or listed in another form than requested.
Paths come with the phase and reason of a failure.

**Names that `manage` may refuse.** `manage` changes most names that a target cannot store, but skips a game if a file
has to keep its name, such as a track that a sheet refers to. A track named `NUL.bin` cannot be stored on Windows, for
example. The names of such files are checked with the rules for portable names, which cover every system. The same check
finds names that leave the target folder or are too long, and files that a sheet refers to by a path that a copy would
not keep. These games are still listed, as `dat match` matches them. A warning after the scan gives their number, and
the summary lists each one with the reason. The exit status does not change.

| Exit status | Meaning |
| --- | --- |
| 0 | Every ROM that was found and passed the filters is listed. Warnings do not change this |
| 3 (`AUTODETECTION_FAILED`) | There was nothing to list, and no DAT was written |
| 15 (`PARTIAL_FAILURE`) | The DAT was written, but at least one game was left out or one file could not be read |

Files that no format recognizes are counted by reason. They do not change the exit status, because most collections hold
readme files and images. If nothing is listed because everything failed, the status is also 3, and the failures are
listed.

### MCP tool

`dat_generate` takes the same options. It differs from the CLI where the frontends already differ:

- It works on a folder of the server, so it is listed in `LOCAL_ONLY_TOOLS` and needs `mcp.local-files`.
- It runs as a job, with `wait`, `job_status` and `job_cancel` as for `manage`. `JobStatus` accepts any summary that has
  `data` and `stopped`, and the job gets a phase for hashing. Only one job runs at a time, so this tool and `manage`
  block each other.
- The output path is required. The current folder of a server means nothing to its client.

A run can be cancelled between files. Nothing has been written by then, as the DAT is written last.

### Items without data

A canonical disc from a CHD has no CUE sheet to hash. The DAT lists it by name, without claiming anything about its
contents. FRIT holds such an item in one form: a `rom` item with status `good`, no size, no hashes, and the extension
`.cue` or `.gdi`. The text form exists only in the files:

| Format | Written as |
| --- | --- |
| FDAT | `size` and `hashes` left out |
| Logiqx, ClrMamePro | A size of `-`, and each hash that the DAT records as `x`, repeated to the length of that hash |

**Reading.** The Logiqx and ClrMamePro readers accept two forms. In both, every hash given is made of `x` with the right
length. The size is either `-`, or `0` with at least one such hash. The second form is not written by FRIT, but some
existing DATs use it. FRIT reads their `x` values as real hashes today, so these items never match. An empty file with
real hashes, or with none, stays an empty file. Anything else is handled as it is today: a size of `-` next to a real
hash remains an error, and a size of `0` next to a real hash keeps all of its values. The Python and Rust parsers follow
the same rule. It does not apply to MAME `-listxml` or DOSCenter files, which share some of the code. The cache
revisions of both formats are raised, so that cached files are read again.

**Matching.** Such an item stays required. In `entry_kind()`, it no longer counts as missing if the ROM has a sheet of
its own with the same extension, that sheet matched no other item, and at least one other file matched by its data. The
match is then `DERIVED` at most. One sheet covers one item. A sheet with real hashes that differ is still `PARTIAL`.
`manage` already accepts these games. Its assembly code does not change, because marking the sheet as matched would make
it rename the tracks without changing the sheet.

**Reporting.** `DERIVED` alone does not show that a sheet was not checked. Matches gain two lists, the names of missing
files and of files that are present but not verified, and `dat match` prints both.

**Effects on existing files.** Any DAT that lists a sheet without size and hashes, or with the `0` form, is affected: a
matching BIN/CUE changes from `PARTIAL` to `DERIVED`. `dat convert` uses the same writers, so it writes the placeholders
too, and turns the `0` form into the `-` form.

**Compatibility.** FRIT versions before this change reject a whole Logiqx or ClrMamePro file that contains a placeholder
with the size `-`, while an FDAT loads. According to their source, RomVault and igir load the file, but igir normally
counts the game as incomplete. ClrMamePro is still to be tested. The summary says when a DAT contains placeholders. The
FDAT specification stays at version 1.0, with a dated note that an item of any status may lack size and hashes, and that
this means its data is not recorded.

### Release stages

Each stage can be released by itself. Options appear with the stage that implements them.

| Stage | Contents |
| --- | --- |
| 1 | The CLI command with stored form, all formats, hashes, filters, names and splitting; scan warnings; the ClrMamePro fix for names that are not valid UTF-8, as its own commit |
| 2 | The MCP tool |
| 3 | `--archives files` |
| 4 | `--form canonical` for copier and emulator headers, with the plugin API |
| 5 | Canonical disc images, and items without data: reading and matching are merged before writing |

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
- **Reason for rejection**: Rejected on technical grounds during the review: it breaks goal 2.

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
- **Reason for rejection**: Not a replacement for the option. The documentation describes it as the way to do this until
  stage 5 is released.

### How exact data is recognized

#### A flag on each view

- **Pros**: A smaller change to the plugin API.
- **Cons**: A flag cannot say what the files are called, or which sheet is missing. The generator would have to guess
  both.
- **Reason for rejection**: Rejected by author, who chose that formats describe their files.

#### A table of safe formats in the generator

- **Pros**: No change to the plugin API.
- **Cons**: Formats of third-party plugins could not take part, and the table would be far from the code that it
  describes.
- **Reason for rejection**: Rejected by author, who chose that formats describe their files.

### Hashing archives

#### Excluding container formats and turning on raw fallback, without an option

- **Pros**: No new behavior is needed.
- **Cons**: It also lists every readme and image, and gives archives no platform.
- **Reason for rejection**: Rejected by author, who chose to recognize the contents and hash the archive.

#### Listing only archives

- **Pros**: Each entry of the DAT would be an archive.
- **Cons**: Loose ROMs in the same folder would be missing from the DAT.
- **Reason for rejection**: Rejected by author, who chose to list everything as it is on disk.

#### Opening single compressed files such as `.gz`

- **Pros**: `game.nes.gz` and `game.nes` would give the same entry.
- **Cons**: The option would treat two kinds of compressed file differently, and the DAT would not describe the file on
  disk.
- **Reason for rejection**: Rejected by author, who chose to list everything as it is on disk.

### Hashing and names

#### Hashing during the scan

- **Pros**: Every ROM is opened once, which helps with solid archives.
- **Cons**: The tracks of BIN/CUE discs were hashed twice in a test, and ROMs that a filter leaves out are hashed for
  nothing.
- **Reason for rejection**: Rejected by author, who chose to hash after the scan.

#### Always computing SHA-256 for duplicates and names

- **Pros**: Different ROMs would never be merged, and names would not depend on `--hashes`.
- **Cons**: It computes a hash that the user did not ask for.
- **Reason for rejection**: Rejected by author: the selected hashes are used, with a warning if CRC32 is the only one.

#### Names such as `game (a)` for ROMs that clash

- **Pros**: A common style for ROM names.
- **Cons**: FRIT reads some words in parentheses as a region or release type: `(a)` as Australia, `(b)` as Brazil, and
  `(Beta)` as a beta release.
- **Reason for rejection**: Rejected by author: a folder name could change how an entry is filtered.

### Sheets without data

#### Listing them as `nodump`

- **Pros**: Matching would not have to change, as such items are never required.
- **Cons**: If a CUE sheet is really missing, nothing reports it. In a test, `manage` wrote a disc without its sheet and
  gave no warning.
- **Reason for rejection**: Rejected by author: it hides missing files.

#### Recording the hashes of a sheet that FRIT makes up

- **Pros**: Every item would have data, and older FRIT versions could read the DAT.
- **Cons**: Its text would differ from the original sheet. Other tools would report the original as wrong.
- **Reason for rejection**: Rejected by author, who chose placeholders.

#### A new version of the FDAT format

- **Pros**: It could mark such items explicitly.
- **Cons**: Version 1.0 already allows an item without size and hashes, and readers of 1.0 load it.
- **Reason for rejection**: Rejected by author, who accepted the existing form with a clarified specification.

### Output and errors

#### Logiqx XML as the default format

- **Pros**: Most other ROM managers read it.
- **Cons**: It stores only four kinds of hashes, and placeholders in it break older FRIT versions.
- **Reason for rejection**: Rejected by author, who chose FDAT. The documentation says which format to use for other
  tools.

#### Requiring an output path

- **Pros**: `dat convert` and `manage` require one, and no file appears where the user did not expect it.
- **Cons**: The shortest form of the command would only give an error.
- **Reason for rejection**: Rejected by author, who chose a file in the current folder.

#### Stopping at the first file that cannot be read

- **Pros**: A DAT would never be incomplete.
- **Cons**: One unreadable file would block the DAT of a whole collection.
- **Reason for rejection**: Rejected by author: the DAT is written, and the failure is reported.

#### Counting broken links as errors

- **Pros**: Scripts could detect them from the exit status.
- **Cons**: `manage` and `dat report` would return 15 for folders where they return 0 today.
- **Reason for rejection**: Rejected by author, who chose a warning in every command.

#### A `--verify` option that matches the finished DAT

- **Pros**: It would check the written file, and not only each entry in memory.
- **Cons**: It reads the collection again, and `dat match` and `dat report` already do this.
- **Reason for rejection**: Rejected by author: `dat match` names missing and unverified files instead.

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Memory:** hashes and names of all entries are held until the DAT is written, and the FDAT writer builds the whole
  file in memory. A run with 100,000 entries MUST stay below 1 GiB in the main process.
- **Speed:** in contents mode, a file outside of an archive is read in full once. ROMs of one archive are hashed by one
  task, so a single large archive is not hashed in parallel.
- **Concurrency:** workers and reader threads follow `concurrency.workers` and `concurrency.readers`. All new code is
  thread safe, as the MCP server runs jobs beside other requests.
- **Safety:** source files are only read. Existing files are never replaced, and a run that fails or is cancelled leaves
  no output.
- **Privacy:** a DAT never holds an absolute path of the local system. The summary does.
- **Rollback:** stages 1 to 4 only add features. Stage 5 changes how existing DATs match, and raises cache revisions, so
  an older version of FRIT reads the affected DATs again after a downgrade.

### Additional Resources

- [dat.md](dat.md), [manage.md](manage.md), [manage-aux.md](manage-aux.md), [fdat.md](fdat.md) and
  [disk-cache.md](disk-cache.md)
- [FDAT 1.0 specification](../specs/fdat/v1.0.md)
- [Issue #25](https://github.com/Ferroin/frit/issues/25)
- igir 5.8.1 and RomVault, whose source was read for the statements about them. Neither was run

### Future Improvements

- **More canonical formats:** each needs only the `canonical_data` property and a test. Candidates are ISZ, ECM, NRG and
  MDS images.
- **Reading solid archives once:** the scan could hash ROMs in solid archives directly, if measurements show that
  opening them twice is too slow.
- **Fixdats:** [issue #26](https://github.com/Ferroin/frit/issues/26) can reuse `MemoryDatabase` and the output rules.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

The work is split into pull requests that follow the release stages. Each one includes its tests and documentation, and
passes every check that the root `AGENTS.md` requires. New Python files get the `GPL-3.0-or-later` header, and the
copyright years of changed files are updated. Files that several pull requests change are listed in each of them.

### PR 1: Groundwork in the core and the scanner (stage 1)

The first two items are separate commits, before the others.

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
  a sheet refers to, without opening them. CUE, GDI and TOC sheets go through their existing parsers. CCD and MDS files
  give the names with the same stem and the extensions `.img`, `.sub` and `.mdf`. It raises `InvalidFormat` if the sheet
  cannot be parsed. The size limit and encodings are those of `_load_sheet()`.
- **Why:** the files of a sheet that does not load have to be withheld, also those after the first missing one.

#### 6. `packages/frit-core/frit/core/rom/optical/cue.py`, `gdi.py`, `toc.py` (Modify)

- **Type / Scope:** internal parsers.
- **Proposed Changes:** each gets a function that returns only the file names of a parsed sheet, built on its
  `_parse()`.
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
  - `conftest.py` uses `MemoryDatabase` for its `memory_database` fixture.
  - The hash override is tested with nested blocks, with threads, and with a ZIP member whose recorded CRC32 is wrong.
  - Sheets are tested with missing files, invalid text, both encodings and more than one file.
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
  - `detect_roms()` takes `resolve_ties`. If it is set, a path with tied formats is loaded in each of them. The first
    one is used if files, views and claims are equal, and on request the platform. Otherwise the tie is returned.
  - Add `file_views(rom, files)`, which pairs each file with the view that presents it, by part or path, or with `None`.
- **Why:** both commands have to find, group and name ROMs in the same way.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/entry_names.py` (Create)

- **Type / Scope:** new module without access to files.
- **Proposed Changes:** `name_entries()` takes, for each game, its name, the path below the source with archives as
  folders, the full name of its primary file, and the sizes and hashes of its files. It returns the final names, the
  duplicates and the renames, following "Names, duplicates and splitting". Names are compared with `path_key()`.
- **Why:** the rules have many special cases, which can then be tested without ROMs.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/generate.py` (Create)

- **Type / Scope:** new module, the core of the feature.

- **Proposed Changes:**

  ```text
  GenerateOptions      source, output, dat_format, flags, strict, hashes, form, archives, split, header,
                       include_extensions, exclude_extensions, entry_filter, autopatch, raw_fallback, exclusions
  GenerateUsageError   options that cannot be used together
  GenerateFrontend     scanning(), hashing(total), warn(message): implemented by each frontend
  GenerateSummary      data, stopped, errors, left_out, renamed, duplicates, patched, decoded_names, refused_names,
                       stored_instead, skipped, reports, settings, warnings, match_options
  check_options()      everything that can fail before the scan
  run_generate()       the six steps of "Overview of a run"
  ```

  - `decoded_names` lists items such as `track.bin.gz`, and `stored_instead` the ROMs without an exact canonical form.
    `match_options` holds the options that a check of the DAT needs if they are not the defaults. `refused_names` lists
    the games that `manage` may skip because of a name, with the reason.
  - The hashing task takes the ROMs of one archive, or a batch of other ROMs. It loads them through the ROM cache,
    computes the hashes in a `verify_recorded_hashes()` block, checks the recorded file states before and after, builds
    the entry, and matches it with a `MemoryDatabase` of that one entry and `MatchKind.DERIVED` as the minimum.
  - Errors of one ROM do not end its task. They are returned with the path, the phase and a text.
  - The start time is taken once, in `run_generate()`, through a function that tests can replace.
  - `form` and `archives` accept only `stored` and `contents` until PR 4 and PR 5.

- **Why:** the behavior has to be the same in both frontends.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/write.py`, `output_path.py` (Modify)

- **Type / Scope:** shared loading of scanned ROMs, and shared rules for names.
- **Proposed Changes:** rename `_load_source()` and `_check_unchanged()` to `load_source()` and `check_unchanged()`, and
  let them take the settings they need instead of a whole `WriteOptions`. In `output_path.py`, add `name_problem()`,
  which takes the name of a file, and whether it is fixed or cannot be moved. It returns the reason why `manage` could
  refuse it under the portable rules, or `None`. `_member_name()` and the new function share their checks.
- **Why:** the hashing pass reopens a ROM as `manage` does, with the format and patches that the scan chose. The warning
  about names must follow the rules of `manage`, but there is no target folder to test.

#### 5. `packages/frit-frontend-cli/frit/frontend/cli/dat/generate.py` (Create)

- **Type / Scope:** new Click command.
- **Proposed Changes:** the options and arguments of "Output", a `GenerateFrontend` with progress bars for the scan and
  the hashing, the summary through `emit_output()`, and the exit statuses 0, 3 and 15. Options of later stages are not
  listed. The docstring explains the limit of generated DATs, the choice of a format for other tools, and `--name`.
- **Why:** it is the command that the issue asks for.

#### 6. `packages/frit-frontend-cli/frit/frontend/cli/dat/__init__.py`, `dat/util.py`, `dat/convert.py`, `util.py` (Modify)

- **Type / Scope:** command registration and shared options.
- **Proposed Changes:**
  - `dat/__init__.py`: register `generate`.
  - `dat/convert.py` and `dat/util.py`: move `_write_options()`, `_log_losses()` and the `--flags` and `--strict`
    options to `dat/util.py`. Call `dat_filter_options()` without the category filter and the `device` kind.
  - `util.py`: `match_hashes_option()` becomes a use of a more general function that also provides `--hashes`, with its
    own help text and the CRC32 warning.
- **Why:** options with the same meaning should have the same syntax, checks and help.

#### 7. Tests of the command (Create and Modify)

- **Type / Scope:** `tests/frontend/_common/test_entry_names.py`, `tests/frontend/_common/test_generate.py`,
  `tests/frontend/cli/dat/test_generate.py` (Create); `tests/frontend/_common/test_selection.py`,
  `tests/frontend/_common/test_write.py`, `tests/frontend/_common/test_output_path.py`,
  `tests/frontend/cli/test_util.py` (Modify).
- **Proposed Changes:**
  - *Names:* every clash of the design, with the input in different orders, and duplicates with only CRC32 selected.
  - *Round trip:* for each ROM fixture and each writable format, generate, load the DAT, match the source, and run
    `manage` into an empty folder. Every fixture that `manage` cannot match is listed in the test with its reason.
  - *Items:* a compressed track that keeps its name, and whose disc still loads after `manage`; a patched ROM; a disc
    with an SBI file; an arcade set as a folder and as an archive.
  - *Failures:* a sheet with a missing track, a damaged archive, a file that changes between the passes, a full disk,
    cancellation in each step, and an existing output file.
  - *Names that `manage` refuses:* a CUE sheet with a track named `NUL.bin` is listed with a warning, and `manage` with
    `--portable-names` skips it. A loose `NUL.bin` gives no warning, as `manage` renames it.
  - *Filters:* `.cue` left out, `game.nes.gz`, sets, and names that are renamed later.
  - *Output:* every row of the table of output paths, split names with `/`, and the default name with a fixed time.
- **Why:** the round trip is the test of goal 2.

#### 8. Documentation of the command (Create and Modify)

- **Type / Scope:** `doc/user/cli/dat-generate.md` (Create); `doc/user/cli/README.md`, `doc/user/dat-conversion.md`,
  `doc/user/cli/manage.md`, `doc/user/CONFIG.md`, `doc/designs/dat.md`, `doc/designs/manage.md`, `README.md` (Modify).
- **Proposed Changes:**
  - The new guide covers the journeys above, the choice of a format, what a generated DAT proves, and how to check one.
  - `README.md` and the CLI README list the command. `CONFIG.md` names it where it lists the commands that an option
    applies to.
  - `manage.md` in `doc/designs/` links here from its non-goal of generating a DAT. `dat.md` links here for writing.
- **Why:** the repository requires documentation in the same commit as the behavior.

### PR 3: The MCP tool (stage 2)

#### 1. `packages/frit-frontend-mcp/frit/frontend/mcp/_jobs.py` (Modify)

- **Type / Scope:** job state.
- **Proposed Changes:** add a protocol `JobSummary` with `data` and `stopped`, and use it in place of `ManageSummary`.
  Add `JobPhase.HASH`. `begin_writing()` becomes `begin(phase, total)`, and the progress of all finished phases is added
  up.
- **Why:** jobs only know the summary and the two phases of `manage`.

#### 2. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/generate.py` (Create)

- **Type / Scope:** new tool `dat_generate`.
- **Proposed Changes:** the arguments of the CLI in the style of `manage`, a required `output_path`, `wait`, and the
  description for AI clients. The code of `tools/manage.py` that starts and waits for a job moves to `tools/_job.py`
  (Create), which both tools use.
- **Why:** generating takes longer than a client waits for a call.

#### 3. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`, `tools/__init__.py`, `_dispatch.py`, `server.py` (Modify)

- **Type / Scope:** registration.
- **Proposed Changes:** use the shared job code, add `dat_generate` to `TOOL_NAMES`, `LOCAL_ONLY_TOOLS` and the job
  tools, and make the descriptions of `job_status` and `job_cancel` name both tools.
- **Why:** a tool is only offered if it is registered, and must be hidden if local files are off.

#### 4. Tests and documentation of the tool (Create and Modify)

- **Type / Scope:** `tests/frontend/mcp/tools/test_generate.py` (Create); `tests/frontend/mcp/test_jobs.py`,
  `tests/frontend/mcp/test_server.py`, `tests/frontend/mcp/tools/test_manage.py` (Modify);
  `packages/frit-frontend-mcp/AGENTS.md`, `doc/user/mcp/README.md` (Modify).
- **Proposed Changes:** test the result, progress over three phases, cancelling in each, the refusal while another job
  runs, rejected filters, and the setting for local files. `AGENTS.md` names the tool beside `manage` as one that works
  on whole folders. The README says that `dat_match` does not match patched games.
- **Why:** the tool shares its job slot and its status with `manage`.

### PR 4: Hashing archives themselves (stage 3)

#### 1. `packages/frit-frontend-common/frit/frontend/_common/generate.py` (Modify)

- **Type / Scope:** `archives='files'`.
- **Proposed Changes:** group the ROMs found by their outermost archive on disk, and make one entry per archive. Collect
  the IDs of all container formats seen. The hashing pass excludes them and turns on raw fallback for every ROM of the
  run, so it loads files exactly as a check with the options in `match_options` would. Refuse `form='canonical'`.
- **Why:** the check of an entry must use the settings that the summary tells the user to use.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Type / Scope:** `FoundROM`.
- **Proposed Changes:** record the outermost archive or compressed file on disk, and the IDs of the container formats
  between it and the ROM.
- **Why:** both are only known while the ROM is open.

#### 3. The CLI command, the MCP tool, tests and documentation (Modify)

- **Type / Scope:** `packages/frit-frontend-cli/frit/frontend/cli/dat/generate.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/generate.py`, `tests/frontend/_common/test_generate.py`,
  `tests/frontend/_common/test_selection.py`, `tests/frontend/cli/dat/test_generate.py`,
  `tests/frontend/mcp/tools/test_generate.py`, `doc/user/cli/dat-generate.md`, `doc/user/mcp/README.md`.
- **Proposed Changes:** add `--archives` and `archives`. Test nested archives, an archive with two platforms, one
  without ROMs, loose ROMs, `game.nes.gz`, an arcade set, and an archive as the source. Run `dat match` and `manage`
  with the options from the summary.
- **Why:** this mode only works with extra options, so the tests must prove that the printed ones are enough.

### PR 5: Canonical form without headers (stage 4)

#### 1. `packages/frit-core/frit/core/rom/base.py`, `rom/__init__.py`, `plugin.py` (Modify)

- **Type / Scope:** plugin API.
- **Proposed Changes:** add the frozen dataclasses `CanonicalFile` and `CanonicalData`, and the property
  `ROM.canonical_data`, which returns `None`. Export the classes from `frit.core.rom`. Raise the minor number of
  `PLUGIN_API_VERSION`, from `(1, 3)` to `(1, 4)`.
- **Why:** formats declare which data is exact.

#### 2. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Type / Scope:** `HeaderROM`.
- **Proposed Changes:** add the class argument `canonical_extension`, `None` by default, to `_HeaderROMMeta`. If it is
  set, `canonical_data` returns the view without the header, with that ending. It returns `None` if the header is empty.
- **Why:** removing a header is the same for these formats, but each one has to opt in.

#### 3. Header formats in `packages/frit-core/frit/core/formats/` (Modify)

- **Type / Scope:** one class argument for each format, from the extension that the format without a header uses.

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
  part of a program file; `gx4000.py` (CPR); and the Game Boy format with a footer in `gameboy.py`.

- **Why:** silence means stored form, so a format that is left out is reported, and not listed with wrong hashes.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/generate.py` (Modify)

- **Type / Scope:** `form='canonical'`.
- **Proposed Changes:** build items from `canonical_data` if there is any. Otherwise use the stored form, and add the
  ROM to `stored_instead` if it has a view that was extracted or had a header removed.
- **Why:** goal 6.

#### 5. The CLI command, the MCP tool, tests and documentation (Modify)

- **Type / Scope:** `packages/frit-frontend-cli/frit/frontend/cli/dat/generate.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/generate.py`, `tests/core/rom/test_base.py`,
  `tests/core/rom/test_flat.py`, `tests/core/test_plugin.py`, the test module of each format in item 3,
  `tests/frontend/_common/test_generate.py`, `tests/frontend/cli/dat/test_generate.py`,
  `tests/frontend/mcp/tools/test_generate.py`, `doc/PLUGIN_DEVELOPMENT.md`, `doc/user/cli/dat-generate.md`,
  `doc/user/mcp/README.md`.
- **Proposed Changes:**
  - Each format is tested with a known body and a header in front of it: the canonical data must be that body. A
    trainer, a Game Doctor file and a CPR file must give stored form.
  - `dat match` must match the entry, and `manage` must skip it for the header, as documented.
  - The help says that disc images are not covered yet. `doc/PLUGIN_DEVELOPMENT.md` describes the property, the promise
    that it makes, and that no check finds a wrong one.
- **Why:** the hashes are only useful if the promise of each format is true.

### PR 6: Reading and matching items without data (stage 5)

#### 1. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Type / Scope:** matching rules.
- **Proposed Changes:**
  - Move `SHEET_EXTENSIONS` and `_own_sheet()` here from `assembly.py`, the latter as `own_sheet()`.
  - `entry_kind()` gets the optional argument `sheet`, the extension of the ROM's own sheet if it matched no item. One
    missing item without size and hashes, with status `good` and that extension, then limits the match to `DERIVED`.
    Without the argument, results do not change.
  - `DatabaseMatch` gets `missing` and `unverified`, tuples of item names, which are part of its `info`.
- **Why:** `dat match` calls these games `PARTIAL` today, and does not name the files.

#### 2. `packages/frit-core/frit/core/dat/base.py`, `assembly.py`, `retroachievements/database.py`, `formats/ra_json.py` (Modify)

- **Type / Scope:** callers of the above.
- **Proposed Changes:** `base.py` works out the sheet, passes it to `entry_kind()`, and fills the new fields.
  `assembly.py` imports the moved names, and its rules do not change. The other two keep the new fields when they add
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
- **Why:** an unsupported value makes FRIT read the whole file again with the slower Python parser. One placeholder
  would do this to every canonical DAT.

#### 5. `packages/frit-core/frit/core/dat/diskcache.py` (Modify)

- **Type / Scope:** cache revisions.
- **Proposed Changes:** raise `clrmamepro-txt` to 3 and `logiqx-xml` to 2, with a comment on the reason.
- **Why:** files read by an older version may be cached with other results.

#### 6. CLI and MCP output (Modify)

- **Type / Scope:** `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py`, `dat/report.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`.
- **Proposed Changes:** `dat match` prints the two lists through the `info` of a match, and the help and the tool
  description explain them. The columns of `dat report` do not change, but its help says that a sheet may be unverified.
- **Why:** `DERIVED` alone does not tell the user what was not checked.

#### 7. Tests, specification and documentation (Modify)

- **Type / Scope:** `tests/core/dat/test_match.py`, `test_assembly.py`, `test_base.py`, `test_diskcache.py`,
  `formats/test_logiqx.py`, `formats/test_clrmamepro.py`, `formats/test_mame_listxml.py`, `formats/test_doscenter.py`,
  `formats/test_fdat.py`, `formats/test_xml_acceleration.py`, `tests/native/dat/test_dat.py`,
  `tests/frontend/_common/test_manage.py`, `tests/frontend/cli/dat/test_match.py`, `tests/frontend/mcp/test_tools.py`;
  `doc/specs/fdat/v1.0.md`, `doc/formats/dat/fdat.md`, `logiqx.md`, `clrmamepro.md`, `doc/designs/dat.md`,
  `doc/designs/manage.md`, `doc/user/cli/README.md`, `doc/user/mcp/README.md`.
- **Proposed Changes:**
  - Match a DAT with a placeholder against a CHD, a BIN/CUE with the same and with other track names, tracks without a
    sheet, a CCD image, and a CUE sheet with other real hashes. Run `manage` on each, and load what it wrote.
  - With and without the native parser: both sizes are read as placeholders, with the attributes in any order. A size of
    `-` with a real hash fails, a size of `0` with a real hash keeps its values, and an empty file with real hashes, or
    with none, keeps its size of 0.
  - The specification says that an item of any status may lack `size` and `hashes`, which means that its data is not
    recorded. It gets a dated note under "Revised".
  - `doc/designs/manage.md` no longer says that `dat match` calls these games `PARTIAL`.
- **Why:** this pull request changes the results of existing DATs.

### PR 7: Canonical disc images and writing items without data (stage 5)

ClrMamePro has to be tested by hand with a placeholder before this pull request is merged. If it rejects the file, the
form of the placeholders is decided again. This does not affect PR 6, as reading the form does no harm.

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
  | `media/bd.py`, `dvd.py`, `sacd.py`, `umd.py` | `BDVideoCHD`, `DVDVideoCHD`, `SACDCHD`, `UMDVideoCHD` | `DiscSource(exact=True)` |
  | `media/cd.py` | The CHD classes of audio, video, photo and enhanced CDs | `DiscSource` in `_load_cd_chd()`, with the same test for pregaps as `load_chd()` |
  | `fallback/disc.py` | `GenericCHD` with a CD, GD-ROM or DVD | `DiscSource`, or its own `canonical_data` for a DVD |
  | `nintendo/gamecube.py` | `GameCubeRVZ`, `GameCubeWIA`, `GameCubeGCZ` | `_CANONICAL_IMAGE` |
  | `nintendo/wii.py` | `WiiRVZ`, `WiiWIA`, `WiiGCZ` | `_CANONICAL_IMAGE` |
  | All that call `load_chd()` | CD and GD-ROM images in CHD | `load_chd()`, no change to the file |

- **Not declared:** CISO, WBFS, NKit, NFS and TGC images of GameCube and Wii; ISZ, ECM, CBN, NRG, MDS, CCD, CDI and PBP
  images; Atari Jaguar CD images in CHD, which do not load through `load_chd()`; and CHD files with a hard disk,
  laserdisc or raw data.

- **Why:** each declaration is a promise about data, so the list is explicit.

#### 4. `packages/frit-core/frit/core/dat/formats/logiqx.py`, `clrmamepro.py` (Modify)

- **Type / Scope:** writers.
- **Proposed Changes:** a `rom` item with status `good`, the extension `.cue` or `.gdi`, and neither size nor hashes is
  written with `size="-"`, and `x` for each standard hash that any item of the DAT records. The FDAT writer does not
  change.
- **Why:** `dat convert` and `dat generate` share the writers.

#### 5. `packages/frit-frontend-common/frit/frontend/_common/generate.py` (Modify)

- **Type / Scope:** canonical disc images.
- **Proposed Changes:** add an item without data for each sheet that `canonical_data` names, and list in the summary the
  games that have one.
- **Why:** the user must know which games other tools may call incomplete.

#### 6. Tests and documentation (Modify)

- **Type / Scope:** `tests/core/rom/optical/test_base.py`, `tests/core/rom/optical/chd/` tests, the test module of each
  format in item 3, `tests/core/dat/formats/test_logiqx.py`, `test_clrmamepro.py`, `tests/core/dat/test_write.py`,
  `tests/frontend/_common/test_generate.py`, `tests/frontend/cli/dat/test_generate.py`,
  `tests/frontend/cli/dat/test_convert.py`, `tests/frontend/mcp/tools/test_dat_convert.py`; `doc/PLUGIN_DEVELOPMENT.md`,
  `doc/user/cli/dat-generate.md`, `doc/user/dat-conversion.md`, `doc/user/mcp/README.md`,
  `doc/formats/dat/logiqx.md`, `doc/formats/dat/clrmamepro.md`, `doc/formats/rom/` pages of the declared formats.
- **Proposed Changes:**
  - For each declared format, compress a known image, and compare the canonical data with the original. The PlayStation
    fixture `240pTestSuitePS1` exists as BIN/CUE and as CHD, and must give the same track hashes.
  - A CHD with a dropped pregap, and one image of each kind that is not declared, must give stored form.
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
- **ROM cache:** `rom_info_cache_action()` stays `KEEP`, as no change affects detection, hashes or reports. A test run
  with a cache from before the change confirms this for PR 1 and PR 7.
- **By hand, with the local collection, before PR 2 is merged:**
  - Generate a DAT for a folder of each platform, and run `dat report` and `manage` with it. Every game must match.
  - Compare the time and the bytes read with `manage` without a DAT, for loose files, ZIP and solid 7z archives. If a
    solid archive takes more than twice as long as its scan and one full extraction, the hashing order is fixed first.
  - Generate a DAT with 100,000 small files, and check the memory limit.
- **By hand, with other tools:** load the Logiqx output in RomVault and igir, and the ClrMamePro output in ClrMamePro.
  Before PR 7, repeat this with placeholders.

--------------------------------------------------------------------------------

*Drafted with EGM.*
