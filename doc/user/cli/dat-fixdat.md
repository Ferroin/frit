# Listing the files that a collection lacks

`frit dat fixdat SOURCE OUTPUT` compares the collection in the directory SOURCE with one or more DATs. For each DAT that
lists files which SOURCE lacks, it writes a *fixdat* to the directory OUTPUT: a DAT with only the missing files. Use it
to check files that you found on their own, without putting them beside the other files of their games first. SOURCE is
never changed.

```sh
# Compare a collection with the DATs in a directory.
frit dat fixdat --dat ~/dats ~/roms ~/fixdats

# Check whether files that you found are among the missing ones.
frit dat report ~/fixdats ~/found report.csv
frit dat match ~/fixdats ~/found/track.bin

# Compare with all databases that FRIT manages, but only for platforms that you collect.
frit dat fixdat --dat db:all --skip-absent-dats ~/roms ~/fixdats

# Write fixdats that other ROM managers read as well.
frit dat fixdat --dat ~/dats --dat-format logiqx-xml ~/roms ~/fixdats
```

A fixdat shows what a collection lacks, and therefore also what it holds. Keep this in mind before you pass one on. It
never contains a path of your system.

## Using a fixdat

Each game in a fixdat lists only its missing files. If a disc has 20 tracks and one of them is missing, the fixdat has a
game with one file:

- **A file that matches is one that you lack**, whatever it is called. If the game lacks more files, the match is only
  `PARTIAL`.
- **An `EXACT` match does not mean that the game is complete.** It only means that the file is all that was missing.
- **Do not use a fixdat with `frit manage`.** It would write games with only the files that were missing. Use the
  original DAT, and give it a folder that holds both the collection and the files that you found.

Fixdats are not updated. Run the command again after you added files. Every fixdat has the time that the command was
started in its name, and earlier ones are neither replaced nor deleted. A DAT that became complete gets no new fixdat,
but an old one may still be there. Delete those that you no longer need, and give OUTPUT to `dat match` only if
everything in it is current.

## What counts as present

A file is present if any file in SOURCE holds its data, wherever it is and whatever it is called:

