# `frit manage`: organizing ROM collections

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-22

--------------------------------------------------------------------------------

## Overview

`frit manage` is a new command that copies ROMs from a source directory into an organized target directory. It
identifies the ROMs with DAT files, managed databases, or FRIT's own format detection, then names and places each one by
the game it belongs to. It can apply patches, write one container per game, and convert formats as it copies.

The command scans the whole source before it copies anything. This lets it put a game together from files in several
places, and give the same result every time it runs on the same input. It replaces existing files only when
`--overwrite` allows it, and never deletes files, except its own new files when a conversion cannot be published
completely.

The command is available in the CLI. The MCP server offers it as a tool when local file access is enabled.

The work also changes existing commands:

- matching uses only the patched data when patches are applied;
- users can choose which hashes are used for matching;
- DAT arguments accept `default` and the IDs of managed databases;
- a final fallback format gives hashes for files FRIT does not recognize;
- hashes are kept in the ROM information cache, so that a second scan does not read unchanged files again;
- the report tools of the MCP server scan in the same way as the CLI.

It is split into 16 pull requests, so that most of these changes can be released before `manage` itself.

**Relation to igir:** igir, clrmame, RomVault and oxyromon are other tools for organizing ROM collections. igir 5.8.1
(source read at commit `b2c72fa`) was used as a reference when deciding how the command should behave, together with the
other three. It is not a specification. FRIT's behavior is defined here and in FRIT's documentation, differs from igir
in places, and does not follow later changes in igir.

## Glossary

- **FRIT:** this project, a command-line tool, an MCP server and a Python module for working with ROM files. MCP is the
  Model Context Protocol, through which AI clients call tools.
- **DAT:** a catalog of known ROMs, published by groups such as No-Intro and Redump. In this document, the term includes
  the databases FRIT manages itself, unless stated otherwise.
- **Managed database:** a set of DATs from one publisher that FRIT downloads and parses itself, through a plugin. `frit
  db update ID` fetches one, and `frit db list` shows them. See `doc/databases/README.md`.
- **FDAT:** FRIT's own DAT format, described in `doc/designs/fdat.md`. It can record more kinds of hashes than others.
- **Entry, or game:** one record in a DAT. It has a name and a list of items.
- **Item:** one file listed in an entry, with its name, size and hashes.
- **Dumped item:** an item the DAT does not record as `nodump`.
- **ROM:** what FRIT loads from a path. It can consist of several files, such as a `.cue` sheet with its tracks.
- **Primary and secondary files:** the file of a ROM that FRIT reads first, such as the `.cue` sheet, and its other
  files.
- **Sheet:** a `.cue` or `.gdi` file, which describes a disc and names the files that hold its tracks.
- **View:** one form of a ROM's data that can be compared with an item. Examples are the file as stored, the data after
  patches, the data after a header, and a track inside a disc image.
- **Container:** an archive that holds other files, such as a ZIP file.
- **Disc image:** a file that holds the data of a disc, possibly compressed, such as CHD, CSO or RVZ.
- **Bundle:** a file that holds several related ROMs in one, such as a 3DS game with its updates.
- **Selected hashes:** the hashes used for matching in one run.
- **Recognized:** identified by one of FRIT's formats other than the final fallback format.
- **Fallback format:** one of the existing formats for data FRIT recognizes only by structure, such as `unknown-elf`.
  The final fallback format is new, comes after all of these, and matches any file.
- **Loose file:** a file written directly into the target, not inside a container.

## The Problem

FRIT can identify ROMs, match them against DATs, apply patches, and read, write and convert many formats. It cannot use
these abilities to organize a collection. `frit dat report` lists what a directory holds, but the user must then rename
and move each file by hand, or use a second tool.

That second tool has to identify every ROM again, and it may support fewer formats or match them by other rules than
FRIT does. FRIT's Python module also has no larger example of its matching, container and conversion parts working
together.

Building the command on the current code is not enough, because the review of the concept found these gaps:

- **Patches:** when a patch is applied, FRIT still matches the unpatched data and ranks it higher.
- **Games in several files:** FRIT matches one ROM at a time. A game whose files load as separate ROMs is only ever a
  partial match, even when every file is present.
- **Kinds of match:** patched data, data without its header, and disc tracks all give a `DERIVED` match. `manage` has to
  treat them differently.
- **MAME disks:** FRIT reads disk entries, but does not compare them with the SHA-1 in a CHD header.
- **Unrecognized files:** these are skipped before they are hashed, even if a DAT lists them.
- **Writing:** outside Windows, the code that publishes new files fails on filesystems without hard links. It also
  cannot replace a file.
- **Scanning:** the CLI and the MCP server each have their own scan code, and they behave differently.
- **Hashing:** `dat report` reads and hashes every ROM again on each run, although FRIT has a cache for ROM hashes.

## Goals

1. **Copy an organized collection.** `frit manage` copies every selected game to a predictable path, on the CLI and
   through MCP. Two runs on the same input and options choose the same files and paths.
2. **One selection interface.** DAT matching and format detection give their results in the same form. The code that
   plans and writes files does not depend on which was used.
3. **Exact matching of whole games.**
   - A game is selected when all of its dumped items are present, from any mix of sources.
   - An item matches when every selected hash the DAT records for it is equal, and at least one is recorded.
   - Files of a ROM that match no item do not affect the match, and are not copied. The exception is the sheet of a disc
     whose tracks all match: the game is accepted, and the sheet is copied.
   - When patches are applied, only the patched data can match.
   - Data without its header cannot stand in for a file that has one.
   - Disc images match by the tracks or image inside them, and MAME disks by the SHA-1 in the CHD header.
4. **Selectable hashes.** The user can choose which hashes are used for matching in `manage`, `dat match`, `dat report`
   and their MCP equivalents. The choices are SHA-256, SHA-1, MD5 and CRC32, which are the default, and the hashes FDAT
   adds: SHA-512, SHA-3, BLAKE2, BLAKE3 and XXH3. Results do not change when nothing is chosen.
5. **Clear choice of source.** `--dat` takes paths, `default` for the configured DATs, `db:ID` or `db:all` for managed
   databases, or `none` for format detection. Without `--dat` or `--db`, the configured DATs are used if there are any,
   and format detection if not. The documentation states this, and recommends giving `--dat` to get one particular
   behavior. A source that is empty or fails to load stops the run.
6. **Files FRIT does not recognize.** A final fallback format gives hashes for any file. It is on by default in `dat
   match`, `dat report` and `rom info`, and in `manage` when a DAT is used. A configuration option and a command option
   change this.
7. **Predictable names.** Names come from the DAT, or from the source file when there is none. No name can place a file
   outside the target. The path options use igir's names.
8. **Containers and conversion.** The command can write one container per game, copy a suitable existing container
   directly, and convert ROMs by source format. MAME disks stay outside containers.
9. **Safe writing.** Files are never deleted, except new files of a conversion that cannot be published completely. By
   default, existing files are never replaced. Copying works on filesystems without hard links, and uses reflinks where
   they are supported and the data is unchanged. Free space is checked before each file is written.
10. **A full account of each run.** The summary counts every file that was skipped, by reason. Path clashes are always
    shown.
11. **Shared scan code.** The CLI and MCP use the same scan code, in `frit.frontend._common`.
12. **No repeated hashing.** Every command and tool that uses the hashes of a local ROM takes them from the ROM
    information cache if the ROM has not changed.

## Non-Goals

- Moving, hard linking or symbolically linking ROMs.
- A preview or dry-run mode. A useful one needs more than a basic dry run, and nothing is deleted or replaced by
  default.
- Writing merged or split MAME sets. The first version always writes non-merged sets.
- Handling auxiliary files, including patched ROMs whose patched data is not in the DAT.
- Detecting trimmed ROMs.
- Output paths built from templates or tokens.
- Sorting for particular frontends, FPGA systems or flashcarts.
- Generating a DAT from a directory, or a DAT of missing games.
- Removing files from the target that are not in the DATs.
- Matching by RetroAchievements hashes, libretro CRCs or serial numbers.
- Matching the behavior of igir, or of any other ROM manager, in full.
- Changing how FRIT's caches are sized, or which entries they remove first. This is a separate issue that does not
  depend on `manage`.
- Control over when hashes that a container records, such as the CRC32 of a ZIP member, are used without reading the
  data. This is a known issue, and is handled separately.

## Open Questions

None at present.

## Critical User Journeys (CUJs)

### CUJ 1: Organize a collection with DATs

- **Given:** No-Intro DATs at the configured `dats` path, and a directory of loose and zipped cartridge ROMs.
- **When:** The user runs `frit manage SOURCE TARGET`.
- **Then:**
  - Each game in the DATs whose dumped items are all present is written under `TARGET/<DAT name>/`, using the names in
    the DAT.
  - A ROM listed in several DATs is written under each of them.
  - The summary counts the games written and the files skipped, by reason.
  - Running the command again writes nothing and reports the existing files.

### CUJ 2: Organize a collection without DATs

- **Given:** A directory of ROMs for several platforms.
- **When:** The user runs `frit manage --dat none SOURCE TARGET`.
- **Then:** Each ROM FRIT recognizes is written under `TARGET/<platform>/` with its source file name. Files FRIT does
  not recognize are counted as skipped.

### CUJ 3: Put a game together from several sources

- **Given:** A MAME DAT, a ZIP file with the ROMs of a game, and its CHD in another directory.
- **When:** The user runs `frit manage` over the directory that holds both.
- **Then:** The game is complete, and all of its files are written to its folder. If the CHD is missing, nothing is
  written for the game, and the summary counts it as incomplete.

### CUJ 4: Organize disc images against Redump

- **Given:** A Redump DAT that lists a game as a `.cue` file and tracks, and a CHD of that game.
- **When:** The user runs `frit manage` without conversion options.
- **Then:** The tracks inside the CHD match, the `.cue` is not checked, and the CHD is written as `<game>.chd`.

### CUJ 5: Two games that want the same path

- **Given:** Two DAT entries that give different data the same output path.
- **When:** The user runs `frit manage`.
- **Then:** The entry that comes first is written, and the other is skipped with a warning. DATs count in the order they
  were given, DATs in a directory in order of their path components, and entries in the order of their DAT.

### CUJ 6: Update files that no longer match

- **Given:** A target from an earlier run, in which one file has been damaged.
- **When:** The user runs `frit manage --overwrite mismatch SOURCE TARGET`.
- **Then:** Only the damaged file is replaced. The others are compared and left alone.

### CUJ 7: Organize a collection through MCP

- **Given:** An MCP server with `mcp.local-files` enabled, and a large collection.
- **When:** The client calls `manage` with a source and a target, then calls `job_status` with the ID it received.
- **Then:** `manage` returns at once. `job_status` reports progress while the job runs, and the summary once it has
  ended.

## Technical Plan (Architecture)

The work has five parts:

- **Part A:** matching changes in `frit.core.dat`, which existing commands also use.
- **Part B:** putting games together from several sources, also in `frit.core.dat`.
- **Part C:** scanning, selecting, planning and writing, in `frit.frontend._common`.
- **Part D:** the CLI command and the MCP tools.
- **Part E:** containers, conversion and reflinks, which extend Part C.

```text
 SOURCE ──► scan (worker processes) ──► match records ─┬─► DAT selection: GameAssembler ─┐
            detect, load, hash, match    (plain data)  │                                 ├─► selected games
                                                       └─► detection selection ──────────┘        │
                                                                                                  ▼
 TARGET ◄── writer: copy, container, convert ◄── plan: ordered list of outputs ◄── choose sources, build paths,
                        │                                                          find clashes
                        ▼
                     summary: written, existing, skipped by reason, clashes, errors
```

No output file is written until the plan is complete. This is what makes games from several sources, a fixed meaning of
"first", and clash handling possible.

**Where the code lives:** assembly is public API in `frit.core.dat`, beside the matching it extends. Scanning, planning
and writing are in `frit.frontend._common`, which has no stable public interface. `frit.core` cannot import from it, so
assembly takes match results as plain data and knows nothing about files or output paths.

### Part A: Matching

**Matching today:** each view has a role, `STORED` for a file as it is on disk and `DERIVED` for anything else. A match
has one of these kinds, from weak to strong: `NAME`, `IDENTIFIER` (such as a serial number), `PARTIAL` (some files of an
entry are missing), `DERIVED` (all are present, but not all as stored files) and `EXACT`. `entry_kind()` decides between
the last three. `match_unreproducible` lists the extensions of files that FRIT cannot recreate from a ROM, which are the
sheets of a disc image.

#### A1. Patched data only

When a ROM has patches applied, `match_views` leaves out the unpatched data. This changes `FlatROM`, the only class of
FRIT that applies patches, and `HeaderROM`, which builds on it. The default implementation in `ROM` follows the same
rule, for plugins. Decoded data, such as the disc in an RVZ file, is always kept as a view. The unpatched data stays
available as the `raw` part.

