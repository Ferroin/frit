# `bizhawk_gamedb` plugin

This format is provided by the `bizhawk_gamedb` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## BizHawk game database

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Detection**: First record structure, or an include directive in a file without records
- **File Extensions**: `.txt`
- **Format ID**: `bizhawk-gamedb`

The `gamedb*.txt` files that the BizHawk emulator uses to identify ROMs. Each record is a line of tab-separated fields:
a SHA-1, MD5, or CRC32 hash, optionally prefixed with its algorithm and a colon (such as `sha1:`), a status letter, the
name, and the BizHawk system ID, optionally followed by a note, core options, a region, and a forced core. Fields after
these are ignored. Lines starting with `;` are comments, lines starting with `#` are directives, and lines holding only
whitespace are ignored. Detection requires the first record in the file to be valid, or, for a file without records,
such as one that only includes others, at least one `#include` or `#includeuser` directive; only the first 4 KiB of the
file are examined, and included files are not. A file matches fully when both its content and its extension match, and
partially when only its content matches.

The `#include` and `#includeuser` directives read the named file at that point, as BizHawk does. Included files are
found in the directory holding the database that was loaded, or a subdirectory of it, including within an archive, and
may include other files in turn. A missing file included with `#include` is reported as a warning; one included with
`#includeuser`, or from a file that was, is skipped silently. Naming a file outside of the directory, or including a
file that is already being read, is an error.

As in BizHawk, only the last record for each hash is kept, comparing hashes without their prefix and ignoring case, and
including records in included files. Each record kept is read as an entry with a single file, both named after the
record, in the order of these records. The file is a bad dump for status `B` or `V`. The system ID, the status (`good`,
`bad`, `translated`, `overdump`, `bios`, `homebrew`, `hack`, or `unknown`), and the optional fields that are not empty
are recorded as extra data of the entry. Lines may end with LF, CR, or CRLF, a UTF-8 byte order mark is ignored, and
invalid UTF-8 is replaced. Game database files have no header, so the database is named after the file.

Limitations:

- Each included file that is itself detected as a game database is also loaded as a database of its own when its
  directory is scanned, so its entries appear in both.
- Hashes are of the ROM data as BizHawk loads it, which for some systems omits a header or uses a different byte order.
- PlayStation (`PSX`) and Nintendo 3DS (`3DS`) records hold hashes defined by BizHawk instead of hashes of the ROM data,
  so they are recorded as the `bizhawk_hash` identifier of the entry, and are only matched by name. PC Engine CD records
  hold a hash of the first sectors of the first data track, but share the `PCE` system ID with HuCards, so their hashes
  are recorded as MD5 hashes that disc images do not match.
