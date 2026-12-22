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
places, and give the same result every time it runs on the same input. It never deletes files, and it replaces existing
files only when `--overwrite` allows it.

The command is available in the CLI. The MCP server offers it as a tool when local file access is enabled.

The work also changes existing commands:

- matching uses only the patched data when patches are applied;
- users can choose which hashes are used for matching;
- DAT arguments accept `default` and the IDs of managed databases;
- a final fallback format gives hashes for files FRIT does not recognize.

It is split into 15 pull requests, so that most of these changes can be released before `manage` itself.

**Relation to igir:** igir 5.8.1 (source read at commit `b2c72fa`) was used as a reference when deciding how the command
should behave, together with clrmame, RomVault and oxyromon. It is not a specification. FRIT's behavior is defined here
and in FRIT's documentation, differs from igir in places, and does not follow later changes in igir.

## Glossary

- **DAT:** a catalog of known ROMs, published by groups such as No-Intro and Redump. In this document, the term includes
  the databases FRIT manages itself, unless stated otherwise.
- **Entry, or game:** one record in a DAT. It has a name and a list of items.
- **Item:** one file listed in an entry, with its name, size and hashes.
- **Dumped item:** an item the DAT does not record as `nodump`.
- **ROM:** what FRIT loads from a path. It can consist of several files, such as a `.cue` sheet with its tracks.
- **View:** one form of a ROM's data that can be compared with an item. Examples are the file as stored, the data after
  patches, the data after a header, and a track inside a disc image.
- **Container:** an archive that holds other files, such as a ZIP file.
- **Disc image:** a file that holds the data of a disc, possibly compressed, such as CHD, CSO or RVZ.
- **Selected hashes:** the hashes used for matching in one run.
- **Recognized:** identified by one of FRIT's formats other than the final fallback format.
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

## Goals

1. **Copy an organized collection.** `frit manage` copies every selected game to a predictable path, on the CLI and
   through MCP. Two runs on the same input and options choose the same files and paths.
2. **One selection interface.** DAT matching and format detection give their results in the same form. The code that
   plans and writes files does not depend on which was used.
3. **Exact matching of whole games.**
   - A game is selected when all of its dumped items are present, from any mix of sources.
   - An item matches when every selected hash the DAT records for it is equal, and at least one is recorded.
   - Files of a ROM that match no item do not affect the match, and are not copied.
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
9. **Safe writing.** Files are never deleted. By default, existing files are never replaced. Copying works on
   filesystems without hard links, and uses reflinks where they are supported and the data is unchanged.
10. **A full account of each run.** The summary counts every file that was skipped, by reason. Path clashes are always
    shown.
11. **Shared scan code.** The CLI and MCP use the same scan code, in `frit.frontend._common`.

## Non-Goals

- Moving, hard linking or symbolically linking ROMs.
- A preview or dry-run mode. A useful one needs more than a basic dry run, and nothing is deleted or replaced by
  default.
- Handling auxiliary files, including patched ROMs whose patched data is not in the DAT.
- Detecting trimmed ROMs.
- Output paths built from templates or tokens.
- Sorting for particular frontends, FPGA systems or flashcarts.
- Generating a DAT from a directory, or a DAT of missing games.
- Removing files from the target that are not in the DATs.
- Matching by RetroAchievements hashes, libretro CRCs or serial numbers.
- Matching the behavior of igir, or of any other ROM manager, in full.

## Open Questions

None at present. Questions from the concept review were settled while drafting the Technical Plan.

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

Nothing is written until the plan is complete. This is what makes games from several sources, a fixed meaning of
"first", and clash handling possible.

**Where the code lives:** assembly is public API in `frit.core.dat`, beside the matching it extends. Scanning, planning
and writing are in `frit.frontend._common`, which has no stable public interface. `frit.core` cannot import from it, so
assembly takes match results as plain data and knows nothing about files or output paths.

### Part A: Matching

#### A1. Patched data only

When a ROM has patches applied, `match_views` leaves out the unpatched data. This changes the default implementation in
`ROM` and the one in `FlatROM`; `HeaderROM` builds on `FlatROM`, so it follows. The unpatched data stays available as
the `raw` part.

`dat match`, `dat report` and their MCP equivalents then list the entry of the patched ROM instead of the unpatched one.
The help of `dat match` already describes this. Serial numbers and other identifiers do not change.

#### A2. How derived data was made

`ROMView` gets two new fields:

- `derivations`: a set of `ViewDerivation` values that say how the data differs from the stored file: `PATCHED`,
  `HEADER_REMOVED` or `EXTRACTED`. One view can have several, such as patched data without its header.
- `path`: the path of the file the view presents unchanged, or `None`.

`MatchKind` and `ROMViewRole` do not change, so `--min-match`, reports and MCP results keep their meaning. A `DERIVED`
view from a third-party format that gives no derivation is treated as unknown, and `manage` does not accept it.

| Match goes through | `MatchKind` today | Accepted by `manage` |
|---|---|---|
| the stored file | `EXACT` | yes |
| patched data | `DERIVED` | yes |
| data without its header or other added structure, patched or not | `DERIVED` | no, counted as `header` |
| a track or image inside a disc image | `DERIVED` | yes, if the image supplies the whole game (B3) |
| the SHA-1 in a CHD header, for a `disk` item | none | yes |
| a derived view with no stated derivation | `DERIVED` | no |

#### A3. Hash selection

- A new constant, `MATCH_HASHES`, lists the 15 hashes of the FDAT registry, strongest first. `FILE_HASHES` stays as the
  default selection, so results do not change when nothing is chosen.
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
- The match is `DERIVED`, because the data itself is not checked. A damaged CHD with a valid header therefore matches.
  `frit rom verify` can check the CHDs FRIT can decode, and the documentation says so.
- If SHA-1 is not selected, disks cannot match.

CHD formats supported by FRIT work as soon as this is merged. Any other CHD, including one whose parent is missing, is
not recognized as a ROM, so it works once the fallback format (A5) is added.