`dat match`, `dat report` and their MCP equivalents then list the entry of the patched ROM instead of the unpatched one.
The help of `dat match` already describes this. Serial numbers and other identifiers do not change.

#### A2. How derived data was made

`ROMView` gets two new fields:

- `derivations`: a set of `ViewDerivation` values that say how the data differs from the stored file: `PATCHED`,
  `HEADER_REMOVED`, `EXTRACTED` (from a disc image or bundle) or `DECOMPRESSED` (from a compressed file that is not a
  disc image). One view can have several, such as patched data without its header.
- `path`: the path of the file the view presents unchanged, or `None`.

`MatchKind` and `ROMViewRole` do not change, so `--min-match`, reports and MCP results keep their meaning. A `DERIVED`
view from a third-party format that gives no derivation is treated as unknown, and `manage` does not accept it.

| Match goes through | `MatchKind` today | Accepted by `manage` |
|---|---|---|
| the stored file | `EXACT` | yes |
| patched data | `DERIVED` | yes |
| data without its header or other added structure, patched or not | `DERIVED` | no, counted as `header` |
| a track or image inside a disc image | `DERIVED` | yes, if the image supplies the whole game (B3) |
| the data of another compressed ROM file, such as ZCCI | `DERIVED` | yes, under the same rule as disc images |
| the SHA-1 in a CHD header, for a `disk` item | none | yes |
| a derived view with no stated derivation | `DERIVED` | no, counted as `unsupported` |

The set of accepted derivations is an argument of the assembly code (B2), and `manage` defines it in one place.
`DECOMPRESSED` is separate from `EXTRACTED` so that such files can be refused later, always or by an option, without
changes to the formats or the assembly code.

#### A3. Hash selection

- A new constant, `MATCH_HASHES`, lists the 15 hashes of the FDAT registry: `crc32`, `md5`, `sha1`, `sha256`, `sha512`,
  `sha3_224`, `sha3_256`, `sha3_384`, `sha3_512`, `blake2b`, `blake2b_256`, `blake2s`, `blake3`, `xxh3_64` and
  `xxh3_128`. In the constant, the strongest come first. `FILE_HASHES` stays as the default selection, so results do not
  change when nothing is chosen.
- `MatchSubject` takes the selection as an optional argument. Databases read it from the subject, so the signature of
  `match_subject()` stays the same and third-party databases keep working.
- `item_matches_view()` and the index lookups use the selection instead of `FILE_HASHES`. The match index already covers
  every hash a DAT records, including in the disk cache.
- All selected hashes of a view are computed in one pass. SHA-512, SHA-3, BLAKE2, BLAKE3 and XXH3 are computed only when
  selected.
- BLAKE3 and XXH3 need optional packages. Selecting one that is not installed is a usage error that names the package.

The commands get `--match-hashes`, with the syntax of `rom info --hashes`: a comma-separated list, with `+` and `-` to
change the default. `--hashes` is not reused, because it selects the hashes that are reported. The MCP tools get
`match_hashes`.

If a DAT records none of the selected hashes, nothing in it can match. The command then prints a message naming the DAT,
whatever the log level is.

#### A4. MAME disks

A `disk` item matches a file that starts with a CHD header if the overall SHA-1 in the header equals the SHA-1 the item
records.

- Only the header is read. It is checked on the stored data of any ROM, so it does not depend on whether FRIT can decode
  the CHD.
- The header SHA-1 is never compared with items that are not disks.
- FRIT hashes a file only if an item in the DAT has its size, or if any item has no size. Disks never have a size, so
  one disk would make FRIT hash every file. Disks, and items without hashes, therefore no longer count for this test,
  and the header is looked up before it.
- The match is `DERIVED`, because the data itself is not checked. A damaged CHD with a valid header therefore matches.
  `frit rom verify` can check the CHDs FRIT can decode, and the documentation says so. The summary of `manage` counts
  the disks that matched in this way.
- If SHA-1 is not selected, disks cannot match.

CHD formats supported by FRIT work as soon as this is merged. Any other CHD, including one whose parent is missing, is
not recognized as a ROM, so it works once the fallback format (A5) is added.

#### A5. Final fallback format

`unknown-raw` ("Unrecognized file") is a `FlatROM` with no headers and the platform `Unknown`. It matches every regular
file as `POSSIBLE_MATCH`, and supports patches as other flat formats do.

- It is the only format in a new priority tier, `PRIORITY_LAST_RESORT`, which comes after `PRIORITY_FALLBACK`. Detection
  checks this tier only when no format in the other tiers matched.
- `detect_format()` gets a `last_resort` argument, off by default, that includes the tier. Module users and other
  commands therefore see no change. Naming the format explicitly always works.
- The tier is decided by the priority a format is registered with, which users can change with the `priorities` option
  of a plugin. A user who gives `unknown-raw` a lower value turns it on for every command. The documentation says so.
  `--no-raw-fallback`, and `manage` without a DAT, leave the format out by its ID, so they win over any priority.
- The scan also uses it when a file cannot be loaded in any of the formats it matched.

| Setting | Name | Default |
|---|---|---|
| Configuration | `raw-fallback` | `true` |
| CLI | `--raw-fallback/--no-raw-fallback` | the configuration |
| MCP | `raw_fallback` | the configuration |

They apply to `dat match`, `dat report`, `rom info` and `manage`. In `manage` without a DAT, the format is off unless
the option is given, whatever the configuration says, so that only recognized ROMs are copied by default.

`rom info` reports the format ID `unknown-raw` and exits with success. Scripts that use its exit status to test for a
ROM need `--no-raw-fallback`, and the release notes say so. The setting is part of the key of the ROM information cache.

### Part B: Putting games together

A new module, `frit.core.dat.assembly`, combines matches from several ROMs.

#### B1. Input

`match_records()` turns the matches of one ROM into small records that can be sent between processes. Each holds the
position of the DAT, the index of the entry and item, the view with its role and derivations, whether it matched as a
MAME disk, the hashes that matched, and the extensions of the files the ROM cannot reproduce (`match_unreproducible`).
The caller adds its own `source` value, which the module passes through without reading it.

#### B2. When a game is complete

`GameAssembler` collects records and returns the complete games in order. It shares its rules with `entry_kind()`,
through one function that lists the required items of an entry:

- Items recorded as `nodump` and audio samples are not required, as today.
- An entry with no required items is never complete.
- Files of a ROM that match no item have no effect.
- Stored files and MAME disks are always accepted. A derived view is accepted if the caller accepts all of its
  derivations. One without a derivation is `unsupported`. Records that are not accepted are ignored, but counted by
  reason.
- Items that a DAT lists for a clone and for its parent are required for both. Each game is written with all of its
  items, which MAME users call a non-merged set.

#### B3. Disc images and sheets

These rules also apply to other compressed ROM files (`DECOMPRESSED`). A disc image is copied whole, so it cannot supply
single tracks to a game. It counts only if it supplies every required item by itself, other than the sheets the ROM
reports in `match_unreproducible`, such as a `.cue` or `.gdi` file. `entry_kind()` allows the same sheets to be missing.
An image with extra tracks still counts, and its extra tracks are copied with it. A bundle follows the same rules.

A ROM that consists of a sheet and separate files is treated as a disc image if all of its tracks match, but its sheet
does not. Sheets for the same disc often differ, for example in the names they use. The ROM must supply every required
item other than the sheet by itself, and it is copied with its own sheet. Tracks without any sheet are not enough if the
DAT lists one. `dat match` and `dat report` do not change, and still call such a match `PARTIAL`.

#### B4. Order

Games are returned in this order:

1. DATs in the order they were given. The DATs of a directory take the place of that directory.
2. Within a directory, DATs sorted by path components, left to right: `bar/a`, `bar/b`, `foo/a`. This is how
   `DatabaseCollection.scan()` orders them today.
3. Entries in the order of their DAT.

Without a DAT, each game corresponds to a single ROM as matched by FRIT. These games are ordered by the path of the
primary file of the ROM (`primary_path`), compared in the same way as DAT paths.

### Part C: Scanning, selecting, planning and writing

#### C1. Shared scan code

The scan code of the CLI moves to `frit.frontend._common.scan`, without `click` and `rich`. The code that loads DATs in
worker processes, and a loader for managed databases that has no user interface, move to `frit.frontend._common` as
well. The report tools of the MCP server then use this code instead of their own loop.

The two scans differ today. They are unified on the behavior of the CLI:

| Difference | CLI today | MCP today | After the move |
|---|---|---|---|
| Order of the scan | breadth first | depth first | breadth first |
| A file fails to load | tries the next format that matched | records an error | tries the next format |
| Fallback formats | considered before the minimum match level is applied | considered after | before |
| Automatic patches | found and applied | never | found and applied, unless the new `autopatch` argument is false |
| Errors | counted, with the text in the log | returned as a list | the scan returns the list; the CLI counts and logs it |
| Loading | directly | through the MCP server's cache of loaded ROMs | directly |
| Playlists | followed | followed only by `ra_report` | followed |

Two things still differ between frontends, which pass in functions for them:

- **Tied formats:** a function that chooses a format. The CLI prompts, or counts an error if it cannot. The MCP server
  takes the format whose ID sorts first. `manage` first checks whether the choice matters (C2).
- **Progress and errors:** functions that show them.

The CLI keeps its current results. The MCP report tools can return more ROMs, in another order, and match the patched
data of ROMs with patches beside them. Before the move, tests record the current output of each report command and tool,
so that every change is visible.

**Archives:** as today, an archive is one ROM if its files together form one, such as a zipped arcade set or a disc
image with its sheet. Otherwise each member is checked by itself, and archives inside it are opened as well. The final
fallback format is therefore tried for each member too, and never for a whole archive.

**The cache of loaded ROMs in MCP:** the MCP server keeps a few loaded ROMs, mainly for files that clients submit. Its
report tools put every ROM they scan through this cache, which pushes out the ROMs that clients are working with. This
is a bug, and the shared scan fixes it, because it loads ROMs directly. Other tools keep using the cache, also for local
files: a client that reads a large file inside a ROM in several ranges should not make FRIT load the ROM each time.

**Hashes:** `dat report` hashes every ROM again on each run, which is also a bug. After the fix, every command and tool
that uses the hashes of a local ROM takes them from the ROM information cache, and adds those it had to compute. This
covers the reports, the `dat`, `lr` and `ra` lookups, and `manage`. ROMs are still detected and loaded on each run, but
unchanged files are not read again for hashing.

- The cache gets the hashes of the views used for matching, such as tracks and patched data, beside those in ROM
  reports.
- Its existing rules decide when an entry is still valid. The cache expects that a file gets a new modification time,
  inode or size when it is changed. A change that keeps all three is not noticed, and the old hashes are used. The
  documentation states this clearly.
- Worker processes read and write entries in batches, because each access locks the whole cache.
- The limit of the cache (10,000 ROMs by default) and the way it removes entries do not change. The entries used longest
  ago are removed first, so a repeated scan of more files than the limit finds almost nothing in the cache. Such a scan
  logs a warning that names `cache.rom-info.disk-entries`, and the documentation recommends raising it for large
  collections. The size of the cache is a separate issue that does not depend on `manage`.
- Whether a hash that a container records can be used without reading the data is decided by the existing rule for ROM
  hashes. Control over this is separate work (see Non-Goals).
- `cache.rom-info.disk-entries: 0` still turns the cache off. `rom verify` never uses it.

#### C2. Selection

Both selections return the same thing: an ordered list of selected games, and a count of skipped files by reason. A
selected game has a group (the DAT or platform), a name, and a list of files. Each file has a name, a size and one or
more sources, and with DATs the hashes that matched.

**With DATs**, the scan matches each ROM in the worker processes, and `GameAssembler` builds the games.

If several formats fit a file equally well, the scan loads the file in each of them and compares the match records that
`manage` accepts. If all are the same, the choice does not matter: the format whose ID sorts first is used, and nobody
is asked. The function for tied formats is used only if the records differ, if the formats claim different files, or if
`--convert` names one of the formats. Without a DAT, it is always used, because the format decides the platform.

**Without a DAT**, each recognized ROM is one game. The scan does not hash the files, because nothing is compared with
them:

- Its group is its platform. Files FRIT recognizes only by structure, and unrecognized files when `--raw-fallback` is
  given, go under `Unknown`.
- Its name is the name of its primary file without the extension. For a split image, this is the first part, whichever
  part FRIT was given.
- Its files are its primary file and its secondary files, with their source names. If patches apply, the patched data is
  written, also under the source name.
- Filters that work on names are applied to an entry built from that name. `--filter-category-regex`, `--no-device` and
  `--only-device` need data from a DAT, so giving one with no DAT is a usage error.

Playlists, such as M3U files, are skipped. With a DAT, they are matched like any other file, because some DATs list
them.

#### C3. Choosing a source

