# `smdb` plugin

This format is provided by the `smdb` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## Hardware Target Game Database and EverDrive SMDB

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Detection**: First line structure
- **File Extensions**: `.txt`
- **Format ID**: `htgdb-smdb`

SMDB files from the Hardware Target Game Database and EverDrive Packs Lists Database list one file per line. Each line
holds tab-separated SHA-256 hash, path, SHA-1 hash, MD5 hash, CRC32 hash, and size in bytes fields, of which only the
SHA-256 hash and path are required, and any of the others may be empty. Detection requires the file to start with a
complete line in this layout, optionally preceded by a byte order mark. A file matches fully when both its content and
its extension match, and partially when only its content matches. Each line is read as an entry with a single file named
after its path; the entry is named after the file name without its extension, and its category is the directory holding
the file. Lines may end with LF or CRLF, and empty lines are ignored. Files that are not valid UTF-8 are read as Latin-1.
SMDB files have no header, so the database is named after the file.