#### A5. Final fallback format

`unknown-raw` ("Unrecognized file") is a `FlatROM` with no headers and the platform `Unknown`. It matches every regular
file as `POSSIBLE_MATCH`, and supports patches as other flat formats do.

- Its priority value is above `PRIORITY_FALLBACK`, so any other format that matches is preferred.
- A new format flag, `last_resort`, keeps it out of autodetection unless the caller asks for it. `detect_format()` gets
  a `last_resort` argument that defaults to off, so module users and other commands see no change. Naming the format
  explicitly always works.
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
position of the DAT, the index of the entry and item, the view, its derivations, and the hashes that matched. The caller
adds its own `source` value, which the module passes through without reading it.

#### B2. When a game is complete

`GameAssembler` collects records and returns the complete games in order. It shares its rules with `entry_kind()`,
through one function that lists the required items of an entry:

- Items recorded as `nodump` and audio samples are not required, as today.
- An entry with no required items is never complete.
- Files of a ROM that match no item have no effect.
- Records whose derivations the caller does not accept are ignored, but counted by reason.

#### B3. Disc images

A disc image is copied whole, so it cannot supply single tracks to a game. It counts only if it supplies every required
item by itself, other than a `.cue` or `.gdi` sheet that FRIT would generate. An image with extra tracks still counts,
and its extra tracks are copied with it.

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

The scan code of the CLI moves to `frit.frontend._common.scan`, without `click` and `rich`. The report tools of the MCP
server then use it instead of their own loop. Frontends pass in what differs between them:

- **Tied formats:** a function that chooses a format. The CLI prompts, or counts an error if it cannot. The MCP server
  takes the format whose ID sorts first. `manage` does the same as the other commands in each.
- **Progress and errors:** functions that show them.

Existing commands keep their current results. That includes the MCP report tools detecting formats without patches,
which stays an option of the scan. Before the move, tests record the current output of each report command, to show that
it does not change.

#### C2. Selection

Both selections return the same thing: an ordered list of selected games, and a count of skipped files by reason. A
selected game has a group (the DAT or platform), a name, and a list of files. Each file has a name, a size, its hashes
and one or more sources.

**With DATs**, the scan matches each ROM in the worker processes, and `GameAssembler` builds the games.

**Without a DAT**, each recognized ROM is one game:

- Its group is its platform. Files FRIT recognizes only by structure, and unrecognized files when `--raw-fallback` is
  given, go under `Unknown`.
- Its name is the name of its primary file without the extension. For a split image, this is the first part, whichever
  part FRIT was given.
- Its files are its primary file and its secondary files, with their source names.
- Filters that work on names are applied to an entry built from that name. `--filter-category-regex`, `--no-device` and
  `--only-device` need data from a DAT, so giving one with no DAT is a usage error.

Playlists, such as M3U files, count as auxiliary files and are skipped. With a DAT, they are matched like any other
file, because some DATs list them.

#### C3. Choosing a source

When several sources hold the same data, the plan takes the first that applies:

1. files that match the items of the game directly, before a disc image that holds them;
2. files on disk, before members of a container;
3. the lowest path, compared by components.

#### C4. Output paths

One function builds every output path, relative to the target:

```text
[<DAT or platform name>/] [<game>/] <file>
```

| Output | File name | Game folder |
|---|---|---|
| file that is one DAT item | item name | if the game has more than one output file |
| disc image copied whole | game name + extension of the source | no |
| MAME disk | item name + `.chd` | if the game has more than one output file |
| file without a DAT | source name | if the ROM has more than one file |

It then makes the path safe:

1. A `/` in an item or game name separates folders. In a DAT or platform name it becomes `-`.
2. A path that is absolute, or has a `..` part or a drive letter, is refused. The game is skipped with a warning.
3. Characters the target cannot store become `_`. At the start of a run, `manage` tests this by creating files in a
   temporary directory in the target, so an exFAT card on Linux is handled as well as Windows. On Windows, reserved
   device names get a `_`, and trailing dots and spaces are removed.

#### C5. Clashes

Paths are compared after these changes, ignoring case and with Unicode normalized. A file with the same path as a folder
is also a clash.

- **Same data:** the file is written once. This is not a clash.
- **Different data within one game:** the game is skipped.
- **Different data in two games:** the first game is kept, and the other is skipped as a whole, so that no game is
  written in part.

#### C6. Writing

Outputs are written one at a time, in the order of the plan. Each file is written to a temporary file beside its final
path, and is renamed to its final name as soon as that file is finished. Files are renamed individually: `manage` does
not wait for the rest of the game, or for the end of the run. A file under its final name is therefore always complete,
but an interrupted run can leave a game with only some of its files.

- **Source check:** the fingerprint of the source (its size, modification time and inode) must be the same as during the
  scan. While copying, the data is hashed and compared with a hash from the scan. A mismatch is an error, and the file
  is not renamed to its final name.
- **Overlap:** before the scan, the source and target are resolved. The command stops if they are the same or one
  contains the other. The scan also never enters the target through a symbolic link.
- **Existing files:** `--overwrite` decides, as described in the table below. An existing directory or symbolic link at
  an output path is an error, and is never replaced.
- **Errors:** a full disk stops the run. After any other error, the remaining files of that game are skipped, and the
  run continues with the next game. Files of the game that already have their final names are kept, because `manage`
  never deletes output.

| `--overwrite` | Existing loose file | Existing container or converted file |
|---|---|---|
| `never` (default) | kept, without being read | kept, without being read |
| `always` | replaced | replaced |
| `mismatch` | replaced if its size or hashes differ from the data to write | the output is built first, and replaces the file if the two differ |
| `invalid` (from the containers PR) | same as `mismatch` | replaced if it cannot be read, or no longer holds the files of the game |

If a run is interrupted, running the same command again completes it, because files that exist are skipped.

#### C7. Publishing files

`new_output()` and `publish_new_output()` in `frit.core.util` get two changes:

