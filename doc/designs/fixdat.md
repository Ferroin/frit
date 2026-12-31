# Fixdat Generation (`frit dat fixdat`)

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-28

--------------------------------------------------------------------------------

## Overview

This document describes `frit dat fixdat`, and an equivalent MCP tool, which compare a ROM collection with one or more
source DATs and write down what the collection lacks ([issue #26](https://github.com/Ferroin/frit/issues/26)). The
result is a *fixdat*: a DAT that lists only the missing files of each game. A file or dump that is found later can be
checked against the fixdat by itself, before it is put in place beside the other files of its game.

The command writes one fixdat for each source DAT that lacks files, in the FDAT format unless another one is chosen. A
source DAT that lacks nothing gets no fixdat. The summary states the result for every source DAT, so that a DAT that
could not be checked is never mistaken for a complete one.

This design extends [dat.md](dat.md), which describes the DAT model, matching and writing. It reuses parts of
[dat-generate.md](dat-generate.md), which writes DATs of what a collection holds, and of [manage.md](manage.md), which
combines the files of a game from a whole collection.

## Glossary

[dat.md](dat.md) defines *view* and the kinds of match, such as `DERIVED` and `PARTIAL`. [manage.md](manage.md) defines
*item*, *entry* or *game*, *sheet* and *container*. This document also uses:

- **Source DAT:** a DAT that the collection is compared with. It is a file, a file in a directory of DATs, or a database
  that FRIT manages.
- **Fixdat:** a DAT with the missing items of one source DAT.
- **Selected hashes:** the hashes that files are matched by. `--match-hashes` sets them.
- **Required item:** an item that a game needs in order to be complete. Items marked `nodump` and audio samples are not
  required, as in the rest of FRIT.
- **Checkable item:** a required item that FRIT can match by its data, because the item records at least one of the
  selected hashes. For a MAME disk, this has to be the SHA-1.
- **Present item:** a checkable item that the collection supplies, by the rules of this document.
- **Missing item:** a checkable item that is not present.
- **Complete DAT:** a source DAT with at least one checkable item, and without missing ones. It can also have items that
  are not checkable.
- **Image:** a file that holds the data of other files in another form, such as a CHD, RVZ or CSO file. An archive is
  not an image, and its members count as files.
- **Partial image:** an image that holds some, but not all, of the tracks of a game.
- **Record:** the note that a file, or data inside an image, matched one item. `GameAssembler`, the class that combines
  the files of a game for `manage`, works with records.
- **Claim:** a ROM that consists of several files claims those beside the one it is loaded from, such as the tracks that
  a CUE sheet names. The scan does not look at claimed files by themselves.

## The Problem

A collection often has games that lack a file, such as one track of a disc or one chip of an arcade set. When a file
turns up that might fill such a gap, the user wants to know whether it is the right one. FRIT has no direct way to
answer that:

- **`frit dat match` with the source DAT gives an unclear answer.** One track out of twenty is a `PARTIAL` match,
  whether or not the track is one that the user needs. The result does not say that the file is good and fills a gap.
- **`frit dat report` with `--min-match MISSING` lists gaps, but nothing can be checked against its report.** It also
  works with whole games and looks at each ROM by itself, so it does not say which file of a game is missing. A game
  that is only partly present is not listed as missing at all.
- **`frit manage` knows which games are incomplete, but it is made for organizing files.** It needs a target, and its
  summary only covers games of which it found at least one file. To check a new file, the user has to add it to the
  collection first, and run `manage` again over all of it.

The user is left with putting each new file in place by hand, beside the other files of its game, and then checking the
game as a whole. This is slow for a large collection, and it mixes files that were not checked yet with files that were.

A fixdat removes this step. Its entries hold nothing but the gaps, so any match by data shows that the file fills one,
and a file that is already present or not wanted does not match. A fixdat is also a DAT like any other. Commands that
accept a DAT can use it, and it can be given to someone else without giving them the collection.

Other ROM managers offer the same feature, but not for the same collections. Reading the source of [igir
5.8.1](https://github.com/emmercm/igir/tree/v5.8.1) and [RomVault](https://github.com/RomVault/RVWorld) (default branch
on 2026-12-28) showed that:

- igir lists every file of a game that lacks one, so a match does not show that the file was missing;
- RomVault lists only the missing files, but does not look at the tracks inside a CHD file, so it lists all tracks of a
  disc that is stored as one;
- neither recognizes a ROM that only matches once a patch beside it is applied.

A fixdat is only as good as its answer to the question of what is missing. An answer can be wrong in two ways, and they
are not equally bad. If a file is listed that the user already has, the user looks for something needlessly. If a file
is left out that the user lacks, the gap stays hidden, and the user believes that the collection is complete. This
design therefore prefers the first kind of error. "Accepted gaps" lists the few cases in which it does not.

## Goals

1. **Write what is missing.** Available as `frit dat fixdat` in the CLI and as a tool of the MCP server, with the same
   result for the same collection, DATs and options.
2. **A found file can be verified by itself.** Every item in a fixdat can be matched by its data. If an entry lists one
   item, a file with that data matches the entry as `DERIVED` or better. If it lists several, one of them is a `PARTIAL`
   match, and all of them together are `DERIVED` or better. No other file of the game is needed.
3. **Only missing files are listed.** Files of a game that are present are not in its entry, and complete games are not
   in the fixdat.
4. **The whole collection counts.** The files of a game may be in different folders and archives.
5. **Present means that FRIT found the data, not that `manage` can write it.** These count as present:
   - a ROM with a header, if the DAT lists the data without it;
   - a ROM that matches with or without the patches beside it;
   - a track inside an image, even if the image lacks other tracks of the game.
6. **When in doubt, list the file.** A file that cannot be read or is damaged counts as missing. This includes archive
   members whose data does not have the checksum that the archive records. A sheet that differs from the hashes in the
   DAT is missing as well.
7. **What cannot be checked is reported, not listed.** This is the one exception to the previous goal. Listing an item
   that nothing can match would break goal 2, and it would stay in every later fixdat. The summary names the games
   that have such items, and the DATs in which nothing is checkable.
8. **One fixdat for each source DAT.** A complete DAT gets none. The summary has a status for each source DAT, so that
   the lack of a fixdat always has a stated reason.
9. **Nothing is overwritten.** Fixdats are written to a directory. Existing files are never replaced, and conflicts are
   reported before the collection is read. The collection and the source DATs are never changed.
10. **Usable in other ROM managers.** Every DAT format that FRIT can write is supported. FDAT is the default.

## Non-Goals

- **Organizing files with a fixdat.** An entry holds only a part of its game, so `frit manage` would treat that part as
  the whole game. To put found files in place, `manage` is run with the source DAT over the old and the new files.
- **Fixdats that list whole games**, as igir writes them.
- **Merging several source DATs into one fixdat.**
- **Finding, copying, renaming, repairing or downloading files.**
- **Listing files of the collection that no DAT knows.**
- **Changing what `dat report` and `manage` call missing.** The three commands answer different questions, and will give
  different numbers for the same collection. The user guide explains how they differ.
- **Removing fixdats of earlier runs.**

## Open Questions

None. The choices made while drafting are explained in the technical plan.

## Critical User Journeys (CUJs)

### CUJ 1: Find out what is missing, and check a new file

- **Given**: a folder of disc and cartridge ROMs, and a DAT for each platform in `~/dats`. One disc lacks track 5.
- **When**: the user runs `frit dat fixdat --dat ~/dats ~/roms ~/fixdats`. Later they find a file, and run `frit dat
  match` on it with the fixdat of that platform.
- **Then**: the entry of the disc in the fixdat lists only track 5. The right file matches that entry as `EXACT`,
  without the other tracks beside it. A bad dump of the track does not match by its data.

### CUJ 2: A game that lacks two files

- **Given**: a disc that lacks tracks 5 and 9, and a fixdat that lists both.
- **When**: the user finds track 5, and runs `frit dat match` on it with the fixdat.
- **Then**: it is a `PARTIAL` match. As the entry only holds missing files, this shows that the file is good and was
  needed. Track 6, which the user already has, does not match.

### CUJ 3: Several DATs, some of them complete

- **Given**: three source DATs. The collection has everything in the first, lacks files of the second, and the third
  records only RetroAchievements hashes.
- **When**: the user makes fixdats for all three.
- **Then**: one fixdat is written, for the second DAT. The summary says that the first is complete, and that the third
  was not checked and why. The exit status is 0.

### CUJ 4: Discs stored as CHD files

- **Given**: a DAT that lists a `.cue` file and all tracks of each disc. One disc is a full CHD, and another is a CHD
  that lacks a track.
- **When**: the user makes a fixdat.
- **Then**: the first disc is not listed. For the second, only the track that the CHD lacks and the `.cue` are listed.

### CUJ 5: A damaged collection

- **Given**: a ZIP archive with a damaged member, and a folder that the user may not read.
- **When**: the user makes a fixdat.
- **Then**: the damaged file and those in the folder are listed, but not the other members of the archive. The summary
  names both paths before anything else, the comment in the fixdat says that two paths could not be read, and the exit
  status is 15.

### CUJ 6: Repeat the run after adding files

- **Given**: a folder with fixdats of last month, and a collection that has since become complete for one DAT.
- **When**: the user runs the same command again.
- **Then**: the DATs that still lack files get new fixdats with a new time in their names. The complete DAT gets none,
  and the summary says that it is complete. The old fixdats stay as they are.

## Technical Plan (Architecture)

### Overview of a run

A new module, `frit.frontend._common.fixdat`, does the work for both frontends.

```text
 SOURCE, source DATs, OUTPUT
   |
   v
 1. Check options, load DATs, assign names ---- problem ----> error, collection is not read
   |
   v
 2. Scan and match (shared with manage) ----> unreadable files
   |      records of all forms of each ROM
   v
 3. GameAssembler: coverage of every entry ----> present, missing, not checkable
   |
   v
 4. Decide the status of each source DAT ----> complete, unchecked, skipped, unwritable
   |
   v
 5. Write the reduced DATs together ----> data that the format cannot hold
   |
   v
 Fixdats + summary + exit status
```

Everything to the right of an arrow ends up in the summary. All source DATs are matched in one scan.

### Components

| Component | Status | Role |
| --- | --- | --- |
| `frit.core.dat.assembly.GameAssembler` | Changed | New result `coverage()`, which says what is missing from each entry |
| `frit.core.dat.match` | Changed | Says whether an item is checkable, and can leave out unreadable files of a ROM |
| `frit.core.dat.write` | Changed | `convert_collection()` accepts the names of the files to write |
| `frit.frontend._common.selection` | Changed | Offers its scanning and matching step for use without `manage` |
| `frit.frontend._common.dat_load` | Changed | Takes over the loading of DATs from `manage` |
| `frit.frontend._common.fixdat` | New | Runs the steps above and returns a `FixdatSummary` |
| `frit dat fixdat`, MCP `dat_fixdat` | New | Command and tool |

### Finding present files

The scan is the one that `manage` uses, but it follows one rule of its own: **every match by data counts, whatever form
of the file it comes from.** The *forms* of a file are the ways in which FRIT can load it. This differs from `manage` in
the following ways, none of which changes what `manage` does:

- **No match by data is dropped.** `manage` leaves out matches that it could not write, such as data that matches only
  without a header.
- **Patches:** if there are patches beside a file, the path is scanned a second time as a whole with patching off. FRIT
  matches only the patched data of a patched ROM today, which would list an intact original as missing.
- **Formats:** if FRIT would have to choose between formats, all of them count. These are the formats that fit equally
  well and share the same priority, for which `manage` asks. The CLI and the MCP tool thus give the same result.
- **Unreadable files:** if a ROM that consists of several files cannot be matched as a whole, each file is matched by
  itself. Those that can be read count. The others are reported.

Each form gives its records and its errors, and those of all forms are put together. If one form cannot be loaded, its
error is reported, and the others still count. If a form without patches and one with them both fail, only the error
without patches is reported. A file is only claimed if all forms that were loaded claim it, so a patch file that a DAT
lists is still found, for example.

**Damaged archives.** FRIT always computes the hashes itself, and does not trust those that an archive records. The
`verify-container-hashes` configuration key does not apply, and there is no option for it, as in `dat generate`. A
damaged member therefore never counts as present. It is reported if reading it fails, which includes a wrong checksum
where the reader of the archive format checks it.

**Plain data.** Files that no format recognizes are matched as plain data according to the `raw-fallback` configuration
key, which `--[no-]raw-fallback` overrides. If this is off, a warning says that files of incomplete discs may be listed
although they are present: a CUE sheet that names a missing track does not load, and its other tracks can then only be
matched as plain data.

### Rules for missing files

`GameAssembler.coverage()` goes through every entry that passes the filters, including those that nothing matched. For
each, it returns the positions of the items that are missing and of those that are not checkable. The existing results,
`games()`, `incomplete()` and `unused()`, do not change, and tests pin what they return today.

*Companions* are sheets (`.cue`, `.gdi`, `.ccd`, `.mds`, `.toc`) and `.sbi`, `.sub` and `.cdt` files. All other items
are *tracks*. Only checkable items are considered:

1. An item is present if any record matches it.
2. A companion that nothing matched is present if records from images match every track of the entry, there is at least
   one track, and each image that supplies one of them states that it cannot reproduce files with that extension.
3. All other items are missing.

Rule 2 exists because an image replaces its sheet. A CHD holds what a `.cue` describes, but FRIT cannot restore the
original file from it. Without the rule, every disc that is stored as a CHD would be listed for its `.cue`. It asks for
images alone, because a loose track gives no hint about its sheet. If one disc of a two-disc game is a CHD and the other
is loose without its `.cue`, both `.cue` files are listed. One of them is listed needlessly, but the missing one is not
hidden.

| Case | Result |
| --- | --- |
| Data matches as stored, patched, or without its header | Present |
| CHD with every track, without the `.cue` | Nothing is missing |
| CHD with every track, and the DAT has checkable data for an `.sbi` that is absent | Only the `.sbi` is missing |
| Two CHDs that together hold every track of a two-disc entry | Nothing is missing |
| CHD that lacks a track, and that track as a loose file | Nothing is missing but the `.cue`, if it is absent |
| CHD that lacks a track, no loose files | That track and the `.cue` are missing |
| Entry with only a `.cue`, which nothing matched | The `.cue` is missing |
| Loose `.cue` that differs from the hashes in the DAT | The `.cue` is missing |
| Loose `.cue`, and the DAT has no hashes for it | Nothing is missing, `.cue` is not checkable |
| Item with only a size, or only hashes that are not selected | Not checkable |
| MAME disk whose CHD header has the SHA-1 | Present. The data itself is not read, as in the rest of FRIT |
| `baddump`, `mia` or `optional` item | As any other item. Its mark is kept in the fixdat |
| `nodump` item, audio sample | Ignored |
| Entry without required items | Nothing is missing |
| File that cannot be read, or whose archive checksum is wrong | Supplies nothing |
| File in several entries, such as a parent and its clone | Decided for each entry. One copy supplies all of them |

`manage` differs from these rules on purpose, as it can only use what it can write. "Not in the fixdat" therefore does
not always mean "`manage` can write it":

| | `dat report` | `manage` | `dat fixdat` |
| --- | --- | --- | --- |
| Unit | Game | File, for games it found files of | File, for all games |
| Combines ROMs | No | Yes | Yes |
| Track in a partial image | Game is `PARTIAL` | Not used, and not reported as missing | Present |
| Header that the DAT leaves out | Matches | Refused | Present |
| Loose `.cue` that differs | Game is `PARTIAL` | Accepted | Missing |

**Accepted gaps.** In these cases, something can be missing without being listed. All of them are in the user guide:

- The `.cue` or `.gdi` file of a disc that is stored as an image, by rule 2.
- Items that are not checkable. The summary names their games.
- Data of a MAME disk that does not agree with the header of its CHD.
- Damage that keeps the size, time and inode of a file, if the ROM cache is used.

### Status of a source DAT

Every source DAT gets exactly one status:

| Status | Meaning | Fixdat |
| --- | --- | --- |
| `written` | Files are missing | Yes |
| `complete` | At least one selected item was checkable, and none is missing | No |
| `unchecked` | No selected entry has a checkable item, with the reason | No |
| `skipped` | No file matched any selected entry, and `--skip-absent-dats` was given | No |
| `unwritable` | Files are missing, but the chosen format can hold the hashes of none of them | No |

- **Selected entries** are those that pass the filters. Files are still matched against all entries. An entry that is
  filtered out is neither missing nor present, and `complete` then only applies to the others.
- By default, a DAT of which no file matched is written like any other, and the summary marks it.
- `unchecked` is decided before the scan, and these DATs are left out of it.
- A DAT that cannot be loaded, or that changes during the run, stops the run, and nothing is written.

### Contents of a fixdat

- **Entries** keep their order, names and other data, with only the missing items. Items are not changed.
- **References** to games that are not in the fixdat are removed: `parent`, `romof`, `sampleof` and `cloneofid`. The
  `merge` value of an item is removed if the game it refers to does not list that file. Unlike in `dat convert` with a
  filter, a clone is not made the parent of others. That is done there to choose one game of each family, which nobody
  does with a fixdat.
- **Name and description** are `<name of the source DAT> (fixdat <time>)`, where the time is the local start of the run,
  such as `2026-12-28 091500`.
- **Version, category** and format-specific header data are kept, as the last can tell other ROM managers how to treat
  headers. The **date** is that of the run, such as `2026-12-28`. Author, homepage and URL are removed, as their owners
  did not make the fixdat.
- **The comment** names the source DAT and its version, and says that only missing files are listed. If paths could not
  be read, it gives their number, and if filters were used, it says so. The fixdat may be kept or passed on without the
  summary, and would otherwise look as if the whole collection had been checked.
- No local path is written to a fixdat.

### Output

```text
frit dat fixdat [OPTIONS] SOURCE OUTPUT

  --dat PATH|default|db:ID|db:all   source DATs, may be repeated; defaults to the configured DATs
  --db ID                           managed databases, as for manage; not together with --dat
  --dat-format FORMAT               fdat (default), logiqx-xml or clrmamepro-txt
  --skip-absent-dats                write nothing for DATs of which no file matched
  --match-hashes, --flags, --autopatch, --raw-fallback, the filters, the --exclude-*-formats options
                                    as for other commands
  --progress                        as for other commands with progress bars
```

- **`SOURCE`** is the folder with the collection. As for `manage`, it has to be a folder, and only one can be given.
- **Source DATs:** without `--dat` or `--db`, the configured DATs are used. If there are none, the command stops with an
  error that names both options. A DAT that is found more than once, such as by its own path and in a directory, is used
  once, in the place where it was found first.
- **`OUTPUT`** is a directory, which is created if something is written. It may not be `SOURCE` or contain it, so that
  fixdats and ROMs are not mixed, and may not be inside a directory of source DATs, as the next run would read the
  fixdats as source DATs. Links are resolved for these checks. `OUTPUT` may be inside `SOURCE`. The scan does not leave
  it out, as ROMs in it would then be listed as missing. No format recognizes the fixdats of earlier runs as ROMs.
- **File names** are the name in the header, made safe for every platform. The part from the source DAT is shortened so
  that no name exceeds 255 bytes. If several source DATs have the same name, `-1` and so on is added to the file names
  of the later ones. Names are assigned over all source DATs in order, so that a DAT that becomes complete does not
  change the names of others. The header always has the full name without a number.
- **Conflicts:** all possible names are checked before the scan, so an existing file stops the run early.
- **Publishing:** all fixdats are first written to a temporary directory in `OUTPUT`, and then put in place one by one.
  If one of them cannot be put in place, those before it are removed again. A run can be cancelled until writing starts.
  After that, it is finished.

**Data that the format cannot hold.** Not every format can hold every hash. What a format can hold is known before the
scan:

- If it can hold none of the selected hashes, the command stops at once.
- If it can hold none of the selected hashes that a missing item records, the item is left out of the fixdat and named
  in the summary. It counts as missing, so its DAT never gets the status `complete`.
- If it can only hold hashes that are not used for matching by default, a warning says that `--match-hashes` is needed
  to use the fixdat.

An entry that the format cannot hold at all is named in the summary as well. Both cases lead to status 15. Other losses
do not keep a file from being verified, and are only counted by DAT and field. The command has no `--strict`, as FDAT
has no place for the numbers that No-Intro gives its entries, so that it would always fail for these DATs.

**Summary.** The fields are in this order:

| Field | Contents | Leads to status 15 |
| --- | --- | --- |
| `errors` | Paths that could not be read, with the reason | Yes |
| `dats` | One object for each source DAT, as below | |
| `matched` | Number of files of the collection that matched an entry of any source DAT | No |
| `warnings` | Texts of the warnings of this run. One says that `SOURCE` may be the wrong folder if `matched` is 0 | No |
| `settings` | Effective settings: format, selected hashes, patching, plain data and filters | No |
| `stopped` | `cancelled` or `worker-lost` if the run ended early, or `null` | No: nothing was written |

| Field of a DAT | Contents | Leads to status 15 |
| --- | --- | --- |
| `name`, `version` | From the header of the source DAT | No |
| `status`, `reason` | The status, and for `unchecked` the reason | `unwritable` does |
| `path` | The fixdat, or `null` | No |
| `absent` | Whether no file matched any selected entry | No |
| `games_missing`, `files_missing` | Number of games that lack files, and of missing files | No |
| `files_uncheckable`, `games_uncheckable` | Number of items that are not checkable, and the names of their games | No |
| `files_trimmed` | Number of files that only trimmed ROMs supply, which are present (see [trim-detection.md](trim-detection.md)) | No |
| `filtered` | Number of entries that the filters left out | No |
| `unrecordable` | Missing files, by game, that the format could not hold in a way that can be verified | Yes |
| `losses` | Number of other values that the format could not hold, by field | No |

| Exit status | Meaning |
| --- | --- |
| 0 | Every source DAT has a status, whether or not fixdats were written. DATs with the status `unchecked` cause a warning |
| 1 (`BAD_ARGUMENTS`) | Options that cannot be combined, no source DATs, a problem with `OUTPUT` or with writing to it, a `SOURCE` whose top folder cannot be read, or a run that was cancelled or lost a worker |
| 2 | Click rejected an argument, such as a `SOURCE` that does not exist or is not a folder |
| 10 (`NOT_SUPPORTED`) | All source DATs are `unchecked`. The collection is not read. This takes precedence over status 0 |
| 12 (`BAD_DAT`) | A source DAT could not be loaded, or changed at any time during the run |
| 15 (`PARTIAL_FAILURE`) | The run is finished, but files could not be read, or a missing file could not be recorded in the format |

### MCP tool

`dat_fixdat` takes the same options, and gives the same result. It differs from the CLI in these points:

- It works on folders of the server, so it is only offered if `mcp.local-files` is on.
- It runs as a job, with `wait`, `job_status` and `job_cancel`. Only one job runs at a time, so it, `manage` and
  `dat_generate` block each other. A job that is cancelled before it writes leaves nothing behind.
- It returns the summary, but `games_uncheckable` holds only the number of games. Missing files are not returned, as
  there can be many thousands. They are in the fixdats. Only those in `unrecordable` are named, as they are in no file.

### Release stages

Each stage is one pull request.

1. **Groundwork without a change in behavior:** the shared scan and the shared loading of DATs, with tests that pin the
   current results of `manage`.
2. **Rules:** `is_checkable()`, `coverage()` and the matching of ROMs with unreadable files, with a test for each row of
   the table of cases.
3. **Command:** `collect_records()`, file names for `convert_collection()`, `frit.frontend._common.fixdat`, `frit dat
   fixdat` and its documentation.
4. **MCP tool:** `dat_fixdat` and its documentation.

## Alternatives Considered

### Contents and number of fixdats

#### List whole games that lack a file

- **Pros**: This is what igir does. Sheets, folders and parents stay together, so `manage` could use the result.
- **Cons**: A found file by itself is only a `PARTIAL` match, because the entry also asks for files that the user
  already has.
- **Reason for Rejection**: Rejected by author: a fixdat has to verify found files in isolation, without putting them
  beside the other files of the game.

#### One fixdat for all source DATs

- **Pros**: One file to handle, whatever the sources are.
- **Cons**: Two DATs can use the same game name for different files, and one header cannot describe several sources.
- **Reason for Rejection**: Rejected by author: a conflict between two games with the same name cannot be solved without
  renaming one of them, and the result would then no longer match the names in its source.

#### List items that cannot be checked beside other missing files

- **Pros**: The fixdat would name the `.cue` of a disc even if the DAT has no hashes for it.
- **Cons**: A found track would only be a `PARTIAL` match, as the `.cue` in the same entry is still required.
- **Reason for Rejection**: Rejected by author: a fixdat has to verify found files, and such an item can never be
  verified. The summary names the games instead.

#### Logiqx XML as the default format

- **Pros**: More ROM managers read it.
- **Cons**: It holds less than FDAT.
- **Reason for Rejection**: FDAT is the default that the issue asks for. Logiqx XML can be chosen with `--dat-format`.

### Where the work is done

#### Extend `dat report`

- **Pros**: Needs the least new code for scanning.
- **Cons**: The report looks at one ROM and at whole games at a time, and keeps only the strongest matches. It cannot
  combine the files of a game from several ROMs.
- **Reason for Rejection**: Its results do not have the information that a fixdat needs.

#### Produce the fixdat from `manage`

- **Pros**: `manage` already combines files from the whole collection.
- **Cons**: It needs a target, refuses ROMs with a header that the DAT leaves out, and accepts a `.cue` that differs.
  Its summary only covers games of which it found a file.
- **Reason for Rejection**: Its rules answer whether a game can be written, not whether its files are present.

#### Use the missing files that `GameAssembler` reports today

- **Pros**: No new rules.
- **Cons**: `incomplete()` has nothing for games that nothing matched, and `games()` calls a game complete although its
  sheet differs. Data that needs a header removed is ignored.
- **Reason for Rejection**: Missing files would be left out, which is the error that this design has to avoid.

#### A separate module for the rules

- **Pros**: It could not affect `manage`, and could be tested by itself.
- **Cons**: The handling of images and sheets would exist twice and could drift apart.
- **Reason for Rejection**: Rejected by author: a second set of rules for images costs more in the long run than the
  risk for `manage`, which tests can limit.

#### Trust the games that `GameAssembler` calls complete, and correct the rest

- **Pros**: The least code.
- **Cons**: The rules would be split over two places.
- **Reason for Rejection**: Rejected by author: nobody could read in one place what counts as present.

#### A new kind of database that builds its entries late

- **Pros**: Only the positions of missing items would be held in memory until a fixdat is written.
- **Cons**: One more class, although `MemoryDatabase` already does the rest. The gain was not measured.
- **Reason for Rejection**: Not needed. The measurements of PR 3 did show that all reduced DATs together need too much
  memory, but it is enough to make each `MemoryDatabase` only when it is written.

### What counts as present

#### List the tracks that only a partial image holds

- **Pros**: `manage` cannot combine a partial image with loose tracks. A user who collects all listed tracks would get a
  game that `manage` can write.
- **Cons**: The user would look for data that FRIT has verified already. The list would also not lead to its goal: once
  the one track that the image lacks is found, the image and that track together supply everything, so the other tracks
  disappear from the next fixdat, while `manage` still cannot write the game.
- **Reason for Rejection**: Rejected by author: a fixdat answers whether data is present, not whether `manage` can write
  it.

#### Never count a partial image, whatever loose files there are

- **Pros**: The list only becomes empty when `manage` can write the game.
- **Cons**: Verified data would be listed as missing, also for a two-disc game that is stored as two complete CHDs.
- **Reason for Rejection**: As above.

#### Treat headered ROMs as missing, as `manage` does

- **Pros**: "Not in the fixdat" would always mean "`manage` can write it".
- **Cons**: The user would look for data that they already have.
- **Reason for Rejection**: Rejected by author: a header is no reason to look for a ROM again. Tools exist that remove
  it.

#### Fixed choices for plain data

- **Pros**: With raw fallback always on, or on unless an option turns it off, files of incomplete discs are never listed
  because of a configuration key.
- **Cons**: The command would ignore a setting that `dat report` and `manage` follow. Always on would also hash large
  unrelated files, with no way to prevent it.
- **Reason for Rejection**: Rejected by author: a user who turned this off did so for all commands, and a warning is
  enough to show the effect.

#### An option to trust the checksums that archives record

- **Pros**: Saves reading archive members if only `crc32` is selected or recorded.
- **Cons**: With the default hashes, nearly all members are read anyway. A damaged member could count as present.
- **Reason for Rejection**: Rejected by author: it saves little, and works against the purpose of the command.

### Output

#### Refuse to run if a fixdat of an earlier run exists

- **Pros**: File names stay the same, and an old fixdat is noticed at once.
- **Cons**: Each run needs an empty folder, or the user has to remove files first.
- **Reason for Rejection**: Rejected by author: the command is meant to be run again and again, and should not need
  cleaning up each time.

#### A new folder for each run

- **Pros**: The files of a run stay together, and their names stay the same.
- **Cons**: Adds one more level of folders.
- **Reason for Rejection**: Rejected by author: the time in each file name separates runs as well, and also shows the
  age of a fixdat that was moved or passed on.

#### List the fixdats of earlier runs in the summary

- **Pros**: The user would see that a DAT is now complete, but still has an old fixdat.
- **Cons**: They can only be recognized by their file names, which fails for shortened names and for DATs that share a
  name.
- **Reason for Rejection**: Rejected by author: the time in each name shows its age, and the summary has a status for
  each DAT.

#### Refuse an `OUTPUT` inside `SOURCE`, as `manage` does

- **Pros**: One simple rule for both commands.
- **Cons**: `frit dat fixdat . ./fixdats` would not work.
- **Reason for Rejection**: Rejected by author: unlike `manage`, the command writes nothing that a later scan could take
  for a ROM.

#### Always write, or never write, DATs of which nothing is present

- **Pros**: Neither needs an option.
- **Cons**: Always writing can give many near copies of whole DATs with `db:all`. Never writing leaves missing files
  unlisted.
- **Reason for Rejection**: Rejected by author: which of them is right depends on whether the user wants to collect the
  whole DAT, so an option decides.

#### `--strict`, as in `dat convert`

- **Pros**: Consistent with the other commands that write DATs.
- **Cons**: FDAT cannot hold the numbers of No-Intro entries, so it would always fail for these DATs.
- **Reason for Rejection**: Losses that matter to a fixdat already lead to exit status 15. The others are counted.

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Safety:** the collection and the source DATs MUST only be read. Existing files MUST NOT be replaced. A run that
  fails or is cancelled MUST NOT leave output behind, unless the process is killed while it puts several files in place.
- **Compatibility:** the results of `manage`, `dat report` and `dat match` MUST NOT change. No existing option, exit
  status or configuration key changes, so a rollback only removes the new command and tool.
- **Speed:** a file SHOULD be read once, however many source DATs there are. It is read more often if there are patches
  beside it, if several formats tie, if only some forms of a ROM claim it, or if its ROM could not be matched as a
  whole. The first run reads every archive member in full. Members of a solid archive are unpacked from its start for
  each of them, so the time for such an archive can grow with the square of the number of its members. The ROM cache
  avoids both in later runs.
- **Scale:** `--dat db:all` compares the collection with every managed database. For 291 files and the 5,432 DATs of
  seven databases, a run took 9 minutes and up to 1.5 GiB in the main process, and wrote 1.4 GiB of fixdats. With
  `--skip-absent-dats` it took 3 minutes and 0.9 GiB. `manage` took half a minute and 0.2 GiB with the same DATs, once
  they were cached, as it does not have to read every entry.
- **Memory:** the main process holds the match records and the positions of all missing files, but only the entries of
  one fixdat at a time. Source DATs in the disk cache are read with `ROMDatabase.stream()`, which does not keep their
  entries. Those that are not cached are held in memory.
- **Security:** DATs, ROMs and archives can come from anywhere. They are read with the existing readers and their
  limits. File names are made from the names in DATs, so they MUST go through `portable_component()`, which removes
  path separators. No file is run, and nothing is downloaded.
- **Concurrency:** workers and reader threads follow `concurrency.workers` and `concurrency.readers`. All new code MUST
  be thread safe, as the MCP server runs jobs beside other requests.
- **Privacy:** a fixdat MUST NOT hold a path of the local system. It does show what the collection lacks, and the user
  guide says so.

## Risks & Mitigations

| Risk | How it is handled |
| --- | --- |
| A drive that is not connected, or a wrong folder, gives a long list that looks valid | A missing drive often leaves an empty folder, which gives no error. A warning is shown if nothing matched at all. If only a part of the collection is missing, this is not detected. The user guide says so |
| Some files could not be read, and the fixdat is kept or passed on without the summary | The comment in its header gives the number of these paths |
| All listed files are found, but `manage` still cannot write a game, because it cannot combine a partial image with loose tracks | Accepted. The user guide explains it |
| Changes for fixdats alter the results of `manage` | The first pull request adds tests that pin these results before the code is moved |
| An unknown companion file counts as a track, so the sheet of a disc that is stored as an image is listed too | Accepted, as the list only gets longer. The extension can be added later |
| The user runs `manage` with a fixdat, and gets folders that hold only a part of each game | The help and the user guide say to use the source DAT |
| Old fixdats are mistaken for current ones | The time is in each file name and header |
| `OUTPUT` holds source DATs that were given as single files. If the folder is used as a source later, the fixdats in it are read as well | Accepted. The user guide recommends a folder that is used for nothing else |

## Additional Resources

- [Issue #26](https://github.com/Ferroin/frit/issues/26), the request
- [dat.md](dat.md), [dat-generate.md](dat-generate.md), [manage.md](manage.md) and [mcp-base.md](mcp-base.md)
- [FDAT 1.0](../specs/fdat/v1.0.md)
- The source code of [igir 5.8.1](https://github.com/emmercm/igir/tree/v5.8.1) and
  [RomVault](https://github.com/RomVault/RVWorld), which was read but not run

## Future Improvements

- **Whole games as an option**, for users who want to pass the result to a tool that expects them.
- **Games with only a partial image:** the summary could name the games whose tracks are present, but cannot be written
  by `manage`.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

Each pull request below is one stage of "Release stages". Tests and documentation are part of the commit that changes
the behavior they cover. These short names are used in paths:

- `core/` is `packages/frit-core/frit/core/`.
- `common/` is `packages/frit-frontend-common/frit/frontend/_common/`.
- `cli/` is `packages/frit-frontend-cli/frit/frontend/cli/`.
- `mcp/` is `packages/frit-frontend-mcp/frit/frontend/mcp/`.

### PR 1: Groundwork (stage 1)

#### 1. `tests/core/dat/test_assembly.py`, `tests/frontend/_common/test_selection.py` (Modify)

- **Type / Scope:** tests, committed before the code is moved.
- **Proposed Changes:** make sure that the results of `manage` are pinned for a loose sheet that differs, a partial
  image with loose tracks, two formats that tie, a ROM with a header that the DAT leaves out, a ROM with patches beside
  it, and a ROM of several files of which one cannot be read. `test_other_sheet`, `test_image` and the `test_tied_*`
  tests cover the first three. The others are checked against the existing tests, and added where no test matches such a
  ROM against a DAT.
- **Why:** the later changes must not alter `manage`.

#### 2. `common/dat_load.py` (Modify)

- **Type / Scope:** shared loading of DATs.

- **Proposed Changes:** move `_load_dats()`, `_LoadedDats`, `_original_path()` and `_file_name()` here from `manage.py`:

  ```text
  load_dats(sources, *, config, exclude_dat_formats, exclude_container_formats, entry_filter, loading, load_database,
            executor, check_cancelled, named) -> LoadedDats
  LoadedDats           collection, sources, folders, file_names, paths
  LoadedDats.select(positions) -> LoadedDats with only these DATs, in the same order
  DatLoadError         raised for each kind of load error
  ```

  - `loading` and `load_database` are the methods of the frontend. `check_cancelled` is a function that raises if the
    run was cancelled, so that `_check_cancelled()` can stay in `manage.py`.
  - `paths` holds the original path of each DAT. `named` is as today.

- **Why:** both commands need the same DATs, with the same strict handling of errors. `select()` keeps the collection
  and its description for the workers in step.

#### 3. `common/manage.py` (Modify)

- **Type / Scope:** caller of the moved code.
- **Proposed Changes:** call `load_dats()`, and raise `ManageDatError` from `DatLoadError` with the same text.
- **Why:** the messages and exit statuses of `manage` stay the same.

#### 4. `common/selection.py` (Modify)

- **Type / Scope:** shared scan.
- **Proposed Changes:** move the part of `select_with_dats()` that collects the states of the DAT files, runs the scan
  and checks the states again to a private function. It takes the *batch function*, which a worker runs for each batch
  of paths, as an argument. It returns the report and the states.
- **Why:** PR 3 adds a second batch function, which must detect changed DATs in the same way.

#### 5. `tests/frontend/_common/test_dat_load.py`, `tests/frontend/_common/test_manage.py` (Modify)

- **Type / Scope:** tests of the moved code.
- **Proposed Changes:** move the tests of loading, test `select()` with and without worker processes, and test that
  `manage` reports each kind of load error as before.
- **Why:** two commands now use the code, and the errors of `manage` must not change.

### PR 2: Rules (stage 2)

#### 1. `core/dat/match.py` (Modify)

- **Type / Scope:** matching rules.
- **Proposed Changes:**
  - Add `is_checkable(item, hashes)`. For a disk, it is true only if `sha1` is both selected and recorded. For any other
    item, it is true if at least one selected hash is recorded.
  - Add `MatchSubject.readable()`. It computes the selected hashes of each view, and returns a new subject with only the
    views for which this worked, and the errors of the others. A view keeps the hashes that it already has, so nothing
    is read twice. `MatchSubject` itself does not change.
- **Why:** `is_checkable()` has to agree with `item_matches_view()`, so it belongs beside it. Only the core can leave
  out views of a ROM.

#### 2. `core/dat/assembly.py` (Modify)

- **Type / Scope:** new result of `GameAssembler`.

- **Proposed Changes:**

  ```text
  EntryCoverage        database, entry   positions, as in a MatchRecord
                       missing           positions of the missing items
                       uncheckable       positions of the required items that are not checkable
                       checkable         number of checkable items
                       matched           whether any record belongs to the entry

  GameAssembler.coverage(hashes) -> iterator of EntryCoverage
  ```

  - It walks `DatabaseCollection.entries()` in order, and yields one result for each entry that passes the filter.
  - It uses all records that were added, and follows the three rules of "Rules for missing files".
  - `accepted` gets an empty default value, as it only applies to the existing results.
  - The extensions of companions are a constant: `SHEET_EXTENSIONS`, `.sbi`, `.sub` and `.cdt`, compared in lower case.
  - The docstrings state the rules, and how they differ from those of `games()`.

- **Why:** the knowledge of images, sheets and what an image cannot reproduce stays in one class.

#### 3. `tests/core/dat/test_assembly.py`, `tests/core/dat/test_match.py` (Modify)

- **Type / Scope:** unit tests.
- **Proposed Changes:**
  - One test for each row of the table of cases that does not depend on the scan, with records added in every order.
  - Rule 2 with two images of which only one cannot reproduce the sheet, with one image and one loose disc, with an
    image that supplies no track, and with an entry that has no track.
  - For each kind of hash, and for disks, `is_checkable()` is false exactly when `item_matches_view()` can never match.
  - `readable()` with no, some and all views unreadable, and that it reads no view twice.
- **Why:** the table gives the expected result of the rules for each case.

#### 4. `doc/designs/dat.md`, `doc/DEVELOPERS.md` (Modify)

- **Type / Scope:** documents about the DAT code.
- **Proposed Changes:** `dat.md` names `coverage()` and links to this document. `DEVELOPERS.md` lists `is_checkable()`
  and `coverage()` with the contents of their modules, and explains `coverage()` beside the example of `GameAssembler`.
- **Why:** both describe the classes that change.

### PR 3: The command (stage 3)

#### 1. `core/dat/write.py`, `tests/core/dat/test_write.py`, `doc/DEVELOPERS.md` (Modify)

- **Type / Scope:** writing several DATs.
- **Proposed Changes:** `convert_collection()` gets the optional argument `names`, with the name of the file for each
  database. Without it, files are named as today. Names that are equal without regard to case raise `ValueError`. The
  tests cover both, and `DEVELOPERS.md` names the argument if it describes the function.
- **Why:** a fixdat has the name that was checked before the scan, which can be shorter than the one in its header.

#### 2. `common/selection.py` (Modify)

- **Type / Scope:** scan for fixdats.

- **Proposed Changes:** add `collect_records()`, which takes the collection, scan options, DAT sources, hashes,
  executor, observer and `cancelled`, as `select_with_dats()` does, and makes the states of the DAT files available:

  ```text
  CollectedRecords     records, matched (number of files with a record), errors, states
  check_dats(states)   the present _check_dats(), made public in the package. Raises DatChanged
  ```

  The batch function works in passes. Each pass is a `cached_scan()` block of its own, in which the paths are loaded and
  matched, so two passes never share a cache lookup:

  - *First pass:* all paths, with the options of the run. If `_scan()` reports a tie, the path is loaded in each of the
    tied formats, as `_match_batch()` does. The function that chooses a format is never called.
  - *Second pass:* with `autopatch` off, for the paths that have patches. These are the ones for which
    `autopatch_candidates()` finds a file, or whose ROM has patches applied. Detection is repeated, as patches can
    change its result. There is no second pass if patching is off for the run.
  - *Matching:* the ROMs of a pass are matched together. If this fails, each is matched by itself, and if that fails,
    once more with `MatchSubject.readable()`.
  - *Result:* one item for each path, with the records of all forms, their errors, and whether anything was loaded.
    `ScanResult.error` is only set if no form was loaded, so that its contract stays as it is. The claims are those that
    all loaded forms have in common.
  - `verify_recorded_hashes()` encloses the whole batch, with its default of true, as the setting is part of the key of
    the cache.

- **Why:** the rule of "Finding present files" is in one function that `manage` does not call.

#### 3. `common/fixdat.py` (Create)

- **Type / Scope:** new module, the core of the feature.

- **Proposed Changes:**

  ```text
  FixdatOptions        source, output, dats, dat_format, flags, hashes, skip_absent, entry_filter, autopatch,
                       raw_fallback, exclusions, option_name
  FixdatUsageError     options that cannot be used together, no source DATs, or a problem with the output
  FixdatDatError       a source DAT that cannot be loaded, or that changed
  FixdatFrontend       loading(), load_database(id), scanning(), writing(total), warn(message)
  DatStatus            written, complete, unchecked, skipped, unwritable
  DatResult, FixdatSummary    the fields of the tables in "Output"; plain data in `data`
  check_options()      everything that can be checked without loading DATs
  run_fixdat()         the five steps of "Overview of a run", with the parameters of run_generate()
  ```

  - *Before loading:* the format, its flags and `stored_hashes()` are checked. `OUTPUT` must be a directory or not
    exist. If it does not exist, its nearest existing parent must be a writable directory, and nothing is created yet.
    It is refused if `directory_contains()` is true for `OUTPUT` and `SOURCE`, or for a source DAT directory and
    `OUTPUT`, after links are resolved.
  - *Before the scan:* the DATs are loaded, and those whose original path was seen before are left out. Those in which
    no selected entry has a checkable item get the status `unchecked`. If no others are left, the run ends. File names
    are assigned over all DATs in order, and each is checked with `refuse_existing_path()`. The warnings of
    `match_hash_warnings()` apply as in `manage`.
  - *File names:* one private function builds a name from that of the source DAT, the time and the extension. It applies
    `portable_component()`, and cuts the part from the source DAT at a whole character so that the name has at most 255
    bytes in UTF-8, with room for a number of up to six digits. It then adds `-N` as `output_name()` does.
  - *Scan:* `LoadedDats.select()` gives the DATs that are left, and `ScanOptions.excluded` is not used. An error for the
    top folder itself raises `OSError`.
  - *Result:* one pass over `coverage()` fills the counts and the positions of missing items. `absent` is true if
    `matched` is false for every entry of the DAT. `filtered` is the number of its entries minus those that `coverage()`
    returned.
  - *Reduced DATs:* a private function makes a `MemoryDatabase` from a source DAT, the positions of its missing items
    and the new header, when the fixdat is written. It leaves out items of which the format can hold none of the selected hashes, and removes
    references:
    - `parent`, `romof` and `sampleof` are kept if an entry in the result has that name.
    - `cloneofid` is kept if an entry in the result has that ID.
    - `merge` is kept if the entry named by `romof`, or else by `parent`, still lists a file with that name.
  - *Write:* `check_dats()` runs once more, and cancelling is checked for the last time. `convert_collection()` then
    writes all databases, without a way to stop it. It takes them from an iterator, which makes each reduced DAT when it
    is needed, and advances the observer after each. `check_dats()` runs again before the files are put in place.
  - *Losses:* `unrecordable` holds the items that were left out, and the items of entries with an `OMITTED_ENTRY` loss.
    All others are counted by field.
  - *Errors:* `DatLoadError`, `DatChanged` and `SourceChanged` become `FixdatDatError` in every step. `OSError`,
    including `FileExistsError` for a file created since the check, and `DATConversionError` are passed on.
  - *Stopping:* `stopped` is `cancelled` or `worker-lost`, as in `run_generate()`. Nothing is written then.
  - The start time comes from a function that tests can replace.

- **Why:** the behavior has to be the same in both frontends.

#### 4. `cli/dat/fixdat.py` (Create), `cli/dat/__init__.py` (Modify)

- **Type / Scope:** new Click command and its registration.
- **Proposed Changes:** the arguments and options of "Output", using the shared decorators for `--db`, `--match-hashes`,
  `--flags`, `--autopatch`, `--raw-fallback`, the exclusions, the filters and `--progress`. `SOURCE` has the type of the
  one in `manage`, and `--dat` as well, but without `none`. The summary goes through `emit_output()`, warnings and
  errors through `logging`, and the exit statuses follow the table. `OSError` and `DATConversionError` become a
  `CLIError`, as in `dat generate`. The help says that a fixdat is for checking files, that `manage` needs the source
  DAT, and that more ROM managers read `logiqx-xml` than the default format.
- **Why:** it is the command that the issue asks for.

#### 5. Tests of the command (Create and Modify)

- **Type / Scope:** `tests/frontend/_common/test_fixdat.py`, `tests/frontend/cli/dat/test_fixdat.py` (Create);
  `tests/frontend/_common/test_selection.py` (Modify).
- **Proposed Changes:**
  - *Round trip,* for each writable format: remove files from a complete collection, some of them from the same game,
    and write the fixdat. It must list exactly the removed files. Each of them must match its entry by data, and all
    those of an entry together must be at least `DERIVED`. A file that was not removed must not match. Then put the
    files back, and check that no fixdat is written.
  - *Scan:* a headered ROM, a headered FDS file, a patched ROM whose original is in the DAT, one whose patched data is,
    a patch that cannot be applied, a patch file that a DAT lists, two formats that tie, each with an empty ROM cache
    and with one that another command filled, and a CUE sheet with a missing track, with and without raw fallback.
  - *Unreadable files:* a set of loose files and an archive, each with one file that cannot be read. Only that file is
    missing, and it is reported.
  - *Damaged archives:* for each archive format that FRIT can read and the tests can write, a member with a wrong
    checksum, for a DAT with only `crc32` and one with all hashes. It never counts as present. The tests pin for which
    formats it is reported.
  - *Unchanged `manage`:* the tests of PR 1 pass without edits.
  - *Source DATs:* none configured, one given twice, one given as a file and found in a directory, and an unchecked DAT
    between two others, with and without worker processes.
  - *Statuses:* each status, a DAT with only identifiers, one with only hashes that are not selected, an empty one, one
    whose entries are all filtered out, and `--skip-absent-dats` with a partial image and with matches only in entries
    that are filtered out.
  - *Output:* `OUTPUT` that is `SOURCE`, contains it, or is inside a DAT directory, each also through a link. One inside
    `SOURCE` that holds ROMs, which must count as present. Two DATs with the same name of which one is complete, names
    that differ only in case, a long name with characters of several bytes, and an existing file.
  - *Header:* the comment with and without unreadable paths and filters, no local paths, and the name without a number.
  - *References:* a complete parent with an incomplete clone and the reverse, each kind of reference, and an entry with
    two items of the same name.
  - *Failures:* an unreadable folder, a top folder that cannot be read, a DAT that is damaged or changes in each step, a
    lost worker process, a failure while writing, and cancellation in each step before it. Each has its exit status, and
    no output where none is allowed.
  - *Formats:* a selection of hashes of which the format can hold none, a DAT with an item that has only `xxh3_64`
    written as Logiqx XML, alone and beside others, and No-Intro numbers in FDAT.
- **Why:** the round trip is the test of goals 2 and 3. The other tests cover the ways in which a gap could stay hidden.

#### 6. Documentation of the command (Create and Modify)

- **Type / Scope:** `doc/user/cli/dat-fixdat.md` (Create); `README.md`, `doc/user/cli/README.md`,
  `doc/user/cli/manage.md`, `doc/user/dat-conversion.md`, `doc/user/CONFIG.md`, `doc/designs/manage.md`,
  `doc/designs/dat-generate.md` (Modify).
- **Proposed Changes:**
  - The new guide follows the user journeys. It explains what a match against a fixdat means, what counts as present,
    the accepted gaps, and the table that compares the three commands. It says that a found track cannot always be
    combined with an image by `manage`, why fixdats should have a folder of their own, how to put found files in place
    with `manage`, and that a fixdat shows what the collection lacks.
  - `README.md` and the CLI README list the command. The CLI README also names it in its lists of commands that use
    worker processes and the ROM cache. The guides of `manage` and of DAT conversion link to the new one. `CONFIG.md`
    names the command where it lists those that an option applies to, and says that `verify-container-hashes` does not
    apply to it.
  - The passages of `manage.md` and `dat-generate.md` in `doc/designs/` that name fixdats as a non-goal or as later work
    get a link to this document.
- **Why:** the repository requires documentation in the same commit as the behavior.

### PR 4: The MCP tool (stage 4)

#### 1. `mcp/tools/fixdat.py` (Create)

- **Type / Scope:** new tool `dat_fixdat`.
- **Proposed Changes:** the arguments of the CLI in the style of `manage` and `dat_generate`, with `dats` and `db_ids`,
  a required `output_path`, `wait`, and a description for AI clients. An unset `raw_fallback` follows the configuration.
  - Like the tool `manage`, it checks the options and the IDs of databases before it starts the job, and the job waits
    for the configured DATs with `wait_for_dats()` if it uses them.
  - Like `dat_generate`, it turns `OSError` into `JobError`. It does the same for `DATConversionError` and the errors of
    the run.
  - The job returns an object with `data` and `stopped`, as the status of a job reads both. `data` is that of
    `FixdatSummary`, with the number of names in place of `games_uncheckable`.
- **Why:** a run can take longer than a client waits for a call.

#### 2. `mcp/tools/__init__.py`, `mcp/tools/_job.py`, `mcp/_dispatch.py`, `mcp/tools/manage.py`, `mcp/tools/generate.py` (Modify)

- **Type / Scope:** registration and descriptions.
- **Proposed Changes:** add `dat_fixdat` to `TOOL_NAMES`, `LOCAL_ONLY_TOOLS` and `create_job_tools()`. The descriptions
  of `job_status`, `job_cancel`, `manage` and `dat_generate` name it where they list the tools that start jobs.
- **Why:** a tool is only offered if it is registered, and must be hidden if local files are off.

#### 3. Tests and documentation of the tool (Create and Modify)

- **Type / Scope:** `tests/frontend/mcp/tools/test_fixdat.py` (Create); `tests/frontend/mcp/test_server.py`,
  `tests/frontend/mcp/test_jobs.py` (Modify); `packages/frit-frontend-mcp/AGENTS.md`, `doc/user/mcp/README.md`,
  `doc/designs/mcp-base.md` (Modify).
- **Proposed Changes:** test the result, both phases, cancelling before and during the write phase, the refusal while
  another job runs, the setting for local files, a database that does not exist, a top folder that cannot be read, and
  that the CLI and the tool write the same entries. The documents list the tool with the others that work on whole
  folders and run as jobs. The numbers of tools in `mcp-base.md` are updated.
- **Why:** the tool shares its job slot and its status with `manage` and `dat_generate`.

### Verification Plan

- **Required checks:** all of those in the root `AGENTS.md`, for each commit: `pytest`, also with every other supported
  Python version and a free-threaded build, `bandit`, `ruff check`, `mypy`, `detect-secrets`, `rumdl`, `typos` and
  `reuse lint`.
- **Coverage:** 100% is the goal for each new module. The commit message and the final report explain any module below
  90%.
- **Windows:** the test suite of each pull request is run on the Windows test system.
- **ROM cache:** `rom_info_cache_action()` stays `KEEP`, as no change affects detection, hashes or reports.
- **By hand, with the local collection, on the branch of PR 3:**
  - Compare the output of `manage` for a folder of each platform with that from before PR 1. It must be the same.
  - Make fixdats for a folder of each platform. For a sample of the listed files, confirm that the collection lacks
    them. Move some present files away, and confirm that exactly these are added.
  - Run the command with `--dat db:all`, and record its time and memory. Compare them with `manage --dat db:all` on the
    same folder. If the reduced DATs need more memory than the source DATs, they are built one at a time while they are
    written. The results go into the pull request.
- **By hand, with other tools, on the branch of PR 3:** load a Logiqx fixdat in RomVault and igir. Both must show the
  listed games and files.

--------------------------------------------------------------------------------

*Drafted with EGM.*
