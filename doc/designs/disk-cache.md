# ROM cache and disk cache changes

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-23

--------------------------------------------------------------------------------

## Overview

FRIT is a tool and a Python library that identifies ROM files and reports what is in them. It has a command line and an
MCP server. It keeps two disk caches of its own results. The ROM info cache holds the report and hashes of each ROM.
The DAT cache holds parsed DAT files, which are lists of known ROMs with their hashes. This design replaces the ROM
info cache with a new **ROM cache**, and changes how the DAT cache records use and removes entries. It resolves [issue
#110](https://github.com/Ferroin/frit/issues/110), but departs from it in several points (see Relation to Issue #110).

The ROM cache is one SQLite database that holds three kinds of entry:

- **hashes** of a file, a track or patched data, shared by every command;
- **selections**, which are the format, archive member and patches found for a file, so that it need not be detected
  again;
- **metadata**, which is the rest of what `frit rom info` reports.

Looking up an entry takes no exclusive lock, so several FRIT processes can use the cache at once. A lookup only writes
the first time that an entry is used again, or if the cache has gone through its entries since. The cache has one size
limit, and entries are removed in small steps.

After the PRs of this design, `frit rom info` and the `rom_info` tool of the MCP server use the ROM cache. The main
benefit comes later. `frit manage`, which `doc/designs/manage.md` describes, compares whole collections with DAT files.
From PR 6 of that design on, **scans** take hashes from the cache. Today, that design still detects the format of each
file on each run. PR 6 of this design changes its text, so that scans take formats from the cache too.

## Glossary

- **Scan:** a command that goes through many ROM files and compares them with DATs, usually with several processes.
- **Hit:** a lookup that finds an entry that can be used. A **miss** is any other lookup.
- **Selection record:** the format, archive member and patches that a command's settings lead to for a path.
- **Content record:** what is known about data that was loaded in one way. Hashes and metadata belong to it.
- **Entry:** a selection record, a content record with its hashes, or the metadata of a content record.
- **View:** one form of a ROM's data that can be hashed, such as the file as stored, the data after patches, or a track
  inside a disc image. `doc/designs/manage.md` uses the same term.
- **File state:** what FRIT records about a file to notice that it has changed, such as its size and modification time.
- **Dependency:** a file that a cached result was made from, or a path that was checked and did not exist. Tracks,
  patches and playlists are examples.
- **Partial entry:** a content record that has some, but not all, of the hashes FRIT supports.
- **Recorded hash:** a hash that a container stores, such as the CRC32 of a ZIP member. FRIT can use it without reading
  the data. A **computed hash** comes from reading the data.
- **New entry:** one that was not used again since it was stored. A **used entry** is one that was.
- **Mark:** a value on a used entry that says it was used since the cache last considered removing it.
- **CLOCK:** a rule for removing entries. It goes through the used entries in a circle. It removes entries without a
  mark, and clears the mark of the others, which gives them one more round.
- **Remembered key:** the key of a new entry that was removed. If it is stored again, the entry counts as used at once
  (A6).
- **Step limit:** the largest number of records that one transaction looks at to remove entries.
- **Cleanup:** what FRIT does if the ROM cache grows to 105% of its limit. Storing is paused until enough entries are
  removed (A6).
- **Plugin snapshot:** a description of the loaded plugins. It has two parts: a **signature** of the active formats,
  their priorities and the plugin configuration, and the **versions** of the plugins. The **environment** of a record
  is the snapshot it was made with, and the settings it depends on.
- **WAL:** a journal mode of SQLite in which reading and writing can happen at the same time. The other modes FRIT uses
  are called **rollback journal** modes here.
- **p99:** the time that 99% of operations stay within.

## The Old ROM Info Cache

All PRs of this design have been merged. This section and the next describe FRIT as it was before them. "Today" and
"the current cache" mean the same in the rest of this document.

Only `frit rom info` and the `rom_info` MCP tool used the ROM info cache. It was an SQLite database with one entry for each
combination of path, loading options, frontend and signature of the plugin snapshot. The plugin versions are stored in
the entry, not in its key. An entry holds the whole report, the hashes computed so far, and the state of the files it
was made from. The limit is a number of entries, 10,000 by default.

A lookup builds the plugin snapshot and the key, takes an exclusive lock, reads the entry, and checks its files. If a
plugin or FRIT itself has another version than when the entry was made, FRIT asks each changed plugin what is still
valid. If the set of plugins is not the same, the entry is not used. Otherwise, it calls the plugin's method
`rom_info_cache_action()` with the format, the old version and the new one. There are three answers: `KEEP`,
`REFRESH_METADATA` and `REFRESH_ALL`. If plugins disagree, the answer that keeps the least is used. Built-in plugins
answer `KEEP` unless they define something else, and other plugins `REFRESH_ALL`. An entry from a newer version of FRIT
is not used. This design keeps these rules.

## The Problem

The ROM info cache works, but it is slow with several processes and when it is full, and few commands use it.

- **Every hit writes.** A hit takes an exclusive lock and saves the time of use. On a disk, saving takes most of the
  time: a hit is 4 to 10 times faster on tmpfs, which keeps files in memory.
- **More processes do not help.** Because of the lock, 8 processes together get about as many hits per second as one on
  XFS, and fewer on tmpfs. A faster disk does not solve this.
- **Removing entries stops everything.** When the cache is full, FRIT reads and checks every entry while other processes
  wait. With 10,000 entries this takes 1.6 to 2 seconds on every filesystem tested, including tmpfs, so the time does
  not come from the disk. It happens about once per 100 new entries.
- **Building the key is slow.** FRIT describes all plugins and formats again for each lookup. This takes longer than the
  lookup itself.
- **Formats are always detected again.** This takes about 117 ms for a ZIP file, even when the file is already in the
  operating system's cache.
- **Commands do not share results.** The CLI and the MCP server never use each other's entries, and any difference in
  the loading options gives a separate entry.

These are measurements of the current cache with 10,000 synthetic entries:

| | Linux, btrfs | Linux, XFS | Linux, tmpfs | Windows |
|---|---|---|---|---|
| Hit with 1 process, median / p99 | 5.5 / 9.9 ms | 2.3 / 6.7 ms | 0.56 / 0.68 ms | 2.9 / 4.5 ms |
| Hit with 4 processes, median / p99 | 23 / 29 ms | 9.7 / 16 ms | 3.5 / 3.9 ms | 3.2 / 192 ms |
| Hit with 8 processes, median / p99 | 45 / 55 ms | 20 / 29 ms | 7.7 / 8.3 ms | 2.9 / 511 ms |
| Hits per second, 8 processes together | 177 | 387 | 1,044 | 333 |
| Insert that removes nothing, median / p99 | 5.8 / 10 ms | 2.5 / 6.6 ms | 0.78 / 1.0 ms | 4.2 / 5.5 ms |
| Insert that removes entries | 1.7 s | 1.6 s | 1.8 s | 1.9 to 2.0 s |

With 1 process, XFS reached 417 hits per second and tmpfs 1,792. The times do not include building the key. Its largest
part is the plugin snapshot, which does not depend on the filesystem and takes 20 to 32 ms for each lookup. The first
lookup of a process also has to load the plugins (see Open Questions).

The three Linux columns come from one session, and the Windows column from two earlier ones. On Linux, btrfs and XFS
were on NVMe drives. The btrfs volume uses compression, and the XFS volume spans two drives, so the difference between
them is not only due to the filesystem. A background computing job was using the processor at the lowest priority
during all Linux tests. The kernel reported almost no waiting for the processor.

The Linux system has a 16-core processor. FRIT also has to work on much slower systems, down to processors of about 1
GHz without instructions that speed up hashing.

In the rest of this document, single times are from the Linux system with btrfs. Ranges cover both Linux filesystems
and Windows, unless the text says otherwise.

No user has reported these problems. They were found by reading and measuring the code. They become important with
`frit manage`: part C8 of `doc/designs/manage.md` makes every command that needs hashes, except `rom verify`, use the
cache, from several processes at once. A scan of 50,000 ROMs would then spend about 2 to 5 minutes on hits alone on
these disks, and longer if the cache is too small for the collection.

The DAT cache has a smaller problem of the same kind. Recording that a DAT was used rewrites the whole index.

## Goals

1. **The second scan reuses results.** The first scan of a collection fills the cache with hashes and formats. The
   second takes them from it for every file that has not changed, as long as the collection fits. There are three
   exceptions: data smaller than the hash cutoff (goal 6), files whose format could not be detected or is ambiguous,
   and the check whether an archive as a whole is a ROM. A scan makes this check for each archive before it looks at
   the members. If the cache is already full of used entries, a new collection is only kept from its second scan on, so
   the third scan is the first that reuses all results (A6).

2. **Hits seldom write.** A hit writes only if its entry is new or has no mark. The second scan of a collection
   therefore saves a mark for each record, in batches of 32. Reading the same entries again, with nothing removed in
   between, writes nothing.

3. **Speed.** These targets apply to the Linux development system and the Windows test system. They include building the
   key, but not the first lookup of a process:

   | Operation | Target |
   |---|---|
   | Hit on a marked entry, 1 process | median of 1 ms or less |
   | Hit on a marked entry, 8 processes | median of 2 ms or less, p99 of 20 ms or less |
   | Hits per second, 8 processes together | 4,000 or more |
   | Any commit, including one that removes entries, but not a cleanup (A6) | p99 of 250 ms or less |
   | Repeated scan of 50,000 unchanged ROMs with 8 processes | less than 1 minute of elapsed time on cache work |
   | Cached `frit rom info` in a new process, whole command | no slower than before this design |

   The target for commits was tested with one process that stores results with short pauses, while seven others read.
   Storing without a pause can take longer (see Limits of the Measurements), and few users are expected to have such a
   load. The first scan of a collection by 8 processes is a normal load, but was not tested. The benchmark of PR 4
   measures it. A result above 250 ms counts as a missed target there too. This happened on btrfs, and the author has
   accepted it (see Results of the Implementation).

   Scans only use the cache after PR 6 of `doc/designs/manage.md`, so the target for the repeated scan is checked
   there. The PRs of this design check it with generated records. The last target includes loading the plugins. Before
   this design, it was about 850 ms on Linux. The value for Windows is measured before PR 2, which already makes
   `rom info` faster.

4. **Results do not depend on the cache.** A command gives the same result with and without it, including after a change
   of plugins, plugin versions, configuration or decryption keys. A change of a file that keeps its size, modification
   time and inode is not noticed, as today.

5. **Commands share hashes.** Commands share hashes when they load the same data from the same path: the same format,
   archive member, applied patches and excluded container formats. The path must be the same too, whether it is typed
   as a relative or an absolute one. Symbolic links count as other paths, and so do paths with `..` in them. The same
   goes for whether recorded hashes are verified, whether a playlist is followed, and the patch limits of a patched
   ROM. It does not matter how the format or patches were chosen, or whether the CLI or the MCP server loaded the ROM.
   A scan that opens a member of an archive shares hashes with a command that opens the archive. Hashes computed by
   different commands or processes are added to the same record, and no hash that was stored is lost. A result that
   could not be stored is computed again.

6. **Hashes of small data are not cached.** Hashes are only stored for views of at least 64 KiB. The user can change
   this cutoff.

7. **Limited size.** The three kinds of entry share one size limit, which the user can set. The default is 1% of the
   size of the filesystem that holds the cache, but at least 256 MiB and at most 1 GiB. Metadata uses at most half of
   the limit.

8. **One-off scans push out few used entries.** New entries are removed before used ones while they take more than 10%
   of the records. A scan of other ROMs can therefore push out some used entries of a full cache, but not most of them,
   however large it is.

9. **The cache never makes a command fail.** Entries that are out of date or damaged are dropped when they are found. If
   the cache cannot be read or written, the command continues without it and says so once.

10. **A full check on request.** `frit cache prune --check` reads every entry and drops the damaged ones.

11. **A journal mode for each database.** The ROM cache uses WAL where it works, and a rollback journal otherwise. The
    DAT cache uses a rollback journal by default. A mode set by the user applies to all of FRIT's databases.

12. **A DAT cache that follows the same rules.** It uses CLOCK, and finding a DAT or recording that it was used no
    longer reads or rewrites the whole index.

## Non-Goals

- Changing the submission cache of the MCP server, which holds files that a client sent instead of naming a path.
- Sharing a cache between systems. Several processes on one system can share it.
- Storing data outside SQLite, or in a format of FRIT's own (Alternative I).
- Deciding by benchmark which hashes are worth caching.
- Changing how the DAT cache stores the contents of DATs. Only its index and the ID of the format change (Part B).
- Finding the entries of a file that was moved or renamed. Its path is part of the keys, so its hashes are computed
  again. This also applies to a whole collection if its directory is renamed.
- Caching failed or ambiguous format detection. Such files are detected again on each scan, because a failure can have
  a passing cause outside FRIT.
- Making the first scan faster.
- Extending the cache to scans and other commands. `doc/designs/manage.md` covers this in PR 6, which builds on this
  design.

## Relation to Issue #110

| Request in the issue | In this design |
|---|---|
| Better rules for removal than LRU, such as CAR, and reads that seldom write | met: CLOCK with two ideas from CAR (A6, Alternative C) |
| Storage that is more efficient than SQLite | not followed: Alternative I |
| Three caches, for hashes, formats and other metadata | changed: tables in one database, and selections instead of formats (Alternative A) |
| Entries with only some of the hashes | met (A5) |
| Only hashes that take more than 250 ms, found by a benchmark, with a `hash benchmark` command | changed: a fixed cutoff that the user can set (Alternative D) |
| Limits that adapt | changed: the default depends on the size of the filesystem (goal 7) |
| Removing some entries more than needed, so that it does not happen for each new entry | met: from 100% to 95% (A6) |
| Damaged entries are dropped when found, and `cache prune --check` | met (A7, A8) |
| Entries of missing files are removed first | not followed when entries are removed to make room: Alternative E. `frit cache prune` still does it. |
| XXH3 for keys | changed: BLAKE2b (smaller decisions) |
| Only the standard library otherwise | met |

## Open Questions

Two questions were answered by the PRs, as Results of the Implementation shows: the plugin snapshot is reused often
enough to meet the 1 ms target, and the complete lookup meets the targets with generated records. These are still open:

- **Does a repeated scan of real ROMs meet its target?** This is measured after PR 6 of `doc/designs/manage.md`.
- **Do the cutoff and the targets fit slow systems?** All measurements were made on two fast systems with local
  storage. No PR answers this. The user can change the cutoff.

The first lookup of a process is not covered by the targets, and this design does not make it faster. FRIT has to load
all format plugins first, which took about 0.4 s on Linux and 0.5 s on Windows (median of 5 runs). Building the
snapshot was only about 35 ms of that. Without Python's compiled files, as in the first run after an update, it took
1.2 s and 1.4 to 2.7 s.

## Critical User Journeys (CUJs)

CUJs 1, 3, 4 and 5 describe scans, so they also need PR 6 of `doc/designs/manage.md`.

### CUJ 1: Scanning a collection again

- **Given:** a cache with enough free space for a collection, which was scanned once, and has not changed. The plugins
  and settings are the same.
- **When:** the user scans it again with any command that uses the cache for hashes.
- **Then:** views of 64 KiB or more are not read for hashing, and formats in the cache are not detected again. For an
  archive, only the check whether it is a ROM as a whole is repeated. The result is the same as that of the first scan.

### CUJ 2: Asking for one more hash

- **Given:** the cache holds the CRC32 and SHA-1 of a ROM.
- **When:** the user asks for CRC32, SHA-1 and SHA-256.
- **Then:** only SHA-256 is computed. The entry then holds all three. If another process adds MD5 at the same time, the
  entry holds all four.

### CUJ 3: Updating FRIT or a plugin

- **Given:** a filled cache, and a new plugin version that fixes the detection of one format.
- **When:** the user scans the collection again.
- **Then:** entries that the plugin says are affected are made again when they are looked up. The others are still used.
  Nothing is made again in bulk when FRIT starts.

### CUJ 4: Scanning a large set once

- **Given:** a full cache with entries that have been used since they were added.
- **When:** the user scans a large set of other ROMs once.
- **Then:** most of the used entries are still there afterwards. No command waits for a check of the whole cache.

### CUJ 5: Several processes at once

- **Given:** a scan with 8 processes, an MCP server and a separate CLI command, all with the same cache.
- **When:** they read and add entries at the same time.
- **Then:** each gets correct results, no hash that was stored is lost, and in WAL mode hits do not wait for processes
  that write.

### CUJ 6: Cleaning the cache

- **Given:** some ROMs were deleted, and others are on a drive that is not connected.
- **When:** the user runs `frit cache prune`.
- **Then:** entries of deleted files are dropped. Entries of files whose directory is missing or empty are kept, so the
  drive can be connected again without losing them. With `--check`, damaged entries are dropped too.
- **Exception:** some filesystems, such as FAT and exFAT on Linux, can give files other inodes when they are mounted
  again. FRIT then takes the files for changed ones, and computes their hashes again.

### CUJ 7: A damaged or read-only cache

- **Given:** a cache database that is damaged, or in a directory that cannot be written.
- **When:** the user runs a command that uses the cache.
- **Then:** the command gives its normal result, with one warning that names the cache.

### CUJ 8: Using cached DATs after the update

- **Given:** a DAT cache from before this design.
- **When:** the user runs a command with these DATs for the first time after the update, and then again.
- **Then:** the first run parses each DAT once more. The second takes them from the cache, and does not write to the
  index.

## Technical Plan (Architecture)

### Part A: The ROM cache

#### A1. Two records per ROM

The cache answers two questions with two records. The first is what a command's settings lead to for a path. The second
is what is known about the data that was loaded.

```text
 absolute path + all settings that affect detection
            |
            v
 +---------------------+   not found or out of date    +------------------+
 |  selection record   | ----------------------------> | detect, load ROM |
 |  format, member,    | <---------------------------- | (stores record)  |
 |  applied patches    |                               +------------------+
 +---------------------+
            |
            v   absolute path + member + format + patches + settings that affect the data (A3)
 +---------------------+
 |  content record     |
 +---------------------+
     |            |
     v            v
 +--------+   +----------+
 | hashes |   | metadata |   read only by commands that report metadata
 +--------+   +----------+
```

- **Selection record.** It holds the format, the archive member and the patches that were applied. It takes the role of
  the format cache in issue #110. A command that names a format has one too, because the archive member and the formats
  of patches still have to be found.
- **Content record.** Hashes and metadata belong to it. Commands share it when they load the same data, however the
  format or the patches were chosen. For example, the CLI looks for patches by default and the MCP server does not. They
  still share hashes of a ROM without patches.
- **Metadata** is optional. Only commands that report metadata, which is `rom info` today, read it. If it is missing or
  out of date, they make it and store it, as for a missing hash. Scans never read or write it.

A result is stored only if it is **definite**. No selection record is stored in these cases, because the next run could
give another result:

- Detection fails, or several formats match equally well. If the user then picks a format, the content record is stored
  under that format.
- A file could not be opened or read during detection. Many formats treat this as "does not match", so another format
  can win. FRIT therefore notes such errors where files are read, in the same way as it notes dependencies.
- A format that matched better could not load the file.
- Only the final fallback format matched, which PR 8 of `doc/designs/manage.md` adds. It means that FRIT does not know
  the file.

In the same way, a hash is not stored if a file that it needs could not be read. Metadata is not stored if any file
could not be read while the ROM was loaded or used, because the report may lack something. If the name of a component
cannot be written as UTF-8, nothing is stored for the ROM. A content record is only stored if it has a hash or
metadata, so a small ROM may only have a selection record.

#### A2. Tables

All tables are in one SQLite database. The names of columns are part of the design, but their exact types are not.

| Table         | Key                                                  | Holds                                                                                                                                                                   |
| ------------- | ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `environment` | `id`; unique on all other columns                    | the two signatures (A4), the plugin versions, and the version of FRIT                                                                                                   |
| `record`      | `id`; unique `key`                                   | kind (selection or content); new, used or marked; environment, path, dependencies, format; for selections also member, match level and patches                          |
| `hash`        | `content` (an `id` of `record`), `view`, `algorithm` | the value, in binary, or as text if it is not lowercase hexadecimal, such as those of libretro, or null if the hash does not apply to the view; for a checksum of a container, whether it is valid                                                |
| `metadata`    | `id`; unique `content` with `variant`                | mark, environment, dependencies, encoding, report                                                                                                                       |
| `removed`     | `id`; unique `key`                                   | remembered keys: the first 8 bytes of the keys of new records that were removed                                                                                         |
| `state`       | `name`                                               | positions of the removal, the end of the CLOCK round, number of all and of new records, size of the metadata, whether entries are being removed or a cleanup is running |

- Both kinds of record are in one table. The two records of a ROM are stored together, so they are next to each other,
  and are removed at about the same time.
- The `id` of `record` uses SQLite's `AUTOINCREMENT`, so it is never used twice.
- `hash` is a `WITHOUT ROWID` table. SQLite stores its rows sorted by the key, so the key is stored once, and all
  hashes of a record are next to each other. A normal table would take 271 instead of 174 bytes per ROM. Packing all
  hashes of a record into one value would take 125 bytes, but adding a hash would then mean changing a value that
  another process may also have changed.
- A null hash value means that the hash does not apply, such as a whole-disc hash of a format that has none. A missing
  row means that it has not been computed.
- Checksums that a container records about its own data, such as those of a CHD file, are rows of `hash` too. FRIT has
  to read the whole disc to tell whether they are valid. That result is stored here and not in the metadata, so it is
  not lost when metadata is removed or made again. The names of their views are `container/NAME`, because a CHD file
  can hold two different SHA-1 values. The cutoff does not apply to them.
- For the CRC32 of a ZIP member, FRIT only knows whether it is valid if the user asks for verification. This setting is
  part of the key, so a stored value never has to change later.
- `mark` is 0 for a new entry, 1 for a used one and 2 for a marked one. Metadata and the index of the DAT cache only
  use 1 and 2.
- `view` is a text. It is `rom` for the whole stream and the two identifiers, `rom/components/NAME` for a component,
  and `container/NAME` for a checksum of the container. If a report has hashes in other places than its top level, the
  location comes first, as in `parts/1/rom`. PR 6 of `doc/designs/manage.md` adds other views, whose text starts with
  `match/`.
- The match level says how well the format fits. Scans compare it with the level that the user asks for. It is null if
  the command does not know it, as `rom info`. A scan then detects the format again, and adds the level.
- `variant` is a digest of what changes a report but not the data: the path and the paths of given patches as typed,
  which the report shows, the settings that decide which patches are found, and the order of the active filename
  parsers, in which the report lists their results. The settings are whether patches are looked for, the excluded patch
  formats and the patch limits. If only the priority of a filename parser is changed, only the report is made again.
  All of this is known before the ROM is loaded. The dependencies of the metadata include the paths of all
  patches that were looked for.
- The lookups use the unique keys. They do not need statistics that SQLite collects. A test of the current cache showed
  that outdated statistics can make a lookup read a whole table.
- The page size is 4 KiB. Dependencies are compressed with zstd if that makes them smaller, and metadata as today. See
  Pages and compression under Measurements.
- A ROM with four hashes takes about 1,123 bytes without metadata, so 256 MiB holds about 239,000 ROMs. Metadata adds
  1,290 bytes.

#### A3. Keys and views

A key is the BLAKE2b hash, with 128 bits, of a list of values in a fixed order. BLAKE2b is part of Python, so the cache
needs no new dependency, and `xxhash` stays optional.

- **Selection key:** the absolute path, and every argument that can change which format, archive member or patches are
  chosen. Today these are the format or that it is detected, the excluded formats of each kind, whether patches are
  looked for, the patches given and their format, the patch limits, whether playlists are followed, and whether
  recorded hashes are verified. The patch limits say how large a patch and its result may be. A new argument of this
  kind must be added to the key. The next one is `raw-fallback` from PR 8 of `doc/designs/manage.md`, which decides
  whether a file in an unknown format is treated as plain data. Its three states, on, off and not given, need different
  keys.
- **Content key:** the absolute path, the archive member, the concrete format, the path and format of each applied
  patch in order, the excluded container formats, and whether recorded hashes are verified. The patch limits are added
  if there are patches, and whether playlists are followed if the format is a playlist. The CLI follows playlists and
  the MCP server does not, so they would otherwise never share hashes.

The **absolute path** is the path as typed, with the current directory in front if it is relative. Symbolic links in it
are not followed. FRIT looks for patches, tracks and other files beside the path that was typed, and uses its file name
to detect some formats. A link and its target can therefore give different data. The current cache does include the
path as typed, so it does not have this problem. Paths that differ in `..` or, on Windows, in the case of letters count
as different ones. Their hashes are computed and stored once for each. The current directory is the one that the
operating system reports. If the user entered it through a link, it may be the target of the link.

If the path leads into an archive, as in a scan that opens `game.zip/game.sfc`, it is split into the archive and the
member before the content key is made. The path in the key is then that of the archive. A command that opens `game.zip`
and finds the same member gets the same key.

Verification of recorded hashes is in the key because it changes which value is reported when a container records a
wrong hash. Without it, a run that asks for verification could get an unverified value. If the user changes this
setting, the next scan computes all hashes again.

Each record also stores its path, and a lookup compares it. This is a cheap check in addition to the key.

A view is identified by four values, as in PR 6 of `doc/designs/manage.md`:

- **part:** the stream of the ROM it comes from, such as the file as stored or the data after patches;
- **name:** which piece of that part it is, such as `rom` for all of it, or `rom/components/NAME` for a track;
- **role:** what the piece is used for when it is compared with a DAT;
- **size:** the number of bytes that are hashed, after decompression and patching.

The whole stream, the components of a disc, and the identifiers used by RetroAchievements and libretro have fixed
names, so every command uses the same ones. For these views, part, role and size follow from the name and the content
record, so only the name is stored (A2). The size is used for the cutoff. The size of the two identifiers is that of
the ROM. Hashes of a view smaller than the cutoff are not stored. The two identifiers of a playlist are an exception.
The playlist itself is a small text file, but computing them can mean reading a disc, so they are stored whatever the
size is.

#### A4. When a record can be used

A lookup reads the records in one read transaction, so that another process cannot remove part of them in between. A
record can be used if all of these are true:

1. **The files have not changed.** Each dependency has the recorded size, modification time, inode and mode, or is still
   missing. Each file is checked once per lookup, even if both records name it. The device number is not compared,
   because it can change when a filesystem is mounted again. The inode can change too on some filesystems (CUJ 6), but
   it helps to notice a file that was replaced by another one with the same size and time.

2. **The environment fits.** Each record names the environment it was made in. If that is the current one, nothing else
   is checked. If not, these checks follow in this order:
   - The signature for this kind of record is compared with the current one. If they differ, the record cannot be used,
     whatever the plugin versions are. This is the case after a change of a setting or a decryption key.
   - If they are equal, the versions of the plugins and of FRIT are compared with `rom_info_cache_action()`, as the
     current cache does.

   The answer is kept in memory for each environment, kind of record and format, so it is worked out once per process.

An environment has two signatures, because the records depend on different things:

| | Selection | Content and metadata |
|---|---|---|
| Active ROM, container and patch formats, and their priorities | yes | no |
| Plugins that provide ROM, container, patch or file name formats, and the plugins they need | yes | yes |
| Configuration of these plugins, without priorities | yes | yes |
| Expanded size limit: how large data may become when it is decompressed | yes | yes |
| Compatibility revision of FRIT: a number in the code that is raised when old results must not be used | yes | yes |

Configuration includes decryption keys. Only a digest of a key goes into a signature, never the key itself. Today a
changed key is not noticed.

File name parsers only change reports, so which ones are active and their priorities are in neither signature. The
`variant` of the metadata has their order instead (A2).

The priorities are left out of the second signature, because the content key already names the format. Playlists are an
exception: their RetroAchievements identifier is that of the first entry, whose format is detected at that time. Content
records of playlists therefore use the first signature. All other
changes of these plugins count for every record. For example, a new PSP key also drops the hashes of NES ROMs.
Comparing only the plugins that a record needs would drop less, but would keep wrong hashes if a plugin does not
declare that it needs another one.

Two processes with different plugins or plugin settings replace each other's records when they load the same ROMs. The
results stay correct, but the cache does not help them. The CLI and the MCP server read the same configuration file, so
this only happens if the user gives them different ones.

If the signatures are equal, `rom_info_cache_action()` decides what is kept:

| Result | Selection | Hashes | Metadata |
|---|---|---|---|
| `KEEP` | kept | kept | kept |
| `REFRESH_METADATA` | kept | kept | dropped |
| `REFRESH_ALL` | dropped | dropped | dropped |

Records are only dropped or replaced when they are looked up. Because the key does not hold the file state or the
environment, a new result replaces the old one instead of leaving it behind.

##### The current environment

The current environment is built from the plugin snapshot, which takes 20 to 32 ms. It is kept, and used again
while the active plugin manager, its change counter, the change counters of the registries, and the expanded size limit
are the same. Whether recorded hashes are verified is a setting of the whole process too, but it belongs to the keys
(A3) and not to the environment. The ROM, container and patch registries already count changes. The plugin manager and
the registry of file name parsers get a counter. If a loaded plugin has configuration that can be modified, or has
replaced its configuration, the snapshot is built for each lookup. Built-in plugins never do this.

#### A5. Storing results

A result is stored after the ROM is loaded. The files are checked again first. If one changed while it was read, nothing
is stored.

- Hashes are added one row at a time, and an existing row is kept. Two processes can therefore add different hashes to
  the same record.
- If the stored record cannot be used (A4), it is changed in place. It keeps its `id`, and stays new or used as it was.
  The old hashes and metadata of a content record are deleted. An update of a plugin therefore does not turn the used
  records of a collection into new ones.
- Loading a ROM can load more plugins. The environment is worked out again before storing, as today.
- If computing a hash opened more files, such as the first entry of a playlist, they are added to the dependencies of
  the record in the same transaction.
- One transaction stores the results of at most 32 ROMs. If a process holds more, it uses several transactions.

#### A6. Removing entries

FRIT removes records and metadata. Removing a content record also removes its hashes and metadata. Metadata can be
removed alone. A record has one of three states:

| Event | State of the record afterwards |
|---|---|
| It is stored, and its key is not remembered | new |
| It is stored, and its key is remembered | used, without a mark |
| A lookup finds it | used, with a mark |
| It is changed in place, because it was out of date (A5) | as before |
| CLOCK comes to a used record with a mark | used, without a mark |
| CLOCK comes to a used record without a mark | removed |
| It is one of the oldest new records, and too many are new | removed, and its key is remembered |

- **What is removed first.** If more than 10% of all records are new, the oldest new ones are removed. Otherwise, CLOCK
  removes used records.
- **Remembered keys.** This is how a collection gets into a cache that is full of other entries: its first scan leaves
  the keys, its second scan stores the records as used, and its third scan finds them. FRIT remembers at most as many
  keys as there are records, and forgets the oldest first. A key takes about 35 bytes. It is shortened to 8 bytes. If
  two are the same by chance, a record counts as used too early, which does no harm.
- **Rounds.** A round of CLOCK ends at the record that was the last one when the round began. Records that are added
  later wait for the next round. Without this rule, CLOCK would always find the newest records in front of it, and
  never return to old ones.
- **No extra index.** New records always get a higher `id` than all others. FRIT stores the position up to which it has
  removed new records. All records before it are used ones.
- **Saving marks.** A hit on a record without a mark adds it to a list in memory. The list is saved when it has 32
  records, and at the end of a command or MCP tool call. A worker process saves it at the end of each batch of files,
  because it does not know when the command ends. If the database is busy, the list is kept and tried again (A7). A hit
  on a marked record writes nothing.
- **Size.** The size is the number of used pages in the database times the page size, which SQLite reports without
  reading the tables. The size of the metadata is counted in `state`, in the transaction that changes it.
- **Limits.** Removing starts when the size reaches the limit, and continues with each later write until it is below
  95% of it. In a test, the size stayed below 104%.
- **Metadata** has the same rule, with half of the limit. CLOCK removes it, in rounds as above, but it has no
  remembered keys and no rule for new entries, because only `rom info` stores it for now. If the whole cache reaches
  its limit, records are removed, and metadata only together with them. This is intended: metadata can always use its
  half.
- **Size of the file.** The limit applies to the used pages. SQLite uses free pages again, but does not make the file
  smaller, so lowering the limit does not free space on the disk. `frit cache prune` does. `frit cache stat` shows both
  sizes, and the message about a cleanup names the command.
- **Small steps.** Removing is part of a transaction that stores results. The step limit is 2,048 records, which are
  those of 1,024 ROMs. With less, CLOCK cannot clear marks as fast as new results are added, if all records have one.
  Source files are not checked.

Measurements shows how this compares with plain CLOCK.

##### Cleanup

Small steps normally keep the size below 105% of the limit. It can still get there, most likely because the
user lowers the limit. FRIT then cleans up the cache in **cleanup passes**. A pass follows the same
rules as above, but without the step limit. It stops when the size is below 95% of the limit.

1. At 105%, all processes stop storing results until the cleanup has finished. A process that has results to store
   keeps them in memory, for at most 10,000 ROMs. If there are more, it drops the oldest. Marks are still saved. The
   process that cleans up holds a third lock file, `cache-v1.cleanup`, so that only one does so at a time. At the end of
   a command, others wait for it for up to 5 seconds.
2. The cleanup ends when the size is below 95%, or when two passes in a row remove nothing. One such pass is normal,
   because the first pass only clears marks if all records have one. If the size is still 105% or more at the end, the
   limit cannot be reached, for example because it is smaller than an empty database. The process then warns once,
   drops the results it holds, and stores nothing more. It still uses the entries in the cache.
3. The cleanup commits about every 250 ms, then releases the lock file and waits 50 ms, so that other processes get a
   turn.
4. When the write-ahead log is larger than 32 MiB after a commit, the cleanup moves its contents to the database and
   empties it.
5. The user is told that the cache is being cleaned up, by a warning that names the setting for the limit and
   `frit cache prune`. Each commit saves the progress in `state`. If the command is
   stopped, the next write continues from there.
6. The target of 250 ms for commits does not apply to the cleanup.

#### A7. Several processes, and problems with the file

- **Reading** takes no lock of FRIT's own. In WAL mode, readers and one writer work at the same time. This includes the
  first lookup of a process, unless the database has no tables yet or has to be switched to or from WAL. This also
  applies where WAL was asked for but does not work, because each process tries again. The first lookup then waits for
  `cache-v1.lock` for up to 5 seconds. If it does not get the lock, it uses the database in the mode it has.
- **Writing** takes FRIT's lock file for writing, `cache-v1.lock`, and then the write lock of SQLite. `AGENTS.md`
  requires the first, and it also shortened the longest waits in a test, because SQLite sleeps for up to 100 ms between
  two tries. A process tries for up to 5 seconds. If it does not get the lock, it keeps the results and marks in
  memory, and tries again with the next batch. The limit for results is the same as during a cleanup (A6). At the end
  of a command, it tries once more, and then warns that they were not saved. A lost result is computed again by the
  next command that needs it. A lost mark only means that the entry may be removed earlier.
- **Creating the database** is a write. One process creates the tables and sets the journal mode while it holds the
  lock file. Without this, several processes that switch a new database to WAL at the same time can fail at once.
- **Connections** are kept open in a pool for each process. A thread takes one that no other thread is using, or opens
  another. Before a fork, the parent waits for up to 5 seconds until no thread is using a connection, and closes those
  in the pool, because a child that inherits them could miss locks of SQLite. The child opens its own. If a connection
  was still in use, the child does not use the cache. It closes the inherited lock files without unlocking them,
  because unlocking would release the locks of the parent.
- **Journal mode.** `sqlite.journal_mode` has no default value any more. If the user sets it, all databases use it. If
  not, the ROM cache asks for WAL, and all others use a rollback journal. SQLite reports the mode it uses. If that is
  not WAL, FRIT uses the rollback journal of the platform. If the user asked for WAL, FRIT also warns. If the mode
  cannot be changed because another process uses the database, the mode it has is kept.
- **Damaged entries** count as not found. They are dropped with the next write, because a lookup does not write. **A
  damaged database** is replaced by a new one if no other process has it open. Otherwise the process continues without
  the cache.
- **Who has the database open.** Each process holds a shared lock on another lock file, `cache-v1.users`, while any of
  its threads has a connection. To replace a damaged database, a process first takes `cache-v1.lock`. It closes the
  connections of all its threads, gives up its shared lock, and tries to lock `cache-v1.users` for itself, without
  waiting. If this works, it checks again whether the database is damaged, because another process may have replaced
  it. Only then does it delete the database with its `-wal` and `-shm` files, and create a new one.
- **Databases of older versions** are only deleted while their own lock is held. For the ROM info cache of today, this
  is `cache.lock`, because older versions of FRIT do not know `cache-v1.users`.
- **Network filesystems.** WAL does not work if several systems use the database, and SQLite does not always notice
  that a directory is on a network filesystem. The user documentation says to set `sqlite.journal_mode` or another
  cache directory in this case.
- **Other errors,** such as a full disk or a read-only directory, turn the cache off for the rest of the process. The
  user gets one warning per run, also when several worker processes have the problem.

#### A8. Settings, files and commands

| Setting | Meaning | Default |
|---|---|---|
| `cache.rom.max-size` | size limit for the ROM cache; `0` turns it off | 1% of the filesystem, from 256 MiB to 1 GiB |
| `cache.rom.min-hash-size` | smallest view whose hashes are stored | 64 KiB |
| `cache.rom.compression` | as `cache.rom-info.compression` today, for metadata only | `auto` |

- `cache.rom-info` is still read. `disk-entries: 0` turns the ROM cache off, unless `cache.rom.max-size` is set. Other
  values of `disk-entries` are ignored with a warning. `compression` is used if `cache.rom.compression` is not set.
- The database is `rom/cache-v1.sqlite3` in the cache directory. A later version of the tables gets another name, so two
  versions of FRIT can use the same directory.
- `frit cache stat` reports the ROM cache as `rom`, with its size, its limit, and the number of entries of each kind.
  This replaces `rom-info` in the output. The MCP tools `cache_stat` and `cache_prune` cover the ROM cache too.
- `frit cache prune` goes through all records in batches. It drops those whose files have changed or been deleted, or
  for which a file now exists that was missing before. It then brings the size below the limit, deletes rows of
  `environment` that no record uses, deletes databases of older versions, and compacts the database. If the directory
  of a missing file is missing or empty, the record stays. `--check` also decodes every record and runs SQLite's own
  check. If another process prevents compacting, the command says so and succeeds.

### Part B: The DAT cache

The DAT cache keeps one directory per DAT, which holds the parsed data. Its layout does not change. Only the index
does: an SQLite database replaces `index.json`. The ID of the format of the parsed data becomes `frit-dat-cache-v1`, to
have the same version as the new directory (B1). FRIT does not accept the old ID, `frit-dat-cache-v0`, any more.

#### B1. The index

| Table | Key | Holds |
|---|---|---|
| `entry` | `id`; unique `path` with `format` | mark, source file, directory, state of the source file, revision of the format, dependencies |
| `detection` | `source` | the formats found in a file, its state, and the detection options they were found with |
| `pending` | `directory` | directories that no entry uses, and that could not be deleted yet |
| `state` | `name` | position of CLOCK, and the end of its round |

- The index holds what `index.json` holds today, except that a mark replaces the time of use. Detection results are
  stored once for each file, not in each entry. As today, results are only kept for files that have an entry. The row
  of a file is deleted together with its last entry.
- The `id` of `entry` uses `AUTOINCREMENT`, as that of `record` does, so new entries always wait for the next round.
- The rules for when an entry can be used do not change. A lookup reads only the rows it needs.
- All paths in the index are absolute, as described in A3, also if the DAT was given by a relative path. A DAT thus has
  the same entry for both. The current directory can change between loading a DAT and storing it, and a relative path may
  then lead to another file. In this case, the DAT is not stored.
- The index uses a rollback journal, unless the user sets another mode (A7). Each write takes the lock file of the
  index, as today.
- The index is a new file in a new directory, `dat-v1`, in the cache directory. Names of directories that are read from
  the index are checked before anything is deleted, as today. Older versions of FRIT keep using `dats`. Existing
  entries are not converted, so each DAT is parsed once more after the update. `frit cache prune` deletes `dats` if no
  process is using it.

#### B2. Use and removal

- **Marks.** Loading DATs marks those without a mark, in one transaction for all DATs that a command loads. If all are
  marked, nothing is written. A DAT that a command parses and stores because it needs it gets its mark at once. One
  that is only stored in advance, as by `frit dat cache`, does not. This replaces the times of use that are kept in
  memory and saved later.
- **Limit.** `cache.dat.disk-entries` stays the limit. When a new DAT would exceed it, CLOCK removes entries until 95%
  of the limit is left, and at least one. It works in rounds, as in A6. The other rules of A6 are not used, because a
  DAT is normally used again.
- **Order.** `frit cache prune` still removes entries whose DAT is missing first, then broken ones, and then uses CLOCK.

#### B3. Directories in use

A directory must not be deleted while a process reads it. FRIT records the directories a process reads in a **lease**, a
file that the process keeps locked. Today, a lookup and the lease are protected by one lock on the index. A lookup no
longer takes that lock, so the order of the steps protects the directory instead:

```text
 Reader                                     Process that removes an entry
 1. find the entry                          1. delete the row, add the directory to `pending`, commit
 2. add the directory to its lease          2. read all leases
 3. look the entry up again                 3. delete the directory if no lease names it,
    same directory: read it                    and then its row in `pending`
    otherwise: drop the lease, start again
```

The order only protects a directory once its lease exists and is locked. A new lease file could be mistaken for one
that a stopped process left behind, and be deleted, in the moment between opening and locking it. Two rules prevent
this:

- A process creates its lease while it holds the lock file of the index. It needs one lease per cache, so this happens
  once, or again after its last reader has closed. Adding a directory to an existing lease does not need the lock file.
- The process that removes an entry holds the lock file of the index in all three steps, as today.

Threads of one process share its lease. After taking the lock file, a thread checks again whether another one has
created the lease. The lock file is always taken before the locks inside the process.

If the reader still finds the entry with the same directory in step 3, the row had not been deleted yet. The other
process then reads the leases after the reader has done its step 2, and finds the directory in use. If the DAT was
parsed again in the meantime, the entry names another directory, and the reader starts again with that one. If there is
no entry any more, it parses the DAT.

These times are for using one DAT, without loading or matching it. They were measured with the default limit of 1,000
entries, and with 10,000:

| Entries | `index.json` | SQLite |
|---|---|---|
| 1,000 | 23 to 25 ms | 0.1 to 4.4 ms |
| 10,000 | about 240 ms | 0.2 to 5 ms |

## Alternatives Considered

"Rejected by author" means that the author made the decision. This document is the record of these decisions. "Not
chosen" means that this design makes it, for the reason given.

### Alternative A: Separate storage for hashes, formats and metadata

- **Description:** Three caches, each with its own file, limit and rules, as issue #110 suggests.
- **Pros:** Damage to one file does not affect the others. Each cache can have its own way of storing data.
- **Cons:** One disk limit across three files needs its own coordination. A lookup opens several files, and entries of
  the same ROM can get out of step.
- **Reason for Rejection:** Rejected by author. Separate tables in one database need one limit and one way to remove
  entries. In a prototype, SQLite was fast enough once hits stopped taking an exclusive lock and writing.

### Alternative B: Another relation between entries and files

- **Description:** Three other data models: one record for each path and set of options, separate entries that each
  hold their own file state, or one record for each file that all entries link to.
- **Pros:** One record needs one lookup. The other two share the most between commands.
- **Cons:** With one record, a detected format and the same format given by the user do not share hashes, and neither
  do the CLI and the MCP server with their default settings. Separate entries store and check the same file state
  several times. Shared file records need more joins, and a way to remove unused ones.
- **Reason for Rejection:** Rejected by author. The two records keep the simple lookup of the first model, and share
  hashes whenever the loaded data is the same.

### Alternative C: Other rules for removing entries

- **Description:** LRU removes the entry that was used longest ago, as today. Plain CLOCK gives each marked entry one
  more round, without other rules. CAR is a form of CLOCK that also adapts to one-off scans.
- **Pros:** LRU keeps the exact order of use. Plain CLOCK needs no remembered keys and no counters. CAR adjusts the
  share for new entries by itself, and this design always uses 10%.
- **Cons:** LRU writes on each hit. That is a main reason for the slow hits today. With plain CLOCK, a one-off scan as
  large as the cache removed almost all used entries, and another collection never got into the cache, because old
  entries were not removed (A6). CAR needs four lists that all processes share and update.
- **Reason for Rejection:** Rejected by author, for LRU. The author accepted lookups without a lock only if hits almost
  never write, and suggested CLOCK or CAR. The rules of A6 take two ideas of CAR: new entries are treated apart from
  used ones, and keys of removed entries are remembered. They need no ordered lists.

### Alternative D: Cache only hashes that are expensive to compute

- **Description:** A benchmark measures the speed of each hash on the user's system. Only hashes that take longer than
  250 ms are stored, as issue #110 suggests.
- **Pros:** It adapts to slow systems, and does not store what is quick to compute.
- **Cons:** On the development system, 250 ms is reached at about 69 MB, so most cartridge ROMs would be read on every
  scan. It also ignores the time to read and decompress a file. The benchmark needs a command, stored results, and
  rules for when to run it again.
- **Reason for Rejection:** Rejected by author. A fixed cutoff that the user can change replaces it. Cutoffs of 128
  KiB, 256 KiB and 1 MiB were also considered. The author chose 64 KiB, because hits are faster with this design.

### Alternative E: Remove entries of missing files first

- **Description:** Before other entries, FRIT looks for entries whose files are gone, as today and in issue #110.
- **Pros:** Entries that can never be used again do not take space from others.
- **Cons:** FRIT has to check every source file while other processes wait. A drive that is not mounted looks like
  deleted files.
- **Reason for Rejection:** Rejected by author. Such entries are dropped when they are found, by `frit cache prune`, or
  by CLOCK, because nothing marks them.

### Alternative F: Other ways to clean up a cache that is too large

- **Description:** At 105% of the limit, use one transaction for each pass, continue with steps of 1,024 records, let
  each pass remove one entry, or stop after a fixed number of passes.
- **Pros:** One transaction for each pass usually finishes first. Small steps keep each write lock short. A fixed
  number of passes always ends.
- **Cons:** One transaction held the write lock for up to 16 seconds in tests. Small steps took up to 3.6 times as
  long, and the write-ahead log grew to 2.3 GiB. Removing one entry for each pass frees too little space. A fixed
  number does not show whether the cleanup makes progress.
- **Reason for Rejection:** Rejected by author. Of all these ways, the one in A6 gives the firmest guarantee for the
  use of disk space, because nothing is stored from 105% of the limit until the cleanup is done. It still does not
  block processes that read for too long: in tests, none waited longer than 2.7 seconds to save marks. The others hold
  the write lock for too long, let the write-ahead log grow, or free too little.

### Alternative G: Keep `index.json` for the DAT cache

- **Description:** Keep the current index, and record the use of a DAT with an empty file for each DAT, or with a mark
  in the index.
- **Pros:** Older versions of FRIT can use the same cache, and no DAT is parsed again after the update.
- **Cons:** Each use still reads and checks the whole index. With 10,000 entries, this took about 100 ms, and 0.2 to 5
  ms with SQLite. The 240 ms in B3 also include writing the index. Marks in the index also mean that it is sometimes
  rewritten.
- **Reason for Rejection:** Rejected by author. Some large collections need up to 10,000 DAT files, and then each use
  of a DAT takes at least 20 times as long with the current index. With the default limit of 1,000 entries, the change
  saves about 20 ms for each use. The author also wants both caches to follow the same rules, and therefore to change
  them together.

### Alternative H: Do not cache metadata

- **Description:** `frit rom info` makes the metadata from the ROM each time, and takes only the format and the hashes
  from the cache.
- **Pros:** The cache needs no table, size limit, compression setting or `variant` for metadata, and saves about 1,290
  bytes for each report. With a known format, making the metadata took 1.9 ms (median of 228 ROMs without patches in 60
  formats, with the files in memory). A whole `frit rom info` of a cached ROM takes about 850 ms.
- **Cons:** The ROM has to be opened each time, and its patches applied. This took up to 141 ms in the test, which had
  no patched ROMs. It takes longer on slow or network storage, which was not tested.
- **Reason for Rejection:** Rejected by author. `rom info` is known to be slow for some patched ROMs. Later functions
  of `frit manage` are also expected to need some of the metadata. Issue #110 asks for this cache too.

### Alternative I: Store data outside SQLite

- **Description:** SQLite only holds an index, and the data is in files of its own, or in a format of FRIT's own. Issue
  #110 suggests this.
- **Pros:** Large data would not go through SQLite's pages and log.
- **Cons:** An index and separate files can get out of step after a stopped process or a loss of power, so FRIT would
  need its own rules for repair. A file for each ROM takes at least one block of the filesystem, usually 4 KiB, and a
  ROM needs about 1,123 bytes.
- **Reason for Rejection:** Rejected by author, on the condition that SQLite is fast enough. The tests showed that the
  time of a hit comes from the exclusive lock and from writing, not from SQLite: a lookup of both records took 0.055
  ms. With the chosen compression, almost all records fit on one page.

### Smaller decisions

| Alternative | Decision | Reason |
|---|---|---|
| No upper bound for the default size limit | Rejected by author | 1% of a 4 TB disk is 40 GB. |
| WAL for all databases, whatever the user sets | Rejected by author | `sqlite.journal_mode` must apply to all databases. |
| Only the write lock of SQLite, without a lock file | Rejected by author | `AGENTS.md` requires a lock file, and waits for the write lock were longer without it. |
| Not saving marks when the database is busy | Rejected by author | Marks decide what stays. A process keeps trying to save them until its command ends (A7). |
| Step limit of the records of 256, 512 or 2,048 ROMs | Rejected by author | 256 and 512 let the cache reach 105%. With 2,048, the p99 of a commit was 42 to 122 ms instead of 31 to 95 ms, and 1,024 was already enough. |
| Separate tables for selection and content records | Not chosen | Each table needs its own positions and counters, and the tables have to take turns so that ROMs do not lose one of their two records. Saving marks was also slower in tests, with a p99 of 335 instead of 126 ms on Windows. |
| Removing new records first, without remembered keys | Not chosen | In a simulation, a new collection never got into a cache that was full of used records. |
| Pages of 8, 16 or 32 KiB | Rejected by author | Larger pages would help if many rows did not fit on one page. With 4 KiB, only about 0.2% of metadata rows are expected not to fit, and no others. |
| Dependencies without compression | Rejected by author | A ROM would take 3,476 instead of 1,123 bytes. |
| A zstd dictionary for metadata | Rejected by author | It has to be shipped and versioned, and only `rom info` stores metadata for now. |
| A normal table, or one packed value, for hashes | Rejected by author | A normal table stores keys twice. A packed value must be merged when a hash is added. |
| No limit for results held in memory during a cleanup | Rejected by author | A long scan could use much memory. |
| Marks in a table of their own | Rejected by author | Marking 50,000 ROMs in the order they were added wrote 49 MiB to the write-ahead log, and 37 MiB with a column. In random order it wrote 340 instead of 392 MiB. Clearing marks was two to three times faster, but is fast enough with a column. |
| Sharing hashes between runs with and without verification | Rejected by author | It needs rules for which value to use. A mistake there would report an unverified hash as verified. The setting is seldom changed. |
| Storing that an archive as a whole is not a ROM | Rejected by author | The check took 4.8 ms (median of 50 ZIP files), or 7% of the time for detection in these files, which were faster to detect than those in The Problem. For 50,000 ZIP files and 8 processes, this is about 30 seconds. |
| Storing failed detections | Rejected by author | A failure can have a passing cause outside FRIT, such as a read error or a network drive that does not respond. If it were stored, FRIT would go on treating the file as unknown after the cause is gone. |
| XXH3-128 for keys | Rejected by author | It takes 0.07 µs for each key, and BLAKE2b-128 0.9 to 1.2 µs. A lookup needs two keys, so this makes no visible difference. XXH3 would make `xxhash` a required dependency. |
| SHA-256 or BLAKE2b-256 for keys | Rejected by author | They are not faster in a way that matters, and their keys take twice the space. This is about 64 bytes more for each ROM. |
| Comparing the device number, or not comparing the inode | Not chosen | The device number can change when a filesystem is mounted again. The inode helps to notice a replaced file. |
| Not adding entries while all others were used recently | Not chosen | It would keep a stable part of a collection that does not fit, but new files would not be cached. |
| Lookups for a scan in the main process only | Not chosen | With this design, hits in several processes do not block each other, and one process could become the bottleneck. |

## Non-Functional Requirements

- **Secrets:** decryption keys only go into a digest (A4). They are never stored, logged or shown by a command.
- **Going back to an older FRIT:** older versions keep using `rom-info` and `dats`, which this design does not change.
  `frit cache prune` deletes them, so an older version then starts with empty caches. An older version warns about the
  new `cache.rom` settings and ignores them.
- **Loss of power:** in WAL mode, the ROM cache uses `synchronous=NORMAL`. The last commits can be lost, but the
  database is not damaged. The other modes, and the index of the DAT cache, keep
  SQLite's default. The databases of parsed DATs do not change.

## Risks & Mitigations

| Risk | How it is handled |
|---|---|
| Reusing the plugin snapshot is not fast enough, or misses a change | PR 2 measures it, and tests each change that must be noticed. Configuration that can be modified turns the reuse off (A4). |
| The complete lookup misses the targets | The benchmark of PR 4 measures it before any command uses the cache. The author then decides. |
| Commits take too long if results are stored without a pause | Accepted. Marks and results stay in memory and are tried again (A7). |
| A read error is not noticed during detection, and a wrong format is stored | FRIT notes errors where files are read, not in each format (A1). PR 6 tests this. |
| A change of one plugin setting or key drops the records of all formats | Accepted. Keeping them could give wrong hashes (A4). |
| Processes with different plugin settings replace each other's records | Accepted. Results stay correct (A4). |
| A collection is larger than the cache | About half of the lookups were hits in tests with 120%. The documentation says how many ROMs fit. |
| The cleanup of a large cache takes long | It gives other processes a turn, can be stopped, and tells the user (A6). It was not tested at 1 GiB. |
| The index of the DAT cache is damaged, and FRIT deletes the wrong directory | Names from the index are checked first (B1). |
| Entries on a drive are lost when it is mounted again | Accepted for filesystems without stable inodes (CUJ 6). |

## Measurements

### Pages and compression

These choices come from tests with 4,328 reports of real ROMs in 62 formats:

- The page size is 4 KiB, and FRIT sets it when it creates the database. Pages of 32 KiB save 3% of the space of
  selection and content records with their hashes, but saving 32 marks then writes 1,889 KiB to the write-ahead log
  instead of 258 KiB.
- Dependencies are compressed with zstd if that makes them smaller. They include the names of all patches that FRIT
  looked for and did not find, usually 11 paths. The median list is 1,629 bytes, and 224 bytes compressed. Users cannot
  change this.
- Metadata is compressed as today. The median report is 1,558 bytes, and 685 bytes as stored. A zstd dictionary that
  all entries share would make it much smaller, but FRIT would have to ship the dictionary and keep old versions of it.
  It is not part of this design.
- With these choices, no selection or content record needs more than one page. Of the metadata records, 0.2% do.

A ROM with four hashes takes 1,123 bytes without metadata, so 256 MiB holds about 239,000 ROMs. Metadata adds 1,290
bytes. A lookup through both records took about 0.055 ms (median, one process). This includes reading the dependencies,
but not checking the files or the plugin snapshot.

### Removing entries

A prototype of the rules in A6, with FRIT's lock file, 65,536 ROMs and all records marked, gave these results. "Plain
CLOCK" is an earlier version of this design with separate tables, and without rounds, remembered keys and the rule for
new records:

| | Plain CLOCK | This design |
|---|---|---|
| Used ROMs kept after a one-off scan as large as the cache | 1% | 78% |
| Another collection that needs 90% of the cache: hits in its scans 2, 3 and 4 | 0%, 0%, 0% | 9%, 100%, 100% |
| Collection that needs 120% of the cache: hits from its scan 3 on | 0% | 46 to 69% |
| Commit that stores 32 ROMs, no other process, p99 on Linux / Windows | 93 / 74 ms | 132 / 84 ms |
| Commit that stores 32 ROMs, 7 processes read, p99 on Linux / Windows | 214 / 175 ms | 112 / 127 ms |
| Commit that saves marks at the same time, p99 on Linux / Windows | 198 / 219 ms | 99 / 126 ms |
| Peak size | 103.2% | 103.1% |

In the rows with 7 processes, one process stored results with pauses of 10 ms. They have about 100 to 200 commits that
store, so the p99 is rough. The rows about other collections used caches for 8,192 ROMs. The result of plain CLOCK for
120% comes from a simulation without a database.

The step limit was tested with plain CLOCK. Commits that stored 32 ROMs and looked at the records of 256 or 512 ROMs
reached 105%. With 1,024, the size stayed at 103.3%, and the p99 of a commit was 31 to 95 ms.

### Cleanup

In tests with all records marked and four processes that read, two passes were always enough. With 409,600 small
records, which took 256 MiB, the cleanup took 5 to 8 seconds from 105%, and 10 to 28 seconds after the limit was
halved. No process waited longer than 2.7 seconds to save marks. With one transaction for each pass, some waited for
more than 5 seconds, and the write-ahead log grew to 340 MiB.

### Results of the Implementation

These are from the descriptions of the pull requests. PR 2 reduced the time to get the environment again from 33 to
0.012 ms on Linux, and from 21 to 35 ms to about 0.01 ms on Windows.

The benchmark of PR 4 used 50,000 generated ROMs and 8 processes. The Linux columns are the range of three runs, and
Windows is one run:

| | Target | Linux, ext4 | Linux, btrfs | Windows |
|---|---|---|---|---|
| Hit on a marked entry, 1 process, median | 1 ms | 0.18 to 0.19 ms | 0.19 to 0.25 ms | 0.28 ms |
| Hit on a marked entry, 8 processes, median | 2 ms | 0.19 to 0.20 ms | 0.20 to 0.33 ms | 0.50 ms |
| Hit on a marked entry, 8 processes, p99 | 20 ms | 0.34 ms | 0.34 to 0.38 ms | 1.03 ms |
| Hits per second, 8 processes | at least 4,000 | 35,115 to 36,365 | 23,914 to 36,222 | 15,348 |
| Commit during the first scan, 8 processes store, p99 | 250 ms | 150 to 179 ms | 350 to 371 ms | 139 ms |
| Commit while 7 processes read, p99 | 250 ms | 15 to 20 ms | 24 to 27 ms | 30 ms |
| The same, and entries are removed, p99 | 250 ms | 50 to 66 ms | 99 to 105 ms | 80 ms |
| Repeated scan of all ROMs | 60 s | 1.0 to 1.1 s | 1.1 to 1.9 s | 2.7 s |

Only the target for commits during the first scan was missed, and only on btrfs. Most of that time is spent waiting for
the lock file. The author has accepted this. With a high load on the system, commits that remove entries also missed the
target there in one of three runs, with 324 ms.

In PR 6, a cached `frit rom info` in a new process took 1,296 ms on Linux and 1,313 ms on Windows, and 1,266 and 1,319
ms before this design. The Linux system was under heavy load, so the difference there is within the noise. The reports
of 184 real ROMs were the same without the cache, and on the first and second run with it.

### Limits of the Measurements

- The cleanup was tested once for each case, and its times differed by up to a factor of two between sessions. At 1
  GiB, it could take about four times as long as at 256 MiB. It was tested with plain CLOCK and without FRIT's lock
  file.
- The step limit, the rules for removal and the cleanup were tested with records that are smaller than real ones, and
  without checks of source files and the environment. A cache of the same size has fewer real records.
- The tests of pages and compression ran once for each choice, with one process and all data in memory. A slow disk
  could favor larger pages. The benchmark of PR 4 can be run on such a system. Only 34 of the reports are of arcade
  ROMs.
- If one process stores results without a pause while seven others read, the p99 for saving marks was 32 to 120 ms on
  Linux and 332 to 435 ms on Windows, with plain CLOCK and the lock file. On Linux, the lock file was tested without a
  time limit.
- Each number for the rules of A6 comes from one run.
- Hits with two records were tested with up to seven processes that read and one that writes, not with eight that read.

## Detailed Implementation Plan

### How to read this plan

Each PR below is one branch from `main`, opened after the PRs it depends on have been merged. The heading of each PR
gives its Conventional Commit subject. Paths are relative to the root of the repository.

| PR | Summary | Depends on |
|---|---|---|
| 1 | Notice changed decryption keys | none |
| 2 | Keep the environment between lookups | 1 |
| 3 | Set the journal mode for each database | none |
| 4 | Add the storage of the ROM cache | 3 |
| 5 | Add the cleanup, and pruning of the ROM cache | 4 |
| 6 | Use the ROM cache for `rom info` | 2, 5 |
| 7 | Move the index of the DAT cache to SQLite | 4 |

PRs 6 and 7 do not need each other, but both change `model.py`, the cache commands and tools, and their documentation.
PR 6 should be merged first.

PR 6 of `doc/designs/manage.md` (called "`manage` PR 6" here) comes after PR 6 of this plan. It makes every other
command that needs hashes use the cache, including scans, but not `rom verify`. Until then, only `rom info` and the MCP
tool of the same name use it, so goal 1 is only reached for them.

Rules that apply to every PR:

- Documentation and tests are part of the PR that changes the behavior, as `AGENTS.md` requires.
- The full test suite also runs on the Windows test system.
- Test data is synthetic. No test needs real ROMs, real reports or real keys. The reports collected for this design
  contain real titles, and stay out of the repository.
- New data classes are frozen, keyword-only and use slots. New classes are safe to use from several threads.

### PR 1: `fix(frontend): notice changed decryption keys in the ROM info cache`

#### 1. `packages/frit-frontend-common/frit/frontend/_common/rom_info.py` (Modify)

- **Proposed Changes**: `_snapshot()` describes the configuration of a plugin by the names and values of all fields of
  its dataclass, not by its `repr`. Fields that are hidden from the `repr` are included. Dataclasses, mappings and
  sequences inside it are followed in the same way. If the configuration is not a dataclass, or a value cannot be
  written as JSON, the `repr` is used for that part. Only the digest of the result leaves the function.
  `_REPORT_COMPATIBILITY` becomes 4.
- **Why**: The Wii, DSi and PSP keys are hidden from the `repr`, so a changed key does not change the cache key today.
  The higher revision drops entries that may have been made with other keys.

#### 2. `tests/frontend/_common/test_rom_info.py` (Modify)

- **Proposed Changes**: A changed hidden field gives another signature. The signature and the database do not contain
  the value of the field. A configuration that is not a dataclass still works.
- **Why**: The first case fails today.

### PR 2: `perf(frontend): keep the plugin snapshot between lookups`

#### 1. `packages/frit-core/frit/core/plugin.py` (Modify)

- **Proposed Changes**: `PluginManager.generation` is a counter that increases under the lock of the manager whenever
  the state or the configuration of a module or plugin changes. This covers loading, a failed load, unloading,
  reloading, blocking, disabling, enabling and `shutdown()`.
  - `PluginManager` gets `__weakref__` in its slots, and keeps the configuration object that it created for each plugin
    until the plugin is unloaded or reloaded. `PluginInfo.config_replaced` says whether the plugin now has another
    object as `config`.
- **Why**: A4. The ROM, container and patch registries already have such a counter. The manager does not, and cannot be
  weakly referenced today.

#### 2. `packages/frit-core/frit/core/file/naming/_base.py` (Modify)

- **Proposed Changes**: `NameInfoRegistry.generation`, with the same meaning as `generation` of the other registries.
- **Why**: Name parsers change reports.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/rom_environment.py` (Create)

- **Proposed Changes**:
  - `Environment`: the two signatures of A4, the plugin versions, and the plugins with their formats. `_snapshot()`,
    `_action()` and `_REPORT_COMPATIBILITY` move here from `rom_info.py`.
  - `current_environment()` returns the last `Environment` if the active manager is the same object, and the counters
    of the manager and of the four registries, and the expanded size limit are the same. Otherwise it builds a new one.
    It reads the counters before and after building, and builds again if they changed.
  - The result is not kept if a loaded plugin has `config_replaced`, or a configuration that could be modified. This
    is checked for all values in it: dataclasses have to be frozen, and other values need a hash of their own. The
    configurations of all 156 built-in plugins that have one can be hashed.
  - The last `Environment` is kept for each manager through a weak reference, under a lock.
- **Why**: The snapshot takes 20 to 32 ms, and a hit has a target of 1 ms.

#### 4. `packages/frit-frontend-common/frit/frontend/_common/rom_info.py` (Modify)

- **Proposed Changes**: Use `current_environment()`, before loading a ROM and again before storing. The key of the old
  cache uses the selection signature. Whether recorded hashes are verified is no longer part of a signature, so the
  value of `get_verify_recorded_hashes()` is added to both keys.
- **Why**: The old cache gets faster at once, and the new one uses the same code.

#### 5. `AGENTS.md` and `doc/PLUGIN_DEVELOPMENT.md` (Modify)

- **Proposed Changes**: `AGENTS.md` names the new module for the compatibility revision. The plugin documentation says
  that configuration that is not frozen makes each lookup slower.
- **Why**: Both describe behavior that moves or changes.

#### 6. Tests (Modify, and create `tests/frontend/_common/test_rom_environment.py`)

- `tests/core/test_plugin.py` and `tests/core/file/naming/`: each change listed above increases the counter, and
  reading does not. `config_replaced` is set after a plugin replaces its configuration, and not after a reload.
- `tests/frontend/_common/test_rom_info.py`: after a change of the setting for verifying recorded hashes, a lookup in
  the same process is a miss.
- `tests/frontend/cli/rom/test_info.py`: it replaces `_snapshot` and `VERSION`, which are now in the new module. The
  tests clear the kept environments before and after, with the private function `_clear()`.
- `tests/frontend/_common/test_rom_environment.py`: the same object is returned until each of the listed parts changes.
  A plugin that changes its own configuration is noticed. Two threads with different active managers get different
  results. The tests of the moved functions move here.

### PR 3: `feat(config): let each database choose its default journal mode`

#### 1. `packages/frit-core/frit/core/sqlite.py` (Modify)

- **Proposed Changes**:
  - `set_sqlite_settings()` accepts `None` as journal mode, which means that the user has not set one. This is the
    initial value.
  - `connect()` gets two arguments. `default_journal_mode` is used if the user has not set a mode, and is
    `DEFAULT_JOURNAL_MODE` by default. `optimize` is true by default. If it is false, the maintenance when the
    connection is closed is skipped.
  - `connect()` reads the mode that SQLite reports. If `WAL` was asked for and is not used, it sets
    `DEFAULT_JOURNAL_MODE`, and logs a warning once for each database if the user asked for it. If the mode cannot be
    changed because the database is busy, the connection keeps the mode that the database has.
- **Why**: Goal 11. SQLite does not raise an error if it cannot use WAL.

#### 2. `packages/frit-config/frit/config/model.py` (Modify)

- **Proposed Changes**: `SQLiteConfig.journal_mode` accepts `null`, which is the new default. The description names the
  default of each database.
- **Why**: FRIT has to know whether the user set the mode.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/workers.py` (Check only)

- **Proposed Changes**: None expected. `apply_core_settings()` passes the value on.
- **Why**: It is the only caller of `set_sqlite_settings()`.

#### 4. `doc/user/CONFIG.md` (Modify)

- **Proposed Changes**: The section on `sqlite` explains `null`, the defaults, and that a mode set by the user applies
  to all databases.
- **Why**: The default value changes.

#### 5. Tests (Modify)

- `tests/core/test_sqlite.py`: no mode set, a mode set, WAL that is not available, and a busy database. A replaced
  connection class stands in for a filesystem without WAL.
- `tests/config/test_model.py` and `tests/frontend/_common/test_workers.py`: the new default.
  `tests/frontend/cli/config/test_dump.py` reads the mode from the model, so it probably needs no change.

### PR 4: `feat(rom): add a disk cache for ROM hashes, formats and metadata`

#### 1. `packages/frit-core/frit/core/filelock.py` (Modify)

- **Proposed Changes**: `FileLock.acquire(*, blocking=True, timeout: float | None = None)`. With a timeout, the lock is
  tried every 10 ms (`_RETRY_DELAY`) on both systems, and `False` is returned when the time is over. A timeout with
  `blocking=False` raises `ValueError`. The new method `abandon()` closes the file without unlocking it.
- **Why**: A7 gives up after 5 seconds, and a blocking lock has no time limit on Linux. `abandon()` is for a child
  process after a fork (A7).

#### 2. `packages/frit-core/frit/core/sqlite.py` (Modify)

- **Proposed Changes**: The function below. It looks at the rows with an `id` above `position` and up to `end`, at most
  `limit` of them. It sets `mark` from 2 to 1, and returns the ids of rows that already had 1. Rows with 0 are new.
  They are skipped, but count toward the limit. It does not delete anything. If there are no rows left, it returns the
  start of the next round: position 0, the highest `id` as `end`, and `looked_at` 0. The caller calls it with 64 rows
  at a time, until enough is removed or the step limit is reached. PR 7 adds `max_remove`. The scan stops at the row
  with which it has found that many to remove.

  ```python
  @dataclass(frozen=True, kw_only=True, slots=True)
  class ClockScan:
      remove: tuple[int, ...]
      position: int
      end: int
      looked_at: int

  def clock_scan(
      db: sqlite3.Connection, table: Literal['record', 'metadata', 'entry'], /, *, position: int, end: int, limit: int,
      max_remove: int | None = None,
  ) -> ClockScan: ...
  ```

- **Why**: Records, metadata and DATs need the same scan, but deleting them differs.

#### 3. `packages/frit-core/frit/core/rom/cache.py` (Create)

- **Proposed Changes**: The class below, with the tables of A2 and the schema version in `user_version`. The name
  differs from `ROMCache`, which the MCP server uses for ROMs in memory.

  ```python
  @dataclass(frozen=True, kw_only=True, slots=True)
  class RecordEnvironment:
      selection_signature: str
      content_signature: str
      plugins: frozendict[str, str]           # versions
      version: str                            # of FRIT

  @dataclass(frozen=True, kw_only=True, slots=True)
  class HashValue:
      view: str
      algorithm: str
      value: str | None                       # None: the hash does not apply
      size: int                               # of the data, only used for the cutoff; 0 when it was read from the cache
      valid: bool | None = None               # only for checksums of a container

  @dataclass(frozen=True, kw_only=True, slots=True)
  class Selection:
      format_id: str
      member: str | None
      match_level: int | None                 # None if it is not known
      patches: tuple[tuple[Path, str], ...]   # path and format, in the order they are applied

  @dataclass(frozen=True, kw_only=True, slots=True)
  class LookupRequest:
      path: Path                              # as in A3
      selection_key: bytes | None
      content_key: bytes | Callable[[Selection], bytes]
      variant: bytes | None = None            # set if the report is needed

  @dataclass(frozen=True, kw_only=True, slots=True)
  class LookupResult:
      selection: Selection | None = None
      hashes: tuple[HashValue, ...] = ()
      report: SafeInfoProp | None = None

  @dataclass(frozen=True, kw_only=True, slots=True)
  class ROMResult:
      path: Path
      environment: RecordEnvironment
      format_id: str
      content_key: bytes
      dependencies: tuple[PathDependency, ...]
      hashes: tuple[HashValue, ...] = ()
      selection_key: bytes | None = None      # None if the selection is not definite (A1)
      selection: Selection | None = None
      selection_dependencies: tuple[PathDependency, ...] = ()
      variant: bytes | None = None
      report: SafeInfoProp | None = None
      report_dependencies: tuple[PathDependency, ...] = ()

  type EnvironmentCheck = Callable[
      [RecordEnvironment, Literal['selection', 'content', 'metadata'], str], ROMInfoCacheAction,
  ]

  class ROMDiskCache:
      def __init__(
          self, path: Path, /, *, max_size: int, min_hash_size: int, compression: ROMInfoCompression,
          check_environment: EnvironmentCheck,
      ) -> None: ...
      def lookup(self, request: LookupRequest, /) -> LookupResult: ...
      def lookup_many(self, requests: Iterable[LookupRequest], /) -> tuple[LookupResult, ...]: ...
      def store(self, results: Iterable[ROMResult], /) -> None: ...
      def flush(self) -> None: ...
      def close(self) -> None: ...
  ```

  - `lookup()` reads the selection, the content record that follows from it and, if `variant` is given, the metadata,
    in one read transaction. It checks each source file once. A part that does not exist, is out of date or is damaged
    is left out of the result. The caller does not need to know which, so this is only logged for debugging. If
    `selection_key` is `None`, `content_key` is a value.
  - `check_environment` gets the environment of a record, its kind and its format, and returns what is still valid
    (A4). The cache does not compare environments itself, because plugins and their versions belong to the frontends.
  - `store()` keeps the results in memory, and writes them in transactions of at most 32 ROMs. It checks the files
    again, adds hashes that are missing, changes outdated records in place, remembers keys, and removes entries (A6).
    It leaves out hashes below the cutoff, except identifiers of playlists and checksums of containers. If nothing is
    left for a content record, the record is not stored. `flush()` writes what is still in memory.
  - `lookup()`, `store()` and `flush()` do not raise errors of SQLite or of the file system. They turn the cache off as
    A7 describes, and log the reason. If the lock is not available, they keep the results and marks, and try again
    later.
  - Each write takes `cache-v1.lock` for at most 5 seconds and then starts the transaction with `BEGIN IMMEDIATE`.
    Reads take no lock. Each process holds a shared lock on `cache-v1.users` while it has a connection (A7).
  - Connections are kept in a pool for each process (A7). They are opened with `default_journal_mode='WAL'` and
    `optimize=False`. If SQLite reports WAL, they use `synchronous=NORMAL`. Otherwise, the default of SQLite is kept.
  - The encoding of reports moves here from `infocache.py`, which imports it from here until PR 6 deletes it.
  - Values that are read are checked before they are used, as `infocache.py` does today.

- **Why**: A1 to A7, except for the cleanup, which PR 5 adds. The code that decides what a key contains stays out of
  `frit.core`, as today.

#### 4. `packages/frit-core/frit/core/rom/infocache.py` (Modify)

- **Proposed Changes**: Import the encoding of reports and `ROMInfoCompression` from `cache.py`.
- **Why**: The code is needed in both modules until PR 6.

#### 5. `tools/bench_rom_cache.py` (Create)

- **Proposed Changes**: A script that measures the targets of goal 3 with generated records: hits with 1 and 8
  processes, commits with and without removal, and a repeated scan of 50,000 files. Hits include the checks of all
  dependencies, of which most are paths that do not exist. It measures hits with and without a mark. The script also
  scans a collection that takes 120% of the limit four times in the same order, fills the cache and scans other ROMs
  for 10%, 50% and 100% of its size, and changes to another collection. It reports how many lookups are hits and how
  many used records are left. A first scan with 8 processes that all store checks the target for commits. It prints the
  results as JSON and says which targets are met. The size of the generated records follows the sizes measured for this
  design.
- **Why**: The prototypes tested parts of the design. The targets have to be checked on the real code.

#### 6. Tests (Create)

- `tests/core/rom/test_cache.py`:
  - each table and kind of record: store, look up, change and drop; a selection without a content record;
  - a changed, replaced and missing file; a dependency that did not exist before and now does;
  - reading marked records again writes nothing, which the test sees from the data version of the database;
  - two processes that add different hashes to the same record; a process that is stopped during a write;
  - a lookup while another process removes the record; several processes that create the database at once;
  - removal: new before used, used before marked, remembered keys of both kinds of record, rounds that end while
    records are added, an `id` that is not used again, a used and a new record that are changed in place, the limit for
    metadata, and the step limit;
  - a playlist, whose identifiers are stored below the cutoff, and are made again after a change of its first entry or
    of the format priorities;
  - a damaged database that is replaced, one that is not because another process or thread uses it, and one that
    another process has replaced in the meantime;
  - a lock that is not available for 5 seconds: results and marks are kept and saved later, and the oldest results are
    dropped above 10,000 ROMs;
  - container checksums: two SHA-1 values of one file, a small file, and values with and without a known result;
  - a damaged record, which is dropped with the next write; a full disk and a read-only directory;
  - the query plans use the keys, without statistics;
  - `synchronous` with WAL and with a rollback journal; a child process after a fork, which leaves the locks of its
    parent in place.
- `tests/core/test_filelock.py`: `timeout` when the lock is free, becomes free and stays held; `abandon()`.
- `tests/core/test_sqlite.py`: `clock_scan()` with each value of `mark`, the limit, and the start of the next round.
- `tests/core/rom/test_bench_rom_cache.py`: the script runs with a few records.

#### 7. `doc/DEVELOPERS.md` (Modify)

- **Proposed Changes**: Describe `ROMDiskCache`, `clock_scan()` and the new arguments.
- **Why**: They are part of the public interface of `frit.core`.

### PR 5: `feat(rom): clean up and prune the ROM cache`

#### 1. `packages/frit-core/frit/core/rom/cache.py` (Modify)

- **Proposed Changes**: The cleanup of A6, which starts at 105% of the limit, and the interface below. `ROMDiskCache`
  gets the argument `on_cleanup: Callable[[bool], None] | None = None`. It is called with `True` when a cleanup starts,
  and with `False` when it ends.

  ```python
  @dataclass(frozen=True, kw_only=True, slots=True)
  class ROMCacheStats:
      selection: int
      content: int
      metadata: int
      size: int                               # used pages, compared with the limit
      file_size: int                          # of the database and its -wal file
      max_size: int

  @dataclass(frozen=True, kw_only=True, slots=True)
  class ROMCachePruneResult:
      selection: int
      content: int
      metadata: int
      freed: int                              # difference of file_size
      compacted: bool

  # methods of ROMDiskCache
  def stat(self) -> ROMCacheStats: ...
  def prune(self, *, check: bool = False) -> ROMCachePruneResult: ...
  ```

  - `prune()` goes through all records in batches of 1,024, as A8 describes, brings the size below the limit with the
    rules of A6, deletes unused rows of `environment`, and then compacts the database. Unlike the other methods,
    `stat()` and `prune()` raise `OSError` and `sqlite3.Error`, because their commands report them.

- **Why**: These parts hold the write lock longest, so they are reviewed separately.

#### 2. `tests/core/rom/test_cache.py` and `tools/bench_rom_cache.py` (Modify)

- **Proposed Changes**: Tests for a cleanup that ends below 95%, one where two passes remove nothing, one that is
  stopped and continued, stores by another process during a cleanup, more held results than allowed, a limit below the
  size of an empty database, which ends with one warning, a cache above its limit that `prune()` brings below it, and
  each case in which A8 says that `prune()` drops or keeps an entry. The script also measures the cleanup.
- **Why**: The cleanup was only tested in prototypes, without the lock file.

#### 3. `doc/DEVELOPERS.md` (Modify)

- **Proposed Changes**: Describe `stat()`, `prune()` and `on_cleanup`.
- **Why**: They are part of the public interface of `frit.core`.

### PR 6: `feat(frontend)!: use the new ROM cache for ROM information`

#### 1. `packages/frit-config/frit/config/model.py` and `packages/frit-config/frit/config/__init__.py` (Modify)

- **Proposed Changes**: `ROMCacheConfig` for `cache.rom`, with the settings of A8. `_parse_size_limit()` parses the
  sizes. For `max-size`, `-1` and `null` mean the default. For `min-hash-size`, both are an error. `__init__.py`
  exports the class.
  - The settings of `ROMInfoCacheConfig` have the default `None`. A setting counts as set if it is in
    `model_fields_set`, so an explicit `null` or `-1` for `cache.rom.max-size` counts as set too, and turns the cache
    on even with `disk-entries: 0`.
  - `CacheConfig.rom_settings(filesystem_size)` is the only place that applies these rules. It returns a
    `ROMCacheSettings` with `max_size`, where 0 means off, `min_hash_size`, `compression`, and `ignored`, the names of
    old settings that have no effect.
  - `rom_path` is added. `rom_info_path` stays for deleting the old database.
- **Why**: A8. Today, the check for a cache that is turned off exists twice.

#### 2. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Proposed Changes**: `Hashes` gets the two methods below, which use `HashValue` from PR 4. `preload()` adds known
  values, and raises `RuntimeError` if a hash was already computed. `known()` returns all values that are known so far,
  including those from `preload()`.

  ```python
  def preload(self, values: Iterable[HashValue], /) -> None: ...
  def known(self) -> tuple[HashValue, ...]: ...
  ```

  | Values | `view` | `algorithm` |
  |---|---|---|
  | digests of the whole stream | `rom` | name of the digest, such as `sha1` |
  | identifiers | `rom` | `retroachievements_hash` or `libretro_crc` |
  | digests of a component | `rom/components/NAME` | name of the digest |
  | checksums of a container | `container/NAME` | type of the checksum |

  - Checksums of a container are only returned if all of them were worked out, so `preload()` can use them without
    reading the disc. Digests of the original identifier input, which `Hashes` keeps for some formats, are not
    returned. It does not matter whether a value was computed or recorded, because the setting for verification is part
    of the key (A3).

- **Why**: Only missing hashes are then computed, and the cutoff needs the sizes. `manage` PR 6 planned the same, and
  adds the views used for matching.

#### 3. `packages/frit-frontend-common/frit/frontend/_common/rom_cache.py` (Create)

- **Proposed Changes**: The interface below.

  ```python
  @dataclass(frozen=True, kw_only=True, slots=True)
  class LoadSettings:
      path: Path                              # as typed
      format: str | None                      # as given, which can be a compound format
      skip_formats: frozenset[str]
      skip_patch_formats: frozenset[str]
      skip_container_formats: frozenset[str]
      patches: tuple[Path, ...]
      patch_format: str | None
      autopatch: bool
      patch_limits: PatchLimits
      follow_playlists: bool
      verify_recorded: bool

      @property
      def selection_key(self) -> bytes: ...
      def content_key(self, selection: Selection, /) -> bytes: ...
      @property
      def variant(self) -> bytes: ...

  class CachedROM:
      selection: Selection | None
      hashes: tuple[HashValue, ...]
      report: SafeInfoProp | None             # assign to it to store a new report
      match_level: int | None                 # assign to it after a detection, if it is known

      def rom(self) -> ROM: ...               # loads the ROM on the first call
      def indefinite(self) -> None: ...       # the selection must not be stored
      def add_hashes(self, values: Iterable[HashValue], /) -> None: ...   # hashes that only the report has

  def open_rom_cache(config: CacheConfig, /) -> ROMDiskCache | None: ...

  @contextmanager
  def cached_rom(
      cache: ROMDiskCache | None, settings: LoadSettings, load: Callable[[str | None], AbstractContextManager[ROM]],
      /, *, report: bool = False,
  ) -> Iterator[CachedROM]: ...

  def close_rom_caches() -> None: ...         # writes everything that is kept in memory

  @contextmanager
  def maintained_rom_cache(config: CacheConfig, /) -> Iterator[ROMDiskCache]: ...   # also if it is turned off

  def delete_old_rom_cache(config: CacheConfig, /) -> tuple[bool | None, int]: ...

  # what the cache commands and tools report (item 7)
  def rom_cache_stats(config: CacheConfig, /) -> dict[str, Any]: ...
  def prune_rom_cache(config: CacheConfig, /, *, check: bool = False) -> dict[str, Any]: ...
  ```

  - `LoadSettings` builds both keys of A3 and splits a path that leads into an archive into the archive and the member.
    A format alias, which is another name for a format, is replaced by its ID in the key. A compound format stands for
    several formats, of which FRIT detects one, so it stays in the selection key as given.
  - `cached_rom()` first looks up both records. `rom()` calls `load` with the format of the selection, or with `None`
    if there is none. If there was no selection, it then builds one from the loaded ROM, and looks up the content
    record, because another command may already have stored hashes for the same data. The known hashes go to
    `Hashes.preload()`.
  - At the end, if the ROM was loaded, the results are given to `ROMDiskCache.store()` with the files used for
    detection, for hashing and for the report. If the block raises an exception, nothing is stored.
  - `indefinite()` is called by the frontend when the user has to choose a format, or when a better format could not
    load the file. A read error during detection has the same effect (item 4). In all these cases, the content record
    is still stored (A1).
  - With `cache=None`, everything works without a cache. `open_rom_cache()` returns `None` if the cache is turned off,
    and the same object for the same settings otherwise. It logs one warning about ignored old settings, and one for
    each run if the cache cannot be used. A cleanup is logged when it starts. Worker processes send these messages to
    the main process with their log records, and `ForwardHandler` in `workers.py` shows equal ones only once.
  - The dependencies of a content record leave out patches that were looked for but not applied.
    `autopatch_names()` in `frit.core.file.patch` returns their paths.
  - The cache is flushed when a command or an MCP tool call ends, and in a worker process at the end of each batch.
  - `delete_old_rom_cache()` deletes the database in `rom_info_path` with its journal files while it holds
    `cache.lock`. It does not wait for the lock, and deletes nothing if it is held. It returns `True`, `False` if the
    database is in use, or `None` if there is none, and the bytes freed. The lock file stays, because an older FRIT may
    be waiting for it.

- **Why**: All frontends need the same behavior. `manage` PR 6 uses this module for scans.

#### 4. Read errors (Modify)

- **Files**: `packages/frit-core/frit/core/util.py`, `packages/frit-core/frit/core/threads.py`,
  `packages/frit-core/frit/core/types/format.py`, `packages/frit-core/frit/core/file/__init__.py`,
  `packages/frit-core/frit/core/file/node.py`, `packages/frit-core/frit/core/file/container/tar.py`,
  `packages/frit-core/frit/core/file/container/rar.py`, `packages/frit-core/frit/core/file/container/zip.py`,
  `packages/frit-core/frit/core/file/container/cab.py`, `packages/frit-core/frit/core/formats/arcade/arcade.py` and
  `packages/frit-core/frit/core/rom/optical/chd/file.py`.
- **Proposed Changes**: `track_read_errors()` in `util.py` is a context manager like `track_path_dependencies()`. It
  returns an object whose `found` says whether an error was noted. Blocks can be nested, and an inner block passes its
  result on to the outer one. The error itself is still raised as today.
  - `open_shared()` always returns a file that notes errors when it is opened and read, whether or not a block is
    active at that time. A file that was opened earlier is therefore covered too. In a test, reading through it took
    the same time as before, within 6%.
  - An error counts if it has an `errno` other than `ENOENT`, `ENOTDIR` and `EISDIR`. A missing file is a dependency
    instead. Damaged compressed data does not count, because it is not an error of the system.
  - `note_read_errors()` is a context manager for code that opens files in other ways. It is used for all calls of
    `rarfile` and `rars` in `rar.py` that open an archive or read a member, and where `zip.py`, `cab.py` and
    `arcade.py` list directories. `tar.py` opens files with `open_shared()` and passes them to `tarfile`, and closes
    them with the archive.
  - Results from a block with an error are not used again: `FormatBase.file_match()` and `get_node()` do not keep them,
    and `_OpenFileEntry.unchanged()` returns `False`.
  - Threads that read files run in a copy of the context: `map_parallel()` in `threads.py` and the read-ahead of CHD
    files. The one of RVZ files already does this. Threads that only hash data do not need it.
- **Why**: Formats catch these errors in more than 80 places, so A1 cannot rely on them to report one.

#### 5. `packages/frit-frontend-mcp/frit/frontend/mcp/submissions.py` (Modify)

- **Proposed Changes**: Move `_nearest_existing()` to `rom_cache.py` in `frit.frontend._common`, and import it from
  there.
- **Why**: The default of `max-size` needs the size of the filesystem before the cache directory exists.

#### 6. `packages/frit-frontend-common/frit/frontend/_common/rom_info.py` (Modify)

- **Proposed Changes**: `rom_info(cache, settings, load, *, hashes)` uses `cached_rom()`, and builds the report from
  cached metadata and hashes. Its `load` gets the `CachedROM` as an additional first argument, so that it can call
  `indefinite()`. It removes and adds hash values as today. A selected hash is missing if a view named in
  the report has no value for it. The ROM is only loaded if the report or a hash is missing. The code for the old cache
  is removed.
- **Why**: It is the main user of the old cache. The others are the cache commands (item 7).

#### 7. Frontends (Modify)

- `packages/frit-frontend-cli/frit/frontend/cli/rom/info.py`: pass `LoadSettings`, and a function that calls
  `get_rom()` with the selected format as `fmt`. `on_ambiguous` calls `indefinite()`. `get_rom()` does not change.

- `packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py`: the same for the `rom_info` tool. The check of
  `disk_entries` is removed. Submitted files do not use the cache, as today.

- `packages/frit-frontend-cli/frit/frontend/cli/cache/commands.py`: `cache stat` and `cache prune` report `rom`, and
  `cache prune` gets `--check`. It also calls `delete_old_rom_cache()`.

- `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`: `cache_stat` and `cache_prune` report `rom` with the
  same keys, and `cache_prune` gets `check`. Without local files, `path` is left out, as today.

- `packages/frit-frontend-mcp/frit/frontend/mcp/tools/config.py` and `packages/frit-config/frit/config/keys.py`: the
  examples in the documentation name `cache.rom.max-size`.

- The output for the ROM cache is as follows. In `cache stat`, `entries` is the sum of the three kinds. In
  `cache prune`, `removed` and `freed` at the top stay the totals of all caches, and the CLI gets a part for each
  cache, as the MCP tool has today. `old-database` is `true` if an old database was deleted, `false` if it is in use,
  and `null` if there is none. Its bytes count as freed.

  ```json
  {"rom": {"path": "…/rom", "entries": 5, "selection": 2, "content": 2, "metadata": 1,
           "size": 40960, "file-size": 53248, "max-size": 1073741824}}
  ```

  ```json
  {"removed": 3, "freed": 8192, "dat": {"removed": 0, "freed": 0},
   "rom": {"removed": 3, "freed": 8192, "selection": 1, "content": 1, "metadata": 1, "compacted": true,
           "old-database": null}}
  ```

- **Why**: A3 and A8.

#### 8. `packages/frit-core/frit/core/rom/infocache.py` and `tests/core/rom/test_infocache.py` (Delete)

- **Proposed Changes**: Delete the module. Its tests for the encoding of reports move to `test_cache.py`.
- **Why**: Nothing uses the old cache any more. This breaks code that imports the module.

#### 9. `doc/designs/manage.md` (Modify)

- **Proposed Changes**: Update goal 12, the non-goal about the size of the cache, C8, the risks about issue #110 and
  about waiting processes, the table of PRs, PR 6 with its documentation, PR 8, and the check of the hash cache in the
  verification plan. They name the new module and settings, and the exception for data below the cutoff. Items 1, 3 and
  4 of `manage` PR 6 only add what this design leaves out: hashes of the views that are compared with DATs, batches for
  scans, and using the selected format in all commands. Its key is replaced by A3, and the warning about `disk-entries`
  is dropped. `manage` PR 8 adds the three states of `raw-fallback` to the selection key (A5 there names the key of
  today's cache), and does not store a selection with the final fallback format (A1). If `manage` PR 8 is merged first,
  this PR does both.
- **Why**: The two designs would contradict each other.

#### 10. User documentation (Modify)

- `doc/user/CONFIG.md`: the new settings, what happens to the old ones, how many ROMs fit, that a collection larger
  than the cache gets hits only for a part of it, that moved files are hashed again, which changes of a file are not
  noticed, and what to set if the cache directory is on a network filesystem (A7).
- `doc/user/cli/README.md` and `doc/user/mcp/README.md`: the changed output of the cache commands and tools, and
  `--check`.
- `doc/DEVELOPERS.md`: `track_read_errors()`, `note_read_errors()` and the new methods of `Hashes`.

#### 11. Tests (Modify, and create `tests/frontend/_common/test_rom_cache.py`)

- `tests/frontend/_common/test_rom_cache.py`: each case in goal 5 that shares hashes, and each that does not. No
  selection record is stored after failed or ambiguous detection, after a read error during detection, or if a better
  format could not load the file. If a format is then used, the content record is stored. A hash is not stored if a
  file that it needs could not be read. The same patch with another patch format does not share hashes. A changed
  decryption key, or a setting of a plugin other than a priority, is a miss for all records, with the same plugin
  versions. A changed priority is a miss for selection records, and for the content records of playlists. A changed
  plugin version follows `rom_info_cache_action()`. Results are the same with and without the cache. A path into an
  archive and the path of the archive share hashes. A relative and an absolute path share them too. A symbolic link
  with the same file name in another directory does not, with a patch beside only one of them. A second `rom info` of a
  CHD file does not read the disc, even if its metadata is gone. After a command without `--format`, one that names the
  same format uses its hashes, also for an archive with several members. The old database is deleted, is in use, or
  does not exist.
- `tests/core/rom/test_hash.py`: known values are not computed again, `known()` returns each row of the table in item
  2, and the checksums of a container are used without reading.
- `tests/core/test_util.py`, `tests/core/test_threads.py`, `tests/core/types/test_format.py`,
  `tests/core/file/test___init__.py`, `tests/core/file/test_node.py` and the tests of the TAR and RAR containers in
  `tests/core/file/container/`: an error when a file is opened and when it is read; a file that was open before the
  block; a second detection in the same process after an error; an error in another thread; a missing file and damaged
  data, which do not count.
- `tests/frontend/_common/test_rom_info.py`, `tests/frontend/cli/rom/test_info.py`,
  `tests/frontend/cli/cache/test_commands.py`, `tests/frontend/mcp/test_tools.py`,
  `tests/frontend/mcp/test_config_tools.py` and `tests/frontend/mcp/test_workflows.py`: the new cache, its settings and
  its output.
- `tests/config/test_model.py`, `tests/config/test_keys.py`, `tests/frontend/_common/test_config.py` and
  `tests/frontend/cli/config/test_dump.py`: the new settings, and the old ones with and without them, including an
  explicit `null` and `-1`.

### PR 7: `perf(dat)!: keep the index of the DAT cache in SQLite`

#### 1. `packages/frit-core/frit/core/dat/diskcache.py` (Modify)

- **Proposed Changes**: The index of B1, `index.sqlite3`, replaces `index.json`. `connect()` is called with the
  rollback journal as default. `INDEX_FILE` has the new name, and `LOCK_FILE` keeps its value. A damaged index is
  ignored with a warning, as today, and replaced by an empty one with the next write.
  - Lookups read without the lock of the index, and take leases in the order of B3. Creating a lease takes the lock.
    Each write takes the lock and then starts the transaction. The process that removes an entry holds the lock until
    it has read the leases and deleted the directory.
  - `_InUse` reads the leases of other processes only once today, because they cannot change while the lock is held.
    This is no longer true. `__locked()` therefore uses a new `_InUse` after each commit that adds to `pending`, and
    not the one from before the change.
  - `load_cached()` marks all entries it returns in one transaction. `load()` stores a DAT with a mark, and `put()` and
    `store()` without one. With `used=True`, `put()` sets a mark too. Workers that parse the DATs of a scan use this,
    because the scan needs them (B2). The `touch` argument and `flush()` are removed, because no times are kept. If a
    mark cannot be saved, a warning is logged, as for `flush()` today.
  - Reads do not create the database, as a writer may have just deleted a damaged one. `connect()` gets the argument
    `create` for this. `stat()` is such a read, and does not delete pending directories.
  - Entries are removed with `clock_scan()` until 95% of the limit is left.
  - `_detection(key, source)` returns the result for one file and replaces `_detections(key)`. `_record_detections()`
    keeps its arguments. It only writes rows that change, and none for files without an entry. When an entry is
    removed, the row of its source file is deleted if no other entry has this source.
  - `delete_old_cache(directory)` deletes the entries in the old directory, `dats`. It takes `index.lock` there without
    waiting, then reads all leases, and tries the lock file of each directory. If any of them is held, nothing is
    deleted. Otherwise, it deletes `index.json` first, and then the directories. It returns the same values as
    `delete_old_rom_cache()` in PR 6. `index.lock` stays, because an older FRIT may be waiting for it.
- **Why**: B1 to B3.

#### 2. `packages/frit-core/frit/core/dat/collection.py` (Modify)

- **Proposed Changes**: Remove `touch=True` and the call of `flush()`. `_Detector` asks for the result of each file
  with `_detection()` when it needs it, instead of reading all of them at the start.
- **Why**: It is the main user of the cache.

#### 3. Users of the cache (Modify)

- `packages/frit-config/frit/config/model.py`: `dat_path` names `dat-v1`. A second property names the old directory,
  for pruning.
- `packages/frit-frontend-cli/frit/frontend/cli/dat/util.py`: `load_dat()` does not call `flush()` any more.
- `packages/frit-frontend-common/frit/frontend/_common/dat_load.py`: `load_collection()` does not call `flush()` any
  more. It first calls `load_cached()` once for all DATs that may use the cache, so their marks are saved together, and
  then `load()` for those that are missing.
- `packages/frit-frontend-cli/frit/frontend/cli/cache/commands.py` and
  `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`: pruning also calls `delete_old_cache()`. The part for
  `dat` gets `old-directory`, with the same three values as `old-database` in PR 6.
- **Why**: Older versions of FRIT keep using the old directory until then.

#### 4. Documentation (Modify)

- `doc/user/CONFIG.md`, `doc/user/cli/README.md`, `doc/user/mcp/README.md` and `doc/DEVELOPERS.md`: the new directory,
  the order in which entries are removed, and the removed interface.

#### 5. Tests (Modify)

- `tests/core/dat/test_diskcache.py`: the tests of the index use the new one. New tests cover the marks, a lookup that
  writes nothing, and the order of B3. For the last one, a process is paused after each step, and also between opening
  and locking a new lease file, while another removes the entry, or parses the DAT again into another directory. Two
  threads that need the first lease at the same time get the same one. A directory that is already in `pending` when
  the process starts, and one that a reader adds to its lease between the commit and the deletion, are not deleted
  while in use. A detection result is deleted with the last entry of its file. A DAT stored by `load()` has a mark, so
  a second run without worker processes writes nothing. The old directory is deleted, is in use, or does not exist. A
  DAT given by a relative path, also in an archive, is stored, and has the same entry as with its absolute path. It is
  not stored if the current directory has changed so that the path leads to another file.
- `tests/core/dat/test_collection.py`, `tests/frontend/cli/dat/test_cache.py`,
  `tests/frontend/cli/cache/test_commands.py`, `tests/frontend/mcp/test_tools.py` and
  `tests/frontend/mcp/test_workflows.py`: the new directory and pruning of the old one.
- `tests/frontend/_common/test_dat_load.py` and `tests/frontend/cli/dat/test_info.py`: they replace `flush()` today.
  They now check that a mark that cannot be saved does not fail the command.
- `tests/config/test_model.py`, `tests/core/dat/test_libretro.py` and `tests/frontend/cli/dat/test_match.py`: they use
  the name of the old directory or edit `index.json`.

### Verification Plan

- **Each PR:** the checks that `AGENTS.md` requires, including `pytest`, `ruff`, `mypy` and the free-threaded build,
  and the test suite on the Windows test system.
- **Coverage:** 100% is the goal for each new module, combined from both systems.
- **PR 2:** the time of `current_environment()` is measured on both systems, for the first call in a process and for
  later ones, and compared with the 1 ms target. The time of a cached `frit rom info` in a new process on Windows is
  measured before the change, for the last target of goal 3.
- **PRs 4 and 5:** `tools/bench_rom_cache.py` runs on both systems. The results are part of the description of the PR.
  If a target of goal 3 is missed, the author decides before the PR is merged.
- **PR 6:** `rom info` on a sample of real ROMs gives the same output with and without the cache, on the first and the
  second run. The time of a second run is measured for the whole command, in a new process, on both systems, and
  compared with the value from before PR 2.
- **PR 7:** `dat report` gives the same output before and after the change, and with several processes at the same
  time.
- **After `manage` PR 6:** a repeated scan of 50,000 files is measured with 8 processes, and compared with the target
  for this in goal 3.

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM (Elephant-Goldfish Model), a process for writing and reviewing designs with AI agents.
