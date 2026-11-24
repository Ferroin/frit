# `bsdiff` plugin

This format is provided by the `bsdiff` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## BSDiff

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.bsdiff`, `.bdf`
- **Generation Flags**: None
- **Format ID**: `bsdiff`

Supports BSDIFF40, including signed source seeks and all three bzip2 streams. BSDIFF40 does not record a source checksum
or size, so `frit patch check` cannot confirm the source’s contents. Bounded transfers and disk-backed output staging
are used when applying patches.
