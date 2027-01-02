# Organizing a ROM collection

`frit manage SOURCE TARGET` copies the ROMs under the directory SOURCE into an organized collection in the directory
TARGET. SOURCE is never changed. TARGET is created if it does not exist, and the two directories must not overlap.

```sh
# Use all DATs in a directory.
frit manage --dat ~/dats ~/unsorted ~/roms

# Use the No-Intro database that FRIT manages, and only copy retail games.
frit manage --db nointro --only-retail ~/unsorted ~/roms

# Sort ROMs by platform, without DATs.
frit manage --dat none ~/unsorted ~/roms

# Write each game to a TorrentZip archive.
frit manage --dat ~/dats --container torrentzip ~/unsorted ~/roms

# Convert Dreamcast discs on CUE sheets to CHD.
frit manage --dat ~/dats --convert sega-dreamcast-cue=sega-dreamcast-chd ~/unsorted ~/roms

# Replace files that were damaged since the last run.
frit manage --dat ~/dats --overwrite mismatch ~/unsorted ~/roms
```

SOURCE is scanned completely before anything is written. Archives are searched like directories, and compressed files
are read as the data they contain. Games are written as loose files, unless you ask for [archives](#archives).

To give several copies of a collection the same names, [generate a DAT](dat-generate.md) from one of them.
To list the files that a collection lacks, [make a fixdat](dat-fixdat.md).

## Choosing DATs

`--dat` can be given more than once. The order counts, both for the order in which games are written and for
[clashes](#clashes).

| Value | Meaning |
| --- | --- |
| a path | a DAT file, or a directory of DAT files |
| `default` | the DATs at the configured [`dats`](../CONFIG.md) path |
| `db:ID` | the [managed database](../../databases/README.md) with that ID, such as `db:nointro` |
| `db:all` | every managed database that is available |
| `none` | no DATs; each ROM is identified by its format, and no other value can be given |

`--db ID` is the same as `--dat db:ID`, but the two options cannot be used together. To use a file with one of these
names, write it as `./default`.

Without either option, `manage` uses the DATs at the configured `dats` path if there is one, and acts as with `--dat
none` if not. Give `--dat` to get the same behavior whatever the configuration is, for example in scripts.

A ROM is written once for each entry that lists it. If databases overlap, you get several copies of the same ROM. This
is most likely with `db:all`.

### With DATs

A game is copied if all of its files are found somewhere under SOURCE, in any mix of loose files, archives, and disc
images. Files get the names in the DAT:

```text
TARGET/<DAT name>/<file>            a game with one file
TARGET/<DAT name>/<game>/<file>     a game with several files, or with a MAME disk
TARGET/<DAT name>/<game>.chd        a disc image whose tracks match, copied as it is
```

- A disc image, such as a CHD, is copied whole under the name of the game if all tracks in the DAT match its contents.
  The `.cue` or `.gdi` file in the DAT is not checked in this case, as it cannot be compared with the image.
- Files on disk are preferred to files in archives, unless an [archive can be copied](#copying-archives), and files that
  match the DAT directly are preferred to disc images.
- `--match-hashes` selects the hashes to compare, as for `frit dat report`.
- If the [raw fallback](../CONFIG.md) is off, files that FRIT does not recognize are not compared with the DATs.
  `--raw-fallback` turns it on.
- A MAME disk that differs from its parent usually matches only by the SHA-1 in its header. Its data is then not
  checked, and the summary counts it under `header_only_disks`. Use `frit rom verify` to check such a disk.

### Without DATs

Each ROM that FRIT recognizes is copied under its platform with the name it has in SOURCE:

```text
TARGET/<platform>/<file>            a ROM in one file
TARGET/<platform>/<ROM>/<file>      a ROM in several files, such as a CUE sheet with its tracks
TARGET/<platform>/<set>/<file>      a directory or archive that is a whole set, such as an arcade game
```

These are the default folders, with and without DATs. See [Folders](#folders) for other choices.

ROMs whose platform is not known are written under `Unknown`. Files in no known format are only copied with
`--raw-fallback`, whatever the configuration is. `--filter-category-regex`, `--no-device`, and `--only-device` need a
DAT.

## Folders

These options choose the folders between TARGET and the files of a game. They are combined in the order of this table:

| Option | Adds | Example |
| --- | --- | --- |
| `--dir-template '{region}'` | the folders that a [template](#templates) gives | `USA/Zelda.gb` |
| `--dir-mirror` | the folder in SOURCE that holds the first file of the game | `rpg/new/No-Intro/Zelda.gb` |
| `--dir-dat-mirror` | the folder of the DAT in the directory given with `--dat` | `Nintendo/No-Intro/Zelda.gb` |
| `--dir-dat-name` (default without `--dir-template`) | the name of the DAT, or the platform without DATs | `No-Intro/Zelda.gb` |
| `--dir-dat-description` | the description of the DAT, if it has one | `No-Intro/Game Boy games/Zelda.gb` |
| `--dir-letter` | the first letter of the name | `No-Intro/Z/Zelda.gb` |
| `--dir-letter --dir-letter-count 3` | the first three letters of the name | `No-Intro/ZEL/Zelda.gb` |
| `--dir-game-subdir always` | the name of the game | `No-Intro/Zelda/Zelda.gb` |

```sh
# Writes, for example, ~/roms/No-Intro/Z/Zelda/Zelda.gb.
frit manage --dat ~/dats --dir-letter --dir-game-subdir always ~/unsorted ~/roms

# Keep the folders of ~/unsorted, without adding any for the DATs.
frit manage --dat ~/dats --dir-mirror --no-dir-dat-name ~/unsorted ~/roms
```

- `--dir-mirror` and `--dir-dat-mirror` cannot be used together.
- `--dir-letter-count` needs `--dir-letter`.
- `--dir-mirror` uses the first file that the DAT lists for the game. For a disc image that is copied whole, and for ROMs
  without DATs, it uses the primary file, such as the CUE sheet. For a whole set found without DATs, it uses the folder
  that the set is in. Archives do not count as folders. Files directly in SOURCE, or outside of it, such as a track that
  a sheet in SOURCE refers to, get no folder.
- `--dir-dat-mirror` adds nothing for managed databases, or for a DAT whose file is given directly.
- `--dir-dat-mirror` and `--dir-dat-description` need a DAT.
- `--no-dir-dat-name` leaves out the name of the DAT or platform. Different DATs then share folders, which makes
  [clashes](#clashes) more likely.

`--dir-letter` uses the folder of the game if it gets one, and otherwise the name of the file without its extension.
Letters are in upper case, `#` stands for any character other than `A` to `Z`, and short names are filled up with `A`.
With `--dir-letter-count 3`, `Go.nes` is written to `GOA`, and `1942.nes` to `###`. Files that need each other, such as
a sheet and its tracks, always get the same letters.

`--dir-game-subdir` selects the games that get a folder of their own:

| Value | Meaning |
| --- | --- |
| `never` | no game; games with files of the same name then clash, which is likely for the tracks of discs |
| `multiple` (default) | games with more than one file |
| `multi-aux` | the same, but [auxiliary files](#auxiliary-files) count as well, also for games in archives |
| `always` | every game |

MAME disks, and whole sets found without DATs, are always written to the folder of their game, also with `never`.

### Templates

`--dir-template TEMPLATE` gives folders in TARGET, separated by `/` on every system. Tokens in it stand for data of the
game:

```sh
# Writes, for example, ~/roms/Retail/USA/Zelda (USA).gb.
frit manage --dat ~/dats --dir-template '{type}/{region}' ~/unsorted ~/roms

# Writes, for example, ~/roms/by-language/EN/No-Intro/Z/Zelda (USA).gb.
frit manage --dat ~/dats --dir-template 'by-language/{language}' --dir-dat-name --dir-letter ~/unsorted ~/roms
```

| Token | Value | Example |
| --- | --- | --- |
| `{datName}` | the name of the DAT, or the platform without DATs | `No-Intro` |
| `{datFileName}` | the name of the DAT file without its extension; needs a DAT | `No-Intro (20260101)` |
| `{datDescription}` | the description of the DAT; needs a DAT | `Game Boy games` |
| `{datVersion}` | the version of the DAT; needs a DAT | `20260101-000000` |
| `{datDate}` | the date of the DAT; needs a DAT | `2026-01-01` |
| `{category}` | each category of the game; needs a DAT | `Games` |
| `{region}` | each region of the game, as a code, found as for [`--filter-region`](README.md#filter-dat-entries) | `USA` |
| `{language}` | each language of the game, as a code, found as for `--filter-language` | `EN` |
| `{type}` | the type of the release, such as `Retail`, `Beta`, `Prototype`, `Demo`, `Bad`, or `BIOS` | `Retail` |
| `{inputDirname}` | the folder that `--dir-mirror` adds, which can be several folders, or none | `rpg/new` |
| `{outputBasename}` | the name of the main file of the game | `Zelda (USA).gb` |
| `{outputName}` | the name of the main file without its extension | `Zelda (USA)` |
| `{outputExt}` | the extension of the main file, without the dot, or `-` if it has none | `gb` |

- The folders of the other options come after those of the template. The name of the DAT is only one of them if
  `--dir-dat-name` is given.
- The names of tokens are case-sensitive, and a name that is not in the table is an error. Other braces are part of the
  name of the folder. The template cannot be absolute, or contain a `\`, or a folder named `.` or `..`.
- `Unknown` stands for a token without a value, such as `{region}` for a game whose name does not have one.
- A `/` in a value is replaced with `-`, except in `{inputDirname}`.
- The main file is the archive with `--container`, and otherwise the sheet or the primary file of a disc image, or the
  first file of the game. All files of a game have the same folder, so `{outputExt}` keeps a CUE sheet and its tracks
  together.
- `{type}` tells more kinds of releases apart than the filters, so `Retail` is not the same as `--only-retail`.
- `{datFileName}` is `Unknown` for a managed database that was parsed by a version of FRIT that did not record the name,
  if its files are gone or cannot be parsed again. Otherwise, `manage` parses them again by itself.

A game with several regions, languages, or categories is written once for each of them that the template uses.
`Game (USA, Europe)` is written to both `USA` and `EUR` with `{region}`. With several of these tokens, there is a copy
for each combination, so a game with 3 regions and 4 languages is written 12 times with `{region}/{language}`.

- The copies share their storage where the filesystem supports [reflinks](#reflinks). Otherwise, each of them needs the
  full space.
- Each copy is planned on its own, so a [clash](#clashes) only leaves out the copies that it affects.
- The summary counts the game once, and the files of every copy.

## Archives

`--container FORMAT` writes each game to one archive that is named after the game:

```text
TARGET/<DAT name>/<game>.zip            the files of the game, with the names they would have as loose files
TARGET/<DAT name>/<game>/<disk>.chd     a MAME disk, which is always written beside the archive
```

FORMAT is `zip`, `7z`, or the ID of another archive format that FRIT can write. Formats that only compress a single
file, such as `gzip`, cannot be used. `--container-flag NAME=VALUE` sets a creation flag, and can be repeated.
`frit container format info FORMAT` lists the flags of a format. For ZIP archives, the flag `type` selects one of these
types, two of which have a short name:

| FORMAT | Same as | Result |
| --- | --- | --- |
| `torrentzip` | `zip` with `type=torrentzip` | the same files always give the same archive |
| `rvzstd` | `zip` with `type=rvzstd` | the same, with Zstandard compression, which fewer programs can read |
| | `zip` with `type=zip` | an ordinary ZIP archive |

`--container zip` without a `type` gives TorrentZip archives, or ordinary ones if the `frit-native-zip` package is not
installed. `torrentzip` and `rvzstd` are errors without this package.

```sh
# Ordinary ZIP archives, but leave the games on CHD images as they are.
frit manage --dat ~/dats --container zip --container-flag type=zip --container-exclude '*.chd' ~/unsorted ~/roms
```

- `--container-exclude GLOB` and `--container-exclude-regex REGEX` write a game as loose files if the name of any of its
  files matches. Globs have to match the whole name and ignore case. Regular expressions can match any part of it, and
  do not ignore case. Both can be repeated.
- A game that consists only of MAME disks gets no archive.
- An archive gets no folder of its own, except with `--dir-game-subdir always`, or with `multi-aux` if the game has
  auxiliary files. `--dir-letter` uses the name of the game.
- Without DATs, the name of a ROM is its file name without the extension. ROMs that only differ in the extension, such
  as `Game.gb` and `Game.gbc` for the same platform, then need the same archive, which is a [clash](#clashes).

### Copying archives

An archive in SOURCE that already holds the right files can be copied as it is, which is faster than creating it again.
It has to hold exactly the files of the game, with the right names, and no other files or empty folders. It is also
not copied if patches apply to its files, or if it is split into several files. `--copy-containers` selects which of
these archives are copied:

| Value | Meaning |
| --- | --- |
| `none` | no archives |
| `valid` (default) | archives of the format and type to write |
| `always` | all archives of the format to write |

If TorrentZip archives are written, an ordinary ZIP archive is thus only copied with `always`. Any ZIP archive is valid
for `type=zip`. `valid` recognizes TorrentZip and RVZSTD by their comment, which has to match the list of files in the
archive. It does not check how the files were compressed, nor any other flags, such as the compression level of a 7z
archive.

If an archive can be copied, it is preferred to all other files with the same data, including those on disk.

## Converting ROMs

`--convert FROM=TO` converts ROMs in the format FROM to the format TO. Both are IDs as listed by `frit rom format list`,
and `frit rom format info FORMAT` lists the conversions that FRIT supports. The option can be repeated, with one TO for
each FROM. A conversion that is not supported is an error before SOURCE is scanned.

```sh
# Write each disc as a CHD in a ZIP archive, and store N64 ROMs in their native byte order.
frit manage --dat ~/dats --container zip --convert sega-dreamcast-cue=sega-dreamcast-chd \
    --convert nintendo-64-byte-swapped=nintendo-64-native ~/unsorted ~/roms
```

**Converted files usually do not match the DAT any more.** Keep the originals if you want to check your collection
against DATs later.

- A ROM is converted for every game that uses all of its files, with the patches found beside it. If a game uses only
  some of them, such as a few tracks of a disc, these are copied without conversion, and the summary counts the ROM
  under `not_converted`.
- The result is named after the game if the game has no other files, and otherwise after the primary file in the DAT,
  such as the sheet of a disc. It gets the [preferred extension](../CONFIG.md#preferred-extensions) of the new
  format.
- Some formats have more than one file, such as a CUE sheet with its tracks. The additional files are written beside the
  primary one. Such a ROM gets no folder of its own if the game has no other files; `--dir-game-subdir always` adds one.
- The names of the additional files are only known after the conversion. If one of them has the path of another file,
  the ROM is an error, and none of its files are written.
- With `--container`, all files of the converted ROM are written to the archive of the game, and `--container-exclude`
  compares the new name. No archive in SOURCE is copied for such a game. A converted MAME disk is also written to the
  archive.
- If several formats match a file equally well, and one of them is given as FROM, `manage` asks which one to use.

### Conversion options

`--convert-option TARGET:NAME[=VALUE]` sets an option of the conversions, such as the compression, and can be repeated.
TARGET is the TO of one or more conversions, or FROM=TO for only that one, which takes precedence. Options that are not
given have the value from the [configuration](../CONFIG.md#conversion-options), which also describes the options, or
else their default. `frit rom format info TO` lists the options of a format as `conversion_options`.

```sh
# Use larger hunks for all CHDs, and do not compress those made from CUE sheets.
frit manage --convert sega-dreamcast-cue=sega-dreamcast-chd --convert sega-dreamcast-gdi=sega-dreamcast-chd \
    --convert-option sega-dreamcast-chd:hunk-size=39168 \
    --convert-option sega-dreamcast-cue=sega-dreamcast-chd:codecs= ~/unsorted ~/roms
```

- Lists are separated by commas, and `NAME=` gives an empty list.
- An option that is not valid, or whose TARGET matches no `--convert`, is an error before SOURCE is scanned.
- The options also apply to [trimmed ROMs](#trimmed-roms) that the conversion applies to.
- Changing the options does not replace converted files that already exist, unless `--overwrite` does.

## Headered ROMs

When a ROM only matches with its header removed, `--strip-headers` decides which bytes to write:

| Mode | Bytes written |
| --- | --- |
| `safe` (default) | Strip redundant headers such as SNES copier headers. Keep required headers such as iNES. |
| `always` | Strip every header that was removed to match the DAT. |
| `never` | Keep the header. |

An exact headerless copy takes precedence in every mode, including when a headered copy is in an archive. Stripping
requires reading the headerless data and packing that data into a new archive. Conversion uses the selected bytes, with
any patches applied. A kept header can make the file differ from the DAT's size and hashes. The name and extension
still come from the DAT, so a kept Lynx header might be written to a `.lyx` file, which some emulators may interpret
as headerless.

Use `--no-match-headered` to disable [matching by headerless data](README.md#headered-roms).

## Trimmed ROMs

A trimmed ROM lacks the padding at the end of the full dump. [Trimmed ROMs](README.md#trimmed-roms) describes which ones
FRIT recognizes, for which it needs a DAT that lists the full dump, or the footer of Rom Weaver. `--untrim` and `--no-untrim` select what is written
for them, with the name in the DAT in both cases:

```sh
# Restore the padding of trimmed ROMs, which is the default.
frit manage --dat ~/dats ~/unsorted ~/roms

# Keep trimmed ROMs as they are, to save space.
frit manage --dat ~/dats --no-untrim ~/unsorted ~/roms
```

| Trimmed ROM | `--untrim` (default) | `--no-untrim` |
| --- | --- | --- |
| GBA, DS, DSi, or CCI | the full dump | the file in SOURCE |
| ZCCI | a ZCCI of the full dump | the file in SOURCE |
| CCI, with `--convert` to ZCCI | a ZCCI of the full dump | a ZCCI of the trimmed image |
| ZCCI, with `--convert` to CCI | a CCI of the full dump | a CCI of the trimmed image |
| CCI or ZCCI with a footer, with `--convert` from `nintendo-3ds-cci` or `nintendo-3ds-zcci` | the full dump in the new format | the trimmed image and its footer in the new format |

- Without a DAT, a ROM with the footer of Rom Weaver is also written as the full dump. The summary then counts it under
  `files_unverified` as well, as nothing confirms that the dump is good. With one, a file that the DAT lists with its
  footer is copied as it is, unless it is converted. To restore only some of these files with `--no-untrim`, convert them, such as with `--convert gba-rwt=gba`.
- **Files that are kept trimmed only match the DAT in tools that detect trimmed ROMs**, such as FRIT, and igir for files
  outside of archives. Others compare the size and hashes of the full dump.
- If SOURCE has both a trimmed and a full copy of a file, `--untrim` uses the full one, and `--no-untrim` the trimmed
  one. This comes before all other preferences, so an archive that could have been [copied](#copying-archives) may be
  created again. The other copy is counted as `duplicate`.
- `--no-untrim` never trims a full dump. To do so, [convert](#converting-roms) it to a format with a footer, whose ID
  ends with `-rwt`, as shown below.
- To compress or convert a full dump, it is first written to a temporary file in TARGET. This needs as much additional
  space as the dump, which is up to 4 GiB for most 3DS games, for one ROM at a time.
- To change the option for a collection that already exists, add `--overwrite mismatch`. By default, existing files are
  kept, whether they are trimmed or not, and `invalid` does not replace a ZCCI or a converted ROM that can be read.

A whole collection can be trimmed, with a footer that lets FRIT and Rom Weaver restore the full dumps:

```sh
frit manage --dat ~/dats --convert gba=gba-rwt --convert nds=nds-rwt ~/unsorted ~/roms
```

- This works the same with `--untrim` and `--no-untrim`. A trimmed ROM without a footer that matches a DAT gets one, and
  a file that already has one is copied as it is.
- A ROM that has no padding, or whose padding is not a single repeated byte, is written in its own format and counted as
  `not_converted`. The log gives the reason with `INFO` as the level.
- The summary counts the files under `files_untrimmed` and `files_kept_trimmed`.

## Auxiliary files

Some ROMs have files that belong to them, but are not part of their data, such as the DOSC overlay of a DOSBox Pure
package. `manage` copies these auxiliary files with the ROM. Patches beside a ROM are auxiliary files as well, but are
not copied by default. `--auxiliary-files` selects others, as a comma-separated list of extensions and these groups:

| Item | Meaning |
| --- | --- |
| `none` | no auxiliary files; it cannot be combined with other items |
| `all` | all auxiliary files |
| `patch` | the extensions of all patch formats, such as `.ips` |
| `autopatch` | the extensions of patches that FRIT finds beside a ROM, including numbered ones, such as `.ips1` |
| any other | the extension itself; case is ignored, and the dot can be left out |

A list replaces the default, which is all files that are not patches. Items that start with `+` or `-` are added to it
or removed from it instead, or change the items before them, in the order they are given. If the first item starts with
`-`, use `=` after the option:

```sh
# Copy patches as well, instead of applying them.
frit manage --dat ~/dats --no-autopatch --auxiliary-files +autopatch ~/unsorted ~/roms

# Do not copy DOSC overlays.
frit manage --dat ~/dats --auxiliary-files=-.dosc ~/unsorted ~/roms

# Of all auxiliary files, leave out all patches except IPS patches.
frit manage --dat ~/dats --no-autopatch --auxiliary-files all,-autopatch,+.ips ~/unsorted ~/roms
```

- Patches that were applied to a ROM are never copied, as the data that is written is already patched. The formats given
  with `--exclude-patch-formats` are not part of the groups.
- A file that matches any entry of a DAT, even one that is not copied, is not an auxiliary file. Without DATs, this
  applies to every file with a format of its own, such as DOSC overlays, which are then copied like any other ROM.
- Only the auxiliary files of ROMs that are copied are used. If several files have the same data, these are the ones
  that belong to the file that is copied.
- An auxiliary file with the name of its ROM gets the new name of the ROM, or that of the archive if the game has only
  one file. A patch keeps its number. Other files keep their names. All of them are written to the folder of the ROM or
  archive, or to the same folder below it as in SOURCE.
- With `--container`, auxiliary files are written beside the archive. If the ROM is in an archive in SOURCE, those in the
  same archive are extracted, and those beside it are copied.

Auxiliary files are written after all games, and never keep a game from being written. One is left out with a warning,
and counted under `auxiliary_skipped`, in these cases:

- Any file of a game, or an auxiliary file with other data, needs the same path. Two auxiliary files with the same path
  and data are written once, also with a warning.
- The name or path is not possible in TARGET.
- The ROM is converted with `--convert`, as the file may not fit the result.
- The file is not in SOURCE or not in the folder of the ROM or below it, also if it is only reached through a link.
- The file is not a regular file, or cannot be accessed.

`--overwrite` and `--reflink` apply to auxiliary files like to others. An auxiliary file that cannot be read or written
is an error, but its game is kept.

With `--no-autopatch`, FRIT looks for the patches of each ROM that is scanned, which takes some time for large
collections on slow filesystems. `--auxiliary-files none` avoids this.

## Names

The names of disc images and similar ROMs in several files need care, because the files can refer to each other by name.
`manage` only renames files that no other file refers to, such as the sheet itself, or the parts of a split image, which
are renamed together. The tracks of a CUE, GDI, or TOC sheet always keep their names, as do the backing files of a disk
image, such as the parent of a VHD. A compressed track, such as `track.bin.gz`, is therefore copied without
decompressing it.

A game is skipped as `fixed-name` if the target cannot store such a name, or if a copy would not be found because of how
the sheet or disk image refers to it. This is the case for an absolute path, and for a path that leaves the folder of the
game and enters it again, such as `../Game/track.bin` in the folder `Game`.

Characters that TARGET cannot store are replaced with `_`. To find them, `manage` creates some files in a temporary
directory in TARGET and removes it again. Names can therefore differ between filesystems. With `--portable-names`, every
character that is unsafe on any platform FRIT supports is replaced instead, so that a collection has the same names
everywhere. A game with a name that would leave TARGET, or that is too long, is skipped with a warning.

Symbolic links to directories in TARGET are followed, so a collection can be spread over several disks. The files behind
the link still get the names chosen for TARGET, so use `--portable-names` if the other filesystem is more limited.
Nothing is ever written through a link that leads into SOURCE.

The options for [folders](#folders) have the names that [igir](https://igir.io/) uses. The layout and the names were
compared with those of igir 5.8.1. It is a reference, not a specification, so the results can differ.

The tokens for [templates](#templates) have the names and the meaning of those of igir 5.8.1, with these differences:

- igir takes them in the output directory. FRIT takes them in an option of its own, and does not replace them in TARGET.
- `{genre}`, and the tokens for the folders of particular frontends and consoles, are not supported.
- `{inputDirname}` is relative to SOURCE, rather than to the current directory.
- `{outputBasename}`, `{outputName}`, and `{outputExt}` are those of the main file for all files of a game.
- A token without a value stands for `Unknown`. In igir, this is an error.
- A `/` in a value is replaced with `-`, rather than with `_`.
- `{region}` has the code `SCA` for Scandinavia, knows `UK` in a list of regions, and uses the regions that FRIT knows if
  others are listed with them. It leaves out unknown regions in the `release` elements of the DAT.

## Clashes

If two games need the same path for different data, the first one is written, and the other is skipped as a whole with a
warning. Case is ignored for this, as many filesystems do, and so are different Unicode forms of the same name. Two
files with the same path and the same data are written once.

With a [template](#templates) that gives a game several copies, only the copies that clash are skipped. The warning then
names the folder of the copy, and each copy that is skipped is a clash of its own in the summary.

## Reflinks

A reflink is a copy that shares its storage with the original until one of them is changed. It is created at once, and
needs almost no space. Unlike with a hard link, changing or deleting one of the two files never affects the other.

`--reflink` selects whether `manage` creates them:

| Value | Effect |
| --- | --- |
| `auto` (default) | create a reflink if possible, and copy the data otherwise |
| `always` | create a reflink, and report an error for the file if that is not possible |
| `never` | always copy the data |

Empty files have no data to share, so they are simply created, also with `always`.

SOURCE and TARGET have to be on the same filesystem, and it has to support reflinks:

| System | Filesystems |
| --- | --- |
| Linux | Btrfs, XFS, and others that support the `FICLONE` operation |
| macOS | APFS |
| Windows | ReFS, which includes Dev Drives |

The option only applies to files on disk that are copied without any change, including archives that are copied from
SOURCE. Files that are extracted, patched, or converted, and archives that `manage` creates, are always written as new
data, also with `always`. On macOS, a reflink also gets the extended attributes and the access control list of the
original.

If a [template](#templates) gives a game several copies, the later ones are first tried as reflinks of the first one that
was written in the same run, unless `never` is given. This also works for files that are extracted, patched, or
converted, for archives that `manage` creates, and if SOURCE is on another filesystem. If it is not possible, the copy
is written in the same way as the first one, which is not an error by itself, also with `always`. A copy that TARGET
already had is never used for this, as it may hold other data.

If the system reports that reflinks are not possible, `manage` does not try them again between the same two filesystems.
This is separate for reflinks of files in SOURCE, which are then copied with `auto`, and for those between copies of a
game. Use `--log-level info` before `manage` to see when this happens.

Some versions of ZFS may refuse to create a reflink of a file that was only just written. This has not been tested with
FRIT. The later copies of a game then take up space of their own.

## Existing files

| `--overwrite` | Effect |
| --- | --- |
| `never` (default) | existing files are kept, without being read |
| `always` | every file is written again |
| `mismatch` | files whose size or hashes differ from those of the data to write are replaced |
| `invalid` | the same, but [archives](#archives) are only replaced if they are damaged or hold other files than the game, and [converted ROMs](#converting-roms) if FRIT cannot read them in their format |

- For archives, `mismatch` creates the new archive first, and then compares the two. Ordinary ZIP archives record when
  they were written, so `mismatch` always replaces them, unless they are copied from SOURCE.
- `invalid` reads every file in an existing archive and compares its name, size, and hashes with those of the game. It
  does not check the type of the archive or how it was compressed, so it keeps an ordinary ZIP archive where a
  TorrentZip archive would be written. It is much faster than `mismatch`, as nothing is compressed.

For converted ROMs:

- `mismatch` converts the ROM first, and then compares the files. `invalid` is much faster, but does not notice a file
  that was made from another ROM.
- The files of a ROM belong together. The primary file is written last, so the ROM is complete if it exists, and `never`
  only looks for this file. The other modes replace all files if one has to be replaced.
- If only other files of the ROM exist, an earlier run was interrupted. `never` then converts the ROM again, and keeps
  the files that have the right data. If one of them has other data, it is an error that names the files. Delete them,
  or use another mode.

A directory or a symbolic link with the name of a file to write is an error, and is never replaced.

Files in TARGET that belong to no game are left alone.

## Interrupted runs and errors

Each file is written under a temporary name and renamed when it is complete. To complete a run that was interrupted, run
the same command again. Files that are already present are kept.

- If a file cannot be read or written, the other files of the same copy of the game are not attempted. The run
  continues with the next copy, or the next game.
- If a game with several files is replaced, its old files are restored if one of the new files cannot be written. If one
  of the files of a converted ROM cannot be written, the others are deleted again.
- A broken symbolic link in SOURCE is logged as a warning. It does not change the exit status.
- If the disk is full, the run stops. The free space is checked before each file. `--no-space-check` turns the check
  off, for filesystems that report their free space wrongly. The size of an archive or a converted ROM is not known
  before it is created, so there is no check for it, but the run also stops if the disk becomes full in the meantime.
  [Reflinks](#reflinks) are not checked either, as they need no space for the data.
- If a file in SOURCE changes after it was scanned, it is an error. FRIT notices this by the size, modification time,
  and inode of the file. **A change that keeps all three is not noticed**, so make sure that any tool that modifies your
  ROMs sets a new modification time. The copied data is not hashed again.

A run that is killed can leave temporary files in TARGET. `manage` never removes them later:

| Name | Contents |
| --- | --- |
| `.frit-<32 digits>` | an incomplete new file; it can be deleted |
| `.frit-<8 characters>` | a directory used to test names, to create an archive, or to convert or untrim a ROM; it can be deleted |
| `.frit-backup-<32 digits>-<name>` | the old file `<name>`, which was about to be replaced |
| `.frit-backup-<32 digits>` | the same, if the longer name was too long for the filesystem |

To restore an old file, rename the backup to `<name>`. If a file with that name exists, it is the complete new one, and
you can delete the backup instead. The backups of a converted ROM with several files belong together: if its primary
file, such as the sheet, exists, the new files are complete, and otherwise all backups have to be restored. Do not do
either while `manage` is running.

## Summary

The command prints a summary in the selected [output format](README.md#output-and-configuration):

| Field | Meaning |
| --- | --- |
| `games_written` | games of which at least one file was written or replaced, and all files of every copy that was not skipped are finished |
| `cache_preloaded`, `cache_reused` | ROMs saved to the cache after writing, and the subset that reused known results |
| `files_written`, `files_replaced`, `files_present` | files that were new, replaced an existing one, or were kept; an archive or a converted ROM counts as one file |
| `files_not_attempted` | files left out after an error in the same copy of the game, or because the run stopped |
| `files_header_stripped`, `files_header_kept` | files matched by their headerless data, counted by the selected write mode |
| `files_untrimmed`, `files_kept_trimmed` | files for [trimmed ROMs](#trimmed-roms) that are to be full dumps, or to stay trimmed; those written, replaced, and already present count, and so does each file in an archive |
| `files_unverified` | files in `files_untrimmed` that were restored from the footer of Rom Weaver, without a DAT that lists the full dump |
| `auxiliary_written`, `auxiliary_replaced`, `auxiliary_present` | the same as for `files_written` and so on, for [auxiliary files](#auxiliary-files), which no other field but `errors` includes |
| `auxiliary_not_attempted` | auxiliary files left out because their game was not finished or the run stopped |
| `auxiliary_skipped` | auxiliary files of the games to write that were left out for another reason |
| `auxiliary_warnings` | the warnings about auxiliary files |
| `skipped` | the number of files in SOURCE that were not used, by reason |
| `incomplete` | games with missing files, with the names of the missing ones |
| `clashes` | the paths that several games needed, with the games; one for each copy that was skipped |
| `header_only_disks` | MAME disks that matched only by the SHA-1 in their header |
| `not_converted` | ROMs that `--convert` applies to, but that were copied, as a game needs only some of their files, or as they cannot be [trimmed](#trimmed-roms) |
| `errors` | the files that could not be read or written |
| `stopped` | why the run ended early: `disk-full`, or `worker-lost` if a worker process stopped unexpectedly; otherwise null |

Clashes, unsafe names, auxiliary files that are left out, and errors are also logged as warnings and errors, which are
shown on stderr by default. To list the other skipped files, use `--log-level info` before `manage`. A file that is used
for any game, or counted as an auxiliary file, is not counted as skipped. Other files are counted once, for the first of
these reasons that applies:

| Reason | Meaning |
| --- | --- |
| `clash` | the game was skipped because of a clash or an unsafe name |
| `fixed-name` | the game was skipped because the target cannot store a name that has to be kept |
| `duplicate` | another file with the same data was used |
| `filtered` | the file belongs only to games that the filters leave out |
| `incomplete` | the file belongs only to games with missing files |
| `header` | the DATs only list the data without its header |
| `unsupported` | the format, usually from a plugin, does not say how the data that matched was derived from the file |
| `patched` | patches beside the ROM were applied, and the DATs do not list the patched data |
| `unmatched` | the DATs do not list the data |
| `playlist` | the file is a playlist, such as an M3U file, and there is no DAT |
| `unrecognized` | FRIT does not know the format, and the raw fallback is off, or the file is a later volume of a split RAR archive, which is read from its first volume |

Patches found beside a ROM are applied before it is compared and copied. Use `--no-autopatch` to ignore them.

| Exit status | Meaning |
| --- | --- |
| 0 | everything planned was written or already present, even if files were skipped |
| 1 | options that cannot be combined, a value that the format does not accept for a flag of `--container`, a regular expression for `--container-exclude-regex` that is not valid, a conversion that is not supported, an invalid list for `--auxiliary-files`, directories that overlap, or a target that cannot be written to |
| 2 | any other option or argument that is not valid by itself, such as a path that does not exist or an unknown flag of `--container` |
| 12 | a DAT could not be loaded, changed during the scan, or was not found |
| 15 | some files could not be read or written, or the run ended early |

## ROM cache pre-loading

Use `--cache-preload none` to skip pre-loading, `reuse` to transfer known results, or `full` to scan new
outputs that need more results. The option overrides `cache.rom.preload`, which defaults to `reuse`.

Reuse skips busy cache writes quietly. Full mode warns if it cannot save a batch. Size `cache.rom.max-size`
to hold the working set if you want to keep its records for a subsequent scan.
