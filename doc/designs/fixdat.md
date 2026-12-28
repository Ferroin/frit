# Fixdat Generation (`frit dat fixdat`)

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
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
- **Required item:** an item that a game needs in order to be complete. Items marked `nodump` and audio samples are not
  required, as in the rest of FRIT.
- **Checkable item:** a required item that FRIT could match by its data. Its entry records at least one of the hashes
  that are used for matching, or it is a MAME disk with a SHA-1.
- **Present item:** a checkable item that the collection supplies, by the rules of this document.
- **Missing item:** a checkable item that is not present.
- **Complete DAT:** a source DAT without missing items. It can still have items that are not checkable.
- **Partial image:** a disc image that holds some, but not all, of the tracks of a game.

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

A fixdat removes this step. Its entries hold nothing but the gaps, so a file that fills a gap matches its entry in full,
and a file that is already present or not wanted does not match. A fixdat is also a DAT like any other. Commands that
accept a DAT can use it, and it can be given to someone else without giving them the collection.

Other ROM managers offer the same feature, but not for the same collections. Reading the source of [igir
5.8.1](https://github.com/emmercm/igir/tree/v5.8.1) and [RomVault](https://github.com/RomVault/RVWorld) (default branch
on 2026-12-28) showed that:

- igir lists every file of a game that lacks one, so a found file by itself still does not match its entry in full;
- RomVault lists only the missing files, but does not look at the tracks inside a CHD file, so it lists all tracks of a
  disc that is stored as one;
- neither recognizes a ROM that only matches once a patch beside it is applied.

A fixdat is only as good as its answer to the question of what is missing. An answer can be wrong in two ways, and they
are not equally bad. If a file is listed that the user already has, the user looks for something needlessly. If a file
is left out that the user lacks, the gap stays hidden, and the user believes that the collection is complete. This
design therefore accepts the first kind of error in order to avoid the second.

## Goals

1. **Write what is missing.** Available as `frit dat fixdat` in the CLI and as a tool of the MCP server, with the same
   result for the same collection, DATs and options.
2. **A found file can be verified by itself.** Every item in a fixdat is checkable. If an entry lists one item, a file
   with that data matches the entry as `DERIVED` or better, without any other file of the game. If it lists several, the
   missing files together do.
3. **Only missing files are listed.** Files of a game that are present are not in its entry, and complete games are not
   in the fixdat.
4. **The whole collection counts.** The files of a game may be in different folders and archives.
5. **Present means that the data is there, not that it can be organized.** These count as present:
   - a ROM with a header, if the DAT lists the data without it;
   - a ROM that matches with or without the patches beside it;
   - a disc image that holds every track of a game. It also counts for the `.cue` file, which it cannot reproduce.
6. **When in doubt, list the file.** A file that cannot be read or is damaged counts as missing. This includes archive
   members whose data does not have the checksum that the archive records, which is checked by default. A sheet that
   differs from the hashes in the DAT is missing as well. Tracks that only a partial image holds are listed too, as
   `manage` cannot combine such an image with loose tracks.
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
  without the other tracks beside it. A bad dump of the track does not match.

### CUJ 2: Several DATs, some of them complete

- **Given**: three source DATs. The collection has everything in the first, lacks files of the second, and the third
  records only RetroAchievements hashes.
- **When**: the user makes fixdats for all three.
- **Then**: one fixdat is written, for the second DAT. The summary says that the first is complete, and that the third
  was not checked and why. The exit status is 0.

### CUJ 3: Discs stored as CHD files

- **Given**: a DAT that lists a `.cue` file and all tracks of each disc. One disc is a full CHD, and another is a CHD
  that lacks a track.
- **When**: the user makes a fixdat.
- **Then**: the first disc is not listed. For the second, all tracks without a loose file are listed, and its `.cue` as
  well.

### CUJ 4: A damaged collection

- **Given**: a ZIP archive with a damaged member, and a folder that the user may not read.
- **When**: the user makes a fixdat.
- **Then**: the files that these would have supplied are listed. The summary names both paths before anything else, and
  the exit status is 15.

### CUJ 5: Repeat the run after adding files

- **Given**: a folder with fixdats of last month, and a collection that has since become complete for one DAT.
- **When**: the user runs the same command again.
- **Then**: the DATs that still lack files get new fixdats with a new time in their names. The complete DAT gets none,
  and the summary names its fixdat of last month as out of date. No file is replaced or removed.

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
 4. Decide the status of each source DAT ----> complete, unchecked, skipped
   |
   v
 5. Write the reduced DATs together ----> data that the format cannot hold
   |
   v
 Fixdats + summary + exit status