- **Filesystems without hard links:** they check that the name is free, and then rename the finished file. Another
  program that creates the same file at that moment could have it replaced.
- **Replacement:** a `replace` argument publishes with `replace_file()`, which is atomic.

The first change applies to every FRIT command that writes files, not only `manage`. ROM converters and containers call
these functions themselves, so `manage` could not work on such filesystems otherwise. Filesystems with hard links keep
the current guarantee. The documentation of the limit in `doc/user/cli/README.md` is updated.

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
`--[no-]autopatch`, the filters of `dat report`, and the options that exclude ROM, patch, container and DAT formats.

The command prints a summary, in the output format the user selected:

- games written, and files written, replaced and already present;
- skipped files by reason;
- incomplete games;
- the clashes, each with both games and the path;
- the errors.

Clashes are also printed to standard error as they are found, whatever the log level is. Other skipped files are listed
in the log at `INFO`. Each file is counted once, under one of these reasons:

| Reason | Meaning |
|---|---|
| `unrecognized` | no format matched, and the fallback format was off |
| `unmatched` | the DATs do not list the data |
| `patched` | patches were applied, and the DATs do not list the patched data |
| `header` | only the data without its header is listed |
| `incomplete` | the file belongs only to games with missing files |
| `filtered` | the file belongs only to games left out by the filters |
| `duplicate` | another source with the same data was used |
| `clash` | the game was skipped because of a clash or an unsafe path |
| `auxiliary` | the file is a playlist, and there is no DAT |

A new exit status, `INCOMPLETE` (15), means that the run finished, but some files could not be read or written. Skipped
files do not count as failures. DAT errors use `BAD_DAT`.

#### D3. MCP

| Tool | Purpose |
|---|---|
| `manage` | starts a run. By default it returns a job ID at once. With `wait` set, it returns the summary when the run ends |
| `job_status` | reports the progress of a job, or its summary once it has ended |
| `job_cancel` | stops a job after the file being written |

All three need `mcp.local-files`. `manage` takes the same options as the CLI, and paths only: DAT data sent with the
call is not accepted.

- **One way to run:** both modes use the same job. With `wait`, the call also forwards the progress of the job to the
  client. If the client gives up, the job continues, and `job_status` can still find it.
- **Where it runs:** a thread of the server process drives the job, and sends the scanning and writing to the shared
  worker processes as separate tasks. The limit on worker processes still holds, and other calls can run between the
  tasks. The server already caches DATs in this way.
- **Configuration changes:** a job uses the options that applied when it started, and does not hold the configuration
  lock. When a reload replaces the worker processes, the job waits for its running tasks, then continues on the new
  ones.
- **Limits:** one job runs at a time. Starting another returns an error with the ID of the running job. The results of
  the last 16 jobs are kept until the server stops. Stopping the server cancels the running job.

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
| `--dir-letter`, with `--dir-letter-count`, `--dir-letter-limit`, `--dir-letter-group` | the first letters of the name |
| `--dir-game-subdir never\|multiple\|always`, default `multiple` | the game folder |

`--dir-dat-mirror` and `--dir-dat-description` are usage errors without a DAT. With `--dir-game-subdir never`, more
clashes are likely, and they are handled as in C5.

#### E2. Containers

`--container FORMAT` writes each game to one archive, named after the game. FORMAT is any archive format FRIT can write.
Formats that hold a single file, such as gzip, are not accepted, because a game can have several files.

- **Members** have the names of the loose files, in the order of the DAT. `WritableArchive` gets a method that creates
  an archive from named streams, because it can only be created from a path or another container today.

- **`--container-flag NAME=VALUE`** sets the creation flags that `frit container create` accepts.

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
  - A container that can be copied directly is preferred as a source.

- **`--container-exclude GLOB`** and **`--container-exclude-regex REGEX`** are compared with the name of each file. If
  any file of a game matches, the whole game is written as loose files.

- **MAME disks** are always written beside the archive, as `<game>/<disk>.chd`, because MAME looks for them as loose
  files. Excluding `*.chd` is not enough, because it would write all files of the game loose.

#### E3. Conversion

`--convert SOURCE=TARGET` converts ROMs of the format SOURCE to the format TARGET, both given as IDs. It can be
repeated, with one target for each source. A conversion FRIT does not support is a usage error, found before the scan.

- A ROM is converted if its files are used for one game only. The result replaces all of its files.
- The result is named after the game if it is the only output, and otherwise after the item. It gets the shortest
  extension of the target format.
- The converter writes to a temporary directory in the target. Every file it writes there is published, because some
  formats have several files.
- Conversion comes before containers, so a converted ROM can be put in an archive.
- The result usually does not match the DAT any more. This is documented.

#### E4. Reflinks

`--reflink auto|always|never` controls copies that share storage with the source until one of them changes. It applies
to outputs that are one unchanged file on disk, including containers copied directly.

- `auto`, the default, tries a reflink and falls back to a normal copy. `always` reports an error instead.
- Linux uses the `FICLONE` call and macOS uses `clonefile`. On Windows, recent versions share storage in the system's
  own file copy function where the filesystem supports it, but FRIT cannot tell whether that happened. `always` is
  therefore not available there.
- A reflink does not read the data, so only the fingerprint of the source is checked, not its hash.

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
- **Reason for Rejection:** Rejected by author. The CLI asks, as it does today.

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
- **Reason for Rejection:** Rejected by author. Images match by their tracks, and generated sheets are not checked, as
  in oxyromon.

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
- **Reason for Rejection:** Rejected by author. The requested scope includes the later parts, and each needs its
  own PR.

### Smaller choices