When several sources hold the same data, the plan takes the first that applies:

1. with `--container`, a container that can be copied directly (E2);
2. files that match every item of the game directly, before a disc image, or a sheet that does not match (B3);
3. files on disk, before members of a container;
4. the lowest path, compared by components.

#### C4. Output paths

One function builds every output path, relative to the target:

```text
[<DAT or platform name>/] [<game>/] <file>
```

| Output | File name | Game folder |
|---|---|---|
| file that is one DAT item | item name | if the game has more than one output file |
| disc image or other compressed ROM file in one file, copied whole | game name + extension of the source | no |
| disc image in several files, copied whole | see below | if the game has more than one output file |
| MAME disk | item name + `.chd` | always, also with `--dir-game-subdir never` |
| file without a DAT | source name | if the ROM has more than one file |

The files of a disc image in several files can depend on each other's names:

- If the files are found only by the name they share, that part of the name is replaced with the game name in all of
  them. This applies to split WBFS and CCI images (`Game.wbfs`, `Game.wbf1`; `Game.1.cci`, `Game.2.cci`) and to CCD
  images.
- Otherwise a file can be named inside another one, or must have a fixed name. The files keep their source names, except
  for a `.cue` or `.gdi` sheet, which gets the game name. A sheet names the other files, but nothing names the sheet.

The second rule also applies to a sheet that does not match, with its separate files (B3). Their names can then differ
from those in the DAT, because `manage` does not change what a sheet contains.

The function then makes the path safe:

1. A `/` in an item or game name separates folders. In a DAT or platform name it becomes `-`.
2. A path that is absolute, or has a `..` part or a drive letter, is refused. The game is skipped with a warning.
3. Characters the target cannot store become `_`. At the start of a run, `manage` creates the target if it does not
   exist, and tests this by creating files in a temporary directory in it, which it then removes, so an exFAT card on
   Linux is handled as well as Windows. On Windows, reserved device names get a `_`, and trailing dots and spaces are
   removed.

With `--portable-names`, which is off by default, the third step replaces every character that is unsafe on any platform
FRIT supports, and applies the rules for Windows device names, dots and spaces everywhere. No test of the target is then
needed, and a collection has the same names on every filesystem. Without the option, names can differ between targets,
but stay as close to the DAT as each target allows.

#### C5. Clashes

Paths are compared after these changes, ignoring case and with Unicode normalized. A file with the same path as a folder
is also a clash.

- **Same data:** the file is written once. This is not a clash. Sizes are compared first. Files of the same size are
  hashed, unless the hashes that matched already decide it.
- **Different data within one game:** the game is skipped.
- **Different data in two games:** the first game is kept, and the other is skipped as a whole, so that no game is
  written in part.

#### C6. Writing

Outputs are written one at a time, in the order of the plan. Writing has two separate steps, building a temporary file
and publishing it. In the MCP server, files are built in worker processes. A later version can also build several
outputs at once, and still publish them in order. Each file is written to a temporary file beside its final path, and is
renamed to its final name as soon as that file is finished. Files are renamed individually: `manage` does not wait for
the rest of the game, or for the end of the run. A file under its final name is therefore always complete, but an
interrupted run can leave a game with only some of its files.

- **Source check:** the fingerprint of the source (`path_fingerprint()`, which includes its size, modification time and
  inode) must be the same as during the scan, before and after the copy. If it is not, this is an error, and the file is
  not renamed to its final name. The copied data is not hashed. As with the hash cache, a source that is changed without
  a new modification time, inode or size is not noticed, and the documentation says so.
- **Overlap:** before the scan, the source and target are resolved. The command stops if they are the same or one
  contains the other. The scan also never enters the target through a symbolic link.
- **Existing files:** `--overwrite` decides, as described in the table below. An existing directory or symbolic link at
  an output path is an error, and is never replaced.
- **Free space:** before each file is written, its length is compared with the free space on the target. If the space is
  not enough, the run stops as for a full disk, and nothing is written for that file. The check is skipped if the length
  cannot be known in advance, as for containers and converted files, and for a reflink, which needs no new space.
  `--no-space-check` turns it off, for filesystems that report their free space wrongly.
- **Errors:** a full disk stops the run, and the temporary file is deleted. This includes a write that fails after the
  check passed. Clashes and unsafe names are found before anything is written, except for the additional files of a
  conversion (E3). After any other error, the remaining files of that game are skipped, and the run continues with the
  next game. Files of the game that already have their final names are kept, because `manage` never deletes output. The
  one exception is a conversion that writes several files (E3).

| `--overwrite` | Existing loose file | Existing container | Existing converted file |
|---|---|---|---|
| `never` (default) | kept, without being read | the same | the same |
| `always` | replaced | replaced | replaced |
| `mismatch` | replaced if its size or hashes differ from the data to write | built first, and replaced if the two differ | converted first, and replaced if the two differ |
| `invalid` (from the containers PR) | same as `mismatch` | replaced if it cannot be read, or no longer holds the files of the game | replaced only if FRIT cannot read it in the target format |

A converted file usually does not match the DAT, so `invalid` cannot tell whether a readable one was made from the right
data. `mismatch` can. If a conversion writes several files, they are handled together: `never` skips the ROM if any of
them exists, and the other modes replace all of them if one has to be replaced.

If a run is interrupted, running the same command again completes it, because files that exist are skipped. A run that
is killed can leave a temporary file or directory in the target. `manage` does not remove it later, and the
documentation says how to recognize it.

#### C7. Publishing files

`new_output()` and `publish_new_output()` in `frit.core.util` get two changes:

- **Filesystems without hard links:** if a hard link is not supported, the finished file is renamed with a system call
  that never replaces a file: `renameat2` with `RENAME_NOREPLACE` on Linux, and `renameatx_np` with `RENAME_EXCL` on
  macOS. Windows already renames in this way. Only if the system or filesystem does not support that call do they check
  that the name is free, and then rename. In that last case, another program that creates the same file at that moment
  could have it replaced.
- **Replacement:** a `replace` argument publishes with `replace_file()`, which is atomic.

The first change applies to every FRIT command that writes files, not only `manage`. ROM converters and containers call
these functions themselves, so `manage` could not work on such filesystems otherwise. Filesystems with hard links, or
with a rename that never replaces, keep the current guarantee. The documentation of the limit in
`doc/user/cli/README.md` is updated.

### Part D: Commands and tools

#### D1. DAT arguments

| Value | `manage --dat` | `DATPATH` of `dat match` and `dat report` | `DATPATH` of `dat cache` |
|---|---|---|---|
| a path | that DAT file or directory | the same | the same |
| `default` | the DATs at the configured `dats` path | the same | the same |
| `db:ID` | the managed database with that ID, such as `db:nointro` | the same | accepted, but does nothing |
| `db:all` | every managed database that is available | the same | accepted, but does nothing |
| `none` | format detection | not accepted | not accepted |

- `--dat` can be given more than once, and the order counts. Paths, `default` and databases can be combined. `none` must
  be the only value.
- `db:all` stands for the databases that have a loaded plugin and have been fetched, in order of their IDs. Others are
  left out and named in the log. If none are available, the run stops. `all` is reserved, so no database plugin can use
  it as its ID.
- `db:ID` with an unknown ID, or for a database that has not been fetched, stops the run.
- The `--default-dats` option of `dat report` is removed. `frit dat report default DIRECTORY REPORTFILE` does the same.
  As today, the configured DATs are also used if DIRECTORY is the only argument.
- The arguments of `dat report` keep their forms: `DIRECTORY`; `DATPATH DIRECTORY [REPORTFILE]`; and `DIRECTORY
  [REPORTFILE]` with `--db`. Without `--db`, the first of two arguments is always `DATPATH`.
- In `dat match` and `dat report`, `db:ID` acts like `--db ID`, with the same limits on other options. The special
  values count only where the command already expects `DATPATH`, so `dat report default` still scans a directory named
  `default`.
- In `dat cache`, `db:ID` and `db:all` parse nothing. The command reports that nothing was added, and succeeds. An
  unknown ID is still an error, so that a typing mistake is noticed.
- Databases can overlap. A ROM is written to every entry it matches, so one that several databases list is written once
  for each. This is most likely with `db:all`, and the help and the documentation warn about it.
- A database that is named more than once, such as by `db:redump` and `db:all`, is used once, at its first position.
- In `manage`, `--db` takes IDs as it does in `dat report`, and means the same as giving `db:ID` for each. It cannot be
  used together with `--dat`, as with `DATPATH` and `--db` today.
- Files whose names look like one of these values can be given as `./default`, `./none` or `./db:name`, in every command
  that accepts them.
- Without `--dat` or `--db`, `manage` acts as `--dat default` if a `dats` path is configured, and as `--dat none` if
  not. The help and the documentation state this, and recommend giving `--dat` to get one particular behavior.
- A DAT that fails to load, a source with no DATs in it, and a configured path that is missing all stop the run before
  the scan.

#### D2. CLI

```text
frit manage [OPTIONS] SOURCE TARGET
```

The options are `--dat`, `--db`, `--match-hashes`, `--overwrite`, `--[no-]dir-dat-name`, `--[no-]raw-fallback`,
`--[no-]autopatch`, `--[no-]portable-names`, `--[no-]space-check`, the filters of `dat report`, and the options that
exclude ROM, patch, container and DAT formats.

The command prints a summary, in the output format the user selected:

- games written, and files written, replaced and already present;
- skipped files by reason;
- incomplete games;
- disks that matched by the SHA-1 in their header only;
- the clashes, each with both games and the path;
- ROMs that `--convert` names, but that were copied without conversion (E3);
- the errors, and the number of files that were not attempted because of an error in the same game or because the run
  stopped.

Clashes are also printed to standard error as they are found, whatever the log level is. Other skipped files are listed
in the log at `INFO`. Each file is counted once, under one of these reasons:

| Reason | Meaning |
|---|---|
| `unrecognized` | no format matched, and the fallback format was off |
| `unmatched` | the DATs do not list the data |
| `patched` | patches were applied, and the DATs do not list the patched data |
| `header` | only the data without its header is listed |
| `unsupported` | the format does not say how the data that matched was derived |
| `incomplete` | the file belongs only to games with missing files |
| `filtered` | the file belongs only to games left out by the filters |
| `duplicate` | another source with the same data was used |
| `clash` | the game was skipped because of a clash or an unsafe path |
| `playlist` | the file is a playlist, and there is no DAT |

| Outcome | Exit status |
|---|---|
| everything planned was written or already present, even if files were skipped | `SUCCESS` |
| some files could not be read or written | `PARTIAL_FAILURE` (15), which is new |
| the run stopped because the disk is full | `PARTIAL_FAILURE` |
| a DAT failed to load, or a source has no DATs | `BAD_DAT` |
| wrong options, or directories that overlap | `BAD_ARGUMENTS` |

#### D3. MCP

| Tool | Purpose |
|---|---|
| `manage` | starts a run. By default it returns a job ID at once. With `wait` set, it returns the summary when the run ends |
| `job_status` | reports the progress of a job, or its summary once it has ended |
| `job_cancel` | stops a job after the file being written |

All three need `mcp.local-files`. `manage` takes the same options as the CLI, with the same values for DATs. DAT data
sent with the call is not accepted. The rule in `packages/frit-frontend-mcp/AGENTS.md` that tools accept files as Base64
data gets an explicit exception for `manage`, because the tool cannot work without local file access.

- **One way to run:** both modes use the same job. With `wait`, the call also forwards the progress of the job to the
  client. If the client gives up, the job continues, and `job_status` can still find it.
- **Where it runs:** all three tools run in the server process, which knows the job, not in a worker process as other
  tools do. A thread of the server process drives the job, and sends the scanning and writing to the shared worker
  processes as separate tasks. The limit on worker processes still holds, and other calls can run between the tasks. The
  server already caches DATs in this way.
- **Cancelling:** during the scan, the job stops before its next task, and nothing has been written yet. During writing,
  it stops after the current file. `job_status` then returns the summary up to that point.
- **No worker processes:** if `concurrency.workers` is 0, the job does its work in the server process.
- **Configuration changes:** a job does not hold the configuration lock. If the configuration is reloaded, the job is
  cancelled after the file being written, and `job_status` gives the reload as the reason. New worker processes could
  have other plugins and options, so the job does not continue on them. Starting it again completes the work, because
  files that exist are skipped.
- **Limits:** one job runs at a time. Starting another returns an error with the ID of the running job. The result of
  the last job is kept until another job starts or the server stops. Stopping the server cancels the running job.

### Part E: Later additions

#### E1. Path options

The path options use igir's names and are combined in this order:

```text
[--dir-dat-mirror]/[--dir-dat-name]/[--dir-dat-description]/[--dir-mirror]/[--dir-letter]/[game folder]/<file>
```

