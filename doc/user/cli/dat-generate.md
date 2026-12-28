# Generating a DAT from ROMs

`frit dat generate SOURCE [OUTPUT]` writes a DAT that lists the ROMs in SOURCE, which is a directory or an archive. Use
it to check a collection for damage or missing files later, or to give another copy of the same files the same names.
SOURCE is never changed.

```sh
# Catalog a collection in an FDAT file.
frit dat generate ~/roms roms.fdat

# Check the collection against it later.
frit dat report roms.fdat ~/roms report.csv

# Give an unsorted copy of the same files the same names.
frit manage --dat roms.fdat ~/unsorted ~/sorted

# Write one Logiqx XML DAT for each platform, for use with other ROM managers.
frit dat generate --dat-format logiqx-xml --split-by-platform --version 1 ~/roms ~/dats
```

A generated DAT shows what the files were like when it was made. It does not show that they are good dumps. For that, use
a DAT from a group that verifies dumps, such as No-Intro or Redump.

## What is listed

Every ROM that FRIT recognizes becomes a game of its own. Archives are searched like directories, and folders never
group files. A disc image with a CUE sheet or another descriptor is one game with all of its files, and an arcade set is
one game that is named after its folder or archive.

- Files are listed as they are stored, including any copier header. A compressed file is the exception: `game.nes.gz`
  is listed as `game.nes`, with the hashes of the data in it. A compressed track of a disc keeps the name that the sheet
  gives it, such as `track.bin.gz`, but also has the hashes of the unpacked data. The summary lists such files under
  `decoded_names`, as other tools do not match them.
- Patches beside a ROM are applied first, so the patched data is listed. Use
  `--no-autopatch` to list the ROM without them. `patched` lists these games.