```

Everything to the right of an arrow ends up in the summary. All source DATs are matched in one scan, so each file is
hashed once however many DATs there are.

### Components

| Component | Status | Role |
| --- | --- | --- |
| `frit.core.dat.assembly.GameAssembler` | Changed | New result `coverage()`, which says what is missing from each entry |
| `frit.core.dat.match` | Changed | New function that says whether an item can match under the selected hashes |
| `frit.core.dat.reduce` | New | `ReducedDatabase`, a source DAT with only the missing items, for the DAT writers |
| `frit.frontend._common.selection` | Changed | Offers its scanning and matching step for use without `manage` |
| `frit.frontend._common.dat_load` | Changed | Takes over the loading of DATs from `manage` |
| `frit.frontend._common.fixdat` | New | Runs the steps above and returns a `FixdatSummary` |
| `frit dat fixdat`, MCP `dat_fixdat` | New | Command and tool |

### Finding present files

The scan is the one that `manage` uses, with four differences. They only apply to fixdats, so `manage` keeps its
results.

- **Every match by data is kept.** `manage` drops matches that it could not write out, such as data that matches only
  without a header. A matching hash shows that the data is there, so all of them count here.
- **A ROM with patches beside it is loaded twice**, with and without them. FRIT matches only the patched data of a
  patched ROM today, which would list an intact original as missing. Only patched ROMs cost a second read. If the
  patches cannot be applied, the ROM without them still counts, and the failure is reported.
- **If several formats fit a file equally well, the matches of all of them count.** `manage` has to choose one, and may
  ask. Here, no choice is needed, so the CLI and the MCP tool give the same result.
- **A ROM only claims a file if it does so in every form that was loaded.** A claimed file is not matched by itself.
  With this rule, a patch file that a DAT lists is still found, for example.

Checksums that archives record are verified, whatever the `verify-container-hashes` configuration key says.
`--no-verify-container-hashes` turns this off. Files that no format recognizes are matched as plain data according to
the `raw-fallback` configuration key, which `--[no-]raw-fallback` overrides. If this is off, a warning says that files
of incomplete discs may be listed although they are present: a CUE sheet that names a missing track does not load, and
its other tracks can then only be matched as plain data.

### Rules for missing files

`GameAssembler.coverage()` goes through every entry of every source DAT, including those that nothing matched. For each,
it returns the positions of the items that are missing and of those that are not checkable. The existing results,
`games()`, `incomplete()` and `unused()`, do not change, and tests pin what they return today.

Two groups of items are told apart in entries that a disc image matched. *Companions* are sheets (`.cue`, `.gdi`,
`.ccd`, `.mds`, `.toc`) and `.sbi` and `.sub` files. All other items are *tracks*. An unknown extension thus counts as a
track, which can only make the list longer. "Image" covers every record that FRIT marks as inside a disc image, bundle
or compressed file, such as CHD, RVZ and CSO.

For each entry:

1. Only required and checkable items are considered. If there are none, nothing is missing.
2. An item is present if a record that is not in an image matches it.
3. If images and loose files together supply every track, all items matched in an image are present as well.
4. If images alone supply every track, a companion that nothing matched is also present, provided that each of these
   images states that it cannot reproduce files with that extension.
5. All other items are missing.

Rule 4 asks for images alone because a loose track gives no hint about its sheet. If one disc of a two-disc game is a
CHD and the other is loose without its `.cue`, both `.cue` files are listed. One of them is listed needlessly, but the
missing one is not hidden.

| Case | Result |
| --- | --- |
| Data matches as stored, patched, or without its header | Present |
| CHD with every track, without the `.cue` | Nothing is missing |
| CHD with every track, and the DAT has checkable data for an `.sbi` that is absent | Only the `.sbi` is missing |
| Two CHDs that together hold every track of a two-disc entry | Nothing is missing |
| CHD that lacks a track, and that track as a loose file | Nothing is missing but the `.cue`, if it is absent |
| CHD that lacks a track, no loose files | Every checkable item is missing |
| CHD that lacks two tracks, one of its other tracks also loose | Every checkable item but the loose track is missing |
| Loose `.cue` that differs from the hashes in the DAT | The `.cue` is missing |
| Loose `.cue`, and the DAT has no hashes for it | Nothing is missing, `.cue` is not checkable |
| Item with only a size, or only hashes that are not selected | Not checkable |
| MAME disk whose CHD header has the SHA-1 | Present. The data itself is not read, as in the rest of FRIT |
| `baddump`, `mia` or `optional` item | As any other item. Its mark is kept in the fixdat |
| `nodump` item, audio sample | Ignored |
| Entry without required items | Complete |
| File that cannot be read, or whose archive checksum is wrong | Supplies nothing |
| File in several entries, such as a parent and its clone | Decided for each entry. One copy supplies all of them |

`manage` differs from these rules on purpose. It refuses ROMs with a header that the DAT leaves out, and accepts a loose
`.cue` that differs. "Not in the fixdat" therefore does not always mean "`manage` can write it".

| | `dat report` | `manage` | `dat fixdat` |
| --- | --- | --- | --- |
| Unit | Game | File, for games it found files of | File, for all games |
| Combines ROMs | No | Yes | Yes |
| Track in a partial image | Game is `PARTIAL` | Not reported as missing | Missing, unless also loose |
| Header that the DAT leaves out | Matches | Refused | Present |
| Loose `.cue` that differs | Game is `PARTIAL` | Accepted | Missing |

### Status of a source DAT

Every source DAT gets exactly one status:

| Status | Meaning | Fixdat |
| --- | --- | --- |
| `written` | Files are missing | Yes |
| `complete` | At least one item was checkable, and none is missing | No |
| `unchecked` | No selected entry has a checkable item, with the reason | No |
| `skipped` | Nothing in it is present, and `--skip-absent-dats` was given | No |

- By default, a DAT of which nothing is present is written like any other, and the summary marks it.
- The status includes the numbers of games and files that are missing or not checkable, and of entries that filters left
  out. Games with items that are not checkable are named, but not the items. The MCP tool only gives their number.
- **Filters** choose which entries are considered. Files are still matched against all entries. An entry that is
  filtered out is neither missing nor present, and `complete` then only applies to the others.
- A DAT that cannot be loaded, or that changes during the run, stops the run, and nothing is written.

### Contents of a fixdat

- **Entries** keep their order, names and other data, with only the missing items. Items are not changed.
- **References** to games that are not in the fixdat are removed: `parent`, `romof`, `sampleof` and `cloneofid`. The
  `merge` value of an item is removed if the game it refers to does not list that file. A clone is never made the parent
  of others.
- **Name and description** are `<name of the source DAT> (fixdat <time>)`, where the time is the local start of the run,
  such as `2026-12-28 091500`.
- **Version** and format-specific header data are kept, as they can tell other ROM managers how to treat headers. The
  **date** is that of the run. The **comment** names the source DAT and its version, and says that only missing files
  are listed. Author, homepage and URL are removed, as their owners did not make the fixdat.
- No local path is written to a fixdat.

### Output

```text
frit dat fixdat [OPTIONS] SOURCE OUTPUT

  --dat PATH|default|db:ID|db:all   source DATs, may be repeated; defaults to the configured DATs
  --dat-format FORMAT               fdat (default), logiqx-xml or clrmamepro-txt
  --skip-absent-dats                write nothing for DATs of which nothing is present
  --match-hashes, --flags, --autopatch, --raw-fallback, the filters, the --exclude-*-formats options
                                    as for other commands
  --no-verify-container-hashes      trust checksums recorded by archives
  --progress                        as for other commands with progress bars