| Option | Adds |
|---|---|
| `--dir-dat-mirror` | the folders of the DAT, relative to the directory given with `--dat`; nothing for a database |
| `--dir-dat-name`, on by default | the DAT or platform name |
| `--dir-dat-description` | the description of the DAT |
| `--dir-mirror` | the folders of the first source file, or of the primary file without a DAT, relative to the source |
| `--dir-letter`, with `--dir-letter-count` | the first letters of the name |
| `--dir-game-subdir never\|multiple\|always`, default `multiple` | the game folder |

igir's options that limit or group letter folders are left out. They make the folder of a game depend on all the other
games, so adding one ROM could move others, and the old copies would stay.

`--dir-dat-mirror` and `--dir-dat-description` are usage errors without a DAT. With `--dir-game-subdir never`, more
clashes are likely, and they are handled as in C5.

#### E2. Containers

`--container FORMAT` writes each game to one archive, named after the game. FORMAT is any archive format FRIT can write.
Formats that hold a single file, such as gzip, are not accepted, because a game can have several files.

- **Members** have the names of the loose files, in the order of the DAT. `WritableArchive` gets a method that creates
  an archive from named streams, because it can only be created from a path or another container today.

- **`--container-flag NAME=VALUE`** sets the creation flags that `frit container create` accepts. For example, `frit
  manage --container zip --container-flag type=torrentzip SOURCE TARGET` writes TorrentZip archives.

- **`--copy-containers none|always|valid`** controls when an existing container is copied directly instead of being
  rebuilt. The default is `valid`.

  | Mode | Existing containers are copied directly |
  |---|---|
  | `none` | never |
  | `always` | whenever they are in the container format FORMAT |
  | `valid` | only if they are also valid examples of the output that was requested, including its creation flags |

  - In every mode, a container is copied directly only if it holds exactly the files of the game, under the right names,
    and no patches apply to them. Otherwise it is rebuilt.
  - `valid` matters for TorrentZip and RVZSTD, which are both ZIP files with a fixed layout. If TorrentZip is requested,
    an ordinary ZIP archive is rebuilt with `valid` and copied with `always`. If an ordinary ZIP archive is requested,
    any ZIP archive is valid, and so is any archive in a format with no such variants.
  - The check is the one FRIT uses to identify these archives today, and `WritableArchive` gets a public method for it.
    It covers the end record and the checksum of the central directory, but not how the members were compressed.
  - A container that can be copied directly is preferred as a source (C3).

- **`--container-exclude GLOB`** and **`--container-exclude-regex REGEX`** are compared with the name of each file. If
  any file of a game matches, the whole game is written as loose files.

- **MAME disks** are always written beside the archive, as `<game>/<disk>.chd`, because MAME looks for them as loose
  files. Excluding `*.chd` is not enough, because it would write all files of the game loose. Other disc images go into
  the container like any file, unless they are excluded, for example with `--container-exclude '*.chd'`.

#### E3. Conversion

`--convert SOURCE=TARGET` converts ROMs of the format SOURCE to the format TARGET, both given as IDs. It can be
repeated, with one target for each source. A conversion FRIT does not support is a usage error, found before the scan.

- A ROM is converted for each game that uses all of its files, and the result replaces them. If a game uses only some of
  the files, they are copied without conversion, and the summary counts the ROM.
- The result is named after the game if it is the only output, and otherwise after the item. It gets the shortest
  extension of the target format.
- The converter writes to a temporary directory in the target. Every file it writes there is published, the primary file
  last, because some formats have several files. If publishing one of them fails, those already published for this ROM
  are deleted again, so that no incomplete set is left. A file that replaced an existing one is not deleted.
- Conversion comes before containers, so a converted ROM can be put in an archive.
- The result usually does not match the DAT any more. This is documented.

#### E4. Reflinks

`--reflink auto|always|never` controls copies that share storage with the source until one of them changes. It applies
to outputs that are one unchanged file on disk, including containers copied directly.

- `auto`, the default, tries a reflink and falls back to a normal copy. `always` reports an error instead.
- Linux uses the `FICLONE` call and macOS uses `clonefile`. On Windows, recent versions share storage in the system's
  own file copy function where the filesystem supports it, but FRIT cannot tell whether that happened. `always` is
  therefore not available there.
- The source check is the same as for a normal copy (C6). `manage` hashes neither.

## Alternatives Considered

The behavior of other ROM managers was compared as a reference: igir 5.8.1, RomVault and oxyromon from their source
code, and clrmame from its manual. None of them was run, and none is a specification for `manage`.

### Alternative A: Match one ROM at a time

- **Description:** Each ROM that matches is written at once, as `dat match` and `dat report` handle ROMs today.
- **Pros:** No assembly step, and output starts before the scan ends.
- **Cons:** A game spread over several source files never matches completely. This leaves out MAME games with a CHD,
  clones in split sets, and some loose games with several files.
- **Reason for Rejection:** Rejected by author. Collections contain many such games.

### Alternative B: Always use format detection when no DAT is named

- **Description:** `manage` uses DATs only when `--dat` or `--db` is given.
- **Pros:** The same command does the same thing on every system, whatever is configured.
- **Cons:** It differs from `dat match` and `dat report`, which use the configured DATs.
- **Reason for Rejection:** Rejected by author. Configured DATs are used if there are any, and `--dat none` asks for
  detection. The help and documentation cover the difference between systems.

### Alternative C: Put all new code in one layer

- **Description:** Assembly, planning and writing all go in `frit.frontend._common`, or all become public in
  `frit.core`.
- **Pros:** The first keeps the public interface unchanged. The second lets module users organize collections too.
- **Cons:** With the first, module users cannot match whole games. With the second, every later PR has to keep the
  planning and writing interfaces stable while they are still growing.
- **Reason for Rejection:** Rejected by author. Assembly is public in `frit.core.dat`, and the rest is private.

### Alternative D: One way of running the MCP tool

- **Description:** `manage` only blocks until the run ends, as `dat_report` does, or only starts a background job.
- **Pros:** Less code, and one behavior to document.
- **Cons:** A blocking call can outlast the client's time limit. A background job needs the client to ask for the
  result.
- **Reason for Rejection:** Rejected by author. Both are offered, with the background job as the default.

### Alternative E: Never prompt for tied formats

- **Description:** When several formats fit a file equally well, `manage` tries each against the DAT, or skips the file.
- **Pros:** The CLI and the MCP tool give the same result, and a run never waits for input.
- **Cons:** It differs from the other CLI commands. Without a DAT, a fixed choice can put a ROM under the wrong
  platform.
- **Reason for Rejection:** Rejected by author. The CLI asks, as it does today, but only if the choice can change the
  result (C2).

### Alternative F: Match headered ROMs against headerless entries

- **Description:** A ROM with a copier or emulator header matches an entry that lists only the data without it. igir
  strips the header when writing. RomVault and oxyromon keep it.
- **Pros:** More ROMs are organized.
- **Cons:** Stripping makes NES ROMs unusable in most emulators. Keeping the header writes a file whose hashes differ
  from the DAT.
- **Reason for Rejection:** Rejected by author. Such ROMs are skipped and counted, as in clrmame.

### Alternative G: Stricter rules for disc images

- **Description:** Disc images never match entries that list tracks, as in clrmame and RomVault. Or they match, but a
  missing `.cue` is accepted only when the image is copied unchanged, as in igir.
- **Pros:** Every file the DAT lists is accounted for.
- **Cons:** With the first, no CHD can be organized against a Redump DAT. The second skips the game when it is
  converted.
- **Reason for Rejection:** Rejected by author. Images match by their tracks, and their sheets are not checked, as in
  oxyromon.

### Alternative H: Other handling of path clashes

- **Description:** The later file replaces the earlier one, as in clrmame and oxyromon, or gets a number added to its
  name, as in RomVault.
- **Pros:** Replacing needs no comparison between games. Numbering keeps every file.
- **Cons:** Replacing loses output that was just written. Numbered names do not match the DAT.
- **Reason for Rejection:** Rejected by author. The first game is kept and the other is skipped with a warning, as in
  igir.

### Alternative I: One container per ROM

- **Description:** Each ROM file goes in its own archive, as the original request said.
- **Pros:** An archive never has to combine several sources.
- **Cons:** A game with several files is split over several archives.
- **Reason for Rejection:** Rejected by author. This was an oversight in the original request.

### Alternative J: Moving, linking and a preview in the first version

- **Description:** `manage` can also move, hard link or symbolically link ROMs, and can show what it would do.
- **Pros:** Moving and linking need no extra disk space. A preview shows a wrong option before anything is written.
- **Cons:** Moving needs rules for when a source may be deleted. Links cannot be combined with conversion or containers.
  A useful preview needs more than a basic dry run.
- **Reason for Rejection:** Rejected by author. The first version only copies, and by default replaces nothing.

### Alternative K: Fewer pull requests

- **Description:** One PR adds selection and copying together, and containers follow. The rest is added on demand.
- **Pros:** A usable command exists sooner, and no PR adds an interface that nothing uses yet.
- **Cons:** The PR that adds selection, assembly, planning, writing, the CLI and the MCP tools is large and hard to
  review.
- **Reason for Rejection:** Rejected by author. The requested scope includes the later parts, and each needs its own PR.

### Smaller choices

| Alternative | Reason for rejection |
|---|---|
| Add the final fallback format last | Rejected by author: files that a DAT lists would be skipped until then. |
| Always, or never, use a folder for loose games (RomVault and clrmame; oxyromon) | Rejected by author: igir's rule was preferred. `--dir-game-subdir` offers the others. |
| Write a ROM to only one of the entries it matches (oxyromon) | Rejected by author: other sets would stay incomplete. |
| A report file with one row per ROM | Rejected by author: the summary has the counts and clashes, and the log has the rest. |
| A record of what each run wrote | Rejected by author: a rerun works from the files that exist, so a record is not needed. |
| Letter folders with a limit or groups (igir) | Rejected by author: the folder of a game would depend on the other games. Only `--dir-letter` and `--dir-letter-count` are added. |
| Replace characters that are unsafe on any platform by default | Rejected by author: it is an option, `--portable-names`. |
| Let an MCP job continue after the configuration is reloaded | Rejected by author: the job is cancelled, and a rerun completes the work. |
| A special flag for the final fallback format | Rejected by author: its priority decides. |
| Hash the data again while copying | Rejected by author: the fingerprint of the source is checked, as the hash cache does. Hashing would also be needed in the scan without a DAT. |
| Skip compressed 3DS files, as files with a header | Rejected by author: their data is only compressed. The design keeps this possible (A2). |
| A list of unexpected files in the target | Rejected by author: this is close to cleaning the target, which is a non-goal. |

## Detailed Implementation Plan

### How to read this plan

Each PR below is one branch from `main`, opened after the PRs it depends on have been merged. The title of each PR is
its Conventional Commit subject. Paths are relative to the root of the repository.

| PR | Subject | Depends on |
|---|---|---|
| 1 | Match only the patched data | none |
| 2 | Say how derived views were made | 1 |
| 3 | Match MAME disks | 2 |
| 4 | Share the scan code | none |
| 5 | Select the matching hashes | 4 |
| 6 | Take hashes from the ROM information cache | 3, 5 |
| 7 | Accept `default` and `db:` as DAT arguments | 4 |
| 8 | Add the fallback format | 4, 6 |
| 9 | Select and assemble games | 2, 3, 6, 7, 8 |
| 10 | Publish files without hard links | none |
| 11 | Add `frit manage` | 9, 10 |
| 12 | Add the MCP tools | 11 |
| 13 | Add the path options | 12 |
| 14 | Write containers | 13 |
| 15 | Convert ROMs | 14 |
| 16 | Use reflinks | 14 |

Rules that apply to every PR:

- Documentation and tests are part of the PR that changes the behavior, as `AGENTS.md` requires.
- New Python files use the `GPL-3.0-or-later` header. Files under `doc/` are already covered by `REUSE.toml`.
- From PR 13 on, each PR adds its options to the CLI, the MCP tool and their documentation together, so the two never
  differ.
- Test data is synthetic. No test needs the network, real ROMs or real DATs.
- New data classes are frozen, keyword-only and use slots, as elsewhere in FRIT. Everything sent between processes can
  be pickled.

### PR 1: `fix(rom): match only the patched data of patched ROMs`

#### 1. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Proposed Changes**: `FlatROM.match_views` returns the view of `raw` if no patches are applied, and otherwise only
  the view of `patched`. `HeaderROM` keeps adding its `data` view, which is already patched.
- **Why**: A1. `FlatROM` is the only class that applies patches. The formats that extend it with their own `match_views`
  (`gx4000.py` and `gameboy.py`) call `super()` and add patched data, so they need no change beyond a check in review.

#### 2. `packages/frit-core/frit/core/rom/base.py` (Modify)

- **Proposed Changes**: In the default `match_views`, a `patched` part with another data source than `raw` takes the
  place of the `raw` and `fileNN` parts. The `data` part is always kept. The docstrings of `match_views` and
  `ROMViewRole` are updated. `_hash_components` does not change.