| Alternative | Reason for rejection |
|---|---|
| Add the final fallback format last | Rejected by author: files that a DAT lists would be skipped until then. |
| Always, or never, use a folder for loose games (RomVault and clrmame; oxyromon) | Rejected by author: igir's rule was preferred. `--dir-game-subdir` offers the others. |
| Write a ROM to only one of the entries it matches (oxyromon) | Rejected by author: other sets would stay incomplete. |
| A report file with one row per ROM | Rejected by author: the summary has the counts and clashes, and the log has the rest. |
| A record of what each run wrote | Rejected by author: a rerun works from the files that exist, so a record is not needed. |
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
| 6 | Accept `default` and `db:` as DAT arguments | none |
| 7 | Add the fallback format | 4 |
| 8 | Select and assemble games | 2, 3, 4, 5, 6, 7 |
| 9 | Publish files without hard links | none |
| 10 | Add `frit manage` | 8, 9 |
| 11 | Add the MCP tools | 10 |
| 12 | Add the path options | 11 |
| 13 | Write containers | 12 |
| 14 | Convert ROMs | 13 |
| 15 | Use reflinks | 13 |

Rules that apply to every PR:

- Documentation and tests are part of the PR that changes the behavior, as `AGENTS.md` requires.
- New Python files use the `GPL-3.0-or-later` header. Files under `doc/` are already covered by `REUSE.toml`.
- From PR 12 on, each PR adds its options to the CLI, the MCP tool and their documentation together, so the two never
  differ.
- Test data is synthetic. No test needs the network, real ROMs or real DATs.
- New data classes are frozen, keyword-only and use slots, as elsewhere in FRIT. Everything sent between processes can
  be pickled.

### PR 1: `fix(rom): match only the patched data of patched ROMs`

#### 1. `packages/frit-core/frit/core/rom/base.py` (Modify)

- **Proposed Changes**:
  - Move the unpatched views, which are now built at the start of `match_views`, to a private property, `_stored_views`.
  - `match_views` returns `_stored_views` if no patches are applied, and otherwise only the view of `patched`.
  - `_hash_components` reads `_stored_views` instead of `match_views`.
  - Update the docstrings of `match_views` and `ROMViewRole`.
- **Why**: This is the default for all formats (A1). `_hash_components` describes the files as stored, so its result
  must not change with matching.

#### 2. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Proposed Changes**: The same change in `FlatROM`. `HeaderROM` keeps adding its `data` view, which is already
  patched.
- **Why**: `FlatROM` has its own implementation. The formats that extend it (`gx4000.py`, `gameboy.py`, `snes.py`,
  `a7800.py`) call `super()` or read patched data, so they need no change beyond a check in review.

#### 3. `packages/frit-core/frit/core/formats/arcade/arcade.py` and `packages/frit-core/frit/core/rom/optical/base.py` (Check only)

- **Proposed Changes**: None expected. Neither format applies patches. Change them only if a test shows otherwise.
- **Why**: They override `match_views`, so the author of the PR needs to rule them out.

#### 4. Tests (Modify)

- `tests/core/rom/test_flat.py`: `test_match_views_patched` expects only the patched view. Add a patched ROM with a
  copier header.
- `tests/core/rom/test_base.py`: the default implementation, and `_hash_components` with and without patches.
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
  - Add the `ViewDerivation` enumeration: `PATCHED`, `HEADER_REMOVED`, `EXTRACTED`.
  - Add `derivations: frozenset[ViewDerivation]`, empty by default, and `path: Path | None`, `None` by default, to
    `ROMView`.
  - Fill both in the default `match_views`. `path` is set only if the stream presents a whole file unchanged.
- **Why**: `manage` needs to accept some derived matches and refuse others (A2). The defaults keep third-party formats
  working.

#### 2. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Proposed Changes**: `FlatROM` sets `path` and `PATCHED`. `HeaderROM` sets `HEADER_REMOVED`, and also `PATCHED` if
  patches are applied.
- **Why**: Headered ROMs are the main case that `manage` refuses.

#### 3. `packages/frit-core/frit/core/rom/optical/base.py` (Modify)

- **Proposed Changes**: Views of tracks and images inside a disc image get `EXTRACTED`. Tracks stored as separate files
  get their own `path`.
- **Why**: The assembly rules treat a track file and a track inside an image differently (B3).

#### 4. Formats with their own views (Modify)

| Path | Value |
|---|---|
| `packages/frit-core/frit/core/formats/arcade/arcade.py` | `path` of each file of the set |
| `packages/frit-core/frit/core/formats/atari/a7800.py` | `HEADER_REMOVED` |
| `packages/frit-core/frit/core/formats/amstrad/gx4000.py` | `HEADER_REMOVED`, for the cartridge data in a CPR file |
| `packages/frit-core/frit/core/formats/nintendo/gameboy.py` | `HEADER_REMOVED`, for data without the GBX footer |
| `packages/frit-core/frit/core/formats/nintendo/snes.py` | `HEADER_REMOVED` |

- **Why**: A derived view with no derivation is not accepted. The footer of a GBX file and the RIFF structure of a CPR
  file count as headers, because the user's file has data that the DAT does not list.

#### 5. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**: `SubjectView` exposes `derivations` and `path`, and its `info` lists the derivations.
- **Why**: Match results are the input of the assembly code.

#### 6. `doc/PLUGIN_DEVELOPMENT.md` and `doc/DEVELOPERS.md` (Modify)

- **Proposed Changes**: Describe both fields, and say that `manage` ignores derived views without a derivation.
- **Why**: Authors of format plugins must set them to have their formats organized.

#### 7. Tests (Modify)

- `tests/core/rom/test_base.py`, `tests/core/rom/test_flat.py`, `tests/core/rom/optical/test_base.py`,
  `tests/core/dat/test_match.py`, `tests/core/formats/amstrad/test_gx4000.py`, and the existing test modules of the
  other formats in the table: the values of both fields.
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

- **Proposed Changes**: The index lookup also looks up `disk_sha1` in the SHA-1 index.
- **Why**: Entries are found through the index before items are compared. Both classes have their own lookup.

#### 4. Tests (Modify)