- Files that no format recognizes are only counted, under `skipped`. With `--raw-fallback`, each of them is listed as a
  game too. This includes DATs that you generated in SOURCE before, so write DATs somewhere else if you use it. Unlike
  for `dat match`, the [`raw-fallback`](../CONFIG.md#raw-fallback) configuration key has no effect.
- `--exclude-rom-formats`, `--exclude-patch-formats`, and `--exclude-container-formats` work as for
  [`manage`](manage.md).

### Games that are left out

A game is only listed if all of its files could be read, and match the DAT. If one track of a disc cannot be read, the
whole disc is left out. `left_out` gives each such game with the reason. This happens if:

- a file cannot be read, is damaged, or changes during the run,
- the checksum that an archive records for a file is not that of its data, which is always checked,
- a CUE sheet or another descriptor cannot be loaded, for example because a track is missing. The files that it names
  are left out as well, and are listed under `files`, or
- a descriptor refers to files outside of the folder it is in.

The DAT is still written without these games, and the command exits with status 15.

## Archives as files

With `--archives files`, every archive or compressed file that holds at least one ROM is listed as the file that it is on
disk, and not what is in it. Use this for archives that must not change, for example because another tool checks them.
Loose ROMs are listed as usual.

```sh
frit dat generate --archives files ~/zips zips.fdat
```

- FRIT looks into archives when it uses a DAT, so such a DAT only matches with more options. The summary gives them under
  `match_options`, such as `exclude_container_formats: [zip]` and `raw_fallback: true`, which stand for
  `--exclude-container-formats zip --raw-fallback`. A system with other archive formats installed can need another list.
- A game is named after its archive. When splitting by platform, an archive with ROMs for several platforms is in the DAT
  for `Unknown`.
- The filters below apply to the ROMs in an archive. It is listed if any of them passes. All ROMs in it count for its
  platform, whether they pass or not.
- FRIT does not open archives in archives, so an archive that only holds other archives is not listed.
- An archive that is split into several files is left out, with an error. So is a disc image with a sheet that is not
  compressed, but names compressed tracks, and an archive that a patch beside it would be applied to.
- SOURCE cannot be a folder in an archive.
- Of the other tools that such DATs were loaded in, igir 5.8.1 matched the archives. oxyromon 0.26.0 only does so if its
  `--as-is` option is given, and RomVault 3.7.6 did not, as it always looks into them.

The source is scanned a second time with these options, so that only files that match with them are listed.

## Canonical form

With `--form canonical`, ROMs are listed as they would be without the changes that copiers, emulators, and compression
make to a dump. DATs from groups that verify dumps mostly list this form, and dumps that only differ in their headers
are listed as one.

```sh
frit dat generate --form canonical ~/roms roms.fdat
```

| Kind of ROM | What is listed |
| --- | --- |
| ROMs with a copier or emulator header, such as SWC, iNES, A78, LNX, CAR, or a SuperCard header | The data after the header |
| Famicom Disk System images with a fwNES header | The disk sides after the header |
| Compressed 3DS files (ZCCI, ZCXI, Z3DSX, ZCIA) | The uncompressed CCI, CXI, 3DSX, or CIA file |
| CDs in CHD files | One BIN file for each track, and a CUE sheet without a size and hashes |
| CD+G and CD+EG discs in CHD files | The same, with the graphics after each sector in the BIN files |
| GD-ROMs in CHD files | One BIN file for each track, and a GDI sheet without a size and hashes |
| DVDs, Blu-ray discs, and UMDs in CHD files, and CSO and ZSO images | An ISO image |
| GameCube and Wii discs in RVZ, WIA, and GCZ files | An ISO image |
| Everything else | The files as they are stored |

- The files get the extension of the canonical form, such as `game.sfc` for `game.smc`.
- FRIT only lists data as canonical if it is certain to be exact. Other ROMs are listed as they are stored. If they
  are not in canonical form, `stored_instead` names them. Examples are iNES files with a trainer, dumps from a
  Game Doctor, and disc images whose original data is not certain. Those are CISO, WBFS, NKit, and NFS images, CHD files
  that store a gap between tracks which a CUE sheet cannot describe, and CD+G discs in CHD files whose graphics are not
  stored in raw form.
- Tracks are named as Redump does, such as `game (Track 1).bin`, or `game (Track 01).bin` if there are ten or more. A
  disc with one track is `game.bin`.
- The tracks are those of the files that an image was made from. A CHD made from a GDI dump of a GD-ROM can have other
  hashes than the BIN/CUE dump of the same disc in Redump, as the gap between two tracks can belong to either of them.
- `dat match` and `dat report` match a ROM with a header to such a DAT, as `DERIVED`. `manage` does not copy these ROMs,
  as they are not the files that the DAT describes. It does match ROMs without a header.
- This cannot be combined with `--archives files`.

### Sheets without data

A disc image such as a CHD does not hold the CUE or GDI sheet that it was made from, and any sheet that FRIT could write
would have other hashes than the original. The sheet is therefore listed without a size and hashes, and `without_data`
names the games that have one. FRIT accepts any sheet with the same extension for it, and the match is at most `DERIVED`.

In Logiqx XML and ClrMamePro DATs, such a sheet has a size of `-` and hashes made of the letter `x`, as Redump used to
write them:

| Tool | What it does with such a sheet |
| --- | --- |
| FRIT 0.3.0 and older | Rejects the whole DAT. FDAT files are not affected, but no disc with such a sheet matches completely. |
| igir 5.8.1 | Loads the DAT. A disc as BIN and CUE files counts as incomplete and is not written, but a CHD file is. |
| RomVault 3.7.6 | Loads the DAT and finds the BIN files, but not the sheet, which it leaves in ToSort. It does not match CHD files. |
| oxyromon 0.26.0 | Loads the DAT and finds the BIN files, but not the sheet. It matches CHD files, unless `--as-is` is given. |
| ClrMamePro | Reports the size as an error in the DAT |

## Choosing ROMs

`--include-extensions` and `--exclude-extensions` take lists such as `nes,.sfc`. Only the extension of the primary file
of a ROM counts, so use `cue` for discs with a CUE sheet, and not `bin`. For a compressed file, it is that of the file in
it. An arcade set in an archive has the extension of the archive, and one in a folder has none.

The [ROM filtering options](README.md#filter-dat-entries) are applied to the names of the ROMs, before any of them is
renamed. `--filter-category` and the options for devices are not available, as only DATs have this data.

## Names

A game has the name of its primary file, without the extension. If several games have the same name, ignoring case:

1. Games whose data is identical are listed once. `duplicates` lists the others.
2. Games in the same folder get their full file name, such as `game.nes` and `game.sfc`.
3. Other games get the name of their folder, as in `game - folder`, and those of further folders above it if this is
   not enough. Archives count as folders. A ROM directly in SOURCE has no folder to add, and keeps its name.
4. If names are still the same, a number is added.

Games whose only files would have the same name are renamed in the same way, even if their own names differ. In canonical
form, for example, `game.nds` and `game.srl` can both become `game.nds`.

If a game has only one file, the file gets the same addition as the game, because ROM managers may write the files of
all games to one folder. The files of other games keep their names, as CUE sheets refer to them. `renamed` lists all of
these games.

`refused_names` lists games with a file whose name cannot be stored on every system, such as a track named `NUL.bin`.
They are in the DAT, but `manage` may skip them.

## Hashes

`--hashes` selects the hashes to record. It takes the same values as
[`--match-hashes`](README.md#report-on-a-directory-of-roms-against-dats), and defaults to SHA256, SHA1, MD5, and CRC32.
Logiqx XML and ClrMamePro DATs can hold no others.

- With only `crc32`, different ROMs with the same name, size, and CRC32 are listed as one. The command warns about this.
- DATs without any of the default hashes only match if you select the hashes with `--match-hashes`.

## Output

OUTPUT is the file to write, or an existing directory. Without it, the current directory is used. In a directory, the
file is named after the DAT. An existing file is never replaced.

With `--split-by-platform`, OUTPUT is a directory, which is created if it does not exist. The platform is added to the
name and description of each DAT, as in `roms - Nintendo Game Boy`. ROMs without a known platform are in a DAT for
`Unknown`. Names only have to differ within each DAT.

The name of the DAT defaults to `frit-dat-generate-` followed by the date and time that the command was started, and the
description to the name. Set them with `--name` and `--description`, and other values of the header with `--version`,
`--date`, `--author`, `--homepage`, `--url`, `--comment`, and `--category`. `manage` uses the name as a folder by default,
so give the same `--name` each time that you generate a DAT again.

### Formats for other tools

The default format, FDAT, is made for FRIT. Use `--dat-format logiqx-xml` for other ROM managers. Such DATs were loaded
in these tools, which also found all of the listed ROMs:

| Tool | Notes |
| --- | --- |
| igir 5.8.1 | |
| RomVault 3.7.6 | replaces characters in names that some systems cannot store |
| oxyromon 0.26.0 | only loads DATs with a version, so add `--version` |

See [Converting DAT files](../dat-conversion.md) for what each format can hold. Anything that the format cannot hold is
logged. With `--strict`, nothing is written in this case.

## Checking a collection

`dat match`, `dat report`, and `manage` match the DAT if they are given the same options that change what FRIT reads. The
summary lists the options that are needed under `match_options`, for example `raw_fallback: true`.

- If several formats match a ROM equally well, `dat report` has to ask which one to use, and leaves the ROM out if it
  cannot ask, for example because stdin is not a terminal. `dat generate` and `manage` do not need to know the format.
- The MCP tool `dat_match` does not apply patches, so it does not match patched games.
- FRIT may take the CRC32 of a file from its archive without reading the file, and hashes of unchanged files from the
  [ROM cache](README.md#rom-cache). Neither shows damage to a disk. For a full check, set
  [`verify-container-hashes`](../CONFIG.md#verify-container-hashes) to `true`, and turn off the ROM cache.
- `manage` skips games in the DAT whose files it cannot find without counting this as an error. Use `dat report` with
  `--min-match missing` to list missing games.

## Large collections

The source is scanned completely before any ROM is hashed, and each ROM is opened again to hash it. Hashes are kept in
the ROM cache, so generating a DAT again only reads the files that changed. Large solid 7z archives take long, as each
file in them is unpacked from the start of the archive. The time grows with the square of the number of files.

When several formats match a ROM equally well, FRIT only asks which one to use if the DAT depends on it, which is mostly
the case with `--split-by-platform`. It can only ask with human output and stdin attached to a terminal. Otherwise, such
ROMs are errors.

## Exit statuses

| Status | Meaning |
| --- | --- |
| 0 | The DAT was written, and nothing is missing from it. |
| 1 | An option cannot be used, OUTPUT exists or cannot be written, or a worker process was lost. There is no DAT. |
| 3 | There was nothing to list, so there is no DAT. |
| 10 | The format cannot hold all of the data, and `--strict` was given. There is no DAT. |
| 15 | The DAT was written, but games were left out, or files could not be read. |
