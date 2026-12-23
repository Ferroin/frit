# `mame_listxml` plugin

This format is provided by the `mame_listxml` plugin in the `frit.core.dat.formats`
[plugin module](../../user/PLUGINS.md).

## MAME XML machine list

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Detection**: Root element
- **File Extensions**: `.xml`
- **Format ID**: `mame-listxml`

The XML machine list written by `mame -listxml`. Detection requires a `mame` root element, or a document type
declaration for one, optionally preceded by a byte order mark, an XML declaration, and comments. A file matches fully
when both its content and its extension match, and partially when only its content matches. The metadata names MAME,
with the `build` attribute of the root element as the version. Entries are read from `machine` elements, or `game`
elements in lists written before MAME 0.162, including their parent (`cloneof`), and `rom`, `disk`, and `sample` files
with their sizes, CRC32 and SHA-1 hashes, and dump status. The `year`, `manufacturer`, `driver`, `biosset`,
`device_ref`, `feature`, and `softwarelist` elements and other attributes are kept as extra data. Elements describing
the emulated hardware, such as `chip`, `display`, `input`, and `dipswitch`, are left out. Entity definitions and
external references are rejected.

For `disk` items, FRIT matches the recorded SHA-1 to the overall SHA-1 in the header of a stored CHD. A complete
match that uses a CHD header is `DERIVED`. This checks only the header, so a damaged CHD can match.
Use `frit rom verify` to check the data of a CHD FRIT can decode.