- `tests/core/dat/test_match.py`, `tests/core/dat/test_base.py`, `tests/core/dat/formats/test_frit_cache.py` and
  `tests/core/rom/optical/chd/test_file.py`: a match using the existing files `tests/data/chd-raw.chd` and
  `tests/data/chd-hard-disk.chd`; no match between a header SHA-1 and a normal item; a truncated header; a CHD that
  names a missing parent.

#### 5. Documentation (Modify)

- **Files**: `doc/user/cli/README.md`, `doc/user/mcp/README.md`, `doc/formats/dat/logiqx.md`,
  `doc/formats/dat/clrmamepro.md`, `doc/formats/dat/mame_listxml.md` and `doc/formats/dat/fdat.md`.
- **Proposed Changes**: Describe the match, that the data is not checked, and that `frit rom verify` can check it. The
  format pages are those of the formats that record disks.
- **Why**: A damaged CHD can match, which users would not expect.

### PR 4: `refactor(frontend): share the scan code between the CLI and MCP`

#### 1. Tests of the report commands (Modify)

- **Files**: `tests/frontend/cli/rom/test_report.py`, `tests/frontend/cli/dat/test_report.py`,
  `tests/frontend/cli/lr/test_commands.py`, `tests/frontend/cli/ra/test_report.py` and
  `tests/frontend/mcp/tools/test_report.py`.
- **Proposed Changes**: As the first commit of the PR, add tests that record the full output of each report command and
  tool for one directory. It holds loose ROMs, an archive with several ROMs, a CUE sheet with tracks, a playlist, a tied
  format, a file that fails to load, and an autopatched ROM.
- **Why**: They show that the move changes nothing.

#### 2. `packages/frit-frontend-common/frit/frontend/_common/scan.py` (Create)

- **Proposed Changes**: Move from `_report.py`: `ScanOptions`, `ScanResult`, `ScanRequest`, `FormatChoiceRequired`,
  `ScanReport`, `best_formats()`, `load_rom()`, `scan_path()` and `run_scan()`. In addition:
  - `ScanOptions.detect_patches` says whether autopatching is used during detection. The CLI sets it, and MCP does not.
  - `run_scan()` takes a `choose_format` function and a `ScanObserver`, which has methods for the start, progress, an
    error and the end. The default observer does nothing.
  - An optional `cancelled` function is checked before each new task.
- **Why**: C1. The module must not import `click`, `rich` or `mcp`.

#### 3. `packages/frit-frontend-cli/frit/frontend/cli/_report.py` (Modify)

- **Proposed Changes**: Keep `_ScanDisplay`, `_FormatChooser`, `_scan_progress`, `REPORT_FORMAT_OPTION`,
  `report_output()` and `write_report()`. The display becomes a `ScanObserver`, and the chooser becomes the
  `choose_format` function. A small `run_scan()` wrapper passes both to the shared function.
- **Why**: Prompts and progress bars belong to the CLI. The wrapper keeps the report commands short.

#### 4. Report commands (Modify)

- **Files**: `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/rom/report.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/lr/report.py` and
  `packages/frit-frontend-cli/frit/frontend/cli/ra/report.py`.
- **Proposed Changes**: Import the moved names from the shared module.
- **Why**: No aliases are left behind, because `_report` is private.

#### 5. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/report.py` and `packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py` (Modify)

- **Proposed Changes**: `scan_report()` calls the shared `run_scan()`. Its format chooser takes the ID that sorts first.
  Worker code that only served the old loop is removed.
- **Why**: Goal 11.

#### 6. Tests and documentation (Create and Modify)

- `tests/frontend/_common/test_scan.py` (Create): the tests of `tests/frontend/cli/test__report.py` that cover moved
  code move here. Add tests for the observer, cancellation and the MCP chooser.
- `tests/frontend/cli/test__report.py` (Modify): keeps the tests of prompts, progress and output.

### PR 5: `feat(dat): select the hashes used for matching`

#### 1. `packages/frit-core/frit/core/dat/types.py` (Modify)

- **Proposed Changes**: Add `MATCH_HASHES`, the 15 hashes of the FDAT registry, strongest first. Among hashes of equal
  length, the order is SHA-3, BLAKE3, BLAKE2, SHA-2. XXH3 and CRC32 come last.
- **Why**: A3. The order only decides which index is searched first, so it cannot change results.

#### 2. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Proposed Changes**:
  - `MatchSubject(rom, hashes=FILE_HASHES)` checks the names, and exposes the selection as `hashes`.
  - `SubjectView` computes the selected hashes in one pass.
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
  default. The error for a hash whose package is missing names the package.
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
- Cases: every hash on its own; one selected hash that differs while another is equal; no selected hash recorded; the
  same results as before without a selection; results from the disk cache equal to those from the DAT.

#### 8. Documentation (Modify)

- `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the option, and that all recorded hashes must be equal.
- `doc/PLUGIN_DEVELOPMENT.md`: databases that implement `match_subject()` should read `subject.hashes`.
- `doc/designs/fdat.md`: the note that defers matching by the added hashes points to this design.

### PR 6: `feat(cli): accept default and database IDs as DAT arguments`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/dat_source.py` (Create)

- **Proposed Changes**: A parser that turns one argument into a value of one of these kinds: path, `default`, one
  database, all databases, or `none`. The caller says whether `none` is accepted. A second function turns an ordered
  list of values into database IDs and paths, removes repeated databases, and applies the rules of D1 for `db:all`.
- **Why**: Three commands and `manage` share these rules, and MCP `manage` needs them without `click`.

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
- **Why**: D1.

#### 4. `packages/frit-core/frit/core/dat/plugin.py` (Modify)

- **Proposed Changes**: Reject a database plugin with the ID `all`.
- **Why**: `db:all` would otherwise have two meanings.

#### 5. Tests (Create and Modify)

- `tests/frontend/_common/test_dat_source.py` (Create): parsing, order, repeated databases, `none` with other values,
  and no available database.
