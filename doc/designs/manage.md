# `frit manage`: organizing ROM collections

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-22

--------------------------------------------------------------------------------

## Overview

`frit manage` is a new command that copies ROMs from a source directory into an organized target directory. It
identifies the ROMs with DAT files, managed databases, or FRIT's own format detection, then names and places each one by
the game it belongs to. It can apply patches, write one container per game, and convert formats as it copies.

The command scans the whole source before it copies anything. This lets it put a game together from files in several
places, and give the same result every time it runs on the same input. It replaces existing files only when
`--overwrite` allows it, and otherwise never deletes a finished file, except new files of a conversion that cannot be
published completely.

The command is available in the CLI. The MCP server offers it as a tool when local file access is enabled.

The work also changes existing commands:

- matching uses only the patched data when patches are applied;
- MAME disks, and the `.sub`, `.sbi` and CD-TEXT files of a disc, are matched;
- users can choose which hashes are used for matching;
- DAT arguments accept `default` and the IDs of managed databases. The `--default-dats` option of `dat report` is
  removed, which is a breaking change;
- a final fallback format gives hashes for files FRIT does not recognize. Format priorities above 9999 are no longer
  accepted, which is a breaking change;
- hashes are kept in the ROM cache, so that a second scan does not hash unchanged files again;
- the report tools of the MCP server scan in the same way as the CLI;
- every command that writes files works on filesystems without hard links.

The work is split into 16 pull requests, so that most of these changes can be released before `manage` itself. All of
them have been merged. In this document, "today" and descriptions of problems in existing code refer to FRIT as it was
before the first of them.

**Relation to other tools:** igir, clrmame, RomVault and oxyromon are other tools for organizing ROM collections. All
four were used as references when deciding how the command should behave. For igir, this was version 5.8.1 (source read
at commit `b2c72fa`, and run). None of them is a specification. FRIT's behavior is defined here and in FRIT's
documentation. It differs from igir in places, and does not follow later changes in igir.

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
- **Sheet:** a file that describes a disc whose data is in separate files. FRIT reads `.cue`, `.gdi`, `.toc`, `.ccd` and
  `.mds` sheets.
- **ROM part:** a named stream of a ROM, such as `raw`, `patched`, `data` or `file01`.
- **View:** one form of a ROM's data that can be compared with an item. Examples are the file as stored, the data after
  patches, the data after a header, and a track inside a disc image.
- **Container:** an archive that holds other files, such as a ZIP file.
- **Disc image:** a file that holds the data of a disc, possibly compressed, such as CHD, CSO or RVZ.
- **MAME disk:** a `disk` item in a DAT, stored as a CHD file. It is matched in another way than a disc image (A4).
- **Header:** data added before the ROM data by a copier or an emulator, such as the header of an NES ROM.
- **Bundle:** a file that holds several related ROMs in one, such as a 3DS game with its updates.
- **Selected hashes:** the hashes used for matching in one run.
- **Recognized:** identified by one of FRIT's formats other than the final fallback format.
- **Fallback format:** one of the existing formats for data FRIT recognizes only by structure, such as `unknown-elf`.
- **Final fallback format:** the new format `unknown-raw`, which matches any file and is tried after all others (A5).
- **Loose file:** a file stored directly in a directory, not inside a container.
- **Publish:** give a finished temporary file its final name.
- **Reflink:** a copy that shares storage with the original until one of them changes.
- **Non-merged, split and merged sets:** three ways to store MAME games that share files with a parent game. In a
  non-merged set, each game holds all of its files. In a split set, a clone holds only the files its parent lacks. In a
  merged set, the parent also holds the files of its clones.

## The Problem

FRIT can identify ROMs, match them against DATs, apply patches, and read, write and convert many formats. It cannot use
these abilities to organize a collection. `frit dat report` lists what a directory holds, but the user must then rename
and move each file by hand, or use a second tool.

That second tool has to identify every ROM again, and it may support fewer formats or match them by other rules than
FRIT does. FRIT's Python module also has no larger example of its matching, container and conversion parts working
together.

Building the command on the current code is not enough, because it has these gaps:

- **Patches:** when a patch is applied, FRIT still matches the unpatched data and ranks it higher.
- **Games in several files:** FRIT matches one ROM at a time. A game whose files load as separate ROMs is only ever a
  partial match, even when every file is present.
- **Kinds of match:** patched data, data without its header, and disc tracks all give a `DERIVED` match. `manage` has to
  treat them differently.
- **MAME disks:** FRIT reads disk entries, but does not compare them with the SHA-1 in a CHD header.
- **Companion files of discs:** `.sub`, `.sbi` and CD-TEXT files are treated as part of a disc, but are never compared
  with a DAT. A game that lists one is never complete.
- **Choice of hashes:** the user cannot leave out weak hashes such as CRC32, or use the stronger ones that FDAT records.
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
   - Files of a ROM that match no item do not affect the match. They are not copied, unless they belong to a disc image,
     or to a sheet with its tracks, that is copied whole (B3).
   - When patches are applied, only the patched data can match.
   - A file with a header does not match an item that describes only the data without the header.
   - Disc images match by the tracks or image inside them, and MAME disks by the SHA-1 in the CHD header.
   - Users of the Python module can match whole games in the same way.
4. **Selectable hashes.** The user can choose which hashes are used for matching in `manage`, `dat match`, `dat report`
   and their MCP equivalents. The choices are SHA-256, SHA-1, MD5 and CRC32, which are the default, and the hashes FDAT
   adds: SHA-512, SHA-3, BLAKE2, BLAKE3 and XXH3. Results do not change when nothing is chosen.
5. **Clear choice of DATs.** `--dat` takes paths, `default` for the configured DATs, `db:ID` or `db:all` for managed
   databases, or `none` for format detection. Without `--dat` or `--db`, the configured DATs are used if there are any,
   and format detection if not (D1). A DAT that fails to load, or a value that stands for no DATs, stops the run.
6. **Files FRIT does not recognize.** A final fallback format gives hashes for any file. It is on by default in `dat
   match`, `dat report` and `rom info`, and in `manage` when a DAT is used. A configuration option and a command option
   change this.
7. **Predictable names.** Names come from the DAT, or from the source file when there is none. No name in a DAT can
   place a file outside the target. The path options use igir's names.
8. **Containers and conversion.** The command can write one container per game, copy a suitable existing container
   directly, and convert ROMs by format. MAME disks stay outside containers.
9. **Safe writing.** By default, existing files are never replaced. If a game is replaced and this fails, its old files
   are put back. Nothing is written into the source. Copying works on filesystems without hard links, and uses reflinks
   where they are supported and the data is unchanged. Free space is checked before a file is written, if its size is
   known (C6).
10. **A full account of each run.** The summary counts every file that was skipped, by reason. Path clashes are always
    shown.
11. **Shared scan code.** The CLI and MCP use the same scan code, in `frit.frontend._common`.
12. **No repeated hashing.** Every command and tool that uses the hashes of a local ROM, except `rom verify`, takes them
    from the ROM cache if the ROM has not changed and the cache holds them (C8).

## Non-Goals

- Moving, hard linking or symbolically linking ROMs.
- A preview or dry-run mode. By default, nothing is replaced, so a wrong run costs only disk space and time.
- Writing merged or split MAME sets. The first version always writes non-merged sets.
- Copying files that are not part of a game, such as patch files.
- Copying patched ROMs whose patched data is not in the DAT.
- Names of files built from templates or tokens. Those of folders can be (E1).
- Sorting for particular frontends, FPGA systems or flashcarts.
- Generating a DAT from a directory, which [dat-generate.md](dat-generate.md) covers, or a DAT of missing files,
  which [fixdat.md](fixdat.md) covers.
- Removing files from the target that are not in the DATs.
- Matching by RetroAchievements hashes, libretro CRCs or serial numbers.
- Changing how the ROM cache is sized, or which entries it removes. [disk-cache.md](disk-cache.md) covers this. It does
  not depend on `manage`.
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

### CUJ 8: Convert and pack a collection

- **Given:** A Redump DAT with disc images as `.cue` sheets with tracks, and a No-Intro DAT with cartridge ROMs. Two of
  the cartridge ROMs have a patch beside them, and the DAT lists the patched data of only one.
- **When:** The user runs `frit manage --convert FROM=TO --container zip SOURCE TARGET`, where FROM is the format of the
  disc images.
- **Then:** Each disc is converted and written to one ZIP archive that is named after the game. Each cartridge ROM gets
  its own ZIP archive, and one of them holds the patched data. The ROM whose patched data is not listed is skipped and
  counted as `patched`.

## Technical Plan (Architecture)

The work has five parts:

| Part | Content | Where | PRs |
|---|---|---|---|
| A | matching, views of ROMs and format detection, which existing commands also use | `frit.core.dat`, `frit.core.rom`, `frit.core.types` and `frit.core.formats` | 1, 2, 3, 5, 8 |
| B | putting games together from several sources | `frit.core.dat` | 9 |
| C | scanning, selecting, planning and writing | `frit.frontend._common`; publishing files (C7) in `frit.core.util`; the hash cache (C8) also in `frit.core.rom` | 4, 6, 9, 10, 11 |
| D | the CLI command and the MCP tools | the two frontends | 7, 11, 12 |
| E | path options, containers, conversion and reflinks | Part C, `frit.core.file` and `frit.core.util` | 13 to 16 |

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

These modules implement most of the rules in each part. `core`, `common`, `cli` and `mcp` stand for
`packages/frit-core/frit/core`, `packages/frit-frontend-common/frit/frontend/_common`,
`packages/frit-frontend-cli/frit/frontend/cli` and `packages/frit-frontend-mcp/frit/frontend/mcp`.

| Section | Modules |
|---|---|
| A1 to A4 | `core/dat/match.py`, `core/dat/base.py`, `core/rom/base.py`, `core/rom/hash.py`, `common/match_hashes.py` |
| A5 | `core/formats/fallback/raw.py`, `core/types/format.py` |
| Part B | `core/dat/assembly.py` |
| C1 | `common/scan.py`, `common/dat_load.py` |
| C2, C3 | `common/selection.py` |
| C4, E1 | `common/output_path.py`; `common/manage.py` for when the target is tested |
| C5 | `common/plan.py` |
| C6, E3, E4 | `common/write.py`, `core/util.py` |
| C7 | `core/util.py` |
| C8 | `common/rom_cache.py`, `core/rom/cache.py` |
| D1 | `common/dat_source.py`, `common/dat_load.py` |
| D2 | `common/manage.py`, `cli/manage.py` |
| D3 | `mcp/_jobs.py`, `mcp/_dispatch.py`, `mcp/tools/manage.py` |
| E2 | `common/archive_output.py`, `common/plan.py`, `core/file/node.py` |

### Part A: Matching

**Matching today:** each view has a role, `STORED` for a file as it is on disk and `DERIVED` for anything else. A match
has one of these kinds, from weak to strong: `NAME`, `IDENTIFIER` (such as a serial number), `PARTIAL` (some files of an
entry are missing), `DERIVED` (all are present, but not all as stored files) and `EXACT`. `entry_kind()` decides between
the last three. `match_unreproducible` lists the extensions of files that FRIT cannot recreate from a ROM, which are the
sheets of a disc image.

#### A1. Patched data only

When a ROM has patches applied, `match_views` leaves out the unpatched data. This changes two classes: `FlatROM`, the
only class in FRIT that applies patches, and `HeaderROM`, which builds on it. The default implementation in `ROM`
follows the same rule, for plugins. Decoded data, such as the disc in an RVZ file, is always kept as a view. The
unpatched data stays available as the `raw` part.

`dat match`, `dat report` and their MCP equivalents then list the entry of the patched ROM instead of the unpatched one.
The help of `dat match` already describes this. Serial numbers and other identifiers do not change.

#### A2. How views were made

`ROMView` gets two new fields:

- `derivations`: a set of `ViewDerivation` values that say how the data differs from the stored file: `PATCHED`,
  `HEADER_REMOVED` (without a header or other added structure), `EXTRACTED` (from a disc image or bundle),
  `DECOMPRESSED` (from a compressed file that is not a disc image) or `PADDING_RESTORED` (a trimmed ROM with its padding
  restored). One view can have several, such as patched data
  without its header.
- `path`: the path of the file the view presents unchanged, or `None`.

`MatchKind` and `ROMViewRole` do not change, so `--min-match`, reports and MCP results keep their meaning. A `DERIVED`
view from a third-party format that gives no derivation is counted as `unsupported`, and `manage` does not accept it.

| Match goes through | `MatchKind` today | Accepted by `manage` |
|---|---|---|
| the stored file | `EXACT` | yes |
| patched data | `DERIVED` | yes |
| data without its header or other added structure, patched or not | `DERIVED` | no, counted as `header` |
| a track or image inside a disc image | `DERIVED` | yes, if the image supplies the whole game (B3) |
| the data of another compressed ROM file, such as ZCCI | `DERIVED` | yes, under the same rule as disc images |
| the full dump of a trimmed ROM ([trim-detection.md](trim-detection.md)) | `DERIVED` | yes |
| the SHA-1 in a CHD header, for a `disk` item | none | yes |
| a derived view with no stated derivation | `DERIVED` | no, counted as `unsupported` |

The set of accepted derivations is an argument of the assembly code (B2), and `manage` defines it in one place.
`DECOMPRESSED` is separate from `EXTRACTED` so that such files can be refused later, always or by an option, without
changes to the formats or the assembly code.

**Companion files:** the `.sub`, `.sbi` and CD-TEXT files that FRIT loads with a disc become `STORED` views, if they are
separate files. Today they are part of the ROM, but are not offered for matching. `dat match` and `dat report` change as
well: a game whose DAT lists such a file is no longer always `PARTIAL`.

#### A3. Hash selection

- A new constant, `MATCH_HASHES`, lists the 15 hashes of the FDAT registry: `crc32`, `md5`, `sha1`, `sha256`, `sha512`,
  `sha3_224`, `sha3_256`, `sha3_384`, `sha3_512`, `blake2b`, `blake2b_256`, `blake2s`, `blake3`, `xxh3_64` and
  `xxh3_128`. The constant holds them in another order, strongest first. `FILE_HASHES` stays as the default selection,
  so results do not change when nothing is chosen.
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