- **Why**: Plugins can have such a part. No format of FRIT outside `FlatROM` does, so their results do not change. RVZ,
  GCZ and similar images match only through `data`, and arcade sets take the hashes of their files from `match_views`.

#### 3. Other formats with their own views (Check only)

- **Files**: `packages/frit-core/frit/core/formats/arcade/arcade.py`,
  `packages/frit-core/frit/core/formats/atari/a7800.py`, `packages/frit-core/frit/core/formats/nintendo/snes.py` and
  `packages/frit-core/frit/core/rom/optical/base.py`.
- **Proposed Changes**: None expected. None of these classes applies patches. Change them only if a test shows
  otherwise.
- **Why**: They override `match_views`, so the author of the PR needs to rule them out.

#### 4. Tests (Modify)

- `tests/core/rom/test_flat.py`: `test_match_views_patched` expects only the patched view. Add a patched ROM with a
  copier header.
- `tests/core/rom/test_base.py`: the default implementation with and without a patched part, and with a `data` part.
- The existing tests of Wii, GameCube, 3DS, arcade, Atari 7800 and SNES formats must pass without changes.
- `tests/core/dat/test_base.py`: `test_match_derived` expects only the patched entry.
- `tests/frontend/cli/dat/test_match.py`, `tests/frontend/cli/dat/test_report.py` and
  `tests/frontend/mcp/tools/test_report.py`: with a DAT that lists both versions, only the patched entry is reported. If
  only the unpatched version is listed, there is no match.

#### 5. `doc/user/cli/README.md`, `doc/user/mcp/README.md` and `doc/DEVELOPERS.md` (Modify)

- **Proposed Changes**: State that a patched ROM matches by its patched data only.
- **Why**: Results of existing commands change, so users need to be able to find the rule.

### PR 2: `feat(rom): describe how match views were derived`

#### 1. `packages/frit-core/frit/core/rom/base.py` (Modify)

- **Proposed Changes**:
  - Add the `ViewDerivation` enumeration: `PATCHED`, `HEADER_REMOVED`, `EXTRACTED`, `DECOMPRESSED`.
  - Add `derivations: frozenset[ViewDerivation]`, empty by default, and `path: Path | None`, `None` by default, to
    `ROMView`.
  - Fill both in the default `match_views`. `path` is set only if the stream presents a whole file unchanged. The `data`
    part gets the value of a private class attribute, which is `EXTRACTED` unless a format changes it.
  - Add the property `files_share_name` to `ROM`, false by default. It is true if the files of the ROM are found only by
    the part of the name they share.
- **Why**: `manage` needs to accept some derived matches and refuse others (A2). The defaults keep third-party formats
  working.

#### 2. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Proposed Changes**: `FlatROM` sets `path` and `PATCHED`. `HeaderROM` sets `HEADER_REMOVED`, and also `PATCHED` if
  patches are applied.
- **Why**: Headered ROMs are the main case that `manage` refuses.

#### 3. `packages/frit-core/frit/core/rom/optical/base.py` (Modify)

- **Proposed Changes**: Views of tracks and images inside a disc image get `EXTRACTED`. Tracks stored as separate files
  get their own `path`. `files_share_name` is true for CCD images.
- **Why**: The assembly rules treat a track file and a track inside an image differently (B3).

#### 4. Formats with their own views (Modify)

| Path | Value |
|---|---|
| `packages/frit-core/frit/core/formats/arcade/arcade.py` | `path` of each file of the set |
| `packages/frit-core/frit/core/formats/atari/a7800.py` | `path` of each file, for dumps with a CDF descriptor |
| `packages/frit-core/frit/core/formats/amstrad/gx4000.py` | `HEADER_REMOVED`, for the cartridge data in a CPR file |
| `packages/frit-core/frit/core/formats/nintendo/gameboy.py` | `HEADER_REMOVED`, for data without the GBX footer |
| `packages/frit-core/frit/core/formats/nintendo/n3ds.py` | `DECOMPRESSED`, for the data of the ZCCI, ZCXI, Z3DSX and ZCIA formats |
| `packages/frit-core/frit/core/formats/nintendo/wii.py`, `packages/frit-core/frit/core/formats/microsoft/xbox.py` | `files_share_name`, for split WBFS and CCI images |
| `packages/frit-core/frit/core/formats/nintendo/snes.py` | `path` of each file, for BML game folders |

- **Why**: A derived view with no derivation is not accepted. The formats whose views are intact files need only `path`.
  Headered ROMs of the same platforms are covered by `HeaderROM` (item 2). The footer of a GBX file and the RIFF
  structure of a CPR file count as headers, because the user's file has data that the DAT does not list.

#### 5. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**: `SubjectView` exposes `derivations` and `path`, and its `info` lists the derivations.
- **Why**: Match results are the input of the assembly code.

#### 6. `doc/PLUGIN_DEVELOPMENT.md` and `doc/DEVELOPERS.md` (Modify)

- **Proposed Changes**: Describe both fields and `files_share_name`, and say that `manage` ignores derived views without
  a derivation.
- **Why**: Authors of format plugins must set them to have their formats organized.

#### 7. Tests (Modify)

- `tests/core/rom/test_base.py`, `tests/core/rom/test_flat.py`, `tests/core/rom/optical/test_base.py`,
  `tests/core/dat/test_match.py`, `tests/core/formats/amstrad/test_gx4000.py`, and the existing test modules of the
  other formats in the table: the values of both fields and of `files_share_name`.
- One test goes through every built-in format with test data, and fails if a `DERIVED` view has no derivation.

### PR 3: `feat(dat): match MAME disks by CHD header`

#### 1. `packages/frit-core/frit/core/rom/optical/chd/file.py` (Modify)

- **Proposed Changes**: Add a function that returns the overall SHA-1 from the header of a stream, or `None` if the
  stream does not start with a valid CHD header or the header has no overall SHA-1. It uses `read_header()`, and keeps
  the position of the stream.
- **Why**: Only the header may be read. Opening the CHD would fail for unsupported codecs and missing parents (A4).

#### 2. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**:
  - `SubjectView` gets `disk_sha1`, which is computed on first use, and only for `STORED` views.
  - `item_matches_view()` compares a `DISK` item with `disk_sha1` only, and never with the hashes of the file. It never
    compares other items with `disk_sha1`.
  - `entry_kind()` gives `DERIVED` for such a match.
- **Why**: The SHA-1 of a disk in a DAT describes the contents of the CHD, not the file.

#### 3. `packages/frit-core/frit/core/dat/base.py`, `packages/frit-core/frit/core/dat/formats/frit_cache.py` (Modify)

- **Proposed Changes**:
  - The index lookup also looks up `disk_sha1` in the SHA-1 index. It does so before the test that skips files whose
    size is not in the DAT, in `hash_keys()`, `_match_entries()` and `_can_match()`.
  - An index counts as `unsized` only if an item without a size is not a disk and records at least one hash.
  - The format version of the DAT cache is raised, because it stores `unsized`.
- **Why**: Entries are found through the index before items are compared. Both classes have their own lookup.

#### 4. Tests (Modify)

- `tests/core/dat/test_match.py`, `tests/core/dat/test_base.py`, `tests/core/dat/formats/test_frit_cache.py` and
  `tests/core/rom/optical/chd/test_file.py`: a match using the existing files `tests/data/chd-raw.chd` and
  `tests/data/chd-hard-disk.chd`; no match between a header SHA-1 and a normal item; a truncated header; a CHD that
  names a missing parent; a DAT with a disk, with which a file of another size is not hashed; a CHD whose own size is
  not in the DAT.

#### 5. Documentation (Modify)

- **Files**: `doc/user/cli/README.md`, `doc/user/mcp/README.md`, `doc/formats/dat/logiqx.md`,
  `doc/formats/dat/clrmamepro.md`, `doc/formats/dat/mame_listxml.md` and `doc/formats/dat/fdat.md`.
- **Proposed Changes**: Describe the match, that the data is not checked, and that `frit rom verify` can check it. The
  format pages are those of the formats that record disks.
- **Why**: A damaged CHD can match, which users would not expect.

### PR 4: `refactor(frontend)!: share the scan code between the CLI and MCP`

#### 1. Tests of the report commands (Modify)

- **Files**: `tests/frontend/cli/rom/test_report.py`, `tests/frontend/cli/dat/test_report.py`,
  `tests/frontend/cli/lr/test_commands.py`, `tests/frontend/cli/ra/test_report.py` and
  `tests/frontend/mcp/tools/test_report.py`.
- **Proposed Changes**: As the first commit of the PR, add tests that record the full output of each report command and
  tool for one directory. It holds loose ROMs, an archive with several ROMs, a CUE sheet with tracks, a playlist, a tied
  format, a file that fails to load, and an autopatched ROM.
- **Why**: They show that the CLI does not change, and make each change of the MCP tools visible. Later commits of the
  PR change the expected output of the MCP tools only as the table in C1 says.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/scan.py` (Create)

- **Proposed Changes**: Move from `_report.py`: `ScanOptions`, `ScanResult`, `ScanRequest`, `FormatChoiceRequired`,
  `ScanReport`, `best_formats()`, `load_rom()`, `scan_path()` and `run_scan()`. In addition:
  - `ScanReport` holds the path and text of each error, not only their number.
  - `run_scan()` takes a `choose_format` function and a `ScanObserver`, which has methods for the start, progress, an
    error and the end. The default observer does nothing.
  - ROMs are loaded directly, and never go through the MCP server's cache of loaded ROMs.
- **Why**: C1. The module must not import `click`, `rich` or `mcp`.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/dat_load.py` (Create)

- **Proposed Changes**: Two parts:
  - From `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py`: `_Sources`, `_load_collection()` and
    `_worker_collection()`, under public names.
  - A function that returns the collection of a managed database, parsing its files first if needed. It raises errors
    and reports progress and warnings through functions that the caller passes in.
- **Why**: `dat report`, the MCP report tools and `manage` need the same loaders. Managed databases are loaded by two
  copies of the same logic today, in `packages/frit-frontend-cli/frit/frontend/cli/_databases.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/_context.py`. Both become thin wrappers that keep their own
  messages.

#### 4. `packages/frit-frontend-cli/frit/frontend/cli/_report.py` (Modify)

- **Proposed Changes**: Keep `_ScanDisplay`, `_FormatChooser`, `_scan_progress`, `REPORT_FORMAT_OPTION`,
  `report_output()` and `write_report()`. The display becomes a `ScanObserver`, and the chooser becomes the
  `choose_format` function. A small `run_scan()` wrapper passes both to the shared function.
- **Why**: Prompts and progress bars belong to the CLI. The wrapper keeps the report commands short.

#### 5. Report commands and database loaders (Modify)

- **Files**: `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/rom/report.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/lr/report.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/ra/report.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/_databases.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/_context.py`.
- **Proposed Changes**: Import the moved names from the shared modules.
- **Why**: No aliases are left behind, because `_report` is private.

#### 6. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/report.py` and `packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py` (Modify)

- **Proposed Changes**: `scan_report()` calls the shared `run_scan()`. Its format chooser takes the ID that sorts first.
  Scanned ROMs no longer go through `ROMCache`. All report tools get an `autopatch` argument, true by default, and still
  return the list of errors. Worker code that only served the old loop is removed.
- **Why**: Goal 11.

#### 7. Tests and documentation (Create and Modify)

- `tests/frontend/_common/test_dat_load.py` (Create): loading in a worker, reuse between batches, order, a DAT that
  fails, and a database that was not fetched.
- `tests/frontend/_common/test_scan.py` (Create): the tests of `tests/frontend/cli/test__report.py` that cover moved
  code move here. Add tests for the observer and the MCP chooser.
- `tests/frontend/mcp/tools/test_report.py` (Modify): a scan does not change the contents of `ROMCache`.
- `tests/frontend/cli/test__report.py` (Modify): keeps the tests of prompts, progress and output.
- `doc/user/mcp/README.md` (Modify): the report tools find patches by themselves, and the changes in the table in C1.
  The description of the PR has a release note about them.

### PR 5: `feat(dat): select the hashes used for matching`

#### 1. `packages/frit-core/frit/core/dat/types.py` (Modify)

- **Proposed Changes**: Add `MATCH_HASHES`, the 15 hashes of the FDAT registry, strongest first. Among hashes of equal
  length, the order is SHA-3, BLAKE3, BLAKE2, SHA-2. XXH3 and CRC32 come last.
- **Why**: A3. The order only decides which index is searched first, so it cannot change results.

#### 2. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**:
  - `MatchSubject(rom, hashes=FILE_HASHES)` checks the names, and exposes the selection as `hashes`.
  - `SubjectView` computes the selected hashes in one pass, with the existing hashing code of `rom/hash.py`.
  - `item_matches_view()` compares the selected hashes that the item records, and needs at least one.
  - `weak` stays true for matches by CRC32 alone, and is also true for matches by XXH3 alone.