- `tests/frontend/cli/dat/test_match.py`, `tests/frontend/cli/dat/test_report.py`,
  `tests/frontend/cli/dat/test_cache.py`, `tests/frontend/cli/dat/test_util.py` and `tests/core/dat/test_plugin.py`
  (Modify). Cases include `dat report default` scanning a directory of that name, `./default`, and an unknown ID in all
  three commands.

#### 6. Documentation (Modify)

- `doc/user/cli/README.md`: the values, the `./` form, and the warning about databases that overlap.
- `doc/PLUGIN_DEVELOPMENT.md` and `doc/databases/README.md`: `all` is reserved.

### PR 7: `feat(rom): add a fallback format for unrecognized files`

#### 1. `packages/frit-core/frit/core/types/format.py` (Modify)

- **Proposed Changes**:
  - Add `PRIORITY_LAST_RESORT`, with the value 2000, and the `last_resort` format flag, off by default.
  - `detect_format(last_resort=False)` leaves out formats with the flag unless the argument is true or the caller lists
    the format by name.
  - With the argument, these formats are checked only if no other format gave a match. They are not checked if another
    format returned `UNDETECTABLE`.
- **Why**: A5. `UNDETECTABLE` means that the file is an archive with several candidates, for which `rom info` has a
  specific error. The fallback must not hide it.

#### 2. `packages/frit-core/frit/core/formats/fallback/raw.py` (Create)

- **Proposed Changes**: `UnknownRaw`, a `FlatROM` with the ID `unknown-raw`, the name `Unrecognized file`, no
  extensions, the platform `Unknown`, no RetroAchievements or libretro support, softpatching, and both the fallback and
  last-resort flags. It matches every regular file, including an empty one, as `POSSIBLE_MATCH`.
- **Why**: The format itself. Empty files occur in some DATs and have valid hashes.

#### 3. `packages/frit-core/frit/core/formats/__init__.py` (Modify)

- **Proposed Changes**: Add `('fallback', 'raw')` to the list of built-in format modules.
- **Why**: Each module is provided by its own plugin, here `fallback_raw`.

#### 4. `packages/frit-core/frit/core/formats/AGENTS.md` (Modify)

- **Proposed Changes**: Add the last-resort tier above tier 1, and say that only `unknown-raw` may use it.
- **Why**: The priority rules list every tier.

#### 5. `packages/frit-config/frit/config/model.py` (Modify)

- **Proposed Changes**: Add `raw-fallback`, a boolean that is true by default, at the top level.
- **Why**: The CLI and MCP server share it.

#### 6. `packages/frit-frontend-common/frit/frontend/_common/scan.py` (Modify)

- **Proposed Changes**: `ScanOptions.last_resort`. If set, it is passed to detection, and the fallback format is also
  used when a file cannot be loaded in any format it matched. The failure is then logged at `INFO`.
- **Why**: A5.

#### 7. `packages/frit-frontend-common/frit/frontend/_common/rom_info.py` (Modify)

- **Proposed Changes**: Add the setting to the cache key, and increment `_REPORT_COMPATIBILITY`.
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
  candidates keeps its error; the option overrides the configuration in both directions.

#### 10. Documentation (Modify)

- `doc/user/CONFIG.md`: the new option.
- `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the option, and the change to the exit status of `rom info`.
- `doc/formats/rom/fallback.md` and `doc/formats/README.md`: the format.
- `doc/PLUGIN_DEVELOPMENT.md`: the flag, and that plugins should not use it.
- The description of the PR has a release note about the exit status.

### PR 8: `feat(dat): assemble games from several sources`

#### 1. `packages/frit-core/frit/core/dat/assembly.py` (Create)

- **Proposed Changes**: The public assembly API (Part B). It does no file access.

  ```text
  MatchRecord:    source (any value), database, entry, item   positions in the collection
                  part, path, derivations, matched            from the view and the match
                  size, image                                 image: the view is inside a disc image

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
  - `SelectedFile`: name, size, hashes, and the possible sources. `SelectedGame`: group, name, kind (DAT game, disc
    image or detected ROM), and files.
  - `SelectionResult`: the ordered games, the skipped files by reason, the incomplete games, and the errors.
  - `select_with_dats()` and `select_by_detection()`, which both call `run_scan()` and return a `SelectionResult`.
  - The function that chooses between sources (C3).
- **Why**: C2. Later steps read only `SelectionResult`, so they do not depend on where it came from.
- **Details to follow**:
  - Worker processes load the DATs themselves, as in `dat report`, and return records only. The main process sends them
    the fingerprints of the DAT files. A worker that finds a different file stops the run, because positions in the DAT
    would no longer agree.
  - A file can have several reasons for being skipped. The first in this order counts: `clash`, `duplicate`, `filtered`,
    `incomplete`, `header`, `patched`, `unmatched`, `auxiliary`, `unrecognized`. A file that is used for any game is not
    counted as skipped.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/dat_filter.py` (Modify)

- **Proposed Changes**: Add a function that names the given filters that need data from a DAT.
- **Why**: These are usage errors without a DAT, on the CLI and in MCP.

#### 5. Tests (Create and Modify)

- `tests/core/dat/test_assembly.py` (Create): games from several sources; every order of adding records; `nodump` items
  and samples; entries with no required items; images with extra tracks, a missing track, and a missing `.cue`; an image
  that must not supply a single track; refused derivations.
- `tests/core/dat/test_match.py` (Modify): `required_items()`.
- `tests/frontend/_common/test_selection.py` (Create): each reason for skipping; the choice of source; split images
  named after their first part; games ordered by primary file; playlists with and without a DAT; filters without a DAT;
  a DAT that changes during the scan; equal results with no worker process and with several.
- `tests/frontend/_common/test_dat_filter.py` (Modify): the new function.

#### 6. `doc/DEVELOPERS.md` (Modify)

- **Proposed Changes**: Add `frit.core.dat.assembly` to the list of modules, with a short example.
- **Why**: It is public API.

### PR 9: `feat(util): publish output files without hard links`

#### 1. `packages/frit-core/frit/core/util.py` (Modify)

- **Proposed Changes**:
  - `publish_new_output()`: where hard links are not supported, check with `lstat` that the name is free, then rename.
    Windows keeps its rename that never replaces.
  - `new_output(replace=False)` and `publish_new_output(replace=False)`: if true, skip the check for an existing file,
    and publish with `replace_file()`. An existing directory or symbolic link is still an error. With `dir_fd`,
    `os.replace()` is used with the directory.
  - Update the docstrings with the remaining risk described in C7.
- **Why**: C7. All converters and containers call these functions, so they need no change of their own.

#### 2. `tests/core/test_util.py` (Modify)

- **Proposed Changes**: Simulate missing hard links by making `os.link` fail with each error that `_links_unsupported()`
  recognizes. Test a free name, an existing file, a file created between check and rename, replacement, replacement of a
  directory and of a symbolic link, and the same with `dir_fd`. An existing test that expects an error without hard
  links changes.

#### 3. `doc/user/cli/README.md` and `doc/user/mcp/README.md` (Modify)

- **Proposed Changes**: Replace the statement that output fails on such filesystems with the new behavior and its risk.
- **Why**: C7.

### PR 10: `feat(cli): add the manage command`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/output_path.py` (Create)