If a DAT records none of the selected hashes, nothing in it can match by hash. The command then prints a message naming
the DAT, whatever the log level is.
Databases that record only identifiers, such as the RetroAchievements database, are not named, because they never match
by the hashes of files.

#### A4. MAME disks

A `disk` item matches a file that starts with a CHD header if the overall SHA-1 in the header equals the SHA-1 the item
records.

- Only the header is read. It is checked on the stored data of any ROM, so it does not depend on whether FRIT can decode
  the CHD.
- The header SHA-1 is never compared with items that are not disks.
- Disks have no size in a DAT, and one item without a size makes FRIT hash every file. Disks are therefore left out of
  this rule, so that they do not slow down a scan.
- The match is `DERIVED`, because the data itself is not checked. A damaged CHD with a valid header therefore matches.
  `frit rom verify` can check the CHDs FRIT can decode, and the documentation says so. The summary of `manage` counts
  the disks that matched in this way.
- If SHA-1 is not selected, disks cannot match.

CHD formats supported by FRIT work as soon as this change is merged. Any other CHD, including one whose parent is
missing, is not recognized as a ROM today. It can match once the final fallback format (A5) is added.

#### A5. Final fallback format

`unknown-raw` ("Unrecognized file") is a `FlatROM` with no headers and the platform `Unknown`. It matches every regular
file as `POSSIBLE_MATCH`, and supports patches as other flat formats do.

It has no file extensions. FRIT refuses to define such a format today, so the class parameters of formats get a way to
say that a format is not tied to any extension (PR 8).

- It has the priority 9999, called `PRIORITY_LAST_RESORT`, which is a new tier after `PRIORITY_FALLBACK` (1000). It is
  the only format FRIT gives this priority. Detection checks the tier only when no other format matched.
- `detect_format()` gets a `last_resort` argument, off by default, that includes the tier. Naming a format explicitly
  always works. An archive is a match only if it holds exactly one file, which is then used, so that `dat match` and
  `rom info` agree with a scan. An archive with more files keeps its current error in these two commands.
- 9999 becomes the highest priority a format can have. A higher value, from a plugin or from the `priorities` option, is
  refused as other invalid values are.
- The priority that counts is the configured one. A user who gives `unknown-raw` a lower value turns it on for every
  command. A user who gives another format the value 9999 moves it into the tier, so most commands no longer detect it.
  The documentation describes both. Values from 1001 to 9998 work as today.
- `--no-raw-fallback`, and `manage` without a DAT, leave out `unknown-raw` by its ID, so they win over any priority.
- The scan also uses it when a file cannot be loaded in any of the formats it matched.

| Setting | Name | Default |
|---|---|---|
| Configuration | `raw-fallback` | `true` |
| CLI | `--raw-fallback/--no-raw-fallback` | the configuration |
| MCP | `raw_fallback` | the configuration |

These settings apply to `dat match`, `dat report`, `rom info` and `manage`. In `manage` without a DAT, the format is off
unless the option is given, whatever the configuration says, so that only recognized ROMs are copied by default.

`rom info` uses the `unknown-raw` format, reports `Unrecognized file` and exits with success. Scripts that use its exit status to test for a
ROM need `--no-raw-fallback`, and the release notes say so. The setting is part of the key of the ROM cache.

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

A disc image is copied whole, so it cannot supply single tracks to a game. It counts only if it supplies every required
item by itself, other than the sheets the ROM reports in `match_unreproducible`, such as a `.cue` or `.gdi` file.
`entry_kind()` allows the same sheets to be missing. An image with extra tracks still counts, and its extra tracks are
copied with it. Bundles and other compressed ROM files (`DECOMPRESSED`) follow the same rules.