```

- `OUTPUT` is a directory, which is created if something is written. The file name is the name in the header, made safe
  for every platform. If several source DATs have the same name, `-1` and so on is added to the file name and header of
  the later ones. This is assigned over all source DATs in order, so that a DAT that becomes complete does not change
  the names of others. The part from the source is shortened if a file name would exceed 255 bytes. A source DAT that is
  given twice is used once.
- All possible names are checked before the scan, so an existing file stops the run early. All fixdats are published
  together at the end, or none of them.
- `OUTPUT` may not be inside a directory of source DATs, as the next run would read the fixdats as source DATs. If it is
  inside `SOURCE`, the scan leaves it out.
- **Earlier fixdats** in `OUTPUT` are recognized by their names. The summary lists them for each source DAT as out of
  date, also for complete DATs, where nothing else would show it. They are not removed.
- Reduced entries are built while they are written, one DAT at a time. Until then, only the positions of missing items
  are held.

**Data that the format cannot hold.** FDAT has no place for the numbers that No-Intro gives its entries, so `--strict`
would always fail for these DATs. The command does not offer it. Losses are counted by DAT and field instead. A loss
that keeps a missing file from being verified is an error: an entry that the format cannot hold, or an item that keeps
none of the selected hashes. The summary names these, and the exit status is 15.

**Summary.** It starts with the files that could not be read, followed by the source DATs with their status, and then
the counts and warnings. If no file of the collection matched any DAT, a warning says that `SOURCE` may be the wrong
folder.

| Exit status | Meaning |
| --- | --- |
| 0 | Every source DAT has a status, whether or not fixdats were written. DATs with the status `unchecked` cause a warning |
| 1 (`BAD_ARGUMENTS`) | Options that cannot be combined, a problem with `OUTPUT`, a `SOURCE` that cannot be read, or a lost worker |
| 10 (`NOT_SUPPORTED`) | None of the source DATs could be checked. The collection is not read if this is clear before |
| 12 (`BAD_DAT`) | A source DAT could not be loaded, or changed during the run |
| 15 (`PARTIAL_FAILURE`) | The run is finished, but files could not be read, or a missing file could not be written in the format |

### MCP tool

`dat_fixdat` takes the same options, and gives the same result. It differs from the CLI in these points:

- It works on folders of the server, so it is only offered if `mcp.local-files` is on.
- It runs as a job, with `wait`, `job_status` and `job_cancel`. Only one job runs at a time, so it, `manage` and
  `dat_generate` block each other. A cancelled job writes nothing.
- It returns the status, counts and path for each source DAT, and the errors. It does not return the missing files,
  which can be many thousands. They are in the fixdats.

### Release stages

Each stage is one pull request.

1. **Groundwork without a change in behavior:** the shared scan and the shared loading of DATs, with tests that pin the
   current results of `manage`.
2. **Rules:** `coverage()` and its tests, one for each row of the table of cases.
3. **Command:** `frit.frontend._common.fixdat`, `frit dat fixdat` and its documentation.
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
- **Reason for Rejection**: Rejected by author, who first asked for it and then chose one fixdat for each source DAT.

#### List items that cannot be checked beside other missing files

- **Pros**: The fixdat would name the `.cue` of a disc even if the DAT has no hashes for it.
- **Cons**: A found track would only be a `PARTIAL` match, as the `.cue` in the same entry is still required.
- **Reason for Rejection**: Rejected by author: such items are never listed. The summary names their games.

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
- **Cons**: `IncompleteGame.missing` leaves out tracks that only a partial image holds, and has nothing for games that
  nothing matched.
- **Reason for Rejection**: Missing files would be left out, which is the error that this design has to avoid.

#### A separate module for the rules

- **Pros**: It could not affect `manage`, and could be tested by itself.
- **Cons**: The handling of images and sheets would exist twice and could drift apart.
- **Reason for Rejection**: Rejected by author in favor of a new result of `GameAssembler`.

#### Trust the games that `GameAssembler` calls complete, and correct the rest

- **Pros**: The least code.
- **Cons**: The rules would be split over two places.
- **Reason for Rejection**: Rejected by author in favor of a new result of `GameAssembler`.

### What counts as present

#### Count every track inside a partial image

- **Pros**: Simpler. An item would be present if any verified data matches it, and most special cases would go away.
- **Cons**: `manage` cannot combine a partial CHD with loose tracks, so the game would stay incomplete even after all
  files in the fixdat are found.
- **Reason for Rejection**: Rejected by author: the rule for partial images is kept in its narrower form.

#### Treat headered ROMs as missing, as `manage` does

- **Pros**: "Not in the fixdat" would always mean "`manage` can write it".
- **Cons**: The user would look for data that they already have.
- **Reason for Rejection**: Rejected by author: headered ROMs count as present.

#### Fixed choices for plain data

- **Pros**: With raw fallback always on, or on unless an option turns it off, files of incomplete discs are never listed
  because of a configuration key.
- **Cons**: The command would ignore a setting that `dat report` and `manage` follow. Always on would also hash large
  unrelated files, with no way to prevent it.
- **Reason for Rejection**: Rejected by author: the configuration key applies, and a warning is shown when it is off.

### Output

#### Refuse to run if a fixdat of an earlier run exists

- **Pros**: File names stay the same, and an old fixdat is noticed at once.
- **Cons**: Each run needs an empty folder, or the user has to remove files first.
- **Reason for Rejection**: Rejected by author in favor of the time of the run in each file name.

#### A new folder for each run

- **Pros**: The files of a run stay together, and their names stay the same.
- **Cons**: Adds one more level of folders.
- **Reason for Rejection**: Rejected by author in favor of the time of the run in each file name.

#### Always write, or never write, DATs of which nothing is present

- **Pros**: Neither needs an option.
- **Cons**: Always writing can give many near copies of whole DATs with `db:all`. Never writing leaves missing files
  unlisted.
- **Reason for Rejection**: Rejected by author in favor of an option that skips them.

#### `--strict`, as in `dat convert`

- **Pros**: Consistent with the other commands that write DATs.
- **Cons**: FDAT cannot hold the numbers of No-Intro entries, so it would always fail for these DATs.
- **Reason for Rejection**: Losses that matter to a fixdat already lead to exit status 15. The others are counted.

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Safety:** the collection and the source DATs MUST only be read. Existing files MUST NOT be replaced. A run that
  fails or is cancelled MUST NOT leave output behind, unless the process is killed while it publishes several files.
- **Compatibility:** the results of `manage`, `dat report` and `dat match` MUST NOT change. No existing option, exit
  status or configuration key changes, so a rollback only removes the new command and tool.
- **Speed:** a file SHOULD be hashed once, however many source DATs there are. Exceptions are patched ROMs, files that
  several formats fit equally well, and files that are only claimed by some forms of a ROM. The first run reads every
  archive member in full, because recorded checksums are verified. The ROM cache avoids this in later runs.
- **Memory:** the main process holds the source DATs, the match records and the positions of missing items. Reduced
  entries MUST be built one DAT at a time.
- **Concurrency:** workers and reader threads follow `concurrency.workers` and `concurrency.readers`. All new code MUST
  be thread safe, as the MCP server runs jobs beside other requests.
- **Privacy:** a fixdat MUST NOT hold a path of the local system. It does show what the collection lacks, and the user
  guide says so.

## Risks & Mitigations

| Risk | How it is handled |
| --- | --- |
| A drive that is not connected, or a wrong folder, gives a long list that looks valid | Unreadable paths come first in the summary and lead to status 15. A warning is shown if nothing matched |
| Changes for fixdats alter the results of `manage` | The first pull request adds tests that pin these results before the code is moved |
| An unknown companion file causes all tracks of an image to be listed | Accepted, as the list only gets longer. The extension can be added later |
| The user runs `manage` with a fixdat, and gets folders that hold only a part of each game | The help and the user guide say to use the source DAT |
| Old fixdats are mistaken for current ones | The time is in each file name and header, and the summary names the earlier ones |
| `OUTPUT` holds source DATs that were given as single files. If the folder is used as a source later, the fixdats in it are read as well | Accepted. The user guide recommends a folder that is used for nothing else |
| The ROM cache does not notice damage that keeps the size, time and inode of a file | Accepted, as for the other commands |

## Additional Resources

- [Issue #26](https://github.com/Ferroin/frit/issues/26), the request
- [dat.md](dat.md), [dat-generate.md](dat-generate.md), [manage.md](manage.md) and [mcp-base.md](mcp-base.md)
- [FDAT 1.0](../specs/fdat/v1.0.md)
- The source code of [igir 5.8.1](https://github.com/emmercm/igir/tree/v5.8.1) and
  [RomVault](https://github.com/RomVault/RVWorld), which was read but not run

## Future Improvements

- **Whole games as an option**, for users who want to pass the result to a tool that expects them.
- **Reasons for missing files:** the summary could say for each game whether nothing was found, or only a partial image.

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
- **Proposed Changes:** pin the results of `manage` that no test covers yet: a loose sheet that differs, a partial image
  with loose tracks, a headered ROM, a patched ROM, and two formats that fit equally well.
- **Why:** the later changes must not alter `manage`.

#### 2. `common/dat_load.py` (Modify)

- **Type / Scope:** shared loading of DATs.
- **Proposed Changes:** move `_load_dats()`, `_LoadedDats`, `_original_path()` and `_file_name()` here from `manage.py`,
  as `load_dats()`, `LoadedDats` and private helpers. The function takes the excluded formats, the entry filter, the
  cache settings, and two callables for progress and for loading a managed database, instead of `ManageOptions` and
  `ManageFrontend`. `LoadedDats` also holds the original path of each DAT. Errors are raised as the new `DatLoadError`.
- **Why:** both commands need the same DATs, with the same strict handling of errors.

#### 3. `common/manage.py` (Modify)

- **Type / Scope:** caller of the moved code.
- **Proposed Changes:** call `load_dats()`, and raise `ManageDatError` from `DatLoadError` with the same text.
- **Why:** the messages and exit statuses of `manage` stay the same.

#### 4. `common/selection.py` (Modify)

- **Type / Scope:** shared scan.
- **Proposed Changes:**
  - Move the part of `select_with_dats()` that collects the states of the DAT files, runs the scan and checks the states
    again to a private function, which takes the batch function as an argument.
  - Let `_match()` take the predicate that decides which records are kept. `select_with_dats()` passes `_is_usable`.
- **Why:** PR 3 adds a second batch function, which must detect changed DATs in the same way.

#### 5. `tests/frontend/_common/test_dat_load.py`, `tests/frontend/_common/test_manage.py` (Modify)

- **Type / Scope:** tests of the moved code.
- **Proposed Changes:** move the tests of loading, and test that `manage` reports each kind of load error as before.
- **Why:** the code now has a public name in the shared package.

### PR 2: Rules (stage 2)

#### 1. `core/dat/match.py` (Modify)

- **Type / Scope:** matching rules.
- **Proposed Changes:** add `is_checkable(item, hashes)`. It is true if the item records one of the selected hashes. For
  a disk, it is true if `sha1` is selected and recorded.
- **Why:** it has to agree with `item_matches_view()`, so it belongs beside it.

#### 2. `core/dat/assembly.py` (Modify)

- **Type / Scope:** new result of `GameAssembler`.

- **Proposed Changes:**

  ```text
  EntryCoverage        database, entry   positions, as in a MatchRecord
                       missing           positions of the missing items
                       unchecked         positions of the required items that are not checkable
                       checkable         number of checkable items
                       matched           whether any record belongs to the entry

  GameAssembler.coverage(hashes) -> iterator of EntryCoverage
  ```

  - It walks `DatabaseCollection.entries()` in order, and yields one result for each entry that passes the filter.
  - It uses all records that were added, whatever derivations the assembler accepts, and follows the five rules of
    "Rules for missing files". Grouping records by source is shared with `__assemble()`.
  - The extensions of companions are a constant: `SHEET_EXTENSIONS`, `.sbi` and `.sub`, compared in lower case.
  - The docstrings state the rules, and how they differ from those of `games()`.

- **Why:** the author chose to keep all rules about images and sheets in this class.

#### 3. `core/dat/reduce.py` (Create)

- **Type / Scope:** new module without access to files.
- **Proposed Changes:** `ReducedDatabase`, a `ROMDatabase` made from a source database, a mapping from the index of each
  entry to the positions of the items to keep, the metadata, and a name. It builds its entries each time they are read,
  and does not keep them. It removes references as described in "Contents of a fixdat":
  - `parent`, `romof` and `sampleof` are kept if an entry in the result has that name.
  - `cloneofid` is kept if an entry in the result has that ID.
  - `merge` is kept if the entry named by `romof`, or else by `parent`, still lists a file with that name.
- **Why:** the writers need a `ROMDatabase`, and building entries late limits the memory that many DATs need.

#### 4. `tests/core/dat/test_assembly.py`, `tests/core/dat/test_match.py` (Modify), `tests/core/dat/test_reduce.py` (Create)

- **Type / Scope:** unit tests.
- **Proposed Changes:**
  - One test for each row of the table of cases, with records added in every order.
  - Rule 4 with two images of which only one cannot reproduce the sheet, and with one image and one loose disc.
  - For each kind of hash, `is_checkable()` is false only if `item_matches_view()` can never match.
  - A complete parent with an incomplete clone and the reverse, each kind of reference, and an entry with two items of
    the same name.
- **Why:** the table is the definition of the feature.

#### 5. `doc/designs/dat.md` (Modify)

- **Type / Scope:** design of the DAT code.
- **Proposed Changes:** name `coverage()` and `ReducedDatabase`, and link to this document.
- **Why:** it describes who uses `GameAssembler`.

### PR 3: The command (stage 3)

#### 1. `common/selection.py` (Modify)

- **Type / Scope:** scan for fixdats.
- **Proposed Changes:** add `collect_records()`, which takes the collection, scan options, DAT sources, hashes,
  executor, observer and `cancelled`, as `select_with_dats()` does. It returns all match records, the number of ROMs
  that matched, and the errors. Its batch function does the following:
  - It loads each path in every format that fits equally well. If a format applied patches, it loads the path again in
    that format with `autopatch` off, through its own lookup in the ROM cache.
  - It keeps the records of every form that could be loaded. If only the form with patches fails, its error is returned
    beside the records. If all fail, there is only the error.
  - It returns the claims that all loaded forms have in common.
  - With verification on, a `verify_recorded_hashes()` block encloses the whole batch, including the ROM cache, as the
    setting is part of the key of the cache.
- **Why:** the differences listed in "Finding present files" stay in one function that `manage` does not call.

#### 2. `common/fixdat.py` (Create)

- **Type / Scope:** new module, the core of the feature.

- **Proposed Changes:**

  ```text
  FixdatOptions        source, output, dats, dat_format, flags, hashes, skip_absent, verify, entry_filter,
                       autopatch, raw_fallback, exclusions, option_name
  FixdatUsageError     options that cannot be used together, or a problem with the output
  FixdatDatError       a source DAT that cannot be loaded, or that changed
  FixdatFrontend       loading(), load_database(id), scanning(), writing(total), warn(message)
  DatStatus            written, complete, unchecked, skipped
  DatResult            name, version, status, reason, nothing_present, games_missing, files_missing, files_unchecked,
                       unchecked_games, filtered, path, losses, unverifiable, earlier
  FixdatSummary        errors, dats, matched, warnings, settings, stopped; plain data in `data`
  check_options()      everything that can be checked without loading DATs
  run_fixdat()         the five steps of "Overview of a run", with the parameters of run_generate()
  ```

  - *Before loading:* the format and its flags are checked. `OUTPUT` must be a directory or not exist, must be writable,
    and must not be a source DAT directory or inside one, after links are resolved. The same source given twice is used
    once.
  - *Before the scan:* the DATs are loaded, and those without a checkable item that passes the filter get the status
    `unchecked`. If none is left, the run ends without a scan. File names are assigned with `output_name()` over all
    DATs in order, and each is checked with `refuse_existing_path()`.
  - *Scan:* only the DATs that are left are matched. `ScanOptions.excluded` is `OUTPUT`. An error for the root itself
    raises `OSError`.
  - *Result:* one pass over `coverage()` fills the counts and the positions of missing items. "Nothing present" means
    that no record belongs to any entry of the DAT, so a DAT with only a partial image is not skipped.
  - *Write:* the states of the DAT files are checked once more. `convert_collection()` then writes all
    databases. It names files after the headers, so the header of each has the same `-N` or shortened name that was
    assigned before the scan. The names are then the same.
  - *Losses:* `unverifiable` holds the entries with an `OMITTED_ENTRY` loss, and the items whose lost `hashes.*` fields
    leave none of the selected hashes. Other losses are counted by field.
  - *Earlier fixdats:* files in `OUTPUT` with the safe name of a source DAT, ` (fixdat `, a time, `)`, an optional `-N`
    and the extension of any format that can be written. Only names are compared, and no file is opened. DATs that share
    a name share this list.
  - *Stopping:* `stopped` is `cancelled` or `worker-lost`, as in `run_generate()`. Nothing is written then.
  - The start time comes from a function that tests can replace.

- **Why:** the behavior has to be the same in both frontends.

#### 3. `cli/dat/fixdat.py` (Create), `cli/dat/__init__.py` (Modify)

- **Type / Scope:** new Click command and its registration.
- **Proposed Changes:** the arguments and options of "Output", using the shared decorators for `--match-hashes`,
  `--flags`, `--autopatch`, `--raw-fallback`, the exclusions, the filters and `--progress`. `--dat` has the type and the
  default of the one in `manage`, but does not accept `none`. The summary goes through `emit_output()`, warnings and
  errors through `logging`, and the exit statuses follow the table. The help says that a fixdat is for checking files,
  that `manage` needs the source DAT, and that `logiqx-xml` is the format for other ROM managers.
- **Why:** it is the command that the issue asks for.

#### 4. Tests of the command (Create and Modify)

- **Type / Scope:** `tests/frontend/_common/test_fixdat.py`, `tests/frontend/cli/dat/test_fixdat.py` (Create);
  `tests/frontend/_common/test_selection.py` (Modify).
- **Proposed Changes:**
  - *Round trip,* for each writable format: remove files from a complete collection, write the fixdat, and match each
    removed file against it. A single missing file must be at least `DERIVED`. Then put the files back, and check that
    no fixdat is written.
  - *Scan:* a headered ROM, a headered FDS file, a patched ROM whose original is in the DAT, one whose patched data is,
    a patch that cannot be applied, a patch file that a DAT lists, two formats that fit equally well, and a CUE sheet
    with a missing track, with and without raw fallback.
  - *Unchanged `manage`:* for the same collections, `select_with_dats()` gives the results that PR 1 pins.
  - *Evidence:* a ZIP file with a wrong recorded CRC32, with verification on and off, and with a ROM cache that another
    command filled.
  - *Statuses:* each status, a DAT with only identifiers, one with only hashes that are not selected, an empty one, one
    whose entries are all filtered out, and `--skip-absent-dats` with a partial image.
  - *Output:* two DATs with the same name of which one is complete, an existing file, an output inside a DAT directory,
    also through a link, one inside `SOURCE`, a long name, earlier fixdats, and a header without local paths.
  - *Failures:* an unreadable folder, a root that cannot be read, a DAT that is damaged or changes during the run, a
    lost worker process, and cancellation in each step, each with its exit status and without output where none is
    allowed.
  - *Losses:* a DAT with only `xxh3_64` hashes written as Logiqx XML, and No-Intro numbers in FDAT.
- **Why:** the round trip is the test of goals 2 and 3.

#### 5. Documentation of the command (Create and Modify)

- **Type / Scope:** `doc/user/cli/dat-fixdat.md` (Create); `README.md`, `doc/user/cli/README.md`,
  `doc/user/cli/manage.md`, `doc/user/dat-conversion.md`, `doc/user/CONFIG.md`, `doc/designs/manage.md`,
  `doc/designs/dat-generate.md`, `doc/designs/dat.md` (Modify).
- **Proposed Changes:**
  - The new guide follows the user journeys. It explains what counts as present, the table that compares the three
    commands, why fixdats should have a folder of their own, how to put found files in place with `manage`, and that a
    fixdat shows what the collection lacks.
  - `README.md` and the CLI README list the command. The guides of `manage` and of DAT conversion link to the new one.
    `CONFIG.md` names the command where it lists those that an option applies to, and says that
    `verify-container-hashes` does not apply to it.
  - `manage.md` and `dat-generate.md` in `doc/designs/` name fixdats as a non-goal or as later work, and now link here.
- **Why:** the repository requires documentation in the same commit as the behavior.

### PR 4: The MCP tool (stage 4)

#### 1. `mcp/tools/fixdat.py` (Create)

- **Type / Scope:** new tool `dat_fixdat`.
- **Proposed Changes:** the arguments of the CLI in the style of `manage` and `dat_generate`, a required `output_path`,
  `wait`, and a description for AI clients. It checks the options, starts a job with `start_job()`, and reports the scan
  and write phases. An unset `raw_fallback` follows the configuration. Of `FixdatSummary`, it returns everything but the
  names in `unchecked_games`, which it replaces with their number.
- **Why:** a run takes longer than a client waits for a call.

#### 2. `mcp/tools/__init__.py`, `mcp/tools/_job.py`, `mcp/_dispatch.py`, `mcp/tools/manage.py`, `mcp/tools/generate.py` (Modify)

- **Type / Scope:** registration and descriptions.
- **Proposed Changes:** add `dat_fixdat` to `TOOL_NAMES`, `LOCAL_ONLY_TOOLS` and `create_job_tools()`. The descriptions
  of `job_status`, `job_cancel`, `manage` and `dat_generate` name it where they list the tools that start jobs.
- **Why:** a tool is only offered if it is registered, and must be hidden if local files are off.

#### 3. Tests and documentation of the tool (Create and Modify)

- **Type / Scope:** `tests/frontend/mcp/tools/test_fixdat.py` (Create); `tests/frontend/mcp/test_server.py`,
  `tests/frontend/mcp/test_jobs.py` (Modify); `packages/frit-frontend-mcp/AGENTS.md`, `doc/user/mcp/README.md`,
  `doc/designs/mcp-base.md` (Modify).
- **Proposed Changes:** test the result, both phases, cancelling in each, the refusal while another job runs, the
  setting for local files, and that the CLI and the tool write the same entries. The documents list the tool with the
  others that work on whole folders and run as jobs.
- **Why:** the tool shares its job slot and its status with `manage` and `dat_generate`.

### Verification Plan

- **Required checks:** all of those in the root `AGENTS.md`, for each commit: `pytest`, also with every other supported
  Python version and a free-threaded build, `bandit`, `ruff check`, `mypy`, `detect-secrets`, `rumdl`, `typos` and
  `reuse lint`.
- **Coverage:** 100% is the goal for each new module, and the report explains any module below 90%.
- **Windows:** the test suite of each pull request is run on the Windows test system.
- **ROM cache:** `rom_info_cache_action()` stays `KEEP`, as no change affects detection, hashes or reports.
- **By hand, with the local collection, before PR 3 is merged:**
  - Compare the output of `manage` for a folder of each platform before PR 1 and after PR 3. It must be the same.
  - Make fixdats for a folder of each platform. For a sample of the listed files, confirm that the collection lacks
    them. Move some present files away, and confirm that exactly these are added.
  - Run the command with `--dat db:all`, and record its time and memory. Compare them with `manage --dat db:all` on the
    same folder. The results go into the pull request.
- **By hand, with other tools:** before PR 3 is merged, load a Logiqx fixdat in RomVault and igir.

--------------------------------------------------------------------------------

*Drafted with EGM.*
