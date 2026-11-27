# `openmsx` plugin

The `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md) provides this format through the `openmsx` plugin.

## openMSX XML software database

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.xml`
- **Format ID**: `openmsx-xml`

The `softwaredb` root identifies the file. Both legacy nested dumps and current attribute-based ROM records are read.
Each ROM variant is a separate entry named after its software title and indexed by SHA-1 or legacy CRC32. The
Generation MSX ID, software metadata, ROM mapper information, and dump provenance are kept when present.
