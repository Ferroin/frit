# `redump` plugin

This format is provided by the `redump` plugin in the `frit.core.file.naming` [plugin module](../../user/PLUGINS.md).

## Redump naming convention

- **Supported**: Yes
- **Detection**: Filename pattern
- **Format ID**: `redump`

Parses a title followed by a required parenthesized region, with optional languages, disc index, revision, and
supplementary title. A supplementary title is recognized only when a disc index is present. Regions and languages are
returned as lists; disc indices, revisions, and supplementary titles retain their text. A `mastering_codes` list is also
exposed, empty when its tag is absent. Mastering-code tags are recognized, but their code text is not currently
captured; a present tag produces an empty string in the list.

The parser is based on observed Redump names and may not recognize every naming variation. Disc indices accept numbers
from 1 to 99, including a leading zero for single digits, or a single uppercase letter. All ISO 639-1 language codes are
recognized. A recognized prefix can match even when trailing text is not parsed.
