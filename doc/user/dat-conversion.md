# Converting DAT files

FRIT can convert DAT files, and the databases it manages, to Logiqx XML (`logiqx-xml`), ClrMamePro (`clrmamepro-txt`), and
FRIT FDAT (`fdat`) DAT files. Use `frit dat convert` from the [CLI](cli/README.md#convert-dat-files), or the `dat_convert` tool of the
[MCP server](mcp/README.md#dat-conversion). This page describes what a conversion keeps, and what it can lose.

To make a new DAT from a directory of ROMs, see [Generating a DAT from ROMs](cli/dat-generate.md). To
make one that lists only the files that a collection lacks, see [its guide](cli/dat-fixdat.md).

## What can be converted

Any DAT file that FRIT can read can be converted, except for the files FRIT writes for its own use: the
`frit-dat-cache-v1` DAT cache and the `frit-ra-json` RetroAchievements snapshot. The databases FRIT manages can be
converted too, unless they are stored in one of those formats, as `retroachievements` is. Each DAT of a managed database
is written to its own file, named after the DAT.

Only entries that can be matched by the data of their files are written: those with at least one file that has a size
or a CRC32, MD5, SHA-1, or SHA-256 hash, or for FDAT, any hash in the FDAT hash registry. Other entries are left out and
reported. This applies to every output format, not only FDAT.

## What a conversion keeps

FRIT keeps the data it does not recognize when it reads a DAT file, and writes it back out when converting. Data is
placed by its name, following the Logiqx DTD and the files that [SabreTools](https://github.com/SabreTools/SabreTools)
writes, so that data such as `year`, `manufacturer`, `release`, or `driver` ends up where other tools expect it in Logiqx
XML and ClrMamePro DAT files. FDAT files keep such data in the reserved namespaces of their `meta` objects, as listed by the
[FDAT specification](../specs/fdat/v1.0.md), so it is written back in place when an FDAT file is converted to another
format. Converting a Logiqx XML, ClrMamePro, or FDAT file to its own format reads back the same data.

Entries left out with the [ROM filtering options](cli/README.md#filter-dat-entries) are counted, but are not
reported as lost. Each conversion reports the data it lost or changed, and the command or tool can be told to fail
instead. The kinds of
loss reported are:

| Kind | Meaning |
|:--- |:--- |
| `omitted-entry` | An entry was left out, as none of its files has a size or a hash of its data. |
| `dropped-field` | Data the output format cannot hold was left out. |
| `changed-value` | A value was written in a changed form, such as with characters replaced, or removed, as are the `merge` attributes naming files of a parent left out by the ROM filtering options. |
| `moved-field` | Data was written somewhere else than it was read from, so it is read back as extra data. |

## Differences between the formats

- ClrMamePro DAT files have no way to write a double quote inside a value. Double quotes are replaced with two single
  quotes, as SabreTools does.
- ClrMamePro DAT files cannot hold characters that UTF-8 cannot encode, which stand for the invalid bytes of file names
  that are not valid UTF-8. They are replaced with U+FFFD.
- Logiqx XML DAT files cannot hold characters that XML 1.0 does not allow, such as most control characters. They are
  replaced with U+FFFD.
- Logiqx XML DAT files read the serial numbers of an entry from its files. Serial numbers that an entry has but none of
  its files have are written as `serial` elements. ClrMamePro DAT files read only the first `serial` value of an entry
  as its serial number.
- Data of an entry that does not belong to the Logiqx DTD or its SabreTools extensions is written as child elements in
  Logiqx XML DAT files, so a nonstandard attribute of an entry is read back as an element.
- A CUE or GDI sheet without a size and hashes is written with a size of `-` and hashes made of the letter `x` in Logiqx
  XML and ClrMamePro DAT files, as Redump used to do. See [Sheets without data](cli/dat-generate.md#sheets-without-data)
  for what other tools do with it.
- ClrMamePro `resource` entries are written as Logiqx `game` elements with `isbios="yes"`.
- None of the formats can hold whether a database supports a ROM, so support information is dropped.
- FDAT files hold only the hashes in the FDAT hash registry, and only extra data listed in its namespace tables, data
  in private `x-` namespaces, and comments. Identifiers, other hashes, and other extra data are dropped. Comments held
  more than once are joined with newlines, and values JSON cannot hold, such as binary data, are written as text.
- FDAT files are indented by one space for each level unless the `indent` write flag is turned off, which writes them
  with no whitespace outside strings.
- An FDAT entry without a description reads back with its name as its description.

## Converting from other formats

| Source format | Notes |
|:--- |:--- |
| ares BML game manifests (`ares-bml-per-rom`, `ares-bml-whole-rom`) | Files are identified by their SHA-256 hashes. The `id` of an entry is written as the Logiqx `id` attribute, and as an `id` value in ClrMamePro DAT files. The board type is written as a `type` attribute or value. |
| BizHawk game database (`bizhawk-gamedb`) | Entries identified only by a hash that BizHawk computes, rather than a hash of the file data, are left out. |
| ClrMamePro DAT file (`clrmamepro-txt`) | Nested blocks, such as `release` or `video`, are written as elements with attributes in Logiqx XML DAT files. Values they hold more than once, or nested blocks inside them, are written as child elements, which are not read back. |
| DOSCenter DAT file (`doscenter`) | Only the data that FRIT reads from DOSCenter DAT files is converted. File timestamps are written as `date` values. |
| FRIT FDAT (`fdat`) | Keys of the reserved `meta` namespaces are written as the values they name in Logiqx XML and ClrMamePro DAT files. Data in private `x-` namespaces is kept as extra data named `meta:x-...`, which other formats write like any other extra data. |
| Hardware Target Game Database and EverDrive SMDB (`htgdb-smdb`) | Each entry holds one file, with its path, size, and hashes. |
| libretro RDB database (`libretro-rdb`) | Serial numbers are kept. The libretro IDs of each file based on its CRC32 and serial number are written as `libretro_crc` and `libretro_serial` values, and reported as moved. Binary values are written as hexadecimal. |
| Logiqx XML DAT file (`logiqx-xml`) | The `clrmamepro` element of the header is written as values of the ClrMamePro header. |
| MAME XML machine list (`mame-listxml`) | Machine data, such as devices, chips, and drivers, is written by name. |
| openMSX XML software database (`openmsx-xml`) | Identifiers other than file hashes are written as values named after them, and reported as moved. |

## Conversions FRIT does not support

FRIT only writes Logiqx XML, ClrMamePro, and FDAT files. For other output formats, such as MAME XML machine lists, RomCenter
or OfflineList DAT files, or EverDrive SMDB files, and for splitting, merging, or filtering DAT files, use
[SabreTools](https://github.com/SabreTools/SabreTools).
