# `logiqx` plugin

This format is provided by the `logiqx` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## Logiqx XML DAT file

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Detection**: Root element
- **File Extensions**: `.dat`, `.xml`
- **Format ID**: `logiqx-xml`

XML DAT files following the Logiqx `datafile.dtd`, as used by No-Intro and Redump. Detection requires a `datafile` root
element, optionally preceded by a byte order mark, an XML declaration, a document type declaration, and comments. A file
matches fully when both its content and its extension match, and partially when only its content matches. The header is
read from the `header` element. Entries are read from `game` and `machine` elements, including their parent (`cloneof`),
category, No-Intro `id`, and `rom`, `disk`, and `sample` files with their sizes, CRC32, MD5, SHA-1, and SHA-256 hashes,
and serial numbers. Other attributes and elements are kept as extra data. Entity definitions and external references are
rejected.
