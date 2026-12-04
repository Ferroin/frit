# `doscenter` plugin

The `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md) provides this format through the `doscenter` plugin.

## DOSCenter DAT file

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Detection and reading require a DOSCenter header to distinguish the file from a ClrMamePro DAT.
- **File Extensions**: `.dat`, `.txt`
- **Format ID**: `doscenter`

A DOSCenter header identifies the file and supplies database metadata. Game blocks record sets of files, with a name,
size, CRC32, optional SHA-1, and optional timestamp for each file. The file timestamp is kept in extra metadata.
