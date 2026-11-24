# `pmsr` plugin

This format is provided by the `pmsr` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## Paper Mario Star Rod patch

- **Detect Support**: Yes
- **Read Support**: No
- **Write Support**: No
- **File Extensions**: `.mod`
- **Generation Flags**: None
- **Format ID**: `pmsr`

Detection only. Identified by the `PMSR` magic and a big-endian record count, with every record's big-endian offset,
length, and data fitting within the file. Data after the last record is ignored. These patches only apply to the
original USA release of Paper Mario, and cannot be inspected or applied; use the official Star Rod tooling or
RomPatcher.JS instead.
