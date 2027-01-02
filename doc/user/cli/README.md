# Using the FRIT CLI

Install `frit-frontend-cli` in a Python 3.15 or newer environment. Run `frit --help` to see command groups,
`frit rom --help` for ROM operations, or `frit rom fs ls --help` for a specific command.
`frit help` followed by a command prints the same help as that command with `--help`, so `frit help rom info` is the
same as `frit rom info --help`. Running `frit` without any arguments runs `frit help`.
Command-line help and usage errors are formatted with rich-click.

Use a slash to address a file or directory inside an archive, such as
`frit rom info collection.zip/nes/game.nes`. The libretro spelling
`frit rom info 'collection.zip#nes/game.nes'` selects the same member. Reports use slash-separated paths,
and report scans can start at an archive or a directory inside it.

## Run with Docker

FRIT publishes stable images for Linux AMD64 and ARM64. Docker selects the platform automatically, or you can specify
`--platform linux/amd64` or `--platform linux/arm64`. Use `latest` for the highest stable release, `vMAJOR` or
`vMAJOR.MINOR` for a release series, and `vMAJOR.MINOR.PATCH` to pin a release. The same image is available from
[Docker Hub](https://hub.docker.com/r/ahferroin7/frit) as `ahferroin7/frit` and from
[Quay.io](https://quay.io/repository/ahferroin7/frit) as `quay.io/ahferroin7/frit`.

```sh
docker run --rm ahferroin7/frit:latest version
docker run --rm --mount "type=bind,src=$PWD/roms,dst=/roms,readonly" \
  ahferroin7/frit:latest rom info /roms/game.nes
```

Use the paths inside the container for ROMs, DATs, and output. The example assumes that the host directory `roms`
already exists. FUSE mounting through `frit rom fs mount` is outside the container's supported commands.

Docker creates anonymous volumes for the directories below. Use named volumes or bind mounts to preserve their contents
across containers. The same locations apply to the [MCP server](../mcp/README.md#run-with-docker).

| Contents | Container path |
| --- | --- |
| Cache | `/var/cache/frit` |
| State | `/var/lib/frit` |
| Configuration | `/etc/frit` |

```sh
docker run --rm \
  --mount type=volume,src=frit-cache,dst=/var/cache/frit \
  --mount type=volume,src=frit-state,dst=/var/lib/frit \
  --mount type=volume,src=frit-config,dst=/etc/frit \
  ahferroin7/frit:latest features
```

The container runs as root by default. On Linux, files written to a host bind mount can be owned by root. Use
`--user "$(id -u):$(id -g)"` to run as your host identity, and provide mounts writable by that identity for output and
any cache, state, or configuration directories FRIT needs to write.

```sh
mkdir -p frit-cache frit-state frit-config reports
docker run --rm --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$PWD/frit-cache,dst=/var/cache/frit" \
  --mount "type=bind,src=$PWD/frit-state,dst=/var/lib/frit" \
  --mount "type=bind,src=$PWD/frit-config,dst=/etc/frit" \
  --mount "type=bind,src=$PWD/roms,dst=/roms,readonly" \
  --mount "type=bind,src=$PWD/reports,dst=/reports" \
  ahferroin7/frit:latest rom report --report-format json /roms /reports/roms.json
```

## Inspect a ROM

```sh
frit version
frit rom format detect game.nes
frit --output-format json rom info --no-autopatch game.nes
frit ra hash --no-autopatch game.nes
```

Format detection returns a mapping keyed by format ID; each value contains `match` (the detection level) and `name`. For
supported formats and their limitations, see the [format catalog](../../formats/README.md).
`frit rom format info FORMAT_ID` describes one format, including available conversion information. Format IDs and
aliases, here and in options such as `--format`, are matched ignoring case. When loading a ROM,
ambiguous detection may prompt you to choose a format; supply `--format FORMAT_ID` to avoid that prompt.

To inspect or convert an individual child CHD, place its parent chain in the same directory as the child.
If the files share a directory inside an archive, specify the path to the child within that archive.
See [CHD format support](../../formats/README.md#optical-media-formats).

A file inside an archive, such as a CUE sheet or a disk image with a parent, can only refer to other files in the same
archive. Absolute paths are refused, and `..` stops at the root of the archive.

ROM information, conversion, and filesystem commands support softpatching. Automatic patch discovery is enabled by
default. Use `--no-autopatch` to inspect the original image, and repeat `--patch FILE` (`-p FILE`) to apply patches explicitly.
`--patch-format FORMAT_ID` selects a supplied patch's format. Explicit patches still apply with `--no-autopatch`.

For human output, commands show a transient status on stderr when stderr is connected to a terminal.
The status reflects the operation in progress, such as loading plugins, detecting ROM formats, applying a patch,
hashing a ROM, or generating a report. Version, help, `rom fs cat`, and `container cat` omit status messages, as do commands
invoked with `--quiet`.

## Report on a directory of ROMs

```sh
frit rom report /path/to/roms
frit rom report --report-format json --min-match FULL_MATCH /path/to/roms report.json
```

`rom report DIRECTORY [REPORTFILE]` scans `DIRECTORY` recursively, including the members of archives, and writes a
report listing every file whose best matching ROM format matches at least as well as `--min-match`. A directory that
matches as a ROM itself is listed as a single ROM, and its contents are not scanned. An archive is only listed as a
single ROM when it matches a format whose ROMs may consist of more than one file, such as a CUE sheet with its tracks or
an arcade set; otherwise every member of the archive is checked on its own. The other files of a ROM made up of
several files, such as the tracks named by a CUE sheet or the `.wbf1` and later files of a split WBFS image, are not
listed or counted on their own, whether or not they are scanned before the ROM is found. `--min-match` takes a
detection level name other than `UNDETECTABLE`, ignoring case, and defaults to `POSSIBLE_MATCH`. Directories and
archives are only listed as ROMs when they match at least as well as `POSSIBLE_MATCH`, so that lower levels still list
the files inside them. Special files such as named pipes are skipped, and a directory reached again through a symbolic
link is not scanned twice.

Every command that scans a directory logs a warning for each broken symbolic link in it, and for each entry whose type
the system does not report. These warnings do not change the exit status.

`--report-format` selects `csv` (the default), `yaml`, or `json`. A CSV report uses the Excel dialect with UTF-8
encoding, a header row, and one row per ROM. YAML and JSON reports hold a single array with one object per ROM, keyed by
the CSV column names:

| Column | Contents |
| --- | --- |
| `path` | Path of the ROM relative to `DIRECTORY` (`.` if `DIRECTORY` is itself a ROM). |
| `match` | Detection level of the best matching format, such as `FULL_MATCH`. |
| `formats` | IDs of every format that matches at that level, separated by `:` and ordered by priority and then by ID. |
| `autopatched` | Whether automatic softpatching applied any patches to the ROM. |
| `media` | Media type of the ROM. |
| `size` | Size in bytes of the data the digests cover; empty or null when there is no such data, as for directory arcade sets. |
| `crc32`, `md5`, `sha1`, `sha256` | Standard digests of the ROM. |
| `retroachievements_hash` | RetroAchievements hash, or a note such as `Not Supported` when there is none, as printed by `rom info`. |
| `libretro_id` | Libretro ID, as printed by `lr crc`. |
| `libretro_derived_id` | Derived libretro ID, as printed by `lr crc --derived`. |

The ROM is loaded as the first of the matching formats that can load it, in the order of the `formats` column, unless
several of them tie as described below. The report is written to `REPORTFILE`, or to
`frit-rom-report.csv`, `.yaml`, or `.json` in the current directory when it is omitted. The report file must not
already exist. The command then prints the number of ROMs listed (`matched`), the number of files left out because they
did not match well enough (`ignored`), and the number of files that could not be processed (`errors`), which are
reported on stderr and left out of the report. Files are processed in parallel by
[`concurrency.workers`](../CONFIG.md#concurrency) worker processes. The command accepts `--autopatch/--no-autopatch` and
the ROM, patch, and container format exclusion options.

While scanning, human output on a terminal shows a progress bar on stderr counting the paths scanned, including
directories and the members of archives, out of those found so far. Its total starts at one for `DIRECTORY` and grows as
directories and archives are scanned and their contents are found. `dat report`, `ra report`, and `lr report` show the
same progress bar while scanning their `DIRECTORY`.

When several formats match a ROM better than `NO_MATCH` and equally well at the lowest priority among the matching
formats, the command pauses the progress display and asks on stderr which of them to load the ROM as. The answer is used
for every other ROM that the same formats tie for, so each set of tied formats is only asked about once. The ROM is
loaded as the chosen format, or, if that fails, as the first of the matching formats with other priorities that can load
it. The question can only be asked with human output and stdin attached to a terminal; otherwise, such ROMs are counted
as files that could not be processed. When the tied formats match no better than `NO_MATCH`, which only happens with
`--min-match` set to `NO_MATCH` or lower, the format with the lexically first ID is used without asking. `dat report`,
`ra report`, and `lr report` load ROMs the same way.

## Report on a directory of ROMs against DATs

```sh
frit dat report /path/to/dats /path/to/roms
frit dat report --report-format json --min-match missing /path/to/dats /path/to/roms report.json
frit dat report --db libretro /path/to/roms
frit dat report /path/to/roms
frit dat report default /path/to/roms report.csv
frit dat report db:libretro /path/to/roms
```

`dat report DATPATH DIRECTORY [REPORTFILE]` writes a report of the DAT entries matched by ROMs under `DIRECTORY`.
`DIRECTORY` is scanned as `rom report` scans it: files and archive members are matched when their best ROM format
matches at least as well as `POSSIBLE_MATCH`. A directory or archive recognized as a multi-file ROM is matched as a
single ROM, and its component files are skipped during the scan.

`dat match`, `dat report`, and `dat cache` accept these values for `DATPATH`.

- A file or directory path selects that DAT file or scans that directory for DAT files.
- `default` selects the configured [`dats`](../CONFIG.md#dats) path.
- `db:ID` selects a [managed database](#databases) by ID, for example `db:libretro`. Run `frit db list` for IDs.
- `db:all` selects every loaded database with fetched or locally discovered files or retained parsed data, in database
  ID order. FRIT logs skipped databases and stops if none are available.

A managed database is parsed first if needed. If `db clean ID` removed its fetched files, both `db:ID` and
`db:all` can still use its parsed data. Databases can overlap, especially with `db:all`, so a ROM can produce matches
for entries in several databases. Use `./default`, `./none`, or `./db:NAME` for a path with a reserved name.

With `--db DB_IDS`, omit `DATPATH` and use a comma-separated list of database IDs such as `--db libretro,nointro`.
You can repeat `--db`. When `DIRECTORY` is the only argument and `--db` is omitted, FRIT uses the configured DATs.
Without `--db`, the first of two or three positional arguments is always `DATPATH`. Use
`frit dat report default DIRECTORY REPORTFILE` in place of the removed `--default-dats` option.

`dat match` and `dat report` compare a patched ROM using only its patched data. Use `--no-autopatch` to match the
stored data when a sidecar patch would otherwise be applied.

`dat match` and `dat report` match a file by its SHA256, SHA1, MD5, and CRC32. Use `--match-hashes` to select other
hashes: `crc32`, `md5`, `sha1`, `sha256`, `sha512`, `sha3_224`, `sha3_256`, `sha3_384`, `sha3_512`, `blake2b`,
`blake2b_256`, `blake2s`, `blake3`, `xxh3_64`, or `xxh3_128`. It takes a comma-separated list with the same syntax as
the `--hashes` option of [`rom info`](#rom-hashes), but always starts from the four default hashes:

```sh
frit dat match --match-hashes crc32 /path/to/dats game.sfc
frit dat report --match-hashes +blake3,-md5 /path/to/dats /path/to/roms
```

A file matches if every selected hash that the DAT records for it is equal, and the DAT records at least one of them.
The size must also be equal if the DAT records it. If a DAT records none of the selected hashes, no file in it can match
by hash, and the command warns about the DAT. Databases that only record identifiers,
such as `retroachievements`, are not named. The option does not affect matches by identifiers, serial numbers, or names.

`blake3`, `xxh3_64`, and `xxh3_128` need [optional packages](#rom-hashes). `dat match` reports a match as `weak` if only
`crc32`, `xxh3_64`, and `xxh3_128` matched, since these are not cryptographic hashes.

The companion files loaded with a disc in separate files are compared as well: the `.sub` file of a CloneCD image, and
the `.sbi` file and CD-TEXT files of a BIN/CUE image. An entry that lists such a file is only matched completely if the
file matches too. A track that FRIT decodes from another format, such as a CBN image named by a CUE sheet, gives at most a
`DERIVED` match.

A sheet, such as a CUE sheet, cannot always be checked. A disc image such as a CHD does not contain the original, and some
DATs list a sheet without a size and hashes, for example with a size of `-` and hashes made of `x`. Such a file does not
make a match `PARTIAL` if the ROM is an image, or has a sheet of its own with the same extension, but the match is at most
`DERIVED`. `dat match` lists these files as `unverified`, and files that the ROM does not have, or has with
other data, as `missing`.

A DAT `disk` item matches the overall SHA-1 recorded in the header of a stored CHD. A complete entry matched this
way is reported as `DERIVED`. FRIT reads only the header for this match, so a damaged CHD can still match.
Use `frit rom verify` to check the data of a CHD FRIT can decode. Disk items cannot match if `--match-hashes` leaves out
`sha1`.

Each DAT entry that a ROM matches at least as strongly as `--min-match` is listed once for each such ROM. A ROM that
matches several entries is only listed with the entries it matches most strongly. `--min-match` takes a `dat match`
[match strength](#match-strengths), ignoring case, and defaults to `DERIVED_IDENTIFIER`. It also accepts
`MISSING`, which lists ROMs matched with any strength and, in addition, every DAT entry that no listed ROM matched, with
the status `MISSING` and an empty path.

`--report-format` selects `csv` (the default), `yaml`, or `json`, written as for `rom report`, with one row or object per
listed entry and ROM. Rows are sorted by DAT name, entry name, and path:

| Column | Contents |
| --- | --- |
| `dat` | Name of the DAT the entry is in. |
| `game` | Name of the entry in the DAT. |
| `status` | Strength of the match, such as `EXACT`, or `MISSING`. |
| `path` | Path of the ROM relative to `DIRECTORY` (`.` if `DIRECTORY` is itself a ROM), or empty for missing entries. |
| `bios`, `retail`, `unlicensed`, `debug`, `demo`, `beta`, `sample`, `prototype`, `program`, `aftermarket`, `homebrew`, `bad` | Whether the entry is of that kind of release, determined as igir does for the same columns of its reports. |
| `stored_size`, `full_size`, `padding_byte` | For a [trimmed ROM](#trimmed-roms), its size, the size of the full dump, and the value of the byte that pads it. Empty for others. |

The kinds of release are determined from the naming conventions of No-Intro, Redump, and the GoodTools, the `isbios`
attribute, and the categories and manufacturer recorded for the entry. A retail release is one that is none of the kinds
from `debug` through `bad`, nor an alpha, bootleg, cracked, fixed, missing (`[MIA]`), overdumped, pending, pirated,
translated, hacked, or trained release, nor an enhancement chip or copier fix; BIOSes and unlicensed releases may be
retail releases.

The report is written to `REPORTFILE`, or to `frit-dat-report.csv`, `.yaml`, or `.json` in the current directory when it
is omitted, and must not already exist. The command then prints the number of ROMs listed (`matched`), the number of
files left out because they did not match a ROM format or a DAT entry well enough (`ignored`), the number of ROMs left
out because they only matched entries rejected by the [ROM filtering options](#filter-dat-entries) (`filtered`), the
number of entries those options rejected (`filtered_entries`), the number of entries listed as missing (`missing`), and
the number of files that could not be processed (`errors`), which are reported on stderr and left out of the report.
DATs that cannot be loaded are reported on stderr and skipped. The DATs are loaded through the [DAT cache](#dat-cache),
and the files under `DIRECTORY` are processed in parallel by
[`concurrency.workers`](../CONFIG.md#concurrency) worker processes, each of which loads the DATs from the cache, or
parses them itself when [`cache.dat.disk-entries`](../CONFIG.md#cache) is `0`. The command accepts
`--autopatch/--no-autopatch`, the ROM, patch, container, and DAT format exclusion options, and `--dat-format` as
`dat match` does.

### Trimmed ROMs

A ROM can have been *trimmed*, which removes the padding at the end of the dump. If a DAT does not have the data of a
Game Boy Advance, Nintendo DS, DSi, or 3DS (CCI or ZCCI) cartridge dump, FRIT adds the padding back in memory and looks the
result up. It tries the bytes `00` and `FF`, and the cartridge size given by the header, or each known cartridge size for
the Game Boy Advance, whose header gives none. Such a match is `DERIVED`. `dat match`
gives the size of the data that is present as `stored_size`, that of the full dump as `full_size`, and the value of the
byte that pads it as `padding_byte`. `dat report` has columns with these names.
A trimmed ROM can only be found if the DAT records the size and a selected hash other than `crc32`, `xxh3_64`, and
`xxh3_128` for the full dump. Without a DAT, FRIT cannot tell that a ROM was trimmed, unless it has a footer. Patched
ROMs are not checked for this.

[Rom Weaver](https://github.com/rom-weaver/rom-weaver) can add a footer to the ROMs it trims, which states the removed size
and byte. Its browser version always does, and the command line version with `--revert-marker`. Files with this footer
have formats of their own, whose IDs end with `-rom-weaver-trimmed`, or `-rwt` for short, such as `gba-rwt`. For them,

- `rom info` shows the footer as `full_size`, `padding_byte`, `bytes_removed`, and `footer_size`, without a DAT;
- `rom convert` restores the full dump, by converting to the format without a footer, and trims a full dump, by
  converting to the format with one. It fails if there is no padding to remove, or if this is not a single repeated byte;
- only the size and byte in the footer are tried when the ROM is compared with a DAT.

The footer shows that Rom Weaver trimmed the file, but not that the ROM is a good dump, or that all removed bytes were
the same. Only a match with a DAT does.

These trimmed ROMs do not match, as more than one repeated byte was removed, or the file is no longer a valid image:

- DSi games, and DS games with DSi features, that were trimmed with the original `ndstrim`. It cuts off the DSi data.
  `ndstrim-rs` does not.
- Some dumps trimmed with RetroMultiTools: those that ended in both `00` and `FF` bytes, and 3DS images whose data itself
  ends in such bytes.

### Match strengths

`dat match` and `dat report` tell how strongly a ROM matches a DAT entry, from weakest to strongest:

| Strength | What matched |
| --- | --- |
| `NAME` | Only the name of the ROM file. |
| `DERIVED_IDENTIFIER` | Only the [derived libretro ID](#derived-libretro-id), which the data of the ROM would have in another format. |
| `IDENTIFIER` | Only a serial number, RetroAchievements hash, or libretro ID of the ROM. |
| `PARTIAL` | The data of some of the files of the entry. |
| `DERIVED` | The data of all files of the entry, but not all of them as they are stored. |
| `EXACT` | The data of all files of the entry as they are stored. |

RetroArch does not recognize a ROM that is only a `DERIVED_IDENTIFIER` match unless it is converted to another format.
Use `--min-match IDENTIFIER` to leave these matches out.

FRIT looks for only one of the two libretro IDs if any of the DATs has it. This is `libretro_crc` for most formats. For
compressed disc images that RetroArch does not know, such as ISZ and GCZ, and for GameCube and Wii images without the
`.iso` extension, such as `.gcm`, it is `libretro_derived_id`, so that FRIT does not have to read the whole file for a
CRC32 that is hardly ever listed. If a DAT lists both IDs of such an image, use `--min-match IDENTIFIER` to find the
entry with its CRC32.

### Headered ROMs

`dat match`, `dat report`, `dat fixdat`, `manage`, `lr lookup`, and `lr report` accept
`--match-headered/--no-match-headered`. By default, FRIT tries the headerless data only if the ROM has no data match of
`PARTIAL` or stronger across the databases being searched. An intact match still suppresses this fallback if a filter
excludes its entry. Use `--no-match-headered` to turn off the header fallback. Trim detection and patching still apply.

## Filter DAT entries

`dat match`, `dat report`, `dat convert`, `dat fixdat`, `lr lookup`, and `lr report` accept the
[ROM filtering options of igir](https://igir.io/roms/filtering/), which select the DAT entries that ROMs are matched
against, listed as missing, or written. `ra lookup` and `ra report` accept only `--filter-regex` and
`--filter-regex-exclude`, which select RetroAchievements games by title, since their titles do not follow the naming
conventions the other options rely on. An entry is used only if every option given accepts it:

```sh
frit dat report --filter-region USA,EUR --no-bios --no-beta /path/to/dats /path/to/roms
frit dat match -L en -X '/\(proto\)/i' /path/to/dats game.nes
frit dat convert --only-retail --filter-regex-exclude patterns.txt nointro.dat logiqx retail.xml
frit ra lookup --filter-regex-exclude '\[Subset' game.nes
```

| Option | Entries used |
| --- | --- |
| `-x`, `--filter-regex PATTERN\|FILE` | Those whose names match at least one of the regular expressions. |
| `-X`, `--filter-regex-exclude PATTERN\|FILE` | Those whose names match none of the regular expressions. |
| `-L`, `--filter-language CODES` | Those for at least one of the comma-separated two-letter language codes, such as `EN,FR`. |
| `-R`, `--filter-region CODES` | Those for at least one of the comma-separated region codes, such as `USA,EUR`. |
| `--filter-category-regex PATTERN\|FILE` | Those with a category matching at least one of the regular expressions. |
| `--only-retail` | Retail releases, as described for the `retail` column of `dat report`. |
| `--no-KIND` | Those that are not of the kind. |
| `--only-KIND` | Only those of the kind. |

`KIND` is one of `bios`, `device`, `unlicensed`, `debug`, `demo`, `beta`, `sample`, `prototype`, `program`,
`aftermarket`, `homebrew`, `unverified`, or `bad`. The kinds are determined as for the columns of `dat report`. `device`
entries are MAME devices, with the `isdevice` attribute set, and `unverified` entries are those not marked as verified
dumps with `[!]`. `--no-KIND` and `--only-KIND` cannot both be given for the same kind. As in igir, `--only-retail`
does not leave out unverified dumps. `lr lookup` and `lr report` do not accept `--filter-category-regex`, `--no-device`,
or `--only-device`, as libretro databases do not record categories or devices.

The regular expression options may be given more than once. Each value is either a regular expression or the path of a
file holding one regular expression on each line, with empty lines ignored. Regular expressions use
[Python syntax](https://docs.python.org/3/library/re.html), not the JavaScript syntax igir uses, and may be written as
`/PATTERN/FLAGS`, where `FLAGS` are any of the Python flags `i`, `m`, `s`, and `x`, and the JavaScript flags `g` and `u`,
which have no effect. They are case-sensitive unless the `i` flag is given, and match anywhere in the name or category.

The language and region options may also be given more than once. Their codes are compared without regard to case, and
are those igir supports, and `SCA` for Scandinavia; an unknown code is an error that lists them. The regions of an entry
are found from the first group of region names in its name, such as `(USA, Europe)`, or else from the first region tag
in its name, such as `(U)`, or else from the `release` elements of the entry. Its languages are found from the first group of
two-letter language codes in its name, such as `(En,Fr)`, or else from the first group of three-letter codes, such as
`(Fre)`, or else from the `release` elements of the entry, or else from the main languages of its regions.
If the `release` elements name a language, even one that is empty or not supported, those of the regions are not used.

This is how igir finds them as well, except for these cases:

- Regions that FRIT does not know are ignored if the group also has some that it knows, so an entry with
  `(USA, Poland)` is for `USA`. Groups in which every name is known are used first. An entry that only has unknown
  regions, such as `(Poland)`, has none, and no value of `--filter-region` selects it. igir ignores the whole group in
  both cases.
- `(Scandinavia)` is found with `SCA`. igir has no code for it. It has no main language.
- `UK` in a group stands for the United Kingdom, as in `(UK, Australia)`.

`dat match`, `lr lookup`, and `ra lookup` list only the matches of entries that pass the filters, and report the number
of the other matches as `filtered`. The report commands leave out the matches of the other entries, and count the ROMs
that only matched such entries as `filtered`; `lr report` and `ra report` still list them as unmatched. `dat convert`
reports the number of entries left out as `filtered`. When it leaves out an entry whose clones it writes, the first clone
written becomes the parent of the others, and the `merge` attributes of their files, which named files of the entry left
out, are removed, which is reported and logged as a loss.

## Convert Neo Geo cartridges

```sh
frit rom convert mslug.zip neosd mslug.neo
frit rom convert mslug.neo arcade output/mslug.zip
```

Use a fresh destination for each conversion. Arcade input can also be an extracted set directory. The arcade output is
a ZIP containing game chips. Use the emulator's set name for the ZIP and provide its Neo Geo BIOS separately.
For a set with unrecognizable filenames, pass `--input-format arcade`.
FRIT verifies recognized layouts by chip size and hash,
restores their chip labels and boundaries, and handles interleaved sprite lanes and cataloged program bank swaps.
See the [layout DAT option](../CONFIG.md#neo-geo-layout-catalog)
to supply another catalog.

For an unknown NeoSD image, filenames use its lowercase hexadecimal NGH number (at least three digits) and socket, such
as `001-p1.p1`. Nonempty P, S, M, V1 and V2 regions get sockets P1, S1, M1, V11 and V21. Even and odd sprite bytes
go to C1 and C2. Unknown arcade inputs need numbered socket labels. FRIT orders them numerically, assigns V2x sockets
to the second sample region, and interleaves each C pair. Generic layouts do not implement board-specific encryption
or guarantee emulator compatibility. Arcade sets do not store NeoSD menu metadata. FRIT rebuilds the header on import.

## Output and configuration

Output files appear at their final paths only once complete. Commands preserve existing files.
On filesystems without hard links, FRIT uses an exclusive rename when available.
If the filesystem supports neither operation, FRIT checks that the destination is free and then renames the completed
file. Another program that creates the destination between those steps can have its file replaced.
When a command copies several files, a failure can leave earlier
completed files and directories in place.

Global options precede the command group, for example `frit --output-format json rom info game.nes`.
`--output-format` accepts `human` (default), `yaml`, `json`, `json-terse`, and `shell`.
Human output displays structured data as trees and single values such as hashes as plain text.
It displays sizes with one decimal digit, choosing the largest IEC unit whose value is at least one by default.
For example, `frit --units MB rom info game.nes` reports sizes in megabytes. See the [unit settings](../CONFIG.md#cli-options)
for all choices. Header values retain their recorded values, and structured output reports byte counts as integers.
It may include status messages and progress bars, which fill the width of the terminal, on a terminal connected to
stderr, where both are shown. Each progress bar ends with the time elapsed and the estimated time remaining, which
is shown as `-:--:--` until it can be estimated and is left blank when the total is unknown.
Every command that may show a progress bar accepts `--progress` and `--no-progress` after the command name.
`--progress` shows its progress bars even when their stream is not a terminal, for example when stderr is redirected to
a log file, but without color. `--no-progress` never shows them. Neither changes when status messages are shown, and
other output formats never show progress bars. For example, `frit patch apply --no-progress game.nes fix.ips out.nes`.

When status messages could be shown, human output also reports the status of the command to the terminal on stderr
with [OSC 7501](https://control-codes.page/proposals/osc-7501/) program status reports. Terminals that support them can
show that `frit` is working, with the overall progress of its progress bars, waiting for an answer to a prompt,
finished, failed, or interrupted, for example in a tab title or a notification. Terminals that do not support them
ignore them. Help, `version`, `rom fs cat`, `container cat`, commands given `--quiet`, and `frit mcp` send no
reports.

Inside tmux or GNU screen, the reports are wrapped so that they reach the terminal that the multiplexer runs in. tmux
only passes them on when its `allow-passthrough` option is enabled, for example with `set -g allow-passthrough on` in
`~/.tmux.conf`, and drops them otherwise.

Human output may change across versions, so scripts should select another format.
YAML includes document markers, JSON is indented, and JSON-terse is compact. Mapping key order is not guaranteed.
These three output modes use syntax highlighting when stdout is connected to a color terminal.
Redirected or piped output is plain text, as is terminal output when `NO_COLOR` is set to a nonempty value.
Shell output prints a single string or each item in a list of strings on its own line, without quotes.
Embedded carriage returns and line feeds in these strings appear as `\r` and `\n`.
For structured results, it prints a JavaScript-style path and a JSON value on each line.
For example, a title could appear as `matches[0].title: "Example"`, and a key containing a dot could appear as
`headers["title.en"]: "Example"`. Empty objects and arrays produce no lines.
Shell output is plain text on terminals and when redirected.

Filesystem `cat` always emits raw bytes; configuration dump commands always emit their named format.
Commands that write files generally print nothing on success. Check the exit status; errors are reported on stderr.
`frit manage` prints a summary, and exits with status 15 if it could only do part of its work, because some files could
not be read or written or the run ended early, such as when the disk is full. See [its guide](manage.md) for what each
result means. `frit dat generate` does the same if games are missing from the DAT, as [its guide](dat-generate.md)
explains. For `frit dat fixdat`, status 15 means that files could not be read, so that they are listed as missing, or that
a missing file could not be recorded. See [its guide](dat-fixdat.md).

`--config-file FILE` (`-c FILE`) selects a configuration file; otherwise FRIT searches its user configuration folder for one.
Command-line options override configuration values. See the [configuration guide](../CONFIG.md) for how configuration
files are found and every option they accept, including the [plugins](../PLUGINS.md) to load. `--log-level` (`-l`) and
`--log-file` control logging, which includes the warnings and errors of all commands. The default log level is `WARNING`.
Messages are formatted with Rich and sent to stderr, or only written to the log file if one is configured. Missing
directories leading to the log file are created. With the level `NONE`, no messages are shown at all, so check the exit
status. Errors about how a command was invoked, such as unknown options or an invalid configuration file, are always
shown on stderr. Where this guide says that a command reports something on stderr, this applies as well.

`frit config dump yaml`, `toml`, or `json` prints the effective configuration, including applicable global overrides.
`frit config check` loads and validates the file given with `--config-file`, or else the file found in the user
configuration folder, including the [settings of the plugins](../CONFIG.md#plugins) it configures. It prints a message on
success, including when there is no configuration file. If the file is invalid, it reports the problems on stderr and
exits with status 14. Configured plugins that their module does not provide, and unknown tools in
`mcp.disabled-tools` when the MCP frontend is installed, are reported as warnings on stderr. The
configuration file is only loaded by commands that use it, so help, `frit version`, `frit config check`,
`frit config get --raw`, `frit config get --default`, `frit config set`, and `frit config setup` still work when it is
invalid.

`frit config get KEY` prints the configuration value or section at `KEY` in the selected `--output-format`. `KEY` uses
Python/JSON-style paths: dot-separated identifiers (accepting both hyphenated configuration keys such as
`cache.rom.max-size` and underscored Python field names such as `cache.rom.max_size`), quoted mapping
keys in brackets for keys containing dots (such as `plugins["frit.core.formats"].nintendo_wii.wii_common_key`), and
signed integer list indices (such as `hashes[0]` or `hashes[-1]`). By default, or with `--effective`, it reads from the
effective configuration with global command-line overrides applied. `--raw` reads only the value explicitly written in
the configuration file, and `--default` reads the built-in default value (including declared defaults of plugin
options). Configuration errors and missing keys are reported on stderr and exit with status 14.

`frit config set KEY VALUE` updates `KEY` in the file given with `--config-file`, the file found in the user
configuration folder, or a new `config.yaml` in that folder when none exists, validating the change and replacing the
file atomically without preserving comments or formatting. Values are parsed according to the option's type (accepting
JSON or YAML literals, unquoted strings for text/path options, and comma-separated or bracketed lists for list
options). Suffix a list key with `[]` (for example `frit config set 'hashes[]' blake3`) to append a single element, or
with `[+]` (for example `frit config set 'hashes[+]' 'blake3, xxh3_64'`) to extend the list with multiple elements;
when the list is not yet set in the file, extending starts from its default list (or `[]` when its default is `null`).
`frit config set --unset KEY` removes `KEY` from the file (pruning empty parent sections, or deleting the indexed item
for `KEY[INDEX]`). Warnings are printed on stderr, and invalid changes exit with status 14 without modifying the file.

Where offered, `--exclude-rom-formats`, `--exclude-patch-formats`, `--exclude-container-formats`, and
`--exclude-dat-formats` take comma-separated IDs. They default to the corresponding
[`exclude-formats`](../CONFIG.md#exclude-formats) lists; `none` clears the list. IDs and aliases are matched ignoring
case, and unknown IDs are logged as a warning and ignored. ROM exclusions filter detection rather than an explicitly
selected input format. Use each command's help to see which exclusions it accepts.

`frit config setup [PATH]` edits a configuration file interactively. Each section of the configuration is a numbered
menu of its options and subsections, with their current values, or their defaults when they are not set, and a short
description of each. Select an option by its number to see its full description and enter a new value, `-` to remove it
from the file so that its default is used, or nothing to keep it. Format plugin values, including encryption keys, are
shown and echoed as you type. The RetroAchievements API key and secret options from other plugins are shown as
`<hidden>` and entered without echo. The `plugins` menu lists the plugin modules that are loaded by default, advertised
by installed packages, or listed in the file, and `a` adds another module by name. Each module has a menu of its plugins,
and each plugin has a menu of its options. Use `e`, `d`, and `r` to enable, disable, or reset the module or plugin.
Setting an option of a disabled plugin enables it. The editor checks every change, including plugin options, and rejects
changes that add a problem. This lets you fix an invalid file one problem at a time. Changes are only
written when `s` (save) is chosen; `q` quits, asking first if there are unsaved changes. PATH defaults to the file given
with `--config-file`, then the file that would be loaded from the user configuration folder, then a new `config.yaml` in
that folder. Its extension selects the format. Saving keeps only the options set in the file, so comments and formatting
are not preserved. The file is replaced atomically, and saving asks before overwriting it if something else changed it
since it was opened.

## Run the MCP server

If `frit-frontend-mcp` is installed in the same Python environment, `frit help` lists `mcp`.
Use `frit mcp` to start the server.
Put server options after `mcp`, for example `frit mcp --transport http --port 8000`.
The server also uses the root `--config-file`, `--log-file`, and `--log-level` options. Those given after `mcp` take
precedence.
Run `frit mcp --help` or see the [MCP server guide](../mcp/README.md) for startup options. Its short options are
`-c` (`--config-file`), `-t` (`--transport`), `-h` (`--host`), `-p` (`--port`), and `-l` (`--log-level`); note that
`-h` selects the host rather than showing help, which `--help` does.

## Feature availability

Run `frit features` to see which native extensions are working, whether remote database access is installed, which
hashes `rom info --hashes` and the [`hashes` configuration option](../CONFIG.md#hashes) accept, and which options needed
by initialized plugins were supplied. The report also checks the default DAT source. Plugin entries give configured
`status` and runtime `state`. Requirements use the same `specified` or `unspecified` status strings as `frit plugins`,
alongside the `specified` boolean. An option explicitly set to `null` counts as specified. The report
includes steps for installing missing extensions and the extras of missing hashes, configuring the default DAT source,
and configuring missing options.

Native extensions that pick implementations for the features of the processor at runtime also report which ones are
in use, under `acceleration`. For example, the `dolphin` entry names the implementations of SHA-1, of SHA-1 over many
blocks at once (`sha1_many`), and of AES. `generic` means that no hardware acceleration is used for that operation;
other names, such as `aesni`, `shani`, `avx2`, `armv8-aes`, `armv8-sha1`, or `neon`, name the processor feature in
use.

## Commands

Arguments in capitals are values you supply; options are omitted here for readability.

| Command | Purpose |
| --- | --- |
| `help [COMMAND...]` | Show help for the CLI or a command. |
| `features` | Report optional feature availability and how to enable missing features. |
| `version` | Print the installed version. |
| `plugins` | List plugins, their versions, and the status of options needed for particular features. |
| `mcp` | Start the MCP server (when `frit.frontend.mcp` is installed). |
| `manage SOURCE TARGET` | Copy ROMs into an [organized collection](manage.md). |
| `rom format list` | List ROM format IDs; `--aliases` includes aliases. |
| `rom format info FORMAT_ID` | Describe a ROM format. |
| `rom format detect ROMFILE` | Detect ROM formats. |
| `rom info ROMFILE` | Dump ROM metadata. |
| `rom verify ROMFILE` | Verify ROM storage and internal structures. |
| `rom report DIRECTORY [REPORTFILE]` | Write a CSV, YAML, or JSON report of the ROMs found under a directory. |
| `rom convert INPUTFILE OUTPUTFORMAT OUTPUTFILE` | Convert a supported input to a supported output format. `OUTPUTFILE` can be a folder. |
| `rom fs ls ROMFILE PATH` | List a directory or the specified file. |
| `rom fs stat ROMFILE PATH` | Report entry metadata. |
| `rom fs cat ROMFILE PATH` | Write raw file bytes to stdout. |
| `rom fs cp ROMFILE PATH DESTINATION` | Copy files or trees without overwriting existing files. |
| `rom fs mount ROMFILE MOUNTPOINT` | Mount the ROM's filesystems read-only until unmounted. |
| `patch format list` | List patch format IDs; `--aliases` includes aliases. |
| `patch format info FORMAT_ID` | Describe a patch format, whether it can be read and created, and its generation flags. |
| `patch format detect PATCHFILE` | Detect patch formats. |
| `patch info PATCHFILE` | Dump patch metadata. |
| `patch check INPUTFILE PATCHFILE` | Verify the input using information embedded in the patch. |
| `patch apply INPUTFILE PATCHFILE OUTPUTFILE` | Apply a patch to a new output file. |
| `patch create FORMAT INPUTFILE OUTPUTFILE PATCHFILE` | Compare original and modified files and create a new patch. `PATCHFILE` can be a folder. |
| `patch convert FORMAT INPUTFILE PATCHFILE OUTPUTFILE` | Convert a patch for the given input into a new patch file. `OUTPUTFILE` can be a folder. |
| `patch auto list INPUTFILE` | List discovered patches in application order. |
| `patch auto apply INPUTFILE OUTPUTFILE` | Apply discovered patches to a new output; fail if none can be applied. |
| `container create FORMAT INPUT OUTPUT` | Create a container from a file or directory. |
| `container ls CONTAINER[/MEMBER]` | List directory entries or a single file. |
| `container stat CONTAINER[/MEMBER]` | Report an entry's type and uncompressed size. |
| `container cat CONTAINER[/MEMBER]` | Write raw file bytes to stdout. |
| `container cp CONTAINER[/MEMBER] DESTINATION` | Copy files or trees without overwriting existing files. |
| `container mount CONTAINERFILE MOUNTPOINT` | Mount a container read-only until unmounted. |
| `container convert INPUTFILE OUTPUTFORMAT OUTPUTFILE` | Convert a container to another format. `OUTPUTFILE` can be a folder. |
| `container format list` | List container format IDs; `--aliases` includes aliases. |
| `container format info FORMAT_ID` | Describe a container format. |
| `container format detect CONTAINERFILE` | Detect container formats. |
| `container info CONTAINERFILE` | Dump container metadata. |
| `container verify CONTAINERFILE` | Verify a container and its payloads. |
| `dat format list` | List DAT format IDs; `--aliases` includes aliases. |
| `dat format info FORMAT_ID` | Describe a DAT format. |
| `dat format detect DATFILE` | Detect DAT formats. |
| `dat info DATFILE` | Dump DAT metadata. |
| `dat convert SOURCE OUTPUTFORMAT OUTPUT` | Convert a DAT file, or a managed database with `--db`, to a Logiqx XML, ClrMamePro, or FDAT file. |
| `dat generate SOURCE [OUTPUT]` | Write a [DAT that lists the ROMs](dat-generate.md) in a directory or archive. |
| `dat fixdat SOURCE OUTPUT` | Write [DATs that list only the files that a collection lacks](dat-fixdat.md), one for each DAT that it is compared with. |
| `dat cache [DATPATH]` | Pre-populate the DAT cache with a DAT file or directory of DAT files. |
| `dat match [DATPATH] ROMFILE` | Match a ROM against DAT files, configured DATs, or managed databases, optionally [filtering the entries](#filter-dat-entries). When several entries match the ROM, the order of the matches is not guaranteed. |
| `dat report [DATPATH] DIRECTORY [REPORTFILE]` | Write a CSV, YAML, or JSON report of the ROMs found under a directory that match DAT files, configured DATs, or managed databases. |
| `config check` | Load and validate the configuration file, including its plugin settings. |
| `config dump yaml` / `toml` / `json` | Print effective configuration in the named format. |
| `config get [--effective\|--raw\|--default] KEY` | Print a configuration value or section selected by a Python/JSON-style key path. |
| `config set [--unset] KEY [VALUE]` | Set, append (`KEY[]`), extend (`KEY[+]`), or unset a configuration value in the configuration file. |
| `config setup [PATH]` | Edit a configuration file interactively with menus. |
| `cache stat` | Report the number of entries and the size of the DAT cache (`dat`) and the ROM cache (`rom`). |
| `cache prune [--check]` | Remove outdated and excess cache entries, compact the ROM cache, and report entries removed and space freed. |
| `hash ALGORITHM FILE` | Print a lowercase hexadecimal digest of the file bytes. |
| `ra hash ROMFILE` | Print the RetroAchievements hash. |
| `ra lookup ROMFILE` | Look up a ROM in RetroAchievements data. |
| `ra report DIRECTORY [REPORTFILE]` | Report RetroAchievements matches for ROMs under a directory. |
| `lr crc ROMFILE` | Print the libretro ID, or the derived one with `--derived`. |
| `lr lookup ROMFILE` | Match a ROM against the local libretro database. |
| `lr report DIRECTORY [REPORTFILE]` | Report libretro database matches for the ROMs under a directory. |
| `db list` | List the databases that FRIT manages and the state of their local copies. |
| `db status DB_IDS...` | Report the state of a database, including where its files are kept and how much space they use. |
| `db update DB_IDS...` | Fetch a database and parse it for matching. |
| `db clean DB_IDS...` | Remove downloaded DATs, and remove parsed data too with `--parsed`. |
| `db export DB_IDS... DEST` | Copy the files of a database to a directory, or to an archive with `--archive FORMAT`. |

Detection commands accept repeatable `--format FORMAT_ID`, `--all` to show all detection statuses,
`--ignore-extensions`, and `--quiet` to use only the exit status. Detection failure is nonzero.
Unlike loading commands, detection commands do not select a format interactively. Patch formats that can be detected
but not read are reported by `patch format detect`, but other patch commands reject patches in them.
`ra hash` and `lr crc` print raw strings in human mode and strings in structured modes.

### Verification

Use `frit container verify archive.zip` to check the container structure, read archive members or decompress file data,
and check the integrity values supported by the format reader. It accepts the same format selection and exclusion
options as `container info`.

Use `frit rom verify game.zip` to check the containers that store a ROM and verify the checks supported by the ROM
format, such as header checksums. ROM checks use the patched data when softpatching is enabled. Container checks use
the original stored data. The command accepts the format, exclusion, and softpatch options of `rom info`.

Both commands report each check and its result. A null result means the check could not be performed or did not
apply to the input. If a check fails, the command exits with a nonzero status. For human output, progress is
shown on stderr in a terminal. Use `--progress` to force it or `--no-progress` to hide it.

### File hashes

Run `frit hash sha256 game.zip` to hash the bytes of a file as stored on disk. The command writes the lowercase
hexadecimal digest and a newline to stdout in every output mode. Run `frit hash --help` to see the algorithms available
in your installation. Use `frit ra hash` and `frit lr crc` for the corresponding ROM identifiers.

### Unrecognized files

By default, `rom info` uses the `unknown-raw` format for an unrecognized file. It reports `Unrecognized file`
and exits successfully. This includes empty files
and archives containing exactly one file. Scripts that use the exit status to check for a recognized ROM should pass
`--no-raw-fallback`. The `dat match`, `dat report`, and `dat fixdat` commands also accept
`--raw-fallback/--no-raw-fallback`.
When omitted, the option follows the [raw-fallback setting](../CONFIG.md#raw-fallback).

With the fallback enabled, `dat report` also uses `unknown-raw` for a file that matches other formats but cannot be
loaded in any of them, such as a corrupt ROM, so the file can still match a DAT by its stored data. `rom info` and
`dat match` fail for such a file unless `--format unknown-raw` is given.

### ROM hashes

Use `rom info --skip-hashes ROMFILE` to skip computing hashes. The output contains an empty `hashes` mapping,
including for any arcade set members. By default, `rom info` computes and reports hashes.

Use `rom info --hashes LIST ROMFILE` to choose the hashes to compute. `LIST` is a comma-separated list of hash names,
which are matched ignoring case. The names of the standard digests are `crc32`, `md5`, `sha1`, `sha224`, `sha256`,
`sha384`, `sha512`, `sha3_224`, `sha3_256`, `sha3_384`, `sha3_512`, `blake2b`, `blake2b_256`, `blake2s`, `blake3`, `shake_128`,
`shake_256`, `xxh3_64`, and `xxh3_128`, and those of the identifiers are `ra_hash` (the RetroAchievements hash),
`lr_crc` (the libretro ID), and `libretro_derived_id` (the
[derived libretro ID](#derived-libretro-id)). `shake_128` and `shake_256` digests are 256 and 512 bits long. `blake3` needs the
`frit-core[blake3]` extra, and `xxh3_64` and `xxh3_128` need the `frit-core[xxhash]` extra; selecting one of them
without its extra installed is an error. `frit features` lists the names that can be used, and explains how to install
the extras that are missing. The selection
applies to the top-level and `components` hashes, but not to `container` checksums, which are always reported.
Standard digests that are not selected are left out, while `retroachievements_hash`, `libretro_crc`, and
`libretro_derived_id` are reported as `Skipped` when they are not selected:

```sh
frit rom info --hashes crc32,sha1 game.nes
```

The items of `LIST` are applied in order. A name prefixed with `+` adds that hash to the current selection, and a name
prefixed with `-` removes it. The selection starts out as the hashes selected by the
[`hashes` configuration option](../CONFIG.md#hashes), or empty if the first item is a name without a prefix. The item
`default` replaces the selection with the default hashes, `crc32`, `md5`, `sha1`, `sha256`, `ra_hash`, `lr_crc`, and
`libretro_derived_id`, even if the configuration selects others, and the item `all` replaces it with every available hash:

```sh
frit rom info --hashes -sha256,-ra_hash game.nes
frit rom info --hashes default,-lr_crc,+sha3_256 game.nes
frit rom info --hashes all game.nes
```

`--skip-hashes` takes precedence over `--hashes`.

#### Derived libretro ID

`libretro_crc` is the libretro ID that RetroArch's database scanner records for the file as it is. RetroArch goes by the
extension of the file, so for a format it does not know, such as an ISZ or GCZ disc image, this is only the CRC32 of the
file, which its databases do not list. `libretro_derived_id` is the ID it would record if the same data were stored in a
format it knows, such as the serial number of the disc. If the two differ, converting the ROM can make RetroArch
recognize it.

For most formats, both are the same. The human output format then leaves `libretro_derived_id` out, unless you select it
by name or with `all`. The other output formats always include it:

```sh
frit rom info game.gcz
frit rom info --hashes lr_crc,libretro_derived_id game.nes
```

The top-level CRC32, MD5, SHA1, and SHA256 cover the whole ROM file as loaded, including any applied softpatches,
or a reconstructable optical disc image. They are omitted for other multi-file ROMs and for disc images with missing
sectors. Optical disc hashes use the decoded tracks in disc order, including stored pregaps.
The `components` mapping lists the hashes of
headerless data under `raw`, optical tracks under names such as `track01` and companion files by filename,
and arcade chips and other multi-file ROM components by filename. The `container` mapping reports any
supported storage checksums with their algorithm, recorded value, and verification result.

For human output on a terminal, `patch apply` shows a progress bar on stderr with the bytes written to the output.
The total is shown when the size of the patched file can be determined before applying the patch, and as `?` otherwise.
`patch create` shows a progress bar on stderr with how far into `OUTPUTFILE` the patch data generated so far
reaches, out of the size of `OUTPUTFILE`. `patch convert` shows the same bar, measured against the file the source
patch produces. When the source patch's format must be applied in full before its patched data can be read, as for
UPS and BPS, `patch convert` first shows the same bar as `patch apply` while applying it.

Patch apply, create, convert, and auto apply require their destination file not to exist. Patch create and convert
support repeatable `--flag NAME[=VALUE]` generation options. Choosing the `xdelta3` alias of the VCDIFF format as the
output format sets its `xdelta3` flag unless that flag is given explicitly. `patch convert` also accepts
`--source-format FORMAT` to assume the format of the source patch and `--exclude-patch-formats` to exclude formats
from its detection. For BPS, `--flag prune-candidates` enables optional
match pruning and preserves the generated patch bytes. Use `frit patch format info FORMAT` to list the available flags.

ROM conversion availability depends on the input and output format pair. Use `frit rom format info OUTPUTFORMAT`
to list its supported inputs.

If the output of `rom convert` is an existing directory, the result is written inside it. It is named after the input, with
the [preferred extension](../CONFIG.md#preferred-extensions) of the output format instead of its own. For example,
`frit rom convert game.v64 nintendo-64-native converted` writes `converted/game.z64`. Any other output path is used exactly as
given, even if it has no extension. `patch create` works in the same way, and names the patch after the original file,
`INPUTFILE`, as automatic softpatching expects. `patch convert` names the new patch after the source patch. If the input is
in an archive, characters in its name that are not safe on every platform are replaced.

For example, `frit rom convert game.chd sega-saturn-cue game.cue` writes a CUE sheet and one sibling BIN per track.
For single-track discs the BIN uses the sheet’s basename. Multi-track discs use names such as `game (Track 01).bin`.
Each output path must be available. ISO conversion requires a single data track whose user data the target can hold.
CUE/BIN supports mixed-mode discs, stored pregaps, and Mode 2 Form 2 sectors. The 3DO ISO target writes raw Mode 1 sectors.
Dreamcast GD-ROM images in BIN/CUE or CHD format can be converted with `frit rom convert game.chd sega-dreamcast-gdi game.gdi`.
The GDI sheet records absolute track LBAs and references one sibling file per track.
Mode 1 data tracks use BIN files and audio tracks use RAW files.
A stored pregap is included at the start of its track file and the sheet records its length as a byte offset. If tracks
share a file, only the pregap of the first one is included.
GameCube and Wii ISO targets write the decoded disc image. Wii NFS output marks its partitions as decrypted.
Multi-disc PlayStation PBP images cannot be written to a single CUE sheet or ISO.

`--flag NAME[=VALUE]`, which may also be spelled `--flags`, sets an option of the output format, and can be repeated.
`frit rom format info FORMAT` lists the options as `conversion_options`, and the
[configuration](../CONFIG.md#conversion-options) describes them and can change their defaults. Lists are separated by
commas, and `NAME=` gives an empty list:

```sh
# Compress with Zstandard and FLAC only.
frit rom convert game.cue sega-saturn-chd game.chd --flag codecs=cdzs,cdfl
# Write a CUE sheet with a single BIN file and the line endings of Windows.
frit rom convert game.chd sega-saturn-cue game.cue --flag bin-layout=rom --flag line-ending=crlf
```

See the [filesystem guide](rom-fs.md) for virtual paths, extraction examples, metadata, copy behavior, and mounting.

## Plugin status

Run `frit plugins` to list built-in modules, modules advertised by installed distributions, and modules named in the
configuration. Each module shows the version shared by its plugins. Enabled and disabled status reflect the effective
[plugin configuration](../CONFIG.md#plugins). If FRIT cannot inspect a module, its entry includes the error.

For each option a plugin declares as necessary for a feature, the report describes the feature and shows whether the
option was specified. An explicit value, including `null`, is marked `specified`. Use
`frit --output-format json plugins` to read the report in a script.

## Container commands

Use `frit container format list --aliases` to list format IDs and aliases. The `create` and `convert` commands
accept repeatable `--flags NAME[=VALUE]` options, which may also be spelled `--flag`, as in `db export`. Run
`frit container format info FORMAT` for the target format's
creation flags.

`frit container create zip assets assets.zip --flags type=zip` archives the files under `assets` using paths relative
to that directory. Directory inputs require an archive format. If the output is an existing directory, the container
is named after the input with the [preferred extension](../CONFIG.md#preferred-extensions) of the format appended.
For human output on a terminal, `container create` and `container convert` show a progress bar on stderr with the
uncompressed bytes added to the container out of the total uncompressed size of the input files. When converting a
container whose uncompressed sizes can only be found by decompressing its files, the total is shown as `?` until they
have been measured.

`frit container convert game.zip gzip game.bin.gz` writes the contents of a single-file archive as a compressed file.
Conversion to a compressed-file format requires exactly one file in the source archive. Use `--input-format`
(or `--source-format`) to specify the source container format.

If the output of `container convert` is an existing directory, the container is written inside it, with the
[preferred extension](../CONFIG.md#preferred-extensions) of the output format. It is named after the source without its
extension, such as `game.7z` for `game.zip`. If an archive is converted to a compressed file, it is named after the file in the
archive instead, such as `game.bin.gz`.

`frit container create 7z assets assets.7z` creates a 7-Zip archive when `frit-core[7z]` is installed.

Use `CONTAINER/MEMBER` or `CONTAINER#MEMBER` to select an entry. Give the container alone to select its root.
The two-argument spelling `CONTAINER MEMBER` also works, with `/` or `.` for the container root.
Member paths use POSIX separators. Archives expose their files and
directories, and a compressed file exposes one file named after the input with the compression extension removed.

- `frit container ls assets.zip/sprites` lists the immediate entries in `sprites`.
- `frit container stat assets.zip/sprites/player.png` reports the file's uncompressed size in bytes.
- `frit container cat game.bin.gz/game.bin` writes the decompressed bytes to stdout.
- `frit container cp assets.zip images` copies the root's contents into `images`. The older form
  `frit container cp CONTAINER MEMBER DESTINATION` is also accepted. Missing parent directories of `DESTINATION` are
  created.
- `frit container cp assets.zip/sprites images` copies the directory. If `images` already exists as a directory,
  the copy goes into `images/sprites`. A single file can be copied to a filename or an existing directory.
- For human output on a terminal, `container cp` shows a progress bar on stderr with the uncompressed bytes copied
  out of the total uncompressed size of the files being copied. When the uncompressed sizes can only be found by
  decompressing the files, the total is shown as `?` until they have been measured.
- `frit container mount assets.zip mnt` mounts the container read-only. On UNIX-like systems, install the
  `mount` extra and use an existing directory. On Windows, use Dokany 2.x and a drive letter or an empty
  NTFS directory.

Use `--format` to specify the container format or `--exclude-container-formats` to control autodetection.
The copy leaves existing output files intact.

## DAT cache

With human output and stderr attached to a terminal, `dat info`, `dat match`, and `dat report` show a progress bar
counting DATs processed during loading. `dat cache` shows how many input files it has checked, counting each archive
as one input file. `dat match --quiet` suppresses the progress bar.

`dat cache` and `dat match` use the configured [`dats`](../CONFIG.md#dats) path when `DATPATH` is omitted or is `default`.
`dat cache db:ID` and `dat cache db:all` succeed and report zero additions. An unknown database ID is an error. Both commands scan
directories recursively unless `--no-recursive` is given, and with `--strict` fail if a DAT file they find cannot be
loaded instead of skipping it. `dat cache` also accepts `--format` to check only the given DAT formats,
`--exclude-dat-formats` and `--exclude-container-formats` to leave formats out of autodetection, and `--force` to parse
and store DAT files again even when their cache entries are up to date.

DAT files loaded from the filesystem by `dat info`, `dat match`, `dat report`, and `dat cache` are stored in a disk
cache in the `dat-v1` subdirectory of `cache.path`, in the `frit-dat-cache-v1` format. Later commands load them from the
cache, which is much faster than parsing the original files. DATs inside archives are cached by their path within the
archive. A cached DAT is only used while the file it was loaded from (or the archive holding it) still has the
modification time the filesystem reported when the entry was written; an outdated entry, or one missing its header or
match index, is removed and the DAT is parsed again. DATs that read other files, such as BizHawk game databases that
include other files, are also parsed again when one of those files changes, or when a file they looked for but did not
find is created. Changes that leave the modification time unchanged are not
detected: rewriting a DAT within the timestamp granularity of its filesystem (2 seconds on FAT, or a kernel clock tick
on systems that set timestamps at that granularity), or restoring its previous modification time afterwards, such as
with copying tools that preserve timestamps. Change the modification time of such a DAT, such as with `touch`, to make
frit parse it again. The cache index, the SQLite database `index.sqlite3`, records for each entry the path and format of
the DAT, its modification time, the state of any other files it was read from, and whether it was used lately.

Before a new DAT is cached, space is freed: entries for DAT files that no longer exist are removed first, then entries
that are missing any of their files. If there would still be more than
[`cache.dat.disk-entries`](../CONFIG.md#cache) DATs, entries that were not used lately are removed until 95% of that
number is left. FRIT goes through the entries in turn for this: it removes those that were not used since the last time
it came to them, and gives the others another turn. DATs that `dat cache` stores do not count as used until another
command loads them. `dat cache` checks for missing and broken entries once before caching any DATs, and then only
removes entries that were not used lately. `cache prune` runs the same steps without making room for a new entry. The
files of an entry that is removed while another command or the MCP server is still reading it are kept until it has
finished, and are deleted by a later command that changes the cache.

Each command or MCP server process reading DATs from the cache records which entries it is using in a file in the
`readers` subdirectory of the cache, and keeps one lock file open there however many DATs it uses.

Older versions of FRIT keep their DAT cache in the `dats` subdirectory of `cache.path`. Its entries are not converted, so
each DAT is parsed once more after an update. `cache prune` deletes the old cache, and reports this as `old-directory`
under `dat`: `true` if it was deleted, `false` if an older version is using it, and `null` if there is none.

On systems other than Windows, `frit` and the MCP server also raise the limit on how many files they can have open to
the highest value the system allows when they start.

When `dat cache` is given a directory, its DAT files are checked, parsed, and cached in parallel by
[`concurrency.workers`](../CONFIG.md#concurrency) worker processes. When `dat match` or `dat report` is given a
directory, the DAT files that are not cached yet are parsed and cached in parallel by them, and all
of them are then loaded from the cache; no worker processes are used when every DAT file is already cached. A single DAT
file is always handled by the command itself.

[`cache.dat.mem-entries`](../CONFIG.md#cache) limits how many chunks of entries are kept in memory while matching.
Matching against a cached DAT only reads the chunks that can hold a match, checking chunks already in memory first.

```sh
frit --output-format json cache stat
frit cache prune
frit dat cache /path/to/dats
```

## ROM cache

These commands take the formats and hashes of ROMs from the [ROM cache](../CONFIG.md#rom-cache) if the files have not
changed, and add what is missing:

- `rom info`, which also keeps the metadata, and `rom report`;
- `dat match`, `dat report`, and `dat fixdat`;
- `lr crc`, `lr lookup`, and `lr report`;
- `ra hash`, `ra lookup`, and `ra report`;
- `manage`, for the files in the source directory. Files in the target are always read.

`rom verify` and `hash` always read the files. If several formats match a ROM equally well and one has to be chosen, the
choice is not kept, but the hashes are.

`cache stat` reports the cache as `rom`, with these keys beside `path`, `entries`, and `size`:

- `selection`, `content`, and `metadata`: the number of entries that hold the format, the hashes, and the metadata of a
  ROM. `entries` is their sum.
- `file-size`: the size of the files of the cache. It can be larger than `size`, which leaves out unused space.
- `max-size`: the limit for `size`, see [`cache.rom.max-size`](../CONFIG.md#cache).

`cache prune` removes entries of ROMs that have changed or were deleted, and then others until the size is below the
limit. Entries of a missing file are kept if its directory is missing or empty, as it may be on a drive that is not
connected. With `--check`, all of each entry is read to find damaged ones, which takes longer. Beside the totals `removed`
and `freed`, the output has both numbers for each cache under `dat` and `rom`, and under `rom` also:

- `selection`, `content`, and `metadata`: the number of entries of each kind that were removed.
- `compacted`: whether unused space was returned to the filesystem. It is `false` if something else that uses the cache
  prevented this.
- `old-database`: whether the ROM info cache of older versions of FRIT was deleted, which the ROM cache has replaced. It
  is `false` if that cache is in use, and `null` if there is none.

Arcade ROM sets can be passed as directories or archives to `rom format detect`, `rom info`, `dat match`, and
`ra lookup`. The information dump includes the four standard digests and the size for each chip file.
The libretro ID uses the CRC32 of the existing archive when its TorrentZip comment matches its central directory.
For other archives and extracted sets, FRIT rebuilds the TorrentZip using the `frit-core[zip]` extra.

## Convert DAT files

`dat convert` writes a DAT file in another format. FRIT can write Logiqx XML (`logiqx-xml`), ClrMamePro
(`clrmamepro-txt`), and FRIT FDAT (`fdat`) DAT files, from any DAT file it can read:

```sh
frit dat convert "Nintendo - Game Boy.xml" clrmamepro "Nintendo - Game Boy.dat"
frit dat convert --flags doctype=false gb.dat logiqx gb.xml
```

The output must not exist. If it is an existing directory, the DAT is written inside it, named after the DAT with the
preferred extension of the output format. The source format is detected as for `dat info`, and `--format`,
`--exclude-dat-formats`, and `--exclude-container-formats` work the same way. `--flags NAME[=VALUE]`, which may also be
spelled `--flag`, sets the write flags of the output format; run `frit dat format info FORMAT` to list them. Logiqx XML
DAT files have a `doctype` flag, which is set by default, to write the DOCTYPE declaration of the Logiqx DTD. FDAT
files have an `indent` flag, which is set by default, to indent the file by one space for each level; without it, the
file is written with no whitespace outside strings.

With `--db`, the source is the ID of a database that FRIT manages, as listed by `db list`, and each of its DATs is written
to its own file in the output directory, which is created if it does not exist, named after the DAT. The command fails
without writing anything if any of these files exists. `--dat NAME` converts only the DAT with that name, to the output
file:

```sh
frit dat convert --db nointro logiqx ~/nointro-xml
frit dat convert --db --dat "Nintendo - Game Boy" nointro clrmamepro gb.dat
```

The [ROM filtering options](#filter-dat-entries) select the entries written. The command prints where each DAT was
written, how many entries it holds, how many entries the filtering options left out, and what the conversion lost or
changed, and logs each loss as a warning. With `--strict`, it fails with exit status 10 instead of losing data, without writing any
DAT, even when only one of the DATs of a database would lose data. [Converting DAT files](../dat-conversion.md)
describes what conversions keep and lose, which DAT files cannot be converted, and where to find conversions that FRIT
does not support.

## Databases

FRIT can keep its own copies of some ROM databases, so that you do not need to find DAT files for them. Each database
is provided by a [database plugin](../PLUGINS.md#databases) (see the [database catalog](../../databases/README.md) for
the supported databases) and has an ID; `db list` lists them along with whether their files can be exported, whether
they can be fetched (`fetchable`) or are only found on your system, whether a local copy has been fetched or found,
whether it has been parsed, whether some of its files could not be parsed (`incomplete`), and whether it
needs to be parsed again (`needs_update`):

```sh
frit db list
frit db update libretro
frit db status libretro
```

`db update`, `db status`, `db clean`, and `db export` each accept several database IDs, given as separate arguments
or as comma-separated lists, such as `frit db update libretro,redump tosec`. They then work on all of the databases in
parallel, within the [`concurrency.readers`](../CONFIG.md#concurrency) limit, and print their output keyed by
database ID. A database that fails does not stop the others: its error is logged, the output holds only the databases
that succeeded, and the command exits with the status of the first database that failed. With progress bars, the
updates of several databases share one display, with each bar labelled with its database ID. The bars of each
database stay together, in the order the databases were given, downloads are counted in bytes, and log messages are
printed above the display instead of breaking it up.

`--match` selects part of a database for an update, overriding the selection in the plugin's
[configuration](../CONFIG.md#database-options) for that command. What it matches depends on the database:

| Database | `--match` values |
|:--- |:--- |
| `fbneo`, `lost_level_archive`, `nointro`, `tosec` | One shell glob matched against DAT filenames, replacing `pattern` |
| `libretro` | One case-sensitive shell glob matched against archive member basenames, replacing `pattern` |
| `redump` | Redump system codes, replacing `systems`, and at most one shell glob matched against DAT filenames, replacing `pattern`; values containing `*`, `?`, or `[` are globs |
| `mame` | One MAME shell glob matched against short machine names, replacing `pattern` |
| `retroachievements` | Console IDs whose games are fetched, replacing `consoles`; each value is a comma-separated list of IDs or inclusive `X-Y` ranges |

Other databases do not accept it. Repeat `--match` to give several values, such as several Redump systems or
RetroAchievements console ranges. For
example, `frit db update mame --match 'pacman*'` lists only the matching MAME machines.

If some files of a database cannot be parsed, `db update` keeps the databases of the others, reports the parsed data
as `incomplete`, and lists the files that failed in `errors`; `db status` lists them in `parse_errors` until an update
parses every file. Each later `db update` parses the files again, even if they did not change. If none of the files can
be parsed, the update fails and the previously parsed data, if any, stays in use. Commands that parse a database's
changed files before using it, such as `lr lookup`, log a warning in both cases, and use the previously parsed data
when none of the files can be parsed.

Use `frit db update lost_level_archive --match '*Game Boy*.xml'` to select Lost Level Archive DATs by filename.
Add `--include-legacy` to include the legacy DATs, or `--force-zip` to download the repository ZIP even when Git
is available. Use `--exclude-legacy` or `--auto-fetch` to override the corresponding setting in
[plugin configuration](../CONFIG.md#database-options).

Use `frit db update nointro --match 'Nintendo - Game Boy*.dat'` to select No-Intro DATs by filename.
No-Intro defaults to Parent/Clone DATs. Pass `--regular` to select Regular DATs or `--parent-clone` to select
Parent/Clone DATs explicitly. Each extra category has paired flags:

| Category | Include | Exclude | Default |
|:--- |:--- |:--- |:--- |
| Source Code | `--include-source-code` | `--exclude-source-code` | Excluded |
| Unofficial | `--include-unofficial` | `--exclude-unofficial` | Included |
| Non-Redump | `--include-non-redump` | `--exclude-non-redump` | Included |
| Non-Game | `--include-non-game` | `--exclude-non-game` | Excluded |

These flags override the [No-Intro plugin configuration](../CONFIG.md#database-options) for that command.
On the first interactive download from DAT-o-MATIC, FRIT asks you to accept the published terms. It records
your acceptance in the state directory and asks again only when the terms change or the record is missing.

Use `frit db update redump --match 'Sega - Dreamcast*.dat'` or
`frit db update tosec --match 'Commodore Amiga -*.dat'` to select DATs by filename for an update. Quote globs so that
your shell does not expand them.

Use `frit db update redump --match PSX --match PS2` to download only the DATs of these Redump systems from
redump.info. Each system code is the end of the system's DAT link on <https://redump.info/downloads>. Add a glob, such
as `--match PSX --match '*(Europe)*'`, to also select the downloaded DATs by filename.

`db update DB_IDS` fetches the files of a database into its directory in the [state directory](../CONFIG.md#state-dir)
and parses them for matching, in one step. Files that are already up to date are not downloaded again when the database
supports it, and the files are only parsed again when they changed, or when an older version of FRIT that recorded less
about them parsed them. `--force` fetches every file again and parses the files in any case. The command retries
downloads up to three times after a connection failure, and prints whether the parsed data was updated, how many
databases it holds, and the files that could not be parsed. With `--output-format human` and stderr attached to an
interactive terminal, it shows progress bars for each step of the fetch and for parsing. HTTP downloads need the
`remote` extra (`frit-frontend-cli[remote]`). Databases that cannot be fetched, such as `mame`, are only parsed from the
local copy found on your system.

`db status DB_IDS` reports what `db list` does for one database, along with the directory its files are fetched to,
the directory it is parsed into, and the files or directories it is parsed from. It also reports the total sizes
of the downloaded DAT files and the parsed data in FRIT's state directory. Machine-readable formats report these
totals in bytes as `dat_size` and `parsed_size`, respectively. A database that has not been fetched is parsed from a local
copy found on your system, such as the libretro database kept by RetroArch. For settings such as where FRIT fetches
each database, see
[Database options](../CONFIG.md#database-options).

`db clean DB_IDS` removes the DAT files FRIT downloaded for those databases. DATs found elsewhere on your system are
left in place. The parsed data remains available for matching by default. Use `db clean DB_ID --parsed` to clear
the parsed data as well. If a running command is still using a parsed generation, a later clean or update will
remove it once the reader has finished. Use `db update DB_ID` to fetch and parse the files again.

`db export DB_IDS DEST` copies the files a database is parsed from, in their own DAT format, so that you can use them with
other tools. The files are copied to the new directory `DEST`, keeping their layout:

```sh
frit db export libretro ~/libretro-rdb
frit db export --archive zip libretro ~/libretro-rdb.zip
```

With `--archive FORMAT`, the files are written to an archive in any container format that FRIT can create archives in
instead, and `--flags` sets its creation flags, as for `container create`. If `DEST` is an existing directory, the
export is written inside it, named after the database, such as `libretro` or `libretro.zip`. The command fails without
changing anything if the output already exists, and prints where the export was written and how many files it holds.
With several databases, `DEST` is a directory, which is created if it does not exist, and each database is
exported inside it under its own name, such as `frit db export --archive zip libretro redump ~/exports`, which writes
`libretro.zip` and `redump.zip`. When several databases are exported at once, a status is shown instead of progress
bars, even with `--progress`. Some databases cannot be exported, such as `retroachievements`, whose cache is
built from the RetroAchievements web API; `db list` reports this as `exportable`. Exporting `mame` writes the output
of `mame -listxml`, with its configured pattern, as `mame.xml`.

## RetroAchievements

`ra lookup`, `ra report`, and `db update retroachievements` share a local SQLite cache. Refreshing missing or expired
entries requires the `remote` extra (`frit-frontend-cli[remote]`) and a Web API key. Fresh entries can be read without API
access. `ra hash ROMFILE` prints the RetroAchievements hash of a ROM.
PC-FX and Neo Geo CD disc hashes can be matched against their respective RetroAchievements consoles.
Neo Geo AES `.neo` cartridge hashes are matched against Arcade. PlayStation 2 disc hashes use the boot ELF.
Jaguar CD disc hashes use the boot payload, including the track 2 executable on supported homebrew discs.
Dreamcast MIL-CD hashes use the boot metadata and executable. Atari 5200 raw cartridges and FM Towns D88 and HDM
floppies can be hashed for RetroAchievements.

DSK and extended DSK files are looked up under both Amstrad CPC and ZX Spectrum when databases are available.
Use `ra lookup --console 59 ROMFILE` to query only ZX Spectrum.
M3U hashes and lookups follow the first listed file. Relative paths start in the playlist's directory,
and a playlist in an archive can refer to another member of that archive.

```sh
frit ra hash game.nes
frit ra lookup --api-key YOUR_KEY game.nes
frit db update retroachievements
frit ra lookup game.nes
frit ra report --report-format json /path/to/roms report.json
```

`ra lookup` accepts format selection, softpatching, and format exclusion options, and the name
[filtering options](#filter-dat-entries). It returns the `dat match` structure: `matched`, `matches`, `filtered`, and
`errors`. Match records include game ID, achievements, leaderboards,
points, hash details, and support status. No match returns `matched: false` with a successful exit status. Lookup
failures return a nonzero status. With human output on a terminal, a spinner on stderr shows when the command hashes
the ROM and when it queries the database.

`ra report DIRECTORY [REPORTFILE]` scans a directory recursively using the same ROM detection, archive handling,
and softpatching options as `rom report`. The first column is the `path` relative to DIRECTORY, followed by
`retroachievements_hash`, `status`, `game_id`, and `patch_required`. The hash is empty when it cannot be
computed. Each match lists its support status (`supported`, `no-content`, or `unsupported`), game ID, and
whether the matched hash requires a patch. A ROM without a match is listed as `unverified` with an empty
game ID and patch field. If a hash matches multiple games, each match gets a row.

Use `--report-format` to choose CSV (the default), YAML, or JSON. Empty fields are null in YAML and JSON. If
REPORTFILE is omitted, the command writes `frit-ra-report.csv`, `frit-ra-report.yaml`, or `frit-ra-report.json`
in the current directory. It prints counts of ROMs reported, ROMs with matches, ROMs whose only matches were left out
by the name [filtering options](#filter-dat-entries), paths ignored, and scan errors.
With human output on a terminal, one progress bar counts paths scanned while hashing ROMs. A second counts
ROMs processed while querying the database.

The API key is set by the `api_key` option of the `retroachievements` [database plugin](../CONFIG.md#database-options).
Use `--api-key` to override the configured key for lookups and reports. `db update retroachievements` revalidates the
selected console inventories, requesting at most 1,000 games per page, and makes them available to DAT commands.
A failed refresh leaves the previous complete inventory available for a later retry.

Use `db update retroachievements --match 4,10-12` to refresh only consoles 4, 10, 11, and 12 for one update.
The [`consoles` option](../CONFIG.md#database-options) selects consoles for regular use.

## Libretro

`db update libretro` downloads the `libretro` [database](#databases), so it needs the `remote` extra
(`frit-frontend-cli[remote]`). `lr lookup` and `lr report` read local files and need no extra. `lr crc ROMFILE`
prints the libretro ID of a ROM, which is the one that RetroArch's database scanner records for the file. `--derived`
prints its derived libretro ID instead, which is the one the scanner would record for the same game in a format whose
contents it reads. They only differ for a few formats, such as ISZ and GCZ disc images.

```sh
frit lr crc game.nes
frit lr crc --derived game.gcz
frit db update libretro
frit lr lookup game.nes
frit lr report --database-path /path/to/lr_db /path/to/roms
```

`lr lookup` accepts format selection, softpatching, and format exclusion options. It matches against the `libretro`
database, as fetched by `db update libretro`, or kept by RetroArch if it has not been fetched, parsing its files first
if needed, and returns the `dat match` structure: `matched`, `matches`, `filtered`, and `errors`. It fails if there is
no copy of the database. Both `lr lookup` and `lr report` accept the [ROM filtering options](#filter-dat-entries),
except those for categories and devices.

For human output on a terminal, `lr lookup` and `lr report` show a progress bar on stderr while parsing the database
files. In `lr report`, this bar appears before the ROM scan progress bar.

`lr report DIRECTORY [REPORTFILE]` uses the ROM detection, archive handling, and softpatching options of `rom report`
and the database matching of `lr lookup`. With `--database-path`, it matches against the RDB files in that directory
instead, loading them through the [DAT cache](#dat-cache). The columns are `path` relative to DIRECTORY, `libretro_id`,
`libretro_derived_id`, `database`, `name`, and `rom_name`, in that order. Each match gets a row. If no match is found, the last three fields
are empty. An unavailable ID or an absent record field is also empty.

Use `--report-format` to select CSV (the default), YAML, or JSON. Empty fields are null in YAML and JSON.
If REPORTFILE is omitted, the command writes `frit-lr-report` with the selected format as its extension in the
current directory. It prints counts of ROMs reported, ROMs with matches, ROMs whose only matches were left out by the
filtering options, paths ignored, and errors.

`db update libretro` downloads the database archive from the `source_url` of the
`libretro` [database plugin](../CONFIG.md#database-options), or from RetroArch's default URL, extracts the files that
changed, and parses them. The command retries the download up to
three times after a connection failure. With `--output-format human` and stdout attached to an interactive terminal,
the command shows separate progress bars for the download size, the number of files extracted, and the number of files
parsed. The download total appears as `?` if the server does not provide it.