- **Proposed Changes**: Build output paths from a game and the path options, make them safe, and produce the key used to
  compare them (C4, C5). A `TargetRules` value holds what the target can store. `probe_target()` creates it by writing
  files to a temporary directory in the target.
- **Why**: One place decides every output path. The functions other than `probe_target()` do no file access, so they can
  be tested for every operating system on any of them.

#### 2. `packages/frit-core/frit/core/dat/write.py` (Modify)

- **Proposed Changes**: Make its list of reserved Windows names available to other modules of FRIT.
- **Why**: `output_path.py` needs the same list.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/plan.py` (Create)

- **Proposed Changes**: Turn a `SelectionResult` into a `Plan`: an ordered list of outputs, the clashes, and the final
  list of skipped files. An output holds its path, its game, its `SourceRef` and the expected size and hashes. A game is
  added to the plan only after all of its paths have been checked.
- **Why**: No file is written before every clash is known.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Create)

- **Proposed Changes**:
  - `write_output(output, options)` writes one output and returns `written`, `replaced`, `existing` or an error. It can
    run in a worker process.
  - `run_plan(plan, options, observer, cancelled)` calls it for each output in order, applies the rules for errors in
    C6, and returns a `ManageSummary`.
  - `check_directories(source, target)` refuses directories that overlap, after resolving symbolic links.
  - A source with patches is loaded again in the format recorded in its `SourceRef`, with the patches recorded there,
    not with those found at that moment.
- **Why**: C6. The CLI and MCP differ only in the observer and in where `write_output()` runs.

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

- **Proposed Changes**: Add `manage` to `lazy_commands`, and `INCOMPLETE = 15` to `ExitStatus`.
- **Why**: Commands are loaded only when they are used.

#### 8. Tests (Create)

- `tests/frontend/_common/test_output_path.py`: every row of the table in C4; absolute paths, `..` and drive letters;
  `/` in the names of DATs, platforms, games and items; reserved names; case and Unicode forms.
- `tests/frontend/_common/test_plan.py`: the three kinds of clash, and a file with the path of a folder.
- `tests/frontend/_common/test_write.py`: each `--overwrite` mode; a source that changes after the scan; a full disk; an
  error in the second file of a game, after which the first file remains; a directory or link at an output path; overlap
  through a symbolic link; patched output; a filesystem without hard links.
- `tests/frontend/_common/test_manage.py`: DATs configured or not, with and without `--dat`; two runs that give equal
  plans.
- `tests/frontend/cli/test_manage.py`: CUJs 1 to 6, the exit statuses, and the summary in every output format.

#### 9. Documentation (Create and Modify)

- `doc/user/cli/manage.md` (Create): a guide with examples, the reasons for skipping, `--overwrite`, how a run is
  resumed, and which igir version was used as a reference for names. It states that igir is not a specification.
- `doc/user/cli/README.md` (Modify): the command, the new exit status, and a link to the guide.
- `README.md` (Modify): add the command to the features, and change the statement that FRIT is not currently a ROM
  manager.

### PR 11: `feat(mcp): add the manage tools`

#### 1. `packages/frit-frontend-mcp/frit/frontend/mcp/_jobs.py` (Create)

- **Proposed Changes**: A `JobManager` that starts one job in a thread, gives it an ID, records its state (`running`,
  `cancelling`, `cancelled`, `failed`, `done`), its progress and its result, and keeps the last 16 results. It has
  methods to start, look up, cancel, wait for progress, and shut down. All state is guarded by one lock.
- **Why**: D3. It knows nothing about ROMs, so later tools can use it.

#### 2. `packages/frit-frontend-mcp/frit/frontend/mcp/_dispatch.py` (Modify)

- **Proposed Changes**:
  - Add the three tools to `TOOL_NAMES` and `LOCAL_ONLY_TOOLS`.
  - `ToolState` owns the `JobManager`, and closes it before the worker processes.
  - Add an executor for jobs that sends each task to the current worker processes. When a reload replaces them, running
    tasks finish on the old ones, and new tasks go to the new ones.
- **Why**: A job outlives the call that started it, so it cannot hold the configuration lock as other tools do.

#### 3. MCP tools (Create and Modify)

- **Files**: `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py` (Create) and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/__init__.py` (Modify).
- **Proposed Changes**: `manage`, `job_status` and `job_cancel`. `manage` builds a `ManageOptions` value and starts the
  job. `autopatch` is an argument that is true by default, because the option in the configuration is for the CLI only.
  A tied format uses the ID that sorts first.
- **Why**: D3.

#### 4. `packages/frit-frontend-mcp/frit/frontend/mcp/server.py` (Modify)