- **Why**: XXH3 is not a cryptographic hash, so a match by it alone deserves the same warning as CRC32.

#### 3. Databases with their own lookup (Modify)

- **Files**: `packages/frit-core/frit/core/dat/base.py`, `packages/frit-core/frit/core/dat/formats/frit_cache.py`,
  `packages/frit-core/frit/core/dat/formats/ra_json.py` and
  `packages/frit-core/frit/core/dat/retroachievements/database.py`.
- **Proposed Changes**: Lookups use `subject.hashes`. The RetroAchievements database creates a new `MatchSubject`, which
  must get the selection of the original.
- **Why**: Each has its own use of `FILE_HASHES`, or creates its own subject.

#### 4. `packages/frit-core/frit/core/dat/collection.py` (Modify)

- **Proposed Changes**: Add a method that returns the databases in which no item records any of the given hashes. It
  reads the match index, not the entries.
- **Why**: It supplies the message about DATs that cannot match.

#### 5. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Proposed Changes**: `parse_hash_selection()` and `apply_hash_selection()` accept the set of allowed names and the
  default. The existing error for a hash whose package is missing is kept.
- **Why**: `--match-hashes` has the syntax of `rom info --hashes`, but other names and another default.

#### 6. Commands (Modify)

- `packages/frit-frontend-cli/frit/frontend/cli/util.py`: a shared `--match-hashes` option.
- `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py` and
  `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py`: use it, and print the message. `dat report` passes the
  selection to its workers.
- `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/report.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py`: a `match_hashes` argument for `dat_match` and `dat_report`.
  The message becomes a `warnings` list in the result.
- **Why**: Goal 4. The `lr` and `ra` commands do not change.

#### 7. Tests (Modify)

- `tests/core/dat/test_match.py`, `tests/core/dat/test_types.py`, `tests/core/dat/test_base.py`,
  `tests/core/dat/test_collection.py`, `tests/core/dat/formats/test_frit_cache.py`, `tests/core/rom/test_hash.py`, the
  RetroAchievements database tests, the CLI tests of both commands, and `tests/frontend/mcp/tools/test_report.py`.
- Cases: `MATCH_HASHES` has the same hashes as the FDAT registry; every hash on its own; one selected hash that differs
  while another is equal; no selected hash recorded; the same results as before without a selection; results from the
  disk cache equal to those from the DAT.

#### 8. Documentation (Modify)

- `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the option, and that all recorded hashes must be equal.
- `doc/PLUGIN_DEVELOPMENT.md`: databases that implement `match_subject()` should read `subject.hashes`.
- `doc/designs/fdat.md`: the note that defers matching by the added hashes points to this design.

### PR 6: `fix(frontend): take the hashes of ROMs from the ROM information cache`

#### 1. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Proposed Changes**: `Hashes` can be given values that are already known, and can return the values computed so far.
  It also gets a method that returns selected hashes of a match view, and keeps them with the others. A view is
  identified by its part, name, role and size.
- **Why**: Code that reads `rom.hashes`, in FRIT and in plugins, then uses cached values without any change.

#### 2. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**: `SubjectView` gets its hashes through the new method of `Hashes`.
- **Why**: Views compute their own hashes today, which are lost with the view.

#### 3. `packages/frit-core/frit/core/rom/infocache.py` (Modify)

- **Proposed Changes**:
  - A new table for the hashes of views. An entry may have hashes without a report. The schema version becomes 2. If a
    cache has the old version, its tables are dropped and created again.
  - Methods that look up and store several entries while holding the lock once.
- **Why**: A scan does not need reports, and one lock per ROM would make worker processes wait for each other. The
  contents of the cache can be computed again, so converting old entries is not worth the code. An older version of FRIT
  treats the new cache as unusable, and works without it.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/rom_info.py` (Modify)

- **Proposed Changes**: A context manager that loads a ROM, gives it the cached hashes, and afterwards stores those that
  were computed. A second form does this for a batch. `rom_info()` uses the same key and code, so reports and scans
  share their hashes. The key has only what changes the loaded data: the format, the excluded formats, the patches, and
  whether patches are found automatically. Today the CLI and the MCP server each add their own name to it, which is
  dropped.
- **Why**: All frontends need the same behavior, including when the cache is turned off or cannot be read.

#### 5. Users of hashes (Modify)

- **Files**: `packages/frit-frontend-common/frit/frontend/_common/scan.py`;
  `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/rom/info.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/rom/report.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/lr/lookup.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/lr/report.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/ra/lookup.py` and
  `packages/frit-frontend-cli/frit/frontend/cli/ra/report.py`; `packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py`
  and `packages/frit-frontend-mcp/frit/frontend/mcp/tools/report.py`.
- **Proposed Changes**: Load local ROMs with the context manager. It takes the function that loads the ROM, so MCP tools
  other than the reports can still use `ROMCache`. Files submitted to the MCP server do not use the persistent cache, as
  today. A scan that finds more files than `cache.rom-info.disk-entries` logs a warning (C1).
- **Why**: Goal 12.

#### 6. Tests (Modify)

- `tests/core/rom/test_hash.py`, `tests/core/rom/test_infocache.py`, `tests/core/dat/test_match.py`,
  `tests/frontend/_common/test_rom_info.py`, and the tests of each command and tool above.
- Cases: a second run reads no ROM data for hashing; adding a hash to the selection computes only that hash; a changed
  file, patch or track; a new plugin version; a cache with the old schema; several processes; the cache turned off,
  damaged or read-only; the same results with and without the cache.

#### 7. Documentation (Modify)

- `doc/user/CONFIG.md`: what the cache now holds, how its limit relates to the size of a collection, and that a file
  must get a new modification time, inode or size when it is changed.
- `doc/user/cli/README.md` and `doc/user/mcp/README.md`: which commands and tools use it.
- `doc/DEVELOPERS.md`: the new methods.

### PR 7: `feat(cli)!: accept default and database IDs as DAT arguments`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/dat_source.py` (Create)

- **Proposed Changes**: A parser that turns one argument into a value of one of these kinds: path, `default`, one
  database, all databases, or `none`. The caller says whether `none` is accepted. A second function turns an ordered
  list of values into database IDs and paths, removes repeated databases, and applies the rules of D1 for `db:all`.
- **Why**: The loaders are in `dat_load.py`. Three commands and `manage` share these rules, and MCP `manage` needs them
  without `click`.

#### 2. `packages/frit-frontend-cli/frit/frontend/cli/dat/util.py` (Modify)

- **Proposed Changes**: A `click` parameter type that accepts the special values and otherwise acts like the existing
  `ArchivePath` type. `resolve_dat_path()` and `database_collections()` accept the parsed values.
- **Why**: Paths must keep their current checks and error messages.

#### 3. Commands that take `DATPATH` (Modify)

- **Files**: `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py` and
  `packages/frit-frontend-cli/frit/frontend/cli/dat/cache.py`.
- **Proposed Changes**: Use the new type for `DATPATH`. `dat report` decides which argument is `DATPATH` as it does
  today, before it looks at special values. `dat cache` checks the ID, reports that nothing was added, and succeeds.
  `dat report` loses its `--default-dats` option.
- **Why**: D1.

#### 4. `packages/frit-core/frit/core/dat/plugin.py` (Modify)

- **Proposed Changes**: Reject a database plugin with the ID `all`.
- **Why**: `db:all` would otherwise have two meanings.

#### 5. Tests (Create and Modify)

- `tests/frontend/_common/test_dat_source.py` (Create): parsing, order, repeated databases, `none` with other values,
  and no available database.
- `tests/frontend/cli/dat/test_match.py`, `tests/frontend/cli/dat/test_report.py`,
  `tests/frontend/cli/dat/test_cache.py`, `tests/frontend/cli/dat/test_util.py` and `tests/core/dat/test_plugin.py`
  (Modify). Cases include `dat report default DIRECTORY`, `dat report default` scanning a directory of that name,
  `./default`, and an unknown ID in all three commands.

#### 6. Documentation (Modify)

- `doc/user/cli/README.md`: the values, the replacement for `--default-dats`, the `./` form, and the warning about
  databases that overlap.
- `doc/PLUGIN_DEVELOPMENT.md` and `doc/databases/README.md`: `all` is reserved.

### PR 8: `feat(rom): add a fallback format for unrecognized files`

#### 1. `packages/frit-core/frit/core/types/format.py` (Modify)

- **Proposed Changes**:
  - Add `PRIORITY_LAST_RESORT`, with the value 2000.
  - `detect_format()` gets a third group after the primary and fallback formats: those with a registered priority of
    `PRIORITY_LAST_RESORT` or higher. It is left out unless the new `last_resort` argument is true or the caller lists
    the format by name.
  - The group is checked only if no other format gave a match. It is not checked if another format returned
    `UNDETECTABLE`.
- **Why**: A5. `UNDETECTABLE` means that the file is an archive with several candidates, for which `rom info` has a
  specific error. The fallback must not hide it.

#### 2. `packages/frit-core/frit/core/formats/fallback/raw.py` (Create)

- **Proposed Changes**: `UnknownRaw`, a `FlatROM` with the ID `unknown-raw`, the name `Unrecognized file`, no
  extensions, the platform `Unknown`, no RetroAchievements or libretro support, softpatching, the fallback flag, and the
  priority `PRIORITY_LAST_RESORT`. It matches every regular file, including an empty one, as `POSSIBLE_MATCH`.
- **Why**: The format itself. Empty files occur in some DATs and have valid hashes.

#### 3. `packages/frit-core/frit/core/formats/__init__.py` (Modify)

- **Proposed Changes**: Add `('fallback', 'raw')` to the list of built-in format modules.
- **Why**: Each module is provided by its own plugin, here `fallback_raw`.

#### 4. `packages/frit-core/frit/core/formats/AGENTS.md` (Modify)

- **Proposed Changes**: Add the tier for `PRIORITY_LAST_RESORT` before tier 1, and say that only `unknown-raw` may use
  it.
- **Why**: The priority rules list every tier.

#### 5. `packages/frit-config/frit/config/model.py` (Modify)

- **Proposed Changes**: Add `raw-fallback`, a boolean that is true by default, at the top level.
- **Why**: The CLI and MCP server share it.

#### 6. `packages/frit-frontend-common/frit/frontend/_common/scan.py` (Modify)

- **Proposed Changes**: `ScanOptions.last_resort`. If set, it is passed to detection, and the fallback format is also
  used when a file cannot be loaded in any format it matched. The failure is then logged at `INFO`.
- **Why**: A5.

#### 7. `packages/frit-frontend-common/frit/frontend/_common/rom_info.py` (Modify)

- **Proposed Changes**: Add the setting to the cache key.
- **Why**: The same file gives different results with and without the fallback.

#### 8. Commands (Modify)

- `packages/frit-frontend-cli/frit/frontend/cli/util.py`: a `--raw-fallback/--no-raw-fallback` option that takes its
  default from the configuration, modelled on `autopatch_option()`.
- `packages/frit-frontend-cli/frit/frontend/cli/rom/util.py`: `get_rom()` gets a `last_resort` argument, off by default.
- `packages/frit-frontend-cli/frit/frontend/cli/rom/info.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py` and
  `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py`: use both.
- `packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/report.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py`: a `raw_fallback` argument for `rom_info`, `dat_match` and
  `dat_report`.
- **Why**: No other command changes, because the argument is off by default.

#### 9. Tests (Create and Modify)

- `tests/core/formats/fallback/test_raw.py` (Create): matching, hashes, patches and an empty file.
- `tests/core/types/test_format.py`, `tests/core/test_builtin_formats.py`, `tests/data/builtin-formats.json`,
  `tests/frontend/_common/test_scan.py`, `tests/frontend/_common/test_rom_info.py`, `tests/config/test_model.py`, and
  the CLI and MCP tests of the affected commands (Modify).
- Cases: the format never appears without the argument; every other format is preferred; an archive with several
  candidates keeps its error; the option overrides the configuration in both directions; a changed priority in the
  configuration moves the format to another tier.

#### 10. Documentation (Modify)