- in a folder, an archive or a compressed file,
- with a copier or emulator header that the DAT leaves out, when the [header fallback](README.md#headered-roms) applies,
- [trimmed](README.md#trimmed-roms), if FRIT can restore the full dump that the DAT lists,
- as a ROM with patches beside it. Both the ROM as it is and the patched data count, unless you use `--no-autopatch`,
  and
- as a track in a disc image such as a CHD, even if the image lacks other tracks of the disc.

One copy is enough for all games that need the file, such as a parent and its clones. These files are missing:

- Files that cannot be read, or that do not have the checksum that their archive records. This is always checked,
  whatever [`verify-container-hashes`](../CONFIG.md#verify-container-hashes) is set to. The other files of an arcade set
  or a disc still count.
- A `.cue` or other sheet that differs from the one in the DAT.

If in doubt, a file is listed: it is better to be told about a file that you have than to miss one that you lack.

Some GD-ROMs in images are listed although nothing is missing. A CHD that was made from a GDI dump can divide the disc
into tracks differently from the BIN/CUE dump that Redump lists, as the gap between two tracks can belong to either of
them. The tracks next to such a gap then have other lengths and hashes, and are listed along with the `.cue`.

Items that the DAT marks as `nodump` are ignored, as nobody has them, and so are audio samples.

### What can be missing without being listed

- **Sheets of discs in images.** A CHD does not hold the original `.cue` or `.gdi` file, and FRIT cannot restore it. If
  images hold every track of a game, its sheet is not listed. If a track is missing, or some of them are loose files, it
  is. This can list a sheet that you do not need.
- **Files that cannot be checked.** The DAT may record only a size for a file, or only hashes that are not selected with
  `--match-hashes`. Such files are never listed, as nothing could match them. `games_uncheckable` in the summary names
  their games.
- **Disks of arcade games.** Only the SHA-1 in the header of a CHD is compared, and not the data.
- **Damage to a disk** that changes neither the size nor the time of a file, if its hashes are taken from the [ROM
  cache](README.md#rom-cache). Turn off the cache for a full check.

### Differences to other commands

| | `dat report` | `manage` | `dat fixdat` |
| --- | --- | --- | --- |
| Looks at | Games | Files, for games that it found files of | Files, for all games |
| Combines files from several places | No | Yes | Yes |
| Track in an image that lacks others | The game is `PARTIAL` | Not used | Present |
| Header that the DAT leaves out | Matches | Not copied | Present |
| Loose `.cue` that differs from the DAT | The game is `PARTIAL` | Accepted | Missing |

`manage` can only use what it can write. If a file is not in the fixdat, `manage` can therefore still be unable to write
the game. For example, it cannot combine a CHD that lacks a track with that track as a loose file. Extract the image
first.

### Files that no format recognizes

Whether files that no format recognizes are compared as plain data depends on the
[`raw-fallback`](../CONFIG.md#raw-fallback) configuration key, which is on by default. `--raw-fallback` and
`--no-raw-fallback` override it. Leave it on if possible: a CUE sheet that names a missing track cannot be loaded, and
its other tracks can only be found as plain data. Without it, they may be listed although you have them. A warning says
so.

## Choosing DATs

- `--dat` takes the same values as for [`manage`](manage.md#choosing-dats): a DAT file, a directory, `default`, `db:ID`
  or `db:all`. It can be given more than once. `--db ID` is short for `--dat db:ID`.
- Without either, the configured [`dats`](../CONFIG.md#dats) are used.
- A DAT that is found more than once is used once. If several DATs have the same name, each gets its own fixdat.
- If a DAT cannot be loaded, or changes during the run, the command stops, and nothing is written.

The [filtering options](README.md#filter-dat-entries) select the games that are compared. Those that are left out are
neither missing nor present. For example, use `--filter-region USA` to list only what you lack of the games for the USA.

A DAT for a platform that you do not collect gets a fixdat with all of its files. `--skip-absent-dats` writes nothing
for a DAT if no file matched any of the selected games.

## Output

OUTPUT is a directory, which is created if it does not exist. It may be inside SOURCE, but it may not be SOURCE or
contain it, and it may not be inside a directory of source DATs, as the next run would use the fixdats as source DATs.
ROMs in OUTPUT count as part of the collection if it is inside SOURCE.

A fixdat is named after its DAT and the time, as in `Nintendo - Game Boy (fixdat 2026-12-28 091500).fdat`. Its header
has the same name, the date of the run, and the version of the source DAT, but not its author. The comment says which
DAT it was made from, whether filters were used, and how many paths could not be read. Clones only keep the reference to
their parent if that lacks files too.

Either all fixdats are written or none. SOURCE is scanned completely first, by
[`concurrency.workers`](../CONFIG.md#concurrency) worker processes, and hashes are kept in the [ROM
cache](README.md#rom-cache), so that the next run only reads the files that changed.

### Formats

`--dat-format` selects `fdat`, `logiqx-xml`, or `clrmamepro-txt`. The default format, FDAT, is made for FRIT and can
hold all data that FRIT uses. Use `logiqx-xml` for other ROM managers. [Converting DAT files](../dat-conversion.md)
describes what each format can hold.

If the format can hold none of the selected hashes of a missing file, the file is not in the fixdat. `unrecordable` in
the summary names it, and the command exits with status 15.

## Summary

The command prints a summary. `dats` has one object for each DAT, with one of these values as `status`:

| Status | Meaning | Fixdat |
| --- | --- | --- |
| `written` | Files are missing. | Yes |
| `complete` | No file is missing. If you use filters, this is only about the selected games. | No |
| `unchecked` | No selected game has a file that can be checked. `reason` says why. | No |
| `skipped` | No file matched, and `--skip-absent-dats` was given. | No |
| `unwritable` | Files are missing, but the format can hold the hashes of none of them. | No |

- `path` is the fixdat.
- `absent` is `true` if no file matched any of the selected games.
- `games_missing` and `files_missing` count what is missing.
- `files_uncheckable` and `games_uncheckable` are about files that [cannot be
  checked](#what-can-be-missing-without-being-listed).
- `files_headered` counts files supplied only by ROMs matched after header stripping. Set `--no-match-headered` to disable that fallback.
- `files_trimmed` is the number of files that are present, but only in [trimmed ROMs](README.md#trimmed-roms).
- `filtered` is the number of games that the filters left out.
- `losses` counts other values that the format cannot hold. The files can still be matched.

`errors` lists the paths that could not be read. Check them first: if a whole folder could not be read, everything in it
is listed as missing. `matched` is the number of files that matched any game. If it is 0, SOURCE may be the wrong
directory.

## Exit statuses

| Status | Meaning |
| --- | --- |
| 0 | Every DAT was compared, whether or not files are missing. DATs that cannot be checked only cause a warning. |
| 1 | An option or OUTPUT cannot be used, SOURCE cannot be read, or the run ended early. There are no fixdats. |
| 2 | An argument is not valid, for example because SOURCE does not exist. |
| 10 | None of the DATs can be checked. SOURCE was not read. |
| 12 | A DAT cannot be loaded, or changed during the run. There are no fixdats. |
| 15 | The fixdats were written, but files could not be read, or a missing file could not be recorded. |