- **Proposed Changes**: Register `manage` as an asynchronous tool, like `config_setup`. With `wait`, it forwards
  progress with `report_progress()` at most once a second.
- **Why**: Only an asynchronous tool can report progress while it runs.

#### 5. Tests (Create and Modify)

- `tests/frontend/mcp/test_jobs.py` (Create): states, cancellation, the limit of one job, the limit of 16 results, and
  shutdown while a job runs.
- `tests/frontend/mcp/tools/test_manage.py` (Create): CUJ 7, `wait` with progress, a client that stops waiting, and
  usage errors.
- `tests/frontend/mcp/test_server.py`, `tests/frontend/mcp/test_dispatch.py` and `tests/frontend/mcp/test_reload.py`
  (Modify): the names of the tools; that they are missing without `mcp.local-files`; a reload during a job.

#### 6. `doc/user/mcp/README.md` (Modify)

- **Proposed Changes**: The three tools, the two ways to run, and that jobs are lost when the server stops.

### PR 12: `feat(frontend): add path options to manage`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/output_path.py` (Modify)

- **Proposed Changes**: The options and the order of E1. The letter folder is made as in igir 5.8.1:
  - Take the first `--dir-letter-count` characters (1 by default) of the game folder, or of the file name without its
    extension if there is no game folder. Pad short names with `A`, and change them to upper case.
  - Characters other than `A` to `Z` become `#`. With `--dir-letter-group`, digits are kept.
  - `--dir-letter-group` joins neighboring letters into ranges such as `A-C`, up to `--dir-letter-limit` entries each. A
    letter is never split between two ranges.
  - A folder that still has more entries than the limit is split into numbered folders, such as `A1` and `A2`.
  - `--dir-letter-count`, `--dir-letter-limit` and `--dir-letter-group` need `--dir-letter`, and `--dir-letter-group`
    also needs `--dir-letter-limit`. Anything else is a usage error.
  - The contents of a folder with a limit depend on every game in the plan, so letters are assigned after all games are
    known, and before clashes are checked.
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
  together, and letters for digits, non-Latin names and groups.
- `doc/user/cli/manage.md` and `doc/user/mcp/README.md`: the options, with an example path for each.

### PR 13: `feat(frontend): write games to containers`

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

#### 4. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Proposed Changes**:
  - Write archives to a temporary directory beside the output, then publish them.
  - For `mismatch`, build the archive first and compare the two files.
  - For `invalid`, read the existing archive, and compare its names, sizes and hashes with the plan.
- **Why**: C6. `invalid` avoids building an archive if the existing one holds the same files.

#### 5. Frontends (Modify)

- `packages/frit-frontend-common/frit/frontend/_common/manage.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/manage.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`: the options of E2 and `--overwrite invalid`. The other
  container options are usage errors without `--container`. The CLI reads flags with the existing `parse_flags()`.

#### 6. Tests (Modify)

- `tests/core/file/test_node.py`, `tests/core/file/container/test_zip.py`: both methods, for every writable archive
  format.
- `tests/frontend/_common/test_plan.py`, `tests/frontend/_common/test_write.py`, `tests/frontend/cli/test_manage.py` and
  `tests/frontend/mcp/tools/test_manage.py`: each `--copy-containers` mode with TorrentZip and ordinary ZIP files; an
  extra member; a member with another name; patches; exclusions; a game with a disk; a damaged archive with `invalid`.

#### 7. Documentation (Modify)

- `doc/user/cli/manage.md`, `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the options, and what `valid` does
  not check.
- `doc/PLUGIN_DEVELOPMENT.md`: both methods, for authors of container plugins.

### PR 14: `feat(frontend): convert ROMs in manage`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/plan.py` and `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Proposed Changes**: The plan marks outputs to convert, and gives their name from the game or item and the shortest
  extension of the target format (alphabetical order decides between equal lengths). The writer loads the ROM with its
  patches, converts it in a temporary directory in the target, and publishes every file it finds there. The files after
  the first are checked for clashes when they are known. If one clashes, none of them are published.
- **Why**: E3. Only the converter knows how many files it writes.

#### 2. Frontends, tests and documentation (Modify)

- `packages/frit-frontend-common/frit/frontend/_common/manage.py`,
  `packages/frit-frontend-cli/frit/frontend/cli/manage.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`: `--convert`, checked against `ROMConverter.formats`
  before the scan. MCP takes a mapping of source IDs to target IDs.
- `tests/frontend/_common/test_plan.py`, `tests/frontend/_common/test_write.py`, `tests/frontend/cli/test_manage.py` and
  `tests/frontend/mcp/tools/test_manage.py`: a converter with one output file and one with several; a ROM used for two
  games, which is not converted; an unsupported pair; a failed conversion; conversion followed by a container.
- `doc/user/cli/manage.md` and `doc/user/mcp/README.md`: the option, and that the result usually does not match the DAT.

### PR 15: `feat(frontend): use reflinks in manage`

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
- **Windows**: the full test suite runs on the Windows test system for every PR that changes Python code. PRs 9, 10, 13
  and 15 depend most on it.
- **macOS**: covered by CI. If CI cannot run the reflink test there, the PR says so.
- **Filesystems**: for PRs 9, 10 and 15, run the command by hand on Linux with the target on exFAT, on ext4, and on
  Btrfs or XFS with reflinks. Record the results in the PR.
- **No change to existing commands**: the tests recorded in PR 4 must pass without edits in every later PR, except where
  this plan names a change: matching rules in PRs 1 and 3, and the fallback format in PR 7.
- **Real collections**: for PRs 10 to 14, run `manage` on local ROMs and DATs that stay outside the repository. Then run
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
| The fallback format makes scans of unrelated files slower, because every file is hashed | It can be switched off. The documentation explains the cost. |
| The whole plan is held in memory | Only records and paths are kept, never file data. PR 10 measures memory use with a scan of 100,000 small files, and reports it in the PR. |
| On filesystems without hard links, another program can create a file between the check and the rename | Documented in PR 9. |

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM.