- `doc/user/CONFIG.md`: the new option, and the new tier in the table of format priorities.
- `doc/user/PLUGINS.md`: the `fallback_raw` plugin.
- `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the option, and the change to the exit status of `rom info`.
- `doc/formats/rom/fallback.md` and `doc/formats/README.md`: the format.
- `doc/PLUGIN_DEVELOPMENT.md`: the tier, and that plugins should not use it.
- The description of the PR has a release note about the exit status.

### PR 9: `feat(dat): assemble games from several sources`

#### 1. `packages/frit-core/frit/core/dat/assembly.py` (Create)

- **Proposed Changes**: The public assembly API (Part B). It does no file access.

  ```text
  MatchRecord:    source (any value), database, entry, item   positions in the collection
                  part, path, role, derivations, matched      from the view and the match
                  disk                                        matched by the SHA-1 in a CHD header
                  size, image                                 image: the view is inside a disc image or compressed file
                  unreproducible                              extensions of the files the ROM cannot reproduce
                  sheet                                       a sheet with separate files that did not match its item

  match_records(matches, source) -> tuple of MatchRecord

  GameAssembler(collection, accepted derivations)
      add(records)
      games()     -> AssembledGame values, in the order of B4
      unused()    -> for each source: the reasons why it was not used, and the entries it matched

  AssembledGame:  database, entry, required items
                  items:  for each item, the records that supply it
                  images: the sources that supply every required item by themselves
  ```

- **Why**: Module users get whole-game matching, and `manage` needs it. The order in which records are added must not
  change the result, because worker processes finish in any order.

#### 2. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**: Move the list of required items out of `entry_kind()` into a public function,
  `required_items()`.
- **Why**: Both must agree on when an entry is complete (B2).

#### 3. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Create)

- **Proposed Changes**:
  - `SourceRef`: how to read the data of one file again. It holds the path, its fingerprint, the format ID, the patches,
    and the ROM part, which is `None` for an unchanged file.
  - `SelectedFile`: name, size, the possible sources, and the hashes that matched, which are empty without a DAT.
    `SelectedGame`: group, name, kind (DAT game, disc image or detected ROM), and files.
  - `SelectionResult`: the ordered games, the skipped files by reason, the incomplete games, and the errors.
  - The set of derivations that `manage` accepts, which is passed to `GameAssembler` (A2).
  - `select_with_dats()` and `select_by_detection()`, which both call `run_scan()` and return a `SelectionResult`.
  - The function that chooses between sources (C3).
- **Why**: C2. Later steps read only `SelectionResult`, so they do not depend on where it came from.
- **Details to follow**:
  - For tied formats with DATs, the worker loads the file in each format and returns the records of all of them if they
    differ (C2). The main process then calls the function for tied formats.
  - Worker processes load the DATs with `dat_load.py`, as in `dat report`, and return records only. The main process
    sends them the fingerprints of the DAT files. A worker that finds a different file stops the run, because positions
    in the DAT would no longer agree.
  - A file can have several reasons for being skipped. The first in this order counts: `clash`, `duplicate`, `filtered`,
    `incomplete`, `header`, `unsupported`, `patched`, `unmatched`, `playlist`, `unrecognized`. A file that is used for
    any game is not counted as skipped.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/dat_filter.py` (Modify)

- **Proposed Changes**: Add a function that names the given filters that need data from a DAT.
- **Why**: These are usage errors without a DAT, on the CLI and in MCP.

#### 5. Tests (Create and Modify)

- `tests/core/dat/test_assembly.py` (Create): games from several sources; every order of adding records; `nodump` items
  and samples; entries with no required items; images with extra tracks, a missing track, and a missing `.cue`; separate
  tracks with a sheet that matches, one that does not, and none; a clone and its parent; a stored view, a disk and a
  derived view, each without a derivation; an image that must not supply a single track; refused derivations; a
  compressed ROM file, with `DECOMPRESSED` accepted and refused.
- `tests/core/dat/test_match.py` (Modify): `required_items()`.
- `tests/frontend/_common/test_selection.py` (Create): each reason for skipping; the choice of source; split images
  named after their first part; games ordered by primary file; playlists with and without a DAT; filters without a DAT;
  tied formats with equal records, with different records, and without a DAT; a DAT that changes during the scan; equal
  results with no worker process and with several; no file read for hashing without a DAT; an archive with an
  unrecognized member; a sheet that matches preferred to one that does not.
- `tests/frontend/_common/test_dat_filter.py` (Modify): the new function.

#### 6. `doc/DEVELOPERS.md` (Modify)

- **Proposed Changes**: Add `frit.core.dat.assembly` to the list of modules, with a short example.
- **Why**: It is public API.

### PR 10: `feat(util): publish output files without hard links`

#### 1. `packages/frit-core/frit/core/util.py` (Modify)

- **Proposed Changes**:
  - Add a private function that renames a file but never replaces one. It uses `ctypes` to call `renameat2` with
    `RENAME_NOREPLACE` on Linux, and `renameatx_np` with `RENAME_EXCL` on macOS. Windows keeps its own rename. The
    function raises `FileExistsError` if the name is taken, and a separate error if the C library, the system or the
    filesystem does not support the call.
  - `publish_new_output()`: where hard links are not supported, call this function. Only if it is not supported either,
    check with `lstat` that the name is free, then rename. A name that is taken is always an error, and never leads to
    the next method.
  - `new_output(replace=False)` and `publish_new_output(replace=False)`: if true, skip the check for an existing file,
    and publish with `replace_file()`. An existing directory or symbolic link is still an error. `replace` cannot be
    combined with `dir_fd`, because only archive extraction uses `dir_fd`, and it never replaces files.
  - Update the docstrings with the remaining risk described in C7.
- **Why**: C7. All converters and containers call these functions, so they need no change of their own.

#### 2. `tests/core/test_util.py` (Modify)

- **Proposed Changes**: Simulate missing hard links by making `os.link` fail with each error that `_links_unsupported()`
  recognizes. Then simulate a missing rename call in the same way, for each error that means it is not supported. Test a
  free name, an existing file, a file created just before publishing, replacement, and replacement of a directory and of
  a symbolic link. Test publishing without replacement with `dir_fd` as well. An existing test that expects an error
  without hard links changes.

#### 3. `doc/user/cli/README.md` and `doc/user/mcp/README.md` (Modify)

- **Proposed Changes**: Replace the statement that output fails on such filesystems with the new behavior and its risk.
- **Why**: C7.

### PR 11: `feat(cli): add the manage command`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/output_path.py` (Create)

- **Proposed Changes**: Build output paths from a game and the path options, make them safe, and produce the key used to
  compare them (C4, C5). A `TargetRules` value holds what the target can store. `probe_target()` creates it by writing
  files to a temporary directory in the target.
- **Why**: One place decides every output path. The functions other than `probe_target()` do no file access, so they can
  be tested for every operating system on any of them.

#### 2. `packages/frit-core/frit/core/dat/write.py` and `packages/frit-core/frit/core/dat/collection.py` (Modify)

- **Proposed Changes**: Make two existing functions available to other modules of FRIT: the part of `output_name()` that
  makes one path component safe on every platform, and `_safe_member()`, which rejects paths that leave their directory.
- **Why**: `output_path.py` uses the first for `--portable-names` and for Windows, and the second for every name from a
  DAT, so FRIT does not get another copy of these rules. `_safe_member()` accepts an empty name, so `output_path.py`
  refuses empty names itself.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/plan.py` (Create)

- **Proposed Changes**: Turn a `SelectionResult` into a `Plan`: an ordered list of outputs, the clashes, and the final
  list of skipped files. An output holds its path, its game, its `SourceRef`, the expected size, and the hashes that
  matched, if any. The planner calls a function it is given to hash files, and only if two outputs with the same path
  have the same size (C5). A game is added to the plan only after all of its paths have been checked.
- **Why**: No file is written before the clashes are known. The additional files of a conversion are the exception (E3).

#### 4. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Create)

- **Proposed Changes**:
  - `build_output(output, options)` reads the source and writes a temporary file in the folder of the output. It checks
    the size of the result and the fingerprint of the source, and returns the temporary file or an error. It can run in
    a worker process.
  - `publish_output(built, options)` gives the temporary file its final name, and returns `written`, `replaced` or an
    error. For loose files, `--overwrite` is decided before anything is built, so that existing files cost no work.
  - `run_plan(plan, options, observer)` calls both for each output in order, one output at a time, applies the rules for
    errors in C6, and returns a `ManageSummary`.
  - `check_space(output, options)` runs before `build_output()`. It uses `shutil.disk_usage()` on the target, and does
    nothing if the length is unknown or `--no-space-check` is given.
  - For `mismatch`, the sizes are compared first. If they are equal, both files are hashed, and the hashes of the source
    are taken from the ROM information cache if it has them.
  - An error with `ENOSPC` or `EDQUOT`, from any write, deletes the temporary file and stops the run.
  - `check_directories(source, target)` refuses directories that overlap, after resolving symbolic links.
  - A source with patches is loaded again in the format recorded in its `SourceRef`, with the patches recorded there,
    not with those found at that moment.
- **Why**: C6. The CLI and MCP differ only in the observer. The MCP server runs `build_output()` in its worker
  processes. With building and publishing apart, a later version can also build several outputs at once without changing
  what is written, or in which order.

#### 5. `packages/frit-frontend-common/frit/frontend/_common/manage.py` (Create)

- **Proposed Changes**: `ManageOptions`, which holds every option of the command, and `run_manage()`, which checks the
  options, resolves the DATs, and runs the scan, the plan and the writer. `ManageSummary` can be turned into plain data
  for YAML, JSON and MCP.
- **Why**: The rule for a missing `--dat` option (D1) and the usage errors must be the same in both frontends.

#### 6. `packages/frit-frontend-cli/frit/frontend/cli/manage.py` (Create)

- **Proposed Changes**: The command with the options of D2 (the filters come from the existing `dat_filter_options()`),
  its help, its progress display and its summary. The help explains what happens without `--dat`, and recommends giving
  it.
- **Why**: D2.

#### 7. `packages/frit-frontend-cli/frit/frontend/cli/core.py` and `packages/frit-frontend-cli/frit/frontend/cli/util.py` (Modify)

- **Proposed Changes**: Add `manage` to `lazy_commands`, and `PARTIAL_FAILURE = 15` to `ExitStatus`.
- **Why**: Commands are loaded only when they are used.

#### 8. Tests (Create)

- `tests/frontend/_common/test_output_path.py`: every row of the table in C4; the names of split images, CCD images and
  sheets; absolute paths, `..` and drive letters; `/` in the names of DATs, platforms, games and items; reserved names;
  case and Unicode forms; `--portable-names` giving the same paths for every `TargetRules` value.
- `tests/frontend/_common/test_plan.py`: the three kinds of clash, a file with the path of a folder, and hashing only
  for files with the same path and size.
- `tests/frontend/_common/test_write.py`: each `--overwrite` mode; a source that changes after the scan; too little free
  space before a file; an unknown length; `--no-space-check`; `ENOSPC` while writing, after which no temporary file
  remains; an error in the second file of a game, after which the first file remains; a directory or link at an output
  path; overlap through a symbolic link; patched output, with and without a DAT; a target that does not exist; a
  filesystem without hard links.
- `tests/frontend/_common/test_manage.py`: DATs configured or not, with and without `--dat`; two runs that give equal
  plans.
- `tests/frontend/cli/test_manage.py`: CUJs 1 to 6, every exit status, and the summary in every output format.

#### 9. Documentation (Create and Modify)

- `doc/user/cli/manage.md` (Create): a guide with examples, the reasons for skipping, `--overwrite`, how a run is
  resumed, that a source must get a new modification time, inode or size when it is changed, and which igir version was
  used as a reference for names. It states that igir is not a specification.
- `doc/user/cli/README.md` (Modify): the command, the new exit status, and a link to the guide.
- `README.md` (Modify): add the command to the features, and change the statement that FRIT is not currently a ROM
  manager.

### PR 12: `feat(mcp): add the manage tools`

#### 1. `packages/frit-frontend-mcp/frit/frontend/mcp/_jobs.py` (Create)

- **Proposed Changes**: A `JobManager` that starts one job in a thread, gives it an ID, records its state (`running`,
  `cancelling`, `cancelled`, `failed`, `done`), its progress and its result, and keeps the last result. It has methods
  to start, look up, cancel, wait for progress, and shut down. All state is guarded by one lock.
- **Why**: D3.

#### 2. `packages/frit-frontend-mcp/frit/frontend/mcp/_dispatch.py` (Modify)

- **Proposed Changes**:
  - Add the three tools to `TOOL_NAMES` and `LOCAL_ONLY_TOOLS`.
  - `ToolState` owns the `JobManager`, and closes it before the worker processes.
  - The three tools are not sent to worker processes.
  - `_CancellableExecutor` drops each task when it is finished. Today it keeps them all, which would hold the results of
    a long job in memory.
  - A job uses `_CancellableExecutor` with the worker processes that exist when it starts, or runs in the server process
    if there are none.
  - `ToolState.update()` cancels a running job before it replaces the configuration, waits for the file being written,
    and records the reload as the reason.
- **Why**: A job outlives the call that started it, so it cannot hold the configuration lock as other tools do. The
  caching job for DATs is already cancelled in the same way.

#### 3. MCP tools (Create and Modify)

- **Files**: `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py` (Create) and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/__init__.py` (Modify).
- **Proposed Changes**: `manage`, `job_status` and `job_cancel`. `manage` builds a `ManageOptions` value and starts the
  job. `autopatch` is an argument that is true by default, because the option in the configuration is for the CLI only.
  If the choice between tied formats matters (C2), the ID that sorts first is used.
