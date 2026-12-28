# `fdat` plugin

This format is provided by the `fdat` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## FRIT FDAT

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Detection**: `$fdat` first key
- **File Extensions**: `.fdat`, `.json`
- **Format ID**: `fdat`
- **Converts From**: `ares-bml-per-rom`, `ares-bml-whole-rom`, `bizhawk-gamedb`, `clrmamepro-txt`, `doscenter`, `fdat`,
  `htgdb-smdb`, `libretro-rdb`, `logiqx-xml`, `mame-listxml`, `openmsx-xml`

FDAT is FRIT's JSON DAT format, defined by the [FDAT 1.0 specification](../../specs/fdat/v1.0.md). A file is one JSON
object in UTF-8, with an optional byte order mark, whose first key is `$fdat`, the format version. Detection requires that
key at the start of the file, after an optional byte order mark and whitespace, within the first 4 KiB. A file matches
fully when both its content and its extension match, and partially when only its content matches. `.json` is listed only
so that such files are checked during detection; FRIT writes FDAT files as `.fdat`.

The header is read from `header`, and entries from `entries`, with their parent, category, serial numbers, and files
(`items`) with their kind, size, dump status, serial number, and the hashes in the FDAT hash registry, including
`blake2b_256`. An entry without a description takes its name as its description. Every value is checked as it is read,
and a value of the wrong type is reported with where it was found. Unknown keys are ignored, as are unknown hash names
and, in files from a newer 1.x version, unknown file kinds and dump statuses, which are read as `rom` and `good`; each of
these is logged as a warning once per load.

`comment` values of entries and files are kept as their `comment` extra data. Keys of the reserved `meta` namespaces
listed by the specification, such as `frit`, `logiqx`, and `libretro`, are kept as extra data under the names FRIT's
other formats use for them, and private `x-` namespaces are kept as extra data named `meta:x-...`. A value kept this way
may have at most 64 levels of nested arrays and objects, counting a private namespace's own object; a file with a deeper
one is rejected, and such a value is dropped, with its loss recorded, when a file is written.

Numbers too large for a floating point value, such as `1e400`, are rejected rather than read as infinity. Files are
written as UTF-8 without a byte order mark, with LF line endings, `$fdat` first and `header` second, hashes in
registry order and serial numbers sorted. Values equal to their defaults are left out. With the `indent` write flag,
which is on by default, files are indented by one space for each level; with it off, they are written with no whitespace
outside strings. Identifiers, support statuses, hashes outside the registry, and extra data outside the namespace tables
are dropped, and values FDAT can only hold in another form, such as repeated comments or binary data, are converted, with
each loss recorded. Entries are written when one of their files has a size or a valid hash from the registry. A header
larger than the 16 MiB that FRIT reads to find it cannot be written, and the conversion fails.

A file without `size` and `hashes` is one whose data is not recorded, such as the CUE sheet of a disc that was only available as
a CHD. It is still a required file of its entry, unless its status is `nodump`.

For `disk` items, FRIT matches the recorded SHA-1 to the overall SHA-1 in the header of a stored CHD. A complete
match that uses a CHD header is `DERIVED`. This checks only the header, so a damaged CHD can match.
Use `frit rom verify` to check the data of a CHD FRIT can decode.
