# `redump` plugin

This format is provided by the `redump` plugin in the `frit.core.file.naming` [plugin module](../../user/PLUGINS.md).

## Redump naming convention

- **Supported**: Yes
- **Detection**: Filename pattern
- **Format ID**: `redump`

Parses a title followed by a required parenthesized region, with optional languages, disc index, revision,
supplementary title, and mastering codes. A supplementary title is recognized only when a disc index is present.
Regions, languages, and mastering codes are returned as lists; disc indices, revisions, and supplementary titles retain
their text.

The parser is based on observed Redump names and may not recognize every naming variation. Disc indices accept numbers
from 1 to 99, including a leading zero for single digits, or a single uppercase letter. All ISO 639-1 language codes are
recognized.