A ROM that consists of a sheet and separate files is treated as a disc image if all of its tracks match, but its sheet
does not. Sheets for the same disc often differ, for example in the names they use. The ROM must supply every required
item by itself, except for one item with the extension of its own sheet, and it is copied with its own sheet. A `.ccd`
sheet therefore cannot take the place of a `.cue` item. Tracks without any sheet are not enough if the DAT lists one.
`dat match` and `dat report` call such a match `PARTIAL`, unless the DAT records neither a size nor hashes for the sheet.
They then call it `DERIVED`, as described in [the design of `dat generate`](dat-generate.md#items-without-data).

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
| Playlists | the first file a playlist names is opened, but only to compute the RetroAchievements hash | the same, but only in `ra_report` | as in the CLI |

Two things still differ between frontends. Each frontend passes in a function for them:

- **Tied formats:** a function that chooses a format. The CLI prompts, or counts an error if it cannot. The MCP server
  takes the format whose ID sorts first. `manage` first checks whether the choice matters (C2).
- **Progress and errors:** functions that show them.

The CLI keeps its current results. The MCP report tools can return more ROMs, in another order, and match the patched
data of ROMs with patches beside them. Before the move, tests record the current output of each report command and tool,
so that every change is visible.

**Automatic patches in MCP:** these depend on local file access, because FRIT looks for patches beside the ROM on disk.
The report tools and `manage` will find and apply them, as `patch_auto_list` and `patch_auto_apply` do today, and all of
these need `mcp.local-files`. Without it, none of them is available, and so there is no automatic patching. Files that a
client sends are never patched automatically. The client can still send patches with a ROM, as today. The other tools
that load ROMs, such as `rom_info` and `dat_match`, do not look for patches, also for local files, and this does not
change.

**Archives:** as today, an archive is one ROM if its files together form one, such as a zipped arcade set or a disc
image with its sheet. Otherwise each member is checked by itself. An archive inside another archive is not opened,
because FRIT cannot read the files in it. It is treated like any other member. The final fallback format is tried for
each member of an archive with several files. An archive with exactly one file is handled as in A5, which gives the same
result.

**The cache of loaded ROMs in MCP:** the MCP server keeps a few loaded ROMs, mainly for files that clients submit. Its
report tools put every ROM they scan through this cache, which pushes out the ROMs that clients are working with. This
is a bug, and the shared scan fixes it, because it loads ROMs directly. Other tools keep using the cache, also for local
files: a client that reads a large file inside a ROM in several ranges should not make FRIT load the ROM each time.

#### C2. Selection

Both selections return the same thing: an ordered list of selected games, and a count of skipped files by reason. A
selected game has a group (the DAT or platform), a name, and a list of files. Each file has a name, a size and one or
more sources, and with DATs the hashes that matched.

**With DATs**, the scan matches each ROM in the worker processes, and `GameAssembler` builds the games.

If several formats fit a file equally well, the scan loads the file in each of them and compares the match records that
`manage` accepts. The format whose ID sorts first is used, without asking, if all of these are true: the records are the
same, the formats claim the same files, and `--convert` names none of the formats. Otherwise the function for tied
formats chooses. Formats in which the file cannot be loaded or matched are left out first. If only one is left, it is
used without asking, also if `--convert` names it. Without a DAT, that function is always used, because the format
decides the platform.

**Without a DAT**, each recognized ROM is one game. The scan does not hash the files, because nothing is compared with
them:

- Its group is its platform. Files FRIT recognizes only by structure, and unrecognized files when `--raw-fallback` is
  given, go under `Unknown`.
- Its name is the name of its primary file without the extension. For a split image, this is the first part, whichever
  part the scan finds first.
- Its files are its primary file and its secondary files, with their source names. If patches apply, the patched data is
  written, also under the source name.
- If the ROM is a whole set, which is a directory or archive that holds all of its files, such as an arcade set or a
  SNES game folder, the game is named after that directory or archive. Its files are all files of the set, with their
  paths in it.
- Data that was decompressed or patched gets the source name without the extension of the compression, so the data in
  `game.nes.gz` is written as `game.nes`. A primary file that is compressed in this way is always written decompressed,
  because the compression is a container. ROM formats that are compressed themselves, such as CSO, are copied as they
  are.
- Secondary files are copied unchanged, also if they are compressed. If a sheet names a track `track.bin.gz`, the copy
  would not work with a file of another name.
- Filters that work on names are applied to an entry built from that name. `--filter-category-regex`, `--no-device` and
  `--only-device` need data from a DAT, so giving one with no DAT is a usage error.

The scan does not load the files that a playlist, such as an M3U file, names. If they are in SOURCE, the scan finds them
by itself, and otherwise they are not copied. Without a DAT, the playlist itself is skipped. With a DAT, it is matched
like any other file, because some DATs list playlists.

#### C3. Choosing a source

If a file has sources that are trimmed ROMs and others that are not, `--untrim`, the default, first leaves out the
trimmed ones, and `--no-untrim` the others. [trim-detection.md](trim-detection.md) describes this, and what is written
for a trimmed ROM, or if `--convert` names one of the formats that ROMs are trimmed to.

When several sources hold the same data, these rules choose one. Each rule is used only if those before it do not
decide:

1. With `--container`, a container that can be copied directly is preferred (E2).
2. Files that match every item of the game directly are preferred to a disc image, and to a ROM whose sheet does not
   match (B3).
3. Files on disk are preferred to members of a container.
4. The lowest path is preferred, compared by components.

With `--convert`, a ROM to convert (E3) comes before these rules. If all of its files supply items of a game that is put
together from files, it is used for these items, also if other sources have the same data. If there are several such
ROMs, rules 3 and 4 choose one. A game that is a disc image is chosen by the rules above, and then converted.

#### C4. Output paths

One function builds every output path, relative to the target:

```text
[<DAT or platform name>/] [<game>/] <file>
```

| Output | File name | Game folder |
|---|---|---|
| file that matches one DAT item | item name | if the game has more than one output file |
| disc image or other compressed ROM file in one file, copied whole | game name + extension of the source | no |
| disc image in several files, copied whole | see the rules below this table | if the game has more than one output file |
| MAME disk | item name + `.chd` | always, also with `--dir-game-subdir never` |
| file without a DAT | source name (C2) | if the ROM has more than one file |
| whole set without a DAT | path in the set | always, also with `--dir-game-subdir never`, unless it is converted (E3) |
| container (E2) | game name + the preferred extension of the archive format | only with `--dir-game-subdir always` |

The files of a disc image in several files can depend on each other's names. Each format says which of its files can be
renamed together:

- **Files that get the game name:** the sheet, because no other file names it, and all files that FRIT finds by the part
  of the name they share. Only this part is replaced. Examples are split WBFS, CCI and ISZ images (`Game.wbfs` and
  `Game.wbf1`; `Game.1.cci` and `Game.2.cci`), the `.img` and `.sub` files of a `.ccd` sheet, the `.sbi` file of a
  `.cue` sheet, and the data file of an `.mds` sheet that does not give its full name.
- **Files that keep their source names:** all others, such as the tracks that a `.cue`, `.gdi` or `.toc` sheet names.
  They also keep their folders relative to the closest folder that holds all files of the ROM. For example, a Wii NFS
  image is written as `<game>/content/hif_000000.nfs` with its key in `<game>/code/htk.bin`.

These rules also apply to a sheet that does not match, with its separate files (B3). The names of the tracks can then
differ from those in the DAT, because `manage` does not change what a sheet contains.

The function then makes the path safe:

1. A `/` in an item or game name separates folders. In a DAT or platform name it becomes `-`.
2. A path that is absolute, or has a `..` part or a drive letter, is refused. The game is skipped with a warning.
3. Characters the target cannot store become `_`. To find them, `manage` creates files in a temporary directory in the
   target at the start of a run, and then removes the directory. It creates the target first if it does not exist. This
   also handles cases such as an exFAT card on Linux. Some filesystems only store the characters of one language, so the
   target is tested again after the scan if the names have characters outside of ASCII. On Windows, reserved device
   names get a `_`, and trailing dots and spaces are removed.
4. A path that is longer than the target allows, as a whole or in one part, is refused as in step 2. The temporary names
   that files get in the same folder while the game is written or replaced (C6) have to fit as well.

A copied disc works only if the names that its sheet refers to stay the same. This also holds for other files that must
keep their names. If one of these names would be changed or refused by the steps above, or if a sheet or disk image
gives a file as an absolute path, or by a path through a folder that the copy does not have, the game is skipped with a
warning and counted as `fixed-name`. The names of the sheet itself and of the folders above the game can change.

With `--portable-names`, which is off by default, step 3 replaces every character that is unsafe on any platform FRIT
supports, and applies the rules for Windows device names, dots and spaces everywhere. No test of the target is then
needed, and a collection has the same names on every filesystem. Without the option, names can differ between targets,
but stay as close to the DAT as each target allows. If a folder in the target is a link to another filesystem (C6), its
files still follow the rules of the target itself. A name that the other filesystem cannot store is then an error, and
the documentation recommends `--portable-names` for this case.

#### C5. Clashes

Paths are compared after they are made safe (C4), ignoring case and with Unicode normalized. A file with the same path
as a folder is also a clash.

- **Same data:** the file is written once, and belongs to every game that needs it. This is not a clash. Sizes are
  compared first. Files of the same size are hashed, unless the hashes that matched already decide it.
- **Different data within one game:** the game is skipped.
- **Different data in two games:** the first game is kept, and the other is skipped as a whole, so that no game is
  written in part.

#### C6. Writing

Outputs are written one at a time, in the order of the plan. Each file is written to a temporary file beside its final
path, and is renamed to its final name as soon as it is finished. `manage` does not wait for the rest of the game. A
file under its final name is therefore always complete, but an interrupted run can leave a game with only some of its
files. Building and publishing are separate steps, and the MCP server builds files in worker processes.

- **Source check:** FRIT records the fingerprint of every file that an output is read from, including patches and all
  tracks of a disc. A fingerprint (`path_fingerprint()`) includes the size, modification time and inode. All of them
  must be the same as during the scan, before and after the copy. If one is not, this is an error, and the file is not
  renamed to its final name. The copied data is not hashed. As with the hash cache, a source that is changed without a
  new modification time, inode or size is not noticed, and the documentation says so.
- **Overlap:** before the scan, the source and target are resolved. The command stops if they are the same or one
  contains the other. The scan also never enters the target through a symbolic link.
- **Links in the target:** before anything is written to a folder, its real path is resolved. If it is in the source,
  the file is an error, whatever `--overwrite` says. Links to other places are followed, so that a collection can be
  spread over several disks. The documentation says so.
- **Existing files:** `--overwrite` decides, as described in the table below. An existing directory or symbolic link at
  an output path is an error, and is never replaced.
- **Free space:** before each file is written, its length is compared with the free space on the filesystem of its
  folder. If the space is not enough, the run stops as for a full disk, and nothing is written for that file. The check
  is skipped if the length cannot be known in advance, as for containers and converted files, and for a reflink, which
  needs no new space. If a reflink falls back to a normal copy, the check is done before that copy. `--no-space-check`
  turns it off, for filesystems that report their free space wrongly.
- **Errors:** a full disk stops the run, and the temporary file is deleted. This also applies if the disk becomes full
  after the check passed. Clashes and unsafe names are found before anything is written, except for the additional files
  of a conversion (E3). After any other error, the remaining files of that game are skipped, and the run continues with
  the next game. New files of the game that already have their final names are kept, except for a conversion that writes
  several files (E3).
- **Files that several games need:** such a file is written with the first of these games. If that game fails for
  another reason, the file is written with the next one. If the file itself fails, all of these games are incomplete.
- **Copies of a game:** if a template gives a game several folders (E1), each copy is planned and written like a game of
  its own, so a clash, an unusable path or an error only affects that copy. The game is counted once, if all planned
  copies are finished and at least one file is new. The plan records which outputs are copies of each other, for E4.
- **Replacing a game:** if a game has several files, each old file gets a temporary name in the same folder just before
  the new one is published. When all files of the game are written, the old ones are deleted. If the game fails, or the
  run stops, the new files that replaced old ones are deleted, and the old files get their names back. Old and new files
  therefore exist side by side for one game at most. A game with one file needs no such step, because replacing a single
  file is atomic. For a converted set, the old primary file is set aside before anything is published, so that a set
  that was only partly replaced never looks complete.

| `--overwrite` | Existing loose file | Existing container | Existing converted file |
|---|---|---|---|
| `never` (default) | kept, without being read | kept, without being read | kept, without being read |
| `always` | replaced | replaced | replaced |
| `mismatch` | replaced if its size or hashes differ from the data to write | the new container is built first, and replaces the existing one if they differ | the ROM is converted first, and replaces the existing file if they differ |
| `invalid` (added with `--container`, PR 14) | same as `mismatch` | replaced if it cannot be read, or no longer holds the files of the game | replaced only if FRIT cannot read it in the target format |

A converted file usually does not match the DAT, so `invalid` cannot tell whether a readable one was made from the right
data. `mismatch` can.

If a conversion writes several files, they are handled together:

- The primary file is published last, so if it exists, the set is complete. `never` looks only at this file.
- If only other files of the set exist, an earlier run was interrupted. `never` converts the ROM again, and keeps the
  existing files that have the same data. If one of them differs, the ROM is an error that names the incomplete set.
- The other modes replace all files of the set if one has to be replaced.

If a run is interrupted, running the same command again completes it. A run that is killed can leave temporary files in
the target, including old files that were being replaced. `manage` does not remove or restore them later. The
documentation says how to recognize them, and which of them are old files.

#### C7. Publishing files

`new_output()` and `publish_new_output()` in `frit.core.util` get two changes:

- **Filesystems without hard links:** if a hard link is not supported, the finished file is renamed with a system call
  that never replaces a file. Windows already renames in this way. If the system or filesystem does not support that
  call, the functions check that the name is free and then rename the file. In that case, a file that another program
  creates between the two steps could be replaced.
- **Replacement:** a `replace` argument publishes with `replace_file()`, which is atomic.

A new function sets old files aside, and deletes or restores them later (C6).

The first change applies to every FRIT command that writes files, not only `manage`. ROM converters and the containers
that hold a single file, such as gzip, call these functions themselves, so `manage` could not work on such filesystems
otherwise. ZIP and 7z archives are created directly at the path they are given, so `manage` creates them in a temporary
directory and publishes them (PR 14). Filesystems with hard links, or with a rename that never replaces, keep the
current guarantee. The documentation of the limit in `doc/user/cli/README.md` is updated.

#### C8. Hash cache

`dat report` hashes every ROM again on each run, which is a bug. After the fix, every command and tool that uses the
hashes of a local ROM, except `rom verify`, takes them from the ROM cache of [disk-cache.md](disk-cache.md), and adds
those it had to compute. This covers the reports, the `dat`, `lr` and `ra` lookups, and `manage`. The cache also knows
the format, the archive member and the patches of a file, so an unchanged file is neither detected nor hashed again.

- The cache gets the hashes of the views used for matching, such as tracks and patched data, beside those that
  `rom info` stores.
- Its existing rules decide when an entry is still valid. The cache expects that a file gets a new modification time,
  inode or size when it is changed. A change that keeps all three is not noticed, and the old hashes are used. The
  documentation states this clearly.
- Hashes of views smaller than `cache.rom.min-hash-size`, which is 64 KiB by default, are not stored. These files are
  read again on each run, which takes about as long as a lookup.
- Worker processes look up entries in batches, and write them at the end of each batch.
- The cache is limited in size with `cache.rom.max-size`, and removes entries as `disk-cache.md` describes. A scan of
  more files than it can hold gets hits for a part of them.
- Whether a hash that a container records can be used without reading the data is decided by the existing rule for ROM
  hashes.
- `cache.rom.max-size: 0` turns the cache off.

### Part D: Commands and tools

#### D1. DAT arguments

| Value | `manage --dat` | `DATPATH` of `dat match` and `dat report` | `DATPATH` of `dat cache` |
|---|---|---|---|
| a path | that DAT file or directory | the same | the same |
| `default` | the DATs at the configured `dats` path | the same | the same |
| `db:ID` | the managed database with that ID, such as `db:nointro` | the same | accepted, but does nothing |
| `db:all` | every managed database with a loaded plugin and either local source files or retained parsed data | the same | accepted, but does nothing |
| `none` | format detection | not accepted | not accepted |

- `--dat` can be given more than once, and the order counts. Paths, `default` and databases can be combined. `none` must
  be the only value.
- `db:all` uses the databases in order of their IDs. Those that are left out are named in the log. If none are left, the
  run stops. `all` is reserved, so no database plugin can use it as its ID.
- `db:ID` stops the run if the ID is unknown or the database has neither local source files nor retained parsed data.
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
- A DAT that fails to load, a value that stands for no DATs, and a configured path that is missing all stop the run
  before the scan. This includes a DAT of which only the header can be read, so all entries are read before the scan
  unless they come from the DAT cache. `dat match` and `dat report` find such DATs in the same way. As for other DATs
  that fail to load, they report the error and use the other DATs.

#### D2. CLI

```text
frit manage [OPTIONS] SOURCE TARGET
```

The first version has the options `--dat`, `--db`, `--match-hashes`, `--overwrite`, `--[no-]dir-dat-name`,
`--[no-]raw-fallback`, `--[no-]autopatch`, `--[no-]portable-names`, `--[no-]space-check`, the filters of `dat report`,
and the options that exclude ROM, patch, container and DAT formats. Part E adds the options for paths, containers,
conversion and reflinks.

The command prints a summary, in the output format the user selected:

- games written, and files written, replaced and already present;
- files written as the full dump of a trimmed ROM, how many of these no DAT confirmed, and files kept trimmed;
- skipped files by reason;
- incomplete games;
- disks that matched by the SHA-1 in their header only;
- the clashes, each with the path and the games involved;
- ROMs in a format that `--convert` names, but that were copied without conversion (E3);
- the errors, and the number of files that were not attempted because of an error in the same copy of
  the game or because the run stopped.

Clashes are also printed to standard error as they are found, whatever the log level is. Other skipped files are listed
in the log at `INFO`. A file that is used for any game does not count as skipped. Any other file is counted once. If
several reasons apply, the first in this table counts:

| Reason | Meaning |
|---|---|
| `clash` | the game was skipped because of a clash or an unsafe path |
| `fixed-name` | the game was skipped because a file has to keep a name that the target cannot use (C4) |
| `duplicate` | another source with the same data was used |
| `filtered` | the file belongs only to games left out by the filters |
| `incomplete` | the file belongs only to games with missing files |
| `header` | only the data without its header is listed |
| `unsupported` | the format does not say how the data that matched was derived |
| `patched` | patches were applied, and the DATs do not list the patched data |
| `unmatched` | the DATs do not list the data |
| `playlist` | the file is a playlist, and there is no DAT |
| `unrecognized` | no format matched, and the final fallback format was off |

| Outcome | Exit status |
|---|---|
| everything planned was written or already present, even if files were skipped | `SUCCESS` |
| some files could not be read or written | `PARTIAL_FAILURE` (15), which is new |
| the run stopped because the disk is full, or because a worker process stopped unexpectedly | `PARTIAL_FAILURE` |
| a DAT failed to load or changed during the scan, or a value of `--dat` stands for no DATs | `BAD_DAT` |
| options that cannot be combined, a value that the archive format does not accept for a creation flag, a regular expression for `--container-exclude-regex` that is not valid, a conversion that is not supported, directories that overlap, or a target that cannot be written to | `BAD_ARGUMENTS` |
| any other option or argument that is not valid by itself, such as a path that does not exist or an unknown creation flag | 2, which Click uses in all commands |

#### D3. MCP

| Tool | Purpose |
|---|---|
| `manage` | starts a run. By default it returns a job ID at once. With `wait` set, it returns the summary when the run ends |
| `job_status` | reports the progress of a job, or its summary once it has ended |
| `job_cancel` | stops a job |

All three need `mcp.local-files`, and so does automatic patching, which in MCP only exists in tools that need it (C1).
`manage` takes the same options as the CLI, with the same values for DATs. DAT data sent with the call is not accepted.
The rule in `packages/frit-frontend-mcp/AGENTS.md` that tools accept files as Base64 data gets an explicit exception for
`manage`, because the tool cannot work without local file access.

- **One way to run:** both modes use the same job. With `wait`, the call also forwards the progress of the job to the
  client. If the client gives up, the job continues, and `job_status` can still find it.
- **Where it runs:** all three tools run in the server process, which holds the state of the job, not in a worker
  process as other tools do. A thread of the server process drives the job, and sends the scanning and writing to the
  shared worker processes as separate tasks. The limit on worker processes still holds, and other calls can run between
  the tasks.
- **A worker process crashes:** this ends all tasks in the worker processes, also if another call caused it. The job
  then ends with the state `failed` and the summary so far. Starting it again completes the work.
- **Cancelling:** during the scan, the job stops before its next task, and nothing has been written yet. During writing,
  a plain copy stops at once, and its temporary file is deleted. A conversion or container is finished first, which can
  take a while, and the documentation says so. If a game was being replaced, its old files are put back (C6).
  `job_status` then returns the summary up to that point.
- **No worker processes:** if `concurrency.workers` is 0, the job does its work in the server process.
- **Configuration changes:** a job does not prevent the configuration from being reloaded. A reload first cancels the
  job in the way described above and waits for it. Other tools can be used in the meantime, but no new job can start.
  `job_status` gives the reload as the reason. New worker processes could have other plugins and options, so the job
  does not continue on them. Starting it again completes the work. `job_status` answers at any time, also while a reload
  waits for the job.
- **Limits:** one job runs at a time. Starting another returns an error with the ID of the running job. The result of
  the last job is kept until another job starts or the server stops. Stopping the server cancels the running job.

### Part E: Paths, containers, conversion and reflinks

#### E1. Path options

The path options other than `--dir-template` use igir's names, and are combined in the same order as in igir 5.8.1:

```text
[--dir-template]/[--dir-mirror or --dir-dat-mirror]/[--dir-dat-name]/[--dir-dat-description]/[--dir-letter]/[game folder]/<file>
```

| Option | Adds |
|---|---|
| `--dir-template` | the folders of the template, with its tokens replaced |
| `--dir-mirror` | the folders of the source of the first item in the DAT, or of the primary file without a DAT, relative to SOURCE; for a whole set without a DAT, the folders that its directory or archive is in |
| `--dir-dat-mirror` | the folders of the DAT, relative to the directory given with `--dat`; nothing for a database |
| `--dir-dat-name`, on by default without `--dir-template` | the DAT or platform name |
| `--dir-dat-description` | the description of the DAT, with `/` replaced by `-`; nothing if it has none |
| `--dir-letter`, with `--dir-letter-count` | the first letters of the name |
| `--dir-game-subdir never\|multiple\|always`, default `multiple` | the game folder |

The letter folder is made as in igir 5.8.1. It is the first letter of the game folder, or of the file name without its
extension if there is no game folder. `--dir-letter-count` sets another number of letters, from 1 to 255, and is a usage
error without `--dir-letter`. Letters are in upper case, short names are filled up with `A`, and any character other
than `A` to `Z` becomes `#`. Files that belong together always get the same letters if they have no game folder: those
of a disc image or of a ROM without a DAT use the name of the game, and files that a sheet names use the name of the
sheet.

`--dir-mirror` and `--dir-dat-mirror` fill the same place in the path, so giving both is a usage error, as in igir.

`--dir-template` takes the tokens of igir for data of the DAT and names of files, except for `{genre}`. igir takes them
in the output directory itself. An option of its own keeps TARGET a plain path, so that a folder with braces in its name
can be used, and so that the checks of TARGET (C6) do not depend on the games.

- The template is checked before the scan. An unknown token, an absolute path, a `.` or `..` folder, and a token that
  needs a DAT without one are usage errors. A known token without a value becomes `Unknown`.
- `{region}`, `{language}` and `{category}` can have several values. There is a copy for each combination, as in igir.
  Regions and languages are found by the code that the filters use, so that both always agree.
- `{outputBasename}`, `{outputName}` and `{outputExt}` are those of the main file for the whole game. In igir, they
  differ for each file, which would separate a sheet from its tracks.
- `{inputDirname}` is relative to SOURCE, as for `--dir-mirror`, so it cannot lead out of the target.
- The parsed data of managed databases records the names of the original files for `{datFileName}`.

igir's options that limit or group letter folders are left out. They make the folder of a game depend on all the other
games, so adding one ROM could move others, and the old copies would stay.

`--dir-dat-mirror` and `--dir-dat-description` are usage errors without a DAT. With `--dir-game-subdir never`, more
clashes are likely, and they are handled as in C5.

#### E2. Containers

`--container FORMAT` writes each game to one archive, named after the game. FORMAT is any archive format that FRIT can
write and that can hold several files. Formats such as gzip are not accepted.

- **Members** have the names they would have as loose files, in the order of the DAT. `WritableArchive` gets a method
  that creates an archive from named streams, because it can only be created from a path or another container today.

- **`--container-flag NAME=VALUE`** sets the creation flags that `frit container create` accepts. For example, `frit
  manage --container zip --container-flag type=zip SOURCE TARGET` writes ordinary ZIP archives.

- **Aliases:** two values of `--container` stand for a type of ZIP archive:

  | Alias | Same as |
  |---|---|
  | `--container torrentzip` | `--container zip --container-flag type=torrentzip` |
  | `--container rvzstd` | `--container zip --container-flag type=rvzstd` |

  - Everything else, such as the extension `.zip` and `--copy-containers`, works as with the long form. Giving an alias
    with another value for `type` is a usage error.
  - `--container zip` without a `type` keeps the default of FRIT, which is TorrentZip, or an ordinary ZIP archive if
    `frit-native-zip` is not installed. The aliases give an error in that case instead.
  - The aliases belong to `manage`. They are not IDs of container formats, so other commands do not accept them.

- **`--copy-containers none|always|valid`** controls when an existing container is copied directly instead of being
  rebuilt. The default is `valid`. In every mode, the container must hold exactly the files of the game, under the right
  names, and no patches may apply to them. The mode adds a further condition:

  | Mode | Further condition |
  |---|---|
  | `none` | never copied directly |
  | `always` | the container is in the format FORMAT |
  | `valid` | it is also a valid example of the output that was requested, including its creation flags |

  - `valid` matters for TorrentZip and RVZSTD, which are both ZIP files with a fixed layout. If TorrentZip is requested,
    an ordinary ZIP archive is rebuilt with `valid` and copied with `always`. This also applies to `--container zip`
    without a `type`, if its default is TorrentZip. If an ordinary ZIP archive is requested with `type=zip`, any ZIP
    archive is valid. In a format with no such variants, any archive is valid.
  - The check is the one FRIT uses to identify these archives today, and `WritableArchive` gets a public method for it.
    It covers the end record and the checksum of the central directory, but not how the members were compressed.
  - A container that is split into several files is never copied directly.
  - A container that can be copied directly is preferred as a source (C3).

- **`--container-exclude GLOB`** and **`--container-exclude-regex REGEX`** are compared with the name of each file. If
  any file of a game matches, the whole game is written as loose files. Globs ignore case, and their `*` also matches
  `/`. Regular expressions only ignore case with the `i` flag, as in `/pattern/i`.

- **MAME disks** are always written beside the archive, so that a game gives `<game>.zip` and `<game>/<disk>.chd`,
  because MAME looks for them as loose files. Excluding `*.chd` is not enough, because it would write all files of the
  game loose. Other disc images go into the container like any file, unless they are excluded, for example with
  `--container-exclude '*.chd'`. So do MAME disks that are converted (E3), because MAME cannot use them any more.

#### E3. Conversion

`--convert FROM=TO` converts ROMs of the format FROM to the format TO, both given as IDs. It can be repeated, with one
TO for each FROM. A conversion FRIT does not support is a usage error, found before the scan.

- A ROM is converted for each game that uses all of its files. The converted files are written to the target instead of
  copies of the originals. If a game uses only some of the files, they are copied without conversion, and the summary
  counts the ROM.
- The result is named after the game if it is the only output, and otherwise after the item. It gets the preferred
  extension of the format TO.
- If the result is the only output, it is treated as one file, also if the converter writes several. It therefore only
  gets a game folder with `--dir-game-subdir always`. This also applies to a whole set without a DAT.
- The converter writes to a temporary directory in the folder of the output, so that finished files can be renamed even
  if that folder is on another disk. Every file it writes there is published, the primary file last, because some
  formats have several files. The names of the additional files are known only then, so they are checked for clashes at
  this point. If one clashes, none of the files are published. If publishing one of them fails, the new files of this
  ROM are deleted again, and old files that they replaced are put back (C6).
- Conversion comes before containers, so a converted ROM can be put in an archive.
- The result usually does not match the DAT any more. This is documented.

#### E4. Reflinks

`--reflink auto|always|never` controls copies that share storage with the source until one of them changes. It applies
to outputs that are one unchanged file on disk, including containers copied directly.

- `auto`, the default, tries a reflink and falls back to a normal copy. `always` reports an error instead.
- Linux uses the `FICLONE` call, macOS uses `clonefile`, and Windows uses `FSCTL_DUPLICATE_EXTENTS_TO_FILE`, which works
  on ReFS. All three report an error if a reflink is not possible, so the option works in the same way on every system.
- The source check is the same as for a normal copy (C6). The copied data is not hashed in either case.
- Empty files are created without trying a reflink, as there is no data to share, and the attempt always fails.

Unless `never` is given, the later copies of a game (E1) are first tried as reflinks of the first copy written in the
same run, whatever its source is. This saves space, and extracting, packing or converting the data again.

- Files that were already present, were restored, or changed since they were written are not used, and neither is a
  converted ROM with files from an earlier run.
- If this fails, the output is written as if it was the first copy, and only that can be an error. An unsupported reflink
  is not tried again between the same filesystems, but this is recorded separately from reflinks of the source.
- Some versions of ZFS may refuse a reflink of a file that was only just written. This was not tested, and costs only
  space.

## Alternatives Considered

The behavior of other ROM managers was compared as a reference: igir 5.8.1, RomVault and oxyromon from their source
code, and clrmame from its manual. Only igir was also run, on small generated files, to check its paths, clashes and
handling of headers.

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
- **Cons:** With the first, no CHD can be organized against a Redump DAT. With the second, a game with a missing `.cue`
  is skipped if its image is to be converted.
- **Reason for Rejection:** Rejected by author. Images match by their tracks, and their sheets are not checked, as in
  oxyromon.

### Alternative H: Other handling of path clashes

- **Description:** The later file replaces the earlier one, as in clrmame and oxyromon, or gets a number added to its
  name, as in RomVault.
- **Pros:** Replacing needs no comparison between games. Numbering keeps every file.
- **Cons:** Replacing loses output that was just written. Numbered names do not match the DAT.
- **Reason for Rejection:** Rejected by author. The first game is kept and the other is skipped with a warning. igir is
  stricter: it reports an error and writes nothing for the whole DAT.

### Alternative I: One container per ROM

- **Description:** Each ROM file goes in its own archive.
- **Pros:** An archive never has to combine several sources.
- **Cons:** A game with several files is split over several archives.
- **Reason for Rejection:** Rejected by author. A game with several files should stay together in one archive.

### Alternative J: Moving, linking and a preview in the first version

- **Description:** `manage` can also move, hard link or symbolically link ROMs, and can show what it would do.
- **Pros:** Moving and linking need no extra disk space. A preview shows a wrong option before anything is written.
- **Cons:** Moving needs rules for when a source may be deleted. Links cannot be combined with conversion or containers.
  A preview must also show clashes, replaced files and conversions to be useful.
- **Reason for Rejection:** Rejected by author. The first version only copies, and by default replaces nothing.

### Alternative K: Fewer pull requests

- **Description:** One PR adds selection and copying together, and containers follow. The rest is added on demand.
- **Pros:** A usable command exists sooner, and no PR adds an interface that nothing uses yet.
- **Cons:** The PR that adds selection, assembly, planning, writing, the CLI and the MCP tools is large and hard to
  review.
- **Reason for Rejection:** Rejected by author. The requested scope includes the later parts, and each needs its own PR.

### Smaller choices

The author rejected each of these.

| Alternative | Reason for rejection |
|---|---|
| Add the final fallback format last | Files that a DAT lists would be skipped until then. |
| Always use a folder for loose games (RomVault, clrmame), or never use one (oxyromon) | A single file needs no folder, and several files of a game should stay together. This is igir's rule. `--dir-game-subdir` offers the others. |
| Write a ROM to only one of the entries it matches (oxyromon) | Other sets would stay incomplete. |
| A report file with one row per ROM | The summary has the counts and clashes, and the log has the rest. |
| A record of what each run wrote | A rerun works from the files that exist, so a record is not needed. |
| Letter folders with a limit or groups (igir) | The folder of a game would depend on the other games. Only `--dir-letter` and `--dir-letter-count` are added. |
| Replace characters that are unsafe on any platform by default | Names would differ from the DAT more than the target requires. `--portable-names` offers it. |
| Let an MCP job continue after the configuration is reloaded | New worker processes could have other plugins and options, so one run could follow two sets of rules. |
| A special flag for the final fallback format | Priorities already order the other tiers, and a second mechanism is not needed. The cost is that a format configured to 9999 joins the tier (A5). |
| Refuse links to directories in the target | Users can spread a collection over several disks in this way. Only links into the source are refused. |
| Put old files back only for converted sets, and replace the files of other games one by one | After an error, a game would have a mix of old and new files until the next run. |
| Copy a disc although its sheet no longer names its files | The copy would not work, although the run reports success. |
| Hash the data again while copying | The fingerprint of the source is checked, as the hash cache does. Hashing would also be needed in the scan without a DAT. |
| Skip compressed 3DS files, as files with a header | Their data is only compressed. The design keeps this possible (A2). |
| A list of unexpected files in the target | This is close to cleaning the target, which is a non-goal. |

## Risks & Mitigations

| Risk | How it is handled |
|---|---|
| Users rely on the unpatched match that PR 1 removes | It is released as a bug fix with a note. `--no-autopatch` still matches the stored data. |
| Scripts use the exit status of `rom info` to recognize ROMs | Release note, `--no-raw-fallback`, and the configuration option. |
| The final fallback format makes scans of unrelated files slower | Files are hashed only if the DAT has an item of the same size, or items without a size. It can be switched off. The documentation explains the cost. |
| The whole plan is held in memory | Only records and paths are kept, never file data. PR 11 measures memory use with a run over 100,000 small files, and reports it in the PR. |
| Where neither hard links nor a rename that never replaces is supported, another program can create a file between the check and the rename | Documented in PR 10. Linux supports such a rename on exFAT and FAT. |
| The report tools of the MCP server return other results | Every change is in the table in C1, in a release note and in the tests of PR 4. |
| `--default-dats` is removed | Release note. `default` as `DATPATH` does the same. |
| A file is changed but keeps its size, modification time and inode, so old hashes are used, or it is copied under the wrong name | Accepted. The documentation states what the cache expects. `rom verify` never uses the cache, and the cache can be turned off. |
| Worker processes wait for each other at the ROM cache | Reading takes no lock, and entries are written in batches. PR 6 measures the time with several processes. |
| A scan of more files than the ROM cache can hold only finds a part of them there (C8) | The new cache removes entries in small steps and without checking files, so such a scan is not slowed down. The documentation says how many ROMs fit. PR 6 measures such a scan. |
| A format priority above 9999 is in use, or another format is set to 9999 | Release note. The first is a clear error, and the effect of the second is documented (A5). |
| A name in a DAT leads out of the target | Such paths are refused, and the game is skipped with a warning (C4). |
| A link in the target leads into the source, so that source files could be replaced | The real path of every folder is checked before writing (C6). |
| An MCP client writes or replaces local files | The tools exist only with `mcp.local-files`, and nothing is replaced unless the call sets `overwrite`. |
| A damaged CHD with a valid header matches | Accepted. The summary counts such disks, and `rom verify` can check them (A4). |
| An interrupted run or an error leaves part of a game | Every file with its final name is complete, and a second run adds the rest (C6). |
| A run is killed while it replaces a game | The old files stay in the target under temporary names, and the documentation says how to restore them (C6). |
| Converted files no longer match the DAT | Documented. `mismatch` can still check them (C6). |
| Databases that overlap make `manage` write a ROM several times | The help and the documentation warn about it (D1). |

## Detailed Implementation Plan

### How to read this plan

Each PR below is one branch from `main`, opened after the PRs it depends on have been merged. The heading of each PR
gives its Conventional Commit subject. Paths are relative to the root of the repository.

| PR | Summary | Depends on |
|---|---|---|
| 1 | Match only the patched data | none |
| 2 | Say how derived views were made | 1 |
| 3 | Match MAME disks | 2 |
| 4 | Share the scan code | none |
| 5 | Select the matching hashes | 3, 4 |
| 6 | Take hashes from the ROM cache | 5, and PR 6 of [disk-cache.md](disk-cache.md) |
| 7 | Accept `default` and `db:` as DAT arguments | 4 |
| 8 | Add the final fallback format | 4 |
| 9 | Select and assemble games | 5, 7, 8 |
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

- **Proposed Changes**: In the default `match_views`, if the `patched` part reads from another data source than `raw`,
  it takes the place of the `raw` part and of the parts for single files (`file01`, `file02` and so on). If the source
  of either part is not known, they count as different. The `data` part is always kept. The docstrings of `match_views`
  and `ROMViewRole` are updated. `_hash_components`, `_storage_hash_paths` and `secondary_paths` use the views of the
  ROM today. They keep using the full list, without this rule, so their results do not change.
- **Why**: Plugins can have such a part. No format of FRIT outside `FlatROM` does, so their results do not change. RVZ,
  GCZ and similar images match only through `data`, so that part must be kept. Arcade sets take the hashes of their
  files from `match_views`, so they must be tested.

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
  - Fill both in the default `match_views`. `path` is set only if the stream presents a whole file unchanged. The
    derivation of the `data` part comes from a private class attribute, `_DATA_DERIVATION`, which is `EXTRACTED` unless
    a format changes it.
- **Why**: `manage` needs to accept some derived matches and refuse others (A2). The defaults keep third-party formats
  working.

#### 2. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Proposed Changes**: In `FlatROM`, the view of an unpatched ROM gets `path`, under the rule in item 1. The view of a
  patched ROM gets `PATCHED` and no `path`. `HeaderROM` sets `HEADER_REMOVED`, and also `PATCHED` if patches are
  applied.
- **Why**: Headered ROMs are the main case that `manage` refuses.

#### 3. `packages/frit-core/frit/core/rom/optical/base.py` (Modify)

- **Proposed Changes**: Views of tracks and images inside a disc image get `EXTRACTED`. Tracks stored as separate files
  are `STORED` views with their own `path`, but only if the stream is the unchanged file. If FRIT decodes the file, such
  as a CBN image named by a CUE sheet, the view is `DERIVED`, with `DECOMPRESSED` and no `path`. If the files are
  separate, `match_views` also returns the companion files (A2) in `auxiliary_files`, as `STORED` views.
- **Why**: The assembly rules treat a track file and a track inside an image differently (B3). A game that lists a
  `.sub`, `.sbi` or CD-TEXT file can only be complete if that file is matched (A2).

#### 4. Formats with their own views (Modify)

| Path | Value |
|---|---|
| `packages/frit-core/frit/core/formats/arcade/arcade.py` | `path` of each file of the set, which `_SetFile` has to make available |
| `packages/frit-core/frit/core/formats/atari/a7800.py` | `path` of each file, for dumps with a CDF descriptor |
| `packages/frit-core/frit/core/formats/amstrad/gx4000.py` | `HEADER_REMOVED`, for the cartridge data in a CPR file |
| `packages/frit-core/frit/core/formats/nintendo/gameboy.py` | `HEADER_REMOVED`, for data without the GBX footer |
| `packages/frit-core/frit/core/formats/nintendo/n3ds.py` | `DECOMPRESSED`, for the data of the ZCCI, ZCXI, Z3DSX and ZCIA formats |
| `packages/frit-core/frit/core/formats/nintendo/snes.py` | `path` of each file, for BML game folders |

- **Why**: A derived view with no derivation is not accepted. The formats whose views are intact files need only `path`.
  Headered ROMs of the same platforms are covered by `HeaderROM` (item 2). The footer of a GBX file and the RIFF
  structure of a CPR file count as headers, because the user's file has data that the DAT does not list.

#### 5. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**: `SubjectView` exposes `derivations` and `path`, and its `info` lists the derivations.
- **Why**: Match results are the input of the assembly code.

#### 6. `doc/PLUGIN_DEVELOPMENT.md` and `doc/DEVELOPERS.md` (Modify)

- **Proposed Changes**: Describe both fields, and say that a derived view should always state its derivation.
- **Why**: Authors of format plugins must set them for `manage`, which PR 11 documents.

#### 7. Tests (Modify)

- `tests/core/rom/test_base.py`, `tests/core/rom/test_flat.py`, `tests/core/rom/optical/test_base.py`,
  `tests/core/dat/test_match.py`, `tests/core/formats/amstrad/test_gx4000.py`, and the existing test modules of the
  other formats in the table: the values of both fields.
- `tests/core/rom/optical/test_base.py` and `tests/core/dat/test_match.py` also cover a CCD image with its `.sub` file,
  and a `.cue` sheet with an `.sbi` and a CD-TEXT file, each with a DAT that lists the file, one that does not, and one
  that lists another version of it. They also cover a `.cue` sheet that names a CBN image, and one that names a track in
  a compressed file.
- One test goes through every built-in format with test data, and fails if a `DERIVED` view has no derivation.

### PR 3: `feat(dat): match MAME disks by CHD header`

#### 1. `packages/frit-core/frit/core/rom/optical/chd/file.py` (Modify)

- **Proposed Changes**: Add a function that returns the overall SHA-1 from the header of a stream, or `None` if the
  stream does not start with a valid CHD header, or if the header has no overall SHA-1 or one that is all zeros. It uses
  `read_header()`, and keeps the position of the stream.
- **Why**: Only the header may be read. Opening the CHD would fail for unsupported codecs and missing parents (A4).

#### 2. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**:
  - `SubjectView` gets `disk_sha1`, which is computed on first use, and only for `STORED` views.
  - `item_matches_view()` compares a `DISK` item with `disk_sha1` only, and never with the hashes of the file. It never
    compares other items with `disk_sha1`.
  - `entry_kind()` gives `DERIVED` if an item matched by `disk_sha1`.
- **Why**: The SHA-1 of a disk in a DAT describes the contents of the CHD, not the file.

#### 3. `packages/frit-core/frit/core/dat/base.py`, `packages/frit-core/frit/core/dat/formats/frit_cache.py` (Modify)

- **Proposed Changes**:
  - The index lookup also looks up `disk_sha1` in the SHA-1 index. It does so before the test that skips files whose
    size is not in the DAT, in `hash_keys()` and `_match_entries()`. `_can_match()` sees only a summary of the DAT, so
    it returns true for a ROM with a `disk_sha1`.
  - An index counts as `unsized` only if it has an item that has no size, is not a disk, and records at least one hash.
  - The format of the DAT cache does not change. Existing caches already index the SHA-1 of disks and mark such DATs as
    `unsized`, so they give the same matches, but every file is still hashed against them.
- **Why**: Entries are found through the index before items are compared. Both classes have their own lookup. A new
  version of the format would make managed databases that are already parsed fail to open, and `frit db update` would
  not parse them again without `--force`.

#### 4. `packages/frit-core/frit/core/dat/diskcache.py` (Modify)

- **Proposed Changes**: Raise the parser revision (`_FORMAT_REVISIONS`) of the DAT formats that record disks.
- **Why**: Cached copies of these DATs are then made again, and scans no longer hash every file against them.

#### 5. Tests (Modify)

- **Files**: `tests/core/dat/test_match.py`, `tests/core/dat/test_base.py`, `tests/core/dat/test_diskcache.py`,
  `tests/core/dat/formats/test_frit_cache.py` and `tests/core/rom/optical/chd/test_file.py`.
- **Cases**:
  - a match using the existing files `tests/data/chd-raw.chd` and `tests/data/chd-hard-disk.chd`;
  - no match between a header SHA-1 and a normal item;
  - a truncated header, and a header SHA-1 that is all zeros;
  - a CHD that names a missing parent;
  - a DAT that lists a disk, where a file whose size is not in the DAT is still not hashed;
  - a CHD whose own size is not in the DAT, with the DAT and with its cached copy;
  - a cache that has `unsized` set because of a disk, as made before this change, which gives the same matches.

#### 6. Documentation (Modify)

- **Files**: `doc/user/cli/README.md`, `doc/user/mcp/README.md`, `doc/formats/dat/logiqx.md`,
  `doc/formats/dat/clrmamepro.md`, `doc/formats/dat/mame_listxml.md` and `doc/formats/dat/fdat.md`.
- **Proposed Changes**: Describe the match, that the data is not checked, and that `frit rom verify` can check it. The
  format pages are those of the formats that record disks. The description of the PR has a release note that recommends
  `frit db update --force` for managed databases that list disks, to make scans faster.
- **Why**: A damaged CHD can match, which users would not expect.

### PR 4: `refactor(frontend)!: share the scan code between the CLI and MCP`

#### 1. Tests of the report commands (Modify)

- **Files**: `tests/frontend/cli/rom/test_report.py`, `tests/frontend/cli/dat/test_report.py`,
  `tests/frontend/cli/lr/test_commands.py`, `tests/frontend/cli/ra/test_report.py` and
  `tests/frontend/mcp/tools/test_report.py`.
- **Proposed Changes**: As the first commit of the PR, add tests that record the full output of each report command and
  tool for one directory. The directory holds loose ROMs, an archive with several ROMs, a CUE sheet with tracks, a
  playlist, a file that several formats match equally well, a file that fails to load, and a ROM with a patch beside it.
- **Why**: They show that the CLI does not change, and make each change of the MCP tools visible. Later commits of the
  PR change the expected output of the MCP tools only as the table in C1 says.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/scan.py` (Create)

- **Proposed Changes**: Move from `_report.py`: `ScanOptions`, `ScanResult`, `ScanRequest`, `FormatChoiceRequired`,
  `ScanReport`, `best_formats()`, `load_rom()`, `scan_path()` and `run_scan()`, with the private helpers they use. In
  addition:
  - `ScanReport` holds the path and text of each error, not only their number. The text does not repeat the path.
    Logging an error is the task of the observer.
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
- **Proposed Changes**: Import the moved names from the shared modules. No aliases are left behind.
- **Why**: `_report` is private, so no other code can depend on the old names.

#### 6. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/report.py` and `packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py` (Modify)

- **Proposed Changes**: `scan_report()` calls the shared `run_scan()`, without worker processes, because the tool
  already runs in one. Its format chooser takes the ID that sorts first. Scanned ROMs no longer go through `ROMCache`.
  All report tools get an `autopatch` argument, true by default, and still return the list of errors. They are already
  in `LOCAL_ONLY_TOOLS`, so the argument cannot be used without local file access. No tool that accepts submitted files
  gets it. Worker code that only served the old loop is removed.
- **Why**: Goal 11.

#### 7. Tests and documentation (Create and Modify)

- `tests/frontend/_common/test_dat_load.py` (Create): loading in a worker, reuse between batches, order, a DAT that
  fails, and a database that was not fetched.
- `tests/frontend/_common/test_scan.py` (Create): the tests of `tests/frontend/cli/test__report.py` that cover moved
  code move here. Add tests for the observer and the MCP chooser.
- `tests/frontend/mcp/tools/test_report.py` (Modify): a scan does not change the contents of `ROMCache`.
- `tests/frontend/cli/test__report.py` (Modify): keeps the tests of prompts, progress and output.
- `doc/user/mcp/README.md` (Modify): state that the report tools find patches by themselves, that this needs local file
  access, and that files a client sends are never patched automatically. Also describe the other changes in the table in
  C1. The description of the PR has a release note about these changes.

### PR 5: `feat(dat): select the hashes used for matching`

#### 1. `packages/frit-core/frit/core/dat/types.py` (Modify)

- **Proposed Changes**: Add `MATCH_HASHES`, the 15 hashes of the FDAT registry, in this order: `sha3_512`, `blake2b`,
  `sha512`, `sha3_384`, `sha3_256`, `blake3`, `blake2b_256`, `blake2s`, `sha256`, `sha3_224`, `sha1`, `md5`, `xxh3_128`,
  `xxh3_64`, `crc32`.
- **Why**: A3. The order only decides which index is searched first, so it cannot change results.

#### 2. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**:
  - `MatchSubject(rom, hashes=FILE_HASHES)` checks the names, and exposes the selection as `hashes`.
  - `SubjectView` computes the selected hashes in one pass, with the existing hashing code of `rom/hash.py`.
  - `item_matches_view()` matches if the item records at least one selected hash, and every selected hash it records is
    equal.
  - A `DISK` item matches only if `sha1` is selected.
- **Why**: Goal 3 and A4.

#### 3. Databases with their own lookup (Modify)

- **Files**: `packages/frit-core/frit/core/dat/base.py`, `packages/frit-core/frit/core/dat/formats/frit_cache.py` and
  `packages/frit-core/frit/core/dat/retroachievements/database.py`.
- **Proposed Changes**:
  - Lookups use `subject.hashes`, in `base.py` and wherever `frit_cache.py` has its own. `disk_sha1` is looked up only
    if `sha1` is selected.
  - `weak`, which `base.py` sets, is true if only CRC32 and XXH3 hashes matched, alone or together.
  - The RetroAchievements database creates a new `MatchSubject`, which must get the selection of the original.
- **Check only**: `packages/frit-core/frit/core/dat/formats/ra_json.py` and
  `packages/frit-core/frit/core/dat/retroachievements/lookup.py`. The first uses the lookup of its base class, and the
  second needs the default selection.
- **Why**: Results must not depend on which database holds an entry. XXH3 is not a cryptographic hash, so a match by it
  deserves the same warning as CRC32.

#### 4. `packages/frit-core/frit/core/dat/collection.py` (Modify)

- **Proposed Changes**: Add a method that returns the databases in which no item records any of the given hashes. It
  reads the match index, not the entries.
- **Why**: It supplies the message about DATs that cannot match.

#### 5. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Proposed Changes**: `parse_hash_selection()` and `apply_hash_selection()` accept the set of allowed names and the
  default. The existing error for a hash whose package is missing is kept. An empty selection for `--match-hashes` is a
  usage error.
- **Why**: `--match-hashes` has the syntax of `rom info --hashes`, but other names and another default.

#### 6. Commands (Modify)

- `packages/frit-frontend-cli/frit/frontend/cli/util.py`: a shared `--match-hashes` option.
- `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py` and
  `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py`: use it, and print the message about DATs that record
  none of the selected hashes (A3). `dat report` passes the selection to its workers.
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
  while another is equal; no selected hash recorded; an empty selection; a disk with and without `sha1`; matches by
  CRC32 and XXH3 together; the same results as before without a selection; results from the disk cache equal to those
  from the DAT.

#### 8. Documentation (Modify)

- `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the option, and that every selected hash the DAT records must
  be equal.
- `doc/PLUGIN_DEVELOPMENT.md`: databases that implement `match_subject()` should read `subject.hashes`.
- `doc/designs/fdat.md`: the note that defers matching by the added hashes points to this design.

### PR 6: `fix(frontend): take the hashes of ROMs from the ROM cache`

This PR builds on PR 6 of [disk-cache.md](disk-cache.md), which adds the cache itself, its keys, and `cached_rom()` in
`frit.frontend._common.rom_cache`. It only adds what is left out there.

#### 1. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Proposed Changes**: `Hashes` gets a method that returns selected hashes of a match view, and keeps them with the
  others. `Hashes.preload()` and `Hashes.known()`, which already exist, cover them too. A view is identified by its
  part, name, role and size. The text for it in the cache starts with `match/`.
- **Why**: Code that reads `rom.hashes`, in FRIT and in plugins, then uses cached values without any change.

#### 2. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**: `SubjectView` gets its hashes through the new method of `Hashes`.
- **Why**: Views compute their own hashes today, which are lost with the view.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/rom_cache.py` (Modify)

- **Proposed Changes**: A form of `cached_rom()` for a batch of files, which looks them all up with
  `ROMDiskCache.lookup_many()`. The match level that a scan finds is stored with the selection.
- **Why**: Scans look up many files, and compare the match level with the one that the user asks for.

#### 4. Selected formats (Modify)

- **Proposed Changes**: All commands and tools of item 5 load a ROM in the format that the cache knows for it, instead
  of detecting the format again. A new argument that can change what is loaded is added to `LoadSettings`.
- **Why**: Detection is a large part of the time of a repeated scan.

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
  today.
- **If `manage` already exists**: `selection.py` and `write.py` in
  `packages/frit-frontend-common/frit/frontend/_common/` use the context manager as well, with tests: for matching (PR
  9), and for the hashes of clashes and of `--overwrite mismatch` (PR 11). If PR 6 is merged first, PRs 9 and 11 do
  this.
- **Why**: Goal 12. No other PR waits for PR 6, so the order is open.

#### 6. Tests (Modify)

- `tests/core/rom/test_hash.py`, `tests/core/dat/test_match.py`, `tests/frontend/_common/test_rom_cache.py`,
  `tests/frontend/_common/test_rom_info.py`, and the tests of each command and tool above.
- Cases: a second run reads no ROM data for hashing; adding a hash to the selection computes only that hash; a changed
  file, patch or track; a new plugin version; data below the cutoff; several processes; the cache turned off,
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
  list of values into database IDs and paths, removes repeated databases, and applies the rules of D1 for `db:all`. The
  result is one list in the order given, because the order decides which game comes first (B4). `dat_load.py` gets a
  function that loads one collection from this list. Its `_Sources` value has one setting for the disk cache today, so
  the author checks whether databases and paths in one list need separate settings.
- **Why**: Three commands and `manage` share these rules, and MCP `manage` needs them without `click`.

#### 2. `packages/frit-frontend-cli/frit/frontend/cli/dat/util.py` (Modify)

- **Proposed Changes**: A `click` parameter type that accepts the special values and otherwise acts like the existing
  `ArchivePath` type. `resolve_dat_path()` and `database_collections()` accept the parsed values.
- **Why**: Paths must keep their current checks and error messages.

#### 3. Commands that take `DATPATH` (Modify)

- **Files**: `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py` and
  `packages/frit-frontend-cli/frit/frontend/cli/dat/cache.py`.
- **Proposed Changes**: Use the new type for `DATPATH`. `dat match` and `dat report` first decide which argument is
  `DATPATH`, as they do today, and only then look at special values, so that a ROM named `default` still works. `dat
  match` has one `click` argument for both paths. It is read as text, and each path then gets the checks and messages of
  `ArchivePath`. For `db:ID` and `db:all`, `dat cache` reports that nothing was added, and succeeds. An unknown ID is an
  error. `dat report` loses its `--default-dats` option.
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
  `./default`, `dat match` with a ROM named `default`, and an unknown ID in all three commands.

#### 6. Documentation (Modify)

- `doc/user/cli/README.md`: the values, the replacement for `--default-dats`, the `./` form, and the warning about
  databases that overlap.
- `doc/PLUGIN_DEVELOPMENT.md` and `doc/databases/README.md`: `all` is reserved.

### PR 8: `feat(rom)!: add a final fallback format`

#### 1. `packages/frit-core/frit/core/types/format.py` (Modify)

- **Proposed Changes**:
  - Add `PRIORITY_LAST_RESORT`, with the value 9999. Registering a format with a higher priority raises `ValueError`.
  - `detect_format()` gets a third tier after the primary and fallback formats: the formats whose priority is
    `PRIORITY_LAST_RESORT`, whether set by the plugin or by the configuration. The tier is left out unless the new
    `last_resort` argument is true. A format in it that the caller lists by name is always checked.
  - The tier is checked only if no other format gave `POSSIBLE_MATCH` or better. This also applies with `return_all`,
    which then returns the results of the tier in addition to the others. `best_formats()` keeps them last.
  - For an archive, the tier is checked only if the archive holds exactly one file.
  - `FormatBase` gets the class parameter `any_extension`, false by default. If it is true, `file_extensions` must be
    empty. If it is false, an empty `file_extensions` is refused with the same error as today. For this, the field gets
    a default value in `_FormatMeta`, so that the general check in `MetaBase` skips it, and `FormatBase` checks it
    instead.
- **Why**: A5. `unknown-raw` has no extension to declare. An invented one would make FRIT list it as a format for that
  extension. An explicit parameter still catches formats that leave out their extensions by mistake. An archive with
  several files has a specific error in `rom info`, which the final fallback format must not hide. The result
  `UNDETECTABLE` cannot be used to recognize this case, because formats with several files also return it for an archive
  with one unknown file. Without an upper limit, a format could come after the final one.

#### 2. `packages/frit-core/frit/core/plugin.py` (Modify)

- **Proposed Changes**: The `priorities` option refuses values above `PRIORITY_LAST_RESORT`. The check goes beside the
  existing check of their type. This applies to every kind of plugin with this option.
- **Why**: A5. The user gets the same kind of error as for other invalid values, when the configuration is loaded.

#### 3. `packages/frit-core/frit/core/formats/fallback/raw.py` (Create)

- **Proposed Changes**: `UnknownRaw` is a `FlatROM` with these properties:
  - the ID `unknown-raw`, the name `Unrecognized file`, the platform `Unknown` and the media type
    `ROMMedia.DIGITAL_FILE`;
  - no extensions, with `any_extension` set to true;
  - no support for RetroAchievements or libretro;
  - support for softpatching;
  - `fallback` set to true, and the priority `PRIORITY_LAST_RESORT`;
  - a minimum size of 0.

  It has its own match method, which returns `POSSIBLE_MATCH` for every regular file, including an empty one. For an
  archive with exactly one file, it uses that file, whatever its extension is. Matching and loading both need this,
  because FRIT finds the file of a ROM in an archive by the extensions of the format, in `ROM._primary_member()` and in
  the registry. The class therefore overrides how the file is found.

- **Files**: also `packages/frit-core/frit/core/rom/flat.py` and `packages/frit-core/frit/core/rom/base.py`. A format
  that allows a size of 0 can have an empty `raw` part. Nothing changes for other formats.

- **Why**: The format itself. Empty files occur in some DATs and have valid hashes. Today, FRIT refuses to load an empty
  file, and a flat format without headers does not match a file with an unknown extension.

#### 4. `packages/frit-core/frit/core/formats/__init__.py` (Modify)

- **Proposed Changes**: Add `('fallback', 'raw')` to the list of built-in format modules.
- **Why**: Each module is provided by its own plugin, here `fallback_raw`.

#### 5. `packages/frit-core/frit/core/formats/AGENTS.md` (Modify)

- **Proposed Changes**: Add the tier for `PRIORITY_LAST_RESORT` before tier 1, and say that only `unknown-raw` may use
  it.
- **Why**: The priority rules list every tier.

#### 6. `packages/frit-config/frit/config/model.py` (Modify)

- **Proposed Changes**: Add `raw-fallback`, a boolean that is true by default, at the top level.
- **Why**: The CLI and MCP server share it.

#### 7. `packages/frit-frontend-common/frit/frontend/_common/scan.py` (Modify)

- **Proposed Changes**: `ScanOptions.last_resort`, which is true, false or not given. If it is true, it is passed to
  detection, and the final fallback format is also used when a file cannot be loaded in any format it matched. The
  failure is then logged at `INFO`. If it is false, `unknown-raw` is added to the excluded formats, so that a lower
  priority in the configuration does not turn it on. Commands without the option, such as `rom report`, do not give a
  value, and follow the configured priority.
- **Why**: A5.

#### 8. `packages/frit-frontend-common/frit/frontend/_common/rom_info.py` (Modify)

- **Proposed Changes**: Add the `raw-fallback` setting to the cache key. In the new cache, it is part of the selection
  key with its three states: on, off and not given. A selection with the final fallback format is not stored, unless
  the user named the format.
- **Why**: The same file gives different results with and without the final fallback format.

#### 9. Commands (Modify)

- `packages/frit-frontend-cli/frit/frontend/cli/util.py`: a `--raw-fallback/--no-raw-fallback` option that takes its
  default from the configuration, modelled on `autopatch_option()`.
- `packages/frit-frontend-cli/frit/frontend/cli/rom/util.py`: `get_rom()` gets a `last_resort` argument, off by default.
- `packages/frit-frontend-cli/frit/frontend/cli/rom/info.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py` and
  `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py`: use both. If the option is off, they exclude
  `unknown-raw` by its ID (A5).
- `packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/report.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py`: a `raw_fallback` argument for `rom_info`, `dat_match` and
  `dat_report`.
- **Why**: No other command changes, because the argument is off by default.

#### 10. Tests (Create and Modify)

- `tests/core/formats/fallback/test_raw.py` (Create): matching, hashes, patches and an empty file.
- `tests/core/types/test_format.py`, `tests/core/test_plugin.py`, `tests/core/test_builtin_formats.py`,
  `tests/data/builtin-formats.json`, `tests/frontend/_common/test_scan.py`, `tests/frontend/_common/test_rom_info.py`,
  `tests/config/test_model.py`, and the CLI and MCP tests of the affected commands (Modify).
- Cases: with its default priority, the format never appears without the argument; every other format is preferred, also
  with `return_all`; an archive with several files keeps its error; an archive with one unknown file works in `rom info`
  and `dat match`; `--no-raw-fallback` with a lower priority in the configuration; an empty file is still refused by
  other formats; the option overrides the configuration in both directions; a lower priority in the configuration turns
  the format on everywhere; another format set to 9999 joins the tier, and one set to 9998 does not; 10000 is refused; a
  format class with neither extensions nor `any_extension` is refused, and so is one with both; `unknown-raw` is not
  listed for any extension.

#### 11. Documentation (Modify)

- `doc/user/CONFIG.md`: the new option, the new tier in the table of format priorities, the highest value, and what
  happens to a format that is set to 9999.
- `doc/user/PLUGINS.md`: the `fallback_raw` plugin.
- `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the option, and the change to the exit status of `rom info`.
- `doc/formats/rom/fallback.md` and `doc/formats/README.md`: the format.
- `doc/PLUGIN_DEVELOPMENT.md`: the tier, and that plugins should not use it; the `any_extension` parameter.
- The description of the PR has a release note about the exit status, and one about the limit for priorities.

### PR 9: `feat(dat): assemble games from several sources`

#### 1. `packages/frit-core/frit/core/dat/assembly.py` (Create)

- **Proposed Changes**: The public assembly API (Part B). It does no file access.

  ```text
  MatchRecord:    source                                      any value that can be hashed and pickled
                  database, entry, item                       positions in the collection
                  part, path, role, derivations, matched      from the view and the match
                  disk                                        matched by the SHA-1 in a CHD header
                  size, image                                 image: the view is inside a disc image or compressed file
                  unreproducible                              extensions of the files the ROM cannot reproduce
                  sheet                                       the extension of the ROM's own sheet, if the sheet did
                                                              not match an item of this entry

  match_records(subject, matches, collection, source) -> tuple of MatchRecord

  GameAssembler(collection, accepted derivations)
      add(records)
      games()      -> AssembledGame values, in the order of B4
      incomplete() -> IncompleteGame values, in the same order
      unused()     -> for each source, an UnusedSource value

  AssembledGame:  database, entry, required items
                  items:  for each item, the records that supply it
                  images: the sources that supply every required item by themselves
                  direct: whether files that match directly are enough, without an image
  IncompleteGame: database, entry
                  missing: the required items that nothing supplies
  UnusedSource:   reasons: UnusedReason values, which say why the source was not used
                  entries: the entries it matched

  record_refusal(record, accepted derivations) -> the UnusedReason for which a record is ignored, or None
  SHEET_EXTENSIONS                                the extensions of the files that count as sheets
  ```

- **Details**:
  - The matches hold objects, so `match_records()` finds their positions in the collection, as `dat report` does today.
  - `unreproducible`, and whether the ROM has a sheet of its own, come from the subject.
  - `sheet` is set for each entry separately, because a sheet can match in one entry and not in another. All records of
    the entry have it, so the assembler knows about the sheet if only the tracks matched.
  - The order in which records are added must not change the result, because worker processes finish in any order.

- **Why**: Module users get whole-game matching, and `manage` needs it.

#### 2. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**: Move the list of required items out of `entry_kind()` into a public function,
  `required_items()`.
- **Why**: Both must agree on when an entry is complete (B2).

#### 3. Names that files share (Modify)

- **Files**: `packages/frit-core/frit/core/rom/base.py`, `packages/frit-core/frit/core/rom/optical/base.py`,
  `packages/frit-core/frit/core/rom/optical/mds.py`, `packages/frit-core/frit/core/rom/optical/isz.py`,
  `packages/frit-core/frit/core/formats/nintendo/gamecube.py`, `packages/frit-core/frit/core/formats/nintendo/wii.py`,
  `packages/frit-core/frit/core/formats/microsoft/xbox.py`, `tests/core/rom/optical/test_base.py`,
  `tests/core/formats/nintendo/test_gamecube.py`, `tests/core/formats/nintendo/test_wii.py` and
  `tests/core/formats/microsoft/test_xbox.py`.
- **Proposed Changes**: A new property of `ROM`, `renamable_files`, gives the files that can be renamed together. It
  maps the path of each to what follows the shared part of its name, such as `.wbf1` or `.part02.isz`. It is empty by
  default, which means that every file must keep its name. It covers the files that get the game name in C4. A second
  property, `unmovable_paths`, gives the secondary files that a copy of the ROM would not find, because a file refers to
  them by an absolute path, or through a folder that the copy does not have. `manage` skips such a ROM as `fixed-name`.
  By default, it checks the names of the views used for matching. `packages/frit-core/frit/core/formats/ibm/pc.py`
  overrides it for the backing files of disk images. Format plugins can override both properties.
- **Why**: C4. Only the code that finds the files knows whether a name is written in another file.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Create)

- **Proposed Changes**:
  - `SourceRef`: how to read the data of one file again. It holds the path, the format ID, the patches, the ROM part,
    which is `None` for an unchanged file, and the fingerprints of all files that are read. The worker collects these
    with `track_path_dependencies()`.
  - `SelectedFile`: name, size, the possible sources, and the hashes that matched, which are empty without a DAT. For a
    disc image in several files, it also says whether the file gets the game name, and with which ending, or must keep
    its name. It also says whether the file is a MAME disk, and whether it matched by the SHA-1 in its header only.
  - `SelectedGame`: group, name, kind, and files. The kind is a game put together from DAT items, a disc image copied
    whole for a DAT game, a detected ROM, or a detected whole set.
  - `SelectionResult`: the ordered games, the skipped files by reason, the incomplete games, and the errors.
  - The set of derivations that `manage` accepts, which is passed to `GameAssembler` (A2).
  - `select_with_dats()` and `select_by_detection()`, which both call `run_scan()` and return a `SelectionResult`.
  - The function that chooses between sources (C3).
- **Why**: C2. Later steps read only `SelectionResult`, so they do not depend on where it came from.
- **Details to follow**:
  - A whole set (`whole_set`) without a DAT gives one file for each file of the set, with its path in the set.
  - For tied formats with DATs, the worker loads the file in each format. If the conditions in C2 are met, it uses the
    format whose ID sorts first. Otherwise it returns the records and the claimed files of each format, and the main
    process calls `choose_format`. Only the files claimed by the chosen format count as part of a ROM. `ScanResult` in
    `packages/frit-frontend-common/frit/frontend/_common/scan.py` (Modify) gets the field `alternatives` for this,
    because it holds only format IDs for a tied file today. `cached_scan()` in the same module lets the worker match the
    ROMs of a batch together, and stores their hashes in the ROM cache at the end.
  - Worker processes load the DATs with `dat_load.py`, as in `dat report`, and return records only. The main process
    sends them the fingerprints of the DAT files. A worker that finds another fingerprint stops the run with `BAD_DAT`,
    because positions in the DAT would no longer agree.
  - The reasons for skipping, and their order, are those in D2. `clash` and `fixed-name` are added later, by `plan.py`
    (PR 11).

#### 5. `packages/frit-frontend-common/frit/frontend/_common/dat_filter.py` (Modify)

- **Proposed Changes**: Add a function that returns the names of those given filters that need data from a DAT.
- **Why**: Giving such a filter without a DAT is a usage error, on the CLI and in MCP.

#### 6. Tests (Create and Modify)

- `tests/core/dat/test_assembly.py` (Create):
  - Games: from several sources; every order of adding records; `nodump` items and samples; entries with no required
    items; a clone and its parent.
  - Images: extra tracks; a missing track; a missing `.cue`; an image that must not supply a single track.
  - Sheets with separate tracks, for each kind of sheet: one that matches, one that does not, one that matches in only
    one of two entries, and none; a `.ccd` sheet for a game that lists a `.cue`.
  - Derivations: refused ones; a stored view, a disk and a derived view, each without a derivation; a compressed ROM
    file, with `DECOMPRESSED` accepted and refused.
- `tests/core/dat/test_match.py` (Modify): `required_items()`.
- `tests/frontend/_common/test_selection.py` (Create):
  - Skipping and choosing: each reason for skipping; the choice of source; a sheet that matches preferred to one that
    does not; an archive with an unrecognized member.
  - Without a DAT: split images named after their first part; an arcade set in a directory and in an archive; two SNES
    game folders; the names of compressed files, with and without patches; games ordered by primary file; filters; no
    file read for hashing.
  - Playlists, with and without a DAT, and one that names a file outside SOURCE, which is not copied.
  - An archive inside another archive, which is not opened.
  - Tied formats: equal records; different records; equal records but different claimed files; without a DAT; a file
    claimed only by a format that is not chosen, which is still scanned.
  - Workers: a DAT that changes during the scan; equal results with no worker process and with several.
- `tests/frontend/_common/test_dat_filter.py` (Modify): the new function.

#### 7. `doc/DEVELOPERS.md` (Modify)

- **Proposed Changes**: Add `frit.core.dat.assembly` to the list of modules, with a short example.
- **Why**: It is public API.

### PR 10: `feat(util): publish output files without hard links`

#### 1. `packages/frit-core/frit/core/util.py` (Modify)

- **Proposed Changes**:
  - Add a private function that renames a file but never replaces one. It uses `ctypes` to call `renameat2` with
    `RENAME_NOREPLACE` on Linux, and `renameatx_np` with `RENAME_EXCL` on macOS. Both accept a directory descriptor, so
    the function supports `dir_fd`. Windows keeps its own rename. The function raises `FileExistsError` if the name is
    taken, and a separate error if the call is not supported. That is the case if the C library does not have it, or if
    it fails with `ENOSYS`, `EINVAL`, `ENOTSUP` or `EOPNOTSUPP`.
  - `publish_new_output()`: where hard links are not supported, call this function. Only if it is not supported either,
    check with `lstat` that the name is free, then rename. Both steps support `dir_fd` as well. A name that is taken is
    always an error, and never leads to the next method.
  - `new_output(replace=False)` and `publish_new_output(replace=False)`: if true, skip the check for an existing file,
    and publish with `replace_file()`. An existing directory or symbolic link is still an error. `replace` cannot be
    combined with `dir_fd`, because only archive extraction uses `dir_fd`, and it never replaces files.
  - Add a context manager that sets files aside, `set_aside_outputs()`. Inside the block, the caller sets files aside
    one at a time, each just before its replacement is published. A file that is set aside gets a temporary name in the
    same folder. If the block succeeds, it deletes them. If not, it deletes the files that took their place, and gives
    the old files their names back. The temporary names differ from those of unfinished files, and contain the original
    name if its length allows.
  - Update the docstrings with the remaining risk described in C7.
- **Why**: C7. Commands and tools publish the output of containers and of most converters with these functions, so those
  are not changed.

#### 2. `packages/frit-core/frit/core/formats/atari/a7800.py` and `tests/core/formats/atari/test_a7800.py` (Modify)

- **Proposed Changes**: The converter for CDF sets opens its target so that an existing file is an error.
- **Why**: It replaces an existing file today, unlike the other ways in which FRIT writes files.

#### 3. `packages/frit-frontend-cli/frit/frontend/cli/util.py` (Modify)

- **Proposed Changes**: Update the docstring that says publishing needs hard links.
- **Why**: It is no longer true.

#### 4. `tests/core/test_util.py` (Modify)

- **Proposed Changes**: Simulate missing hard links by making `os.link` fail with each error that `_links_unsupported()`
  recognizes. Then simulate a missing rename call in the same way, for each error that means it is not supported. Test a
  free name, an existing file, a file created just before publishing, replacement, and replacement of a directory and of
  a symbolic link. Test publishing without replacement with `dir_fd` as well. Test files that are set aside, then
  deleted or restored, and an error while restoring. Update the existing test that expects an error if hard links are
  not supported.

#### 5. `doc/user/cli/README.md` and `doc/user/mcp/README.md` (Modify)

- **Proposed Changes**: Replace the statement that output fails on such filesystems with the new behavior and its risk.
- **Why**: C7.

### PR 11: `feat(cli): add the manage command`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/output_path.py` (Create)

- **Proposed Changes**: Build output paths from a game and the path options, make them safe, and produce the key used to
  compare them (C4, C5). A `TargetRules` value holds which characters and lengths the target can store. `probe_target()`
  creates it by writing files to a temporary directory in the target.
- **Why**: One place decides every output path. The functions other than `probe_target()` do no file access, so the
  rules for every operating system can be tested on any system.

#### 2. `packages/frit-core/frit/core/dat/write.py` and `packages/frit-core/frit/core/dat/collection.py` (Modify)

- **Proposed Changes**: Make two pieces of existing code available to other modules of FRIT: the part of `output_name()`
  that makes one path component safe on every platform, and `_safe_member()`, which rejects paths that leave their
  directory.
- **Why**: `output_path.py` uses the first for `--portable-names` and for Windows, and the second for every name from a
  DAT, so FRIT does not get another copy of these rules. `_safe_member()` accepts an empty name, so `output_path.py`
  refuses empty names itself.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/plan.py` (Create)

- **Proposed Changes**: Turn a `SelectionResult` into a `Plan`: an ordered list of outputs, the clashes, and the final
  list of skipped files. An output holds its path, the games that need it, its `SourceRef`, the expected size, and the
  hashes that matched, if any. The planner calls a function it is given to hash files, and only if two outputs with the
  same path have the same size, and the hashes that matched do not already decide it (C5). A game is added to the plan
  only after all of its paths have been checked, including names that must stay the same (`fixed-name`).
- **Why**: No file is written before the clashes are known. The additional files of a conversion are the exception (E3).

#### 4. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Create)

- **Proposed Changes**:
  - `build_output(output, options)` reads the source and writes a temporary file in the folder of the output. It checks
    the size of the result and the fingerprints in the `SourceRef` with `path_dependencies_unchanged()`, and returns the
    temporary file or an error. It can run in a worker process.
  - `publish_output(built, options)` gives the temporary file its final name, and returns `written`, `replaced` or an
    error.
  - `run_plan(plan, options, observer)` calls both for each output in order, one output at a time, applies the rules in
    C6 for errors, for files that several games need and for replacing a game, and returns a `ManageSummary`. For loose
    files, it applies `--overwrite` before it calls `build_output()`, so a file that is kept is never built. It counts
    such a file as already present.
  - `check_space(output, options)` runs before `build_output()`. It uses `shutil.disk_usage()` on the real folder of the
    output, and does nothing if the length is unknown or `--no-space-check` is given.
  - For `mismatch`, the sizes are compared first. If they are equal, both files are hashed, and the hashes of the source
    are taken from the scan if it has them.
  - An error with `ENOSPC` or `EDQUOT`, from any write, deletes the temporary file and stops the run.
  - `check_directories(source, target)` refuses directories that overlap, after resolving symbolic links. A second
    function resolves the folder of each output before it is created or written to, and refuses it if it is in the
    source.
  - A source with patches is loaded again in the format recorded in its `SourceRef`, with the patches recorded there,
    not with those found at that moment.
- **Why**: C6. The CLI and MCP differ only in the observer. The MCP server runs `build_output()` in its worker
  processes.

#### 5. `packages/frit-frontend-common/frit/frontend/_common/manage.py` (Create)

- **Proposed Changes**: `ManageOptions`, which holds every option of the command, and `run_manage()`, which checks the
  options, resolves the DATs, and runs the scan, the plan and the writer. `check_options()` only does the checks, so that
  the MCP server can report wrong options before it starts a job. Frontends pass in a `ManageFrontend`, whose methods load
  managed databases, choose between tied formats, and show progress and warnings. By default, it shows nothing, and
  chooses with `first_format()`, which takes the ID that sorts first. `ManageSummary` can be turned into plain data
  for YAML, JSON and MCP, with these fields:

  | Field | Value |
  |---|---|
  | `games_written` | number of games of which at least one file was written or replaced, and all files of every planned copy are finished |
  | `files_written`, `files_replaced`, `files_present`, `files_not_attempted` | numbers of files |
  | `skipped` | for each reason in D2 that occurred, the number of files |
  | `incomplete` | a list of games, each with `group`, `name` and `missing`, the names of the missing items |
  | `clashes` | a list, each with `path` and `games`, a list of `group` and `name` |
  | `header_only_disks` | number of MAME disks that matched by the SHA-1 in their header only |
  | `not_converted` | number of ROMs that `--convert` names but that were copied (added in PR 15) |
  | `errors` | a list, each with `path` and `error` |
  | `stopped` | `null` if the run was completed, otherwise `disk-full`, `cancelled`, or `worker-lost` |

- **Why**: The rule for a missing `--dat` option (D1) and the usage errors must be the same in both frontends.

#### 6. `packages/frit-frontend-common/frit/frontend/_common/scan.py` (Modify)

- **Proposed Changes**: `ScanOptions` gets an excluded directory. A directory whose real path is in it is not scanned.
  `run_manage()` sets it to the target.
- **Why**: C6. The scan follows links to directories, so a link in the source could lead into the target.

#### 7. `packages/frit-frontend-cli/frit/frontend/cli/manage.py` (Create)

- **Proposed Changes**: The command with the options of D2 (the filters come from the existing `dat_filter_options()`),
  its help, its progress display and its summary. The help explains what happens without `--dat`, and recommends giving
  it.
- **Why**: D2.

#### 8. `packages/frit-frontend-cli/frit/frontend/cli/core.py` and `packages/frit-frontend-cli/frit/frontend/cli/util.py` (Modify)

- **Proposed Changes**: Add `manage` to `lazy_commands`, and `PARTIAL_FAILURE = 15` to `ExitStatus`.
- **Why**: Commands are loaded only when they are used.

#### 9. Tests (Create and Modify)

- `tests/frontend/_common/test_scan.py` (Modify): a link in the source that leads to the excluded directory, and one
  that leads to a folder in it.
- `tests/frontend/_common/test_output_path.py`: every row of the table in C4; the names of split images and of the files
  of each kind of sheet, including an `.sbi` file and both kinds of `.mds` sheet; absolute paths, `..` and drive
  letters; `/` in the names of DATs, platforms, games and items; reserved names; case and Unicode forms;
  `--portable-names` giving the same paths for every `TargetRules` value; names that are too long; a sheet that names
  files in a subfolder, through `..`, by an absolute path, and with characters the target cannot store; a Wii NFS image.
- `tests/frontend/_common/test_plan.py`: the three kinds of clash, a file with the path of a folder, a file that two
  games need, and hashing only for files with the same path and size.
- `tests/frontend/_common/test_write.py`:
  - Overwriting: each `--overwrite` mode; a directory or a link at an output path.
  - Changes after the scan: a source, a patch and a track.
  - Free space: too little before a file; an unknown length; `--no-space-check`; `ENOSPC` while writing, after which no
    temporary file remains.
  - Links and overlap: directories that overlap through a symbolic link; a link in the target to a folder in the source;
    a link in the target to another filesystem that cannot store the name of a file.
  - Games: an error in the second file, after which the first file remains; a file that two games need, when the first
    game fails and when the file itself fails; a game with several files that is replaced, and one where this fails at
    each file.
  - Other: patched output, with and without a DAT; a target that does not exist; a filesystem without hard links.
- `tests/frontend/_common/test_manage.py`: DATs configured or not, with and without `--dat`; two runs that give equal
  plans.
- `tests/frontend/cli/test_manage.py`: CUJs 1 to 6, every exit status, and the summary in every output format.

#### 10. Documentation (Create and Modify)

- `doc/user/cli/manage.md` (Create): a guide with examples, the reasons for skipping, `--overwrite`, how a run is
  resumed, how to recognize temporary files and restore old ones, that links in the target are followed, that a source
  must get a new modification time, inode or size when it is changed, and which igir version was used as a reference for
  names. It states that igir is not a specification.
- `doc/user/cli/README.md` (Modify): the command, the new exit status, and a link to the guide.
- `doc/PLUGIN_DEVELOPMENT.md` (Modify): `manage` does not accept derived views without a derivation, and counts them as
  `unsupported`.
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
  - A job uses `_CancellableExecutor` with the shared worker processes, and starts them if they do not exist yet. It
    runs in the server process only if `concurrency.workers` is 0.
  - The flag that cancels a job is created together with the worker processes, and passed to them when they start,
    because it cannot be sent with a task. It is cleared before each job. New worker processes get a new flag. It is a
    byte in shared memory without a lock. An event of `multiprocessing` has a lock, and a worker process that is killed
    while it holds the lock would block the server forever.
  - `JobManager.paused()` cancels a running job, records the reason, waits until the job has stopped, and refuses new jobs
    until the reload is finished.
  - If the worker processes are lost, the job ends as `failed` and keeps its summary so far. `ToolState` gets a method
    that drops the broken worker processes, so that the next call starts new ones.
  - The job tools read the state of a job without the configuration lock. `manage` does not hold this lock while it
    waits for the job.
  - `manage` waits for DATs that are being cached at the start of the server, as `dat_match` does.
- **Why**: A job outlives the call that started it, so it cannot hold the configuration lock as other tools do. The
  caching job for DATs is already cancelled in the same way.

#### 3. MCP tools (Create and Modify)

- **Files**: `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py` (Create) and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/__init__.py` (Modify).

- **Proposed Changes**: `manage`, `job_status` and `job_cancel`. `manage` builds a `ManageOptions` value and starts the
  job. All three return the same fields:

  | Field | Value |
  |---|---|
  | `job_id` | the ID of the job |
  | `state` | `running`, `cancelling`, `cancelled`, `failed` or `done` |
  | `reason` | why the job was cancelled or failed, such as `reload`, otherwise `null` |
  | `phase` | `scan` or `write` |
  | `completed`, `total` | progress in the current phase, in files; `total` is `null` if it is not known |
  | `summary` | the fields of `ManageSummary` once the job has ended; `null` before that, and if an error such as a damaged DAT left none |

  `job_cancel` returns at once, with the state `cancelling` if the job is still running. An unknown job ID is an error
  in `job_status` and `job_cancel`.

  `autopatch` is an argument that is true by default, because the option in the configuration is for the CLI only. Like
  the tool itself, it needs local file access. If the choice between tied formats matters (C2), the ID that sorts first
  is used.

- **Why**: D3.

#### 4. `packages/frit-frontend-mcp/frit/frontend/mcp/server.py` (Modify)

- **Proposed Changes**: Register the three tools so that they run in the server process and check `mcp.local-files`
  themselves, like `config_setup`. `manage` is asynchronous. With `wait`, it forwards progress with `report_progress()`
  at most once a second. A reload cancels the job and waits for it before it takes the write lock and loads plugins
  again.
- **Why**: `wrap_tool()` would run them in a worker process, which does not know the job. Only an asynchronous tool can
  report progress while it runs. A job must not run while its plugins are replaced, and other tools should not have to
  wait for it.

#### 5. Cancelling a run (Modify)

- **Files**: `packages/frit-frontend-common/frit/frontend/_common/scan.py`,
  `packages/frit-frontend-common/frit/frontend/_common/write.py` and
  `packages/frit-frontend-common/frit/frontend/_common/manage.py`.
- **Proposed Changes**: `run_scan()`, `run_plan()` and `run_manage()` get an optional `cancelled` function, which is
  checked before each new task. A plain copy also checks for it between blocks. In a worker process, the function reads
  the flag described in item 2. `run_scan()` raises `RunCancelled`, which holds the errors found so far.
- **Why**: Only jobs can be cancelled from outside.

#### 6. Tests (Create and Modify)

- `tests/frontend/_common/test_scan.py` and `tests/frontend/_common/test_write.py` (Modify): cancellation, also in the
  middle of a copy and while a game is being replaced.
- `tests/frontend/mcp/test_jobs.py` (Create): states, cancellation, the limit of one job, the result kept until the next
  job, no worker processes, a worker process that crashes, a job that is the first to need the worker processes, a
  second job after a cancelled one, and shutdown while a job runs.
- `tests/frontend/mcp/tools/test_manage.py` (Create): CUJ 7, `wait` with progress, a client that stops waiting,
  `job_status` and `job_cancel` with worker processes, and usage errors.
- `tests/frontend/mcp/test_server.py`, `tests/frontend/mcp/test_dispatch.py` and `tests/frontend/mcp/test_reload.py`
  (Modify): the names of the tools; that they are missing without `mcp.local-files`; a reload during a job, while which
  other tools answer and no job can start, and after which a second run completes the work.

#### 7. `packages/frit-frontend-mcp/AGENTS.md` (Modify)

- **Proposed Changes**: Add an exception for `manage` to the rule that tools MUST also accept files as Base64 data.
- **Why**: D3. The tool reads and writes local directories, so it is never available without local file access.

#### 8. `doc/user/mcp/README.md` (Modify)

- **Proposed Changes**: The three tools, the two ways to run, that a reload cancels the job, and that jobs are lost when
  the server stops.

### PR 13: `feat(frontend): add path options to manage`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/output_path.py` (Modify)

- **Proposed Changes**: The options, their order and the letter folder, as described in E1.
- **Why**: E1.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/selection.py` and `packages/frit-frontend-common/frit/frontend/_common/manage.py` (Modify)

- **Proposed Changes**: `SelectedGame` also holds the description of the DAT, and its folder relative to the directory
  given with `--dat`. `ManageOptions` gets the options and their usage errors.
- **Why**: The path functions do not read DATs.

#### 3. Frontends, tests and documentation (Modify)

- `packages/frit-frontend-cli/frit/frontend/cli/manage.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`: the options.
- `tests/frontend/_common/test_output_path.py`, `tests/frontend/_common/test_manage.py`,
  `tests/frontend/cli/test_manage.py` and `tests/frontend/mcp/tools/test_manage.py`: each option alone, all options that
  can be combined together, both mirror options, which is an error, and the letter folder for names that start with a
  digit, short names and non-Latin names.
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
- **Why**: These are the only variants FRIT writes. TorrentZip fixes the order of members itself, so the order of the
  DAT has no effect on it.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/plan.py` (Modify)

- **Proposed Changes**: An output can be an archive with members. Exclusions apply to whole games, and MAME disks become
  loose outputs. If an existing container can be copied directly, the output is one unchanged file. The path of an
  archive follows C4, and one archive counts as one output file, also if disks are written beside it. Clashes between
  members are found as for loose files.
- **Why**: E2. Deciding this in the plan keeps the writer simple.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Proposed Changes**: A container that can be copied directly becomes the first choice of source.
- **Why**: C3.

#### 5. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Proposed Changes**:
  - Write archives to a temporary directory beside the output, then publish them.
  - For `mismatch`, build the archive first and compare the two files.
  - For `invalid`, `verify_archive()` reads the existing archive, and compares its names, sizes and hashes with the plan.
- **Why**: C6. `invalid` avoids building an archive if the existing one holds the same files.

#### 6. Frontends (Modify)

- `packages/frit-frontend-common/frit/frontend/_common/manage.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/manage.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`: the options of E2 and `--overwrite invalid`. The
  options of E2 other than `--container` are usage errors without it. The CLI reads flags with the existing
  `parse_flags()`. The aliases `torrentzip` and `rvzstd` are resolved in a new shared module,
  `packages/frit-frontend-common/frit/frontend/_common/archive_output.py`, so that the CLI and MCP accept the same
  values. Its class `Packer` decides which games get an archive, and which existing archives are copied for them.
  `is_valid_output()` gets the flags after `check_flags()` has filled in the defaults.

#### 7. Tests (Modify)

- `tests/core/file/test_node.py`, `tests/core/file/container/test_zip.py`: both methods, for every writable archive
  format.
- `tests/frontend/_common/test_plan.py`, `tests/frontend/_common/test_write.py`, `tests/frontend/cli/test_manage.py` and
  `tests/frontend/mcp/tools/test_manage.py`: each `--copy-containers` mode with TorrentZip and ordinary ZIP files; an
  extra member; a member with another name; patches; exclusions; a game with a disk, for each value of
  `--dir-game-subdir`; a damaged archive with `invalid`; each alias, alone, with the same `type`, with another `type`,
  and without `frit-native-zip`; `--container zip` without a `type`.

#### 8. Documentation (Modify)

- `doc/user/cli/manage.md`, `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the options, the aliases, the default
  type of ZIP archive, and what `--copy-containers valid` does not check.
- `doc/PLUGIN_DEVELOPMENT.md`: both methods, for authors of container plugins.

### PR 15: `feat(frontend): convert ROMs in manage`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/plan.py` and `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Proposed Changes**: The plan marks outputs to convert, and gives their name from the game or item and the preferred
  extension of the target format. `build_output()` loads the ROM with
  its patches, and converts it in a temporary directory in the folder of the output. `publish_output()` publishes every
  file it finds there. Before that, it compares the new files with any that an interrupted conversion left behind, and
  does not publish those that are the same (C6). The additional files are checked for clashes when they are known. The
  rules of `--overwrite` for converted files (C6) are added: `never` looks for the primary file before anything is
  converted, and `invalid` loads the existing file in the target format with `verify_conversion()`.
- **Why**: E3. Only the converter knows how many files it writes.

#### 2. Publishing several files together (Modify)

- **Files**: `packages/frit-core/frit/core/util.py`, `packages/frit-core/frit/core/dat/write.py`,
  `packages/frit-frontend-mcp/frit/frontend/mcp/_io.py` and `tests/core/test_util.py`.
- **Proposed Changes**: Add `publish_outputs()` to `util.py`, beside `publish_new_output()`. It checks all targets,
  publishes the files of a temporary directory with the primary file last, and deletes those already published if a later
  one fails. `staged_outputs()` lists these files in the same order.
  It has an argument that allows files to be replaced. Old files are then set aside with the context manager from PR 10,
  the primary file first. `convert_collection()`, `ToolOutputs.files()` and `publish_output()` in
  `frit.frontend._common.write` use it. The primary file is optional, because `convert_collection()` has none. That
  function still removes the directory it created if it fails.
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
  `tests/frontend/mcp/tools/test_manage.py`:
  - Converting: a converter with one output file and one with several; a ROM used for two games, which is converted for
    both; a game that uses only some files of a ROM, which are copied and counted; conversion followed by a container.
  - Choosing: two tied formats of which `--convert` names one; an unsupported pair.
  - Errors: a failed conversion; a file that cannot be published after others of the same ROM were.
  - Existing files: each `--overwrite` mode with a readable, a damaged and a missing file, and with only one of several
    files present.
  - Interruption: a run that is killed after each file of a set is published, and then repeated, for a new set and for
    one that is being replaced, with `never` and `invalid`.
  - `tests/frontend/cli/test_manage.py` also covers CUJ 8.
- `doc/user/cli/manage.md` and `doc/user/mcp/README.md`: the option, and that the result usually does not match the DAT.

### PR 16: `feat(frontend): use reflinks in manage`

#### 1. `packages/frit-core/frit/core/util.py` (Modify)

- **Proposed Changes**: Add `reflink_file(source, target)`, which creates `target` as a reflink or raises an error that
  says it is not supported. Linux uses `fcntl.FICLONE`, and macOS uses `clonefile` through `ctypes`. Windows uses
  `FSCTL_DUPLICATE_EXTENTS_TO_FILE` through `ctypes`: the target first gets its full length, while it is marked as
  sparse, as this would otherwise allocate space for all of the data. The data is then shared in pieces of less than 4 GiB
  that are whole clusters. The end of the last piece is rounded up to a whole cluster, because the call refuses any other
  length. Other systems always raise the error. A failed call leaves no file.
- **Why**: E4. Python has no public function that fails if a reflink is not possible.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Proposed Changes**: For an output that is one unchanged file on disk, `reflink_output()` creates the temporary file
  with `reflink_file()`. Then check the fingerprint of the source, and publish it. If reflinks are not supported, `auto`
  copies normally, and `always` gives an error. `check_space()` runs only after a reflink has failed (C6). After the
  first failure for a pair of filesystems, `auto` does not try again.
- **Why**: E4. The temporary file keeps the rule that a file under its final name is complete.

#### 3. Frontends, tests and documentation (Modify)

- `packages/frit-frontend-common/frit/frontend/_common/manage.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/manage.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`: `--reflink`.
- `tests/core/test_util.py` and `tests/frontend/_common/test_write.py`: simulated success and failure on each system;
  too little free space, with a reflink that works and with one that fails. A test with real reflinks covers an empty
  file, files smaller and larger than a cluster, and sizes that are not whole clusters. It is skipped if the temporary
  directory does not support reflinks. On the Windows test system, it runs on `D:`, which is ReFS.
- `doc/user/cli/manage.md` and `doc/user/mcp/README.md`: the option and the systems it works on.

### Verification Plan

- **Required checks**: those listed in `AGENTS.md`, for every PR, with `reuse lint` last. This includes the runs with
  every supported Python version and with a free-threaded build.
- **Windows**: the full test suite runs on the Windows test system for every PR that changes Python code. PRs 10, 11, 14
  and 16 depend most on it.
- **macOS**: covered by CI. If CI cannot run the reflink test there, the PR says so.
- **Filesystems**: for PRs 10, 11 and 16, run the command by hand on Linux with the target on exFAT, on ext4, and on
  Btrfs or XFS with reflinks. These can be image files that are mounted for the test. Record the results in the PR, and
  say if one of them could not be tested. For PRs 11 and 15, also use a target in which a folder is a link to another
  filesystem, and convert a ROM into it.
- **Memory**: for PR 11, run `manage` on 100,000 small generated files, with and without a DAT, and record the highest
  memory use of the main process and of the workers.
- **No change to existing commands**: the tests recorded in PR 4 must pass without edits in every PR merged after it,
  except where this plan names a change. Within PR 4, only the expected output of the MCP tools changes. The other
  changes are the matching rules in PRs 1 and 3, the derivations and companion files in PR 2, the `warnings` list in PR
  5, the removed option in PR 7, and the final fallback format in PR 8.
- **Hash cache**: for PR 6, run `dat report` twice on a local collection. The second run must give the same report, and
  only read files whose hashes are below the cutoff (C8). Record both times, with one and with several worker processes, and the
  time of a run with the cache turned off. Also measure a scan of more files than the cache can hold.
- **Real collections**: for PRs 11 to 15, run `manage` on local ROMs and DATs that stay outside the repository. Then run
  `dat report` on the target, and check that every file written without conversion matches the entry it was written for.
  Run `manage` again, and check that it writes nothing.
- **Interruption**: stop a run while a file is being written, check that no incomplete file has a final name, and
  complete the run by repeating the command. Do the same while a game with several files is being replaced, and restore
  its old files as the documentation says.
- **Test run time and coverage**: as `AGENTS.md` and `tests/AGENTS.md` require.

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM.
