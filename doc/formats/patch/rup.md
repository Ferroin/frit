# `rup` plugin

This format is provided by the `rup` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## RUP / NINJA 2.0

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.rup`
- **Generation Flags**: None
- **Format ID**: `rup`

Supports reversible XOR, size changes, MD5 validation, metadata, multi-file entries, and ROM normalization.

Entries are matched by source size and MD5 in either direction; ambiguous matches require explicit entry selection.
Embedded filenames are exposed as metadata and never opened automatically. Multi-file patches require a separate
application for each matching file.

Accepts raw and normalized input for all ten ROM type tags, including both SMD byte orders when MD5 confirms a match.
NES, Lynx, UNIF, and SNES NSRT headers are retained; other copier headers and interleaving are removed. Output MD5 is
validated. Resizing a preserved NES, Lynx, UNIF, or NSRT container is rejected because RUP does not describe the
required metadata changes. UNIF bank boundaries are preserved, bank checksums are validated, and existing checksum
chunks are updated.

UTF-8 metadata is decoded strictly. System-codepage metadata is exposed as Latin-1 because the format does not identify
the codepage. The header is 2048 bytes. Platform normalization uses memory within the configured input size limit; patch
transfers and output staging use bounded transfers and temporary storage.