- **Why**: D3.

#### 4. `packages/frit-frontend-mcp/frit/frontend/mcp/server.py` (Modify)

- **Proposed Changes**: Register the three tools so that they run in the server process and check `mcp.local-files`
  themselves, like `config_setup`. `manage` is asynchronous. With `wait`, it forwards progress with `report_progress()`
  at most once a second.
- **Why**: `wrap_tool()` would run them in a worker process, which does not know the job. Only an asynchronous tool can
  report progress while it runs.

#### 5. Cancelling a run (Modify)

- **Files**: `packages/frit-frontend-common/frit/frontend/_common/scan.py`,
  `packages/frit-frontend-common/frit/frontend/_common/write.py` and
  `packages/frit-frontend-common/frit/frontend/_common/manage.py`.
- **Proposed Changes**: `run_scan()`, `run_plan()` and `run_manage()` get an optional `cancelled` function, which is
  checked before each new task.
- **Why**: Only jobs can be cancelled from outside.

#### 6. Tests (Create and Modify)

- `tests/frontend/_common/test_scan.py` and `tests/frontend/_common/test_write.py` (Modify): cancellation.
- `tests/frontend/mcp/test_jobs.py` (Create): states, cancellation, the limit of one job, the result kept until the next
  job, no worker processes, and shutdown while a job runs.
- `tests/frontend/mcp/tools/test_manage.py` (Create): CUJ 7, `wait` with progress, a client that stops waiting,
  `job_status` and `job_cancel` with worker processes, and usage errors.
- `tests/frontend/mcp/test_server.py`, `tests/frontend/mcp/test_dispatch.py` and `tests/frontend/mcp/test_reload.py`
  (Modify): the names of the tools; that they are missing without `mcp.local-files`; a reload during a job, after which
  a second run completes the work.

#### 7. `packages/frit-frontend-mcp/AGENTS.md` (Modify)

- **Proposed Changes**: Add an exception for `manage` to the rule that tools MUST also accept files as Base64 data.
- **Why**: D3. The tool reads and writes local directories, so it is never available without local file access.

#### 8. `doc/user/mcp/README.md` (Modify)

- **Proposed Changes**: The three tools, the two ways to run, that a reload cancels the job, and that jobs are lost when
  the server stops.

### PR 13: `feat(frontend): add path options to manage`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/output_path.py` (Modify)

- **Proposed Changes**: The options and the order of E1. The letter folder is made as in igir 5.8.1:
  - Take the first `--dir-letter-count` characters (1 by default) of the game folder, or of the file name without its
    extension if there is no game folder. Pad short names with `A`, and change them to upper case.
  - Characters other than `A` to `Z` become `#`.
  - `--dir-letter-count` without `--dir-letter` is a usage error.
- **Why**: E1.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/selection.py` and `packages/frit-frontend-common/frit/frontend/_common/manage.py` (Modify)

- **Proposed Changes**: Games also hold the description of the DAT, and its folder relative to the directory given with
  `--dat`. `ManageOptions` gets the options and their usage errors.
- **Why**: The path functions do not read DATs.

#### 3. Frontends, tests and documentation (Modify)

- `packages/frit-frontend-cli/frit/frontend/cli/manage.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`: the options.
- `tests/frontend/_common/test_output_path.py`, `tests/frontend/_common/test_manage.py`,
  `tests/frontend/cli/test_manage.py` and `tests/frontend/mcp/tools/test_manage.py`: each option alone, all of them
  together, and letters for digits, short names and non-Latin names.
- `doc/user/cli/manage.md` and `doc/user/mcp/README.md`: the options, with an example path for each.

### PR 14: `feat(frontend): write games to containers`

#### 1. `packages/frit-core/frit/core/file/node.py` (Modify)

- **Proposed Changes**: Two public class methods of `WritableArchive`:
  - `create_from_members(members, target, flags)` creates an archive from pairs of a name and a function that opens the
    data. `create()` uses it.
  - `is_valid_output(path, flags)` returns whether an existing archive is a valid example of what `create()` writes with
    these flags. By default, it returns whether the file is in the format of the class.
- **Why**: E2. Members come from several sources, and may be patched data that is not a file on disk.

#### 2. `packages/frit-core/frit/core/file/container/zip.py` (Modify)

- **Proposed Changes**: `is_valid_output()` checks for the TorrentZip or RVZSTD marker if the flags ask for one, using
  `has_torrentzip_comment()`.
- **Why**: These are the only variants FRIT writes. TorrentZip fixes the order of members itself, so for these two the
  order of the DAT has no effect.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/plan.py` (Modify)

- **Proposed Changes**: An output can be an archive with members. Exclusions apply to whole games, and MAME disks become
  loose outputs. If an existing container can be copied directly, the output is one unchanged file. Clashes between
  members are found as for loose files.
- **Why**: E2. Deciding this in the plan keeps the writer simple.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Proposed Changes**: A container that can be copied directly becomes the first choice of source.
- **Why**: C3.

#### 5. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Proposed Changes**:
  - Write archives to a temporary directory beside the output, then publish them.
  - For `mismatch`, build the archive first and compare the two files.
  - For `invalid`, read the existing archive, and compare its names, sizes and hashes with the plan.
- **Why**: C6. `invalid` avoids building an archive if the existing one holds the same files.

#### 6. Frontends (Modify)

- `packages/frit-frontend-common/frit/frontend/_common/manage.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/manage.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`: the options of E2 and `--overwrite invalid`. The other
  container options are usage errors without `--container`. The CLI reads flags with the existing `parse_flags()`.

#### 7. Tests (Modify)

- `tests/core/file/test_node.py`, `tests/core/file/container/test_zip.py`: both methods, for every writable archive
  format.
- `tests/frontend/_common/test_plan.py`, `tests/frontend/_common/test_write.py`, `tests/frontend/cli/test_manage.py` and
  `tests/frontend/mcp/tools/test_manage.py`: each `--copy-containers` mode with TorrentZip and ordinary ZIP files; an
  extra member; a member with another name; patches; exclusions; a game with a disk; a damaged archive with `invalid`.

#### 8. Documentation (Modify)

- `doc/user/cli/manage.md`, `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the options, and what `valid` does
  not check.
- `doc/PLUGIN_DEVELOPMENT.md`: both methods, for authors of container plugins.

### PR 15: `feat(frontend): convert ROMs in manage`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/plan.py` and `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Proposed Changes**: The plan marks outputs to convert, and gives their name from the game or item and the shortest
  extension of the target format (alphabetical order decides between equal lengths). `build_output()` loads the ROM with
  its patches, and converts it in a temporary directory in the target. `publish_output()` publishes every file it finds
  there. The files after the first are checked for clashes when they are known. If one clashes, none of them are
  published. The rules of `--overwrite` for converted files (C6) are added. For `invalid`, the existing file is loaded
  in the target format before anything is converted.
- **Why**: E3. Only the converter knows how many files it writes.

#### 2. Publishing several files together (Modify)

- **Files**: `packages/frit-core/frit/core/util.py`, `packages/frit-core/frit/core/dat/write.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/_io.py` and `tests/core/test_util.py`.
- **Proposed Changes**: Add a function to `util.py`, beside `publish_new_output()`. It checks all targets, publishes the
  files of a temporary directory with the primary file last, and deletes those already published if a later one fails.
  It has an argument that allows files to be replaced, which are then not deleted. `convert_collection()`,
  `ToolOutputs.files()` and `write.py` use it.
- **Why**: Two copies of these rules exist today. After this, there is one.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Proposed Changes**: The function for tied formats is also used if `--convert` names one of them.
- **Why**: C2. The choice then decides whether the ROM is converted.

#### 4. Frontends, tests and documentation (Modify)

- `packages/frit-frontend-common/frit/frontend/_common/manage.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/manage.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`: `--convert`, checked against `ROMConverter.formats`
  before the scan. MCP takes a mapping of source IDs to target IDs.
- `tests/frontend/_common/test_plan.py`, `tests/frontend/_common/test_write.py`, `tests/frontend/cli/test_manage.py` and
  `tests/frontend/mcp/tools/test_manage.py`: a converter with one output file and one with several; a ROM used for two
  games, which is converted for both; a game that uses only some files of a ROM, which are copied and counted; two tied
  formats of which `--convert` names one; an unsupported pair; a failed conversion; a file that cannot be published
  after others of the same ROM were; conversion followed by a container; each `--overwrite` mode with a readable, a
  damaged and a missing file, and with only one of several files present.
- `doc/user/cli/manage.md` and `doc/user/mcp/README.md`: the option, and that the result usually does not match the DAT.

### PR 16: `feat(frontend): use reflinks in manage`

#### 1. `packages/frit-core/frit/core/util.py` (Modify)

- **Proposed Changes**: Add `reflink_file(source, target)`, which creates `target` as a reflink or raises an error that
  says it is not supported. Linux uses `fcntl.FICLONE` and macOS uses `clonefile` through `ctypes`. Other systems always
  raise the error. A failed call leaves no file.
- **Why**: E4. Python has no public function that fails if a reflink is not possible.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Proposed Changes**: For an output that is one unchanged file on disk, create the temporary file with
  `reflink_file()`, check the fingerprint of the source, and publish it. If that is not supported, `auto` copies
  normally, and `always` gives an error. On Windows, `auto` uses `CopyFile2`. After the first failure for a pair of
  filesystems, `auto` does not try again.
- **Why**: E4. The temporary file keeps the rule that a file under its final name is complete.

#### 3. Frontends, tests and documentation (Modify)

- `packages/frit-frontend-common/frit/frontend/_common/manage.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/manage.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`: `--reflink`. `always` is a usage error on Windows.
- `tests/core/test_util.py` and `tests/frontend/_common/test_write.py`: simulated success and failure on each system. A
  test with a real reflink is skipped if the temporary directory does not support them.
- `doc/user/cli/manage.md` and `doc/user/mcp/README.md`: the option and the systems it works on.

### Verification Plan

- **Required checks**: those listed in `AGENTS.md`, for every PR, with `reuse lint` last. This includes the runs with
  every supported Python version and with a free-threaded build.
- **Windows**: the full test suite runs on the Windows test system for every PR that changes Python code. PRs 10, 11, 14
  and 16 depend most on it.
- **macOS**: covered by CI. If CI cannot run the reflink test there, the PR says so.
- **Filesystems**: for PRs 10, 11 and 16, run the command by hand on Linux with the target on exFAT, on ext4, and on
  Btrfs or XFS with reflinks. Record the results in the PR.
- **No change to existing commands**: the tests recorded in PR 4 must pass without edits in every later PR, except where
  this plan names a change: the MCP tools in PR 4 itself, matching rules in PRs 1 and 3, the derivations listed in PR 2,
  the `warnings` list in PR 5, the removed option in PR 7, and the fallback format in PR 8.
- **Hash cache**: for PR 6, run `dat report` twice on a local collection. The second run must give the same report, and
  read no more of each file than detection needs. Record both times, with one and with several worker processes, and the
  time of a run with the cache turned off.
- **Real collections**: for PRs 11 to 15, run `manage` on local ROMs and DATs that stay outside the repository. Then run
  `dat report` on the target, and check that every file written without conversion matches the entry it was written for.
  Run `manage` again, and check that it writes nothing.
- **Interruption**: stop a run while a file is being written, check that no incomplete file has a final name, and
  complete the run by repeating the command.
- **Test run time and coverage**: as `AGENTS.md` and `tests/AGENTS.md` require.

### Risks

| Risk | How it is handled |
|---|---|
| Users rely on the unpatched match that PR 1 removes | It is released as a bug fix with a note. `--no-autopatch` still matches the stored data. |
| Scripts use the exit status of `rom info` to recognize ROMs | Release note, `--no-raw-fallback`, and the configuration option. |
| The fallback format makes scans of unrelated files slower | Files are hashed only if the DAT has an item of the same size, or items without a size. It can be switched off. The documentation explains the cost. |
| The whole plan is held in memory | Only records and paths are kept, never file data. PR 11 measures memory use with a scan of 100,000 small files, and reports it in the PR. |
| Where neither hard links nor a rename that never replaces is supported, another program can create a file between the check and the rename | Documented in PR 10. Linux supports such a rename on exFAT and FAT. |
| The report tools of the MCP server return other results | Every change is in the table in C1, in a release note and in the tests of PR 4. |
| `--default-dats` is removed | Release note. `default` as `DATPATH` does the same. |
| A file is changed but keeps its size, modification time and inode, so old hashes are used, or it is copied under the wrong name | Accepted. The documentation states what the cache expects. `rom verify` never uses the cache, and the cache can be turned off. |
| Worker processes wait for each other at the hash cache | Entries are read and written in batches, and PR 6 measures the time with several processes. |

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM.
