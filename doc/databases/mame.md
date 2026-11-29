# `mame` plugin

This database is provided by the `mame` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## MAME database

- **Fetch Support**: No
- **Local Discovery**: Yes
- **Remote Lookup**: Not Applicable
- **Database ID**: `mame`
- **DAT Format**: [`mame-listxml`](../formats/dat/mame_listxml.md#mame-xml-machine-list)
- **Homepage**: <https://www.mamedev.org/>

Reads the machine list of a copy of MAME installed on your system, which FRIT cannot fetch. FRIT uses the first MAME
executable it finds in the directories on `PATH` and the usual install locations that are not on it (or the configured
[`discover_paths`](../user/CONFIG.md#database-options)): `/usr/games`, `/usr/games/bin`, `/usr/local/games`, and
`/opt/mame` on Linux and other Unix-like platforms, the Homebrew directories and `/Applications/mame` on macOS, the
Scoop install directory and `C:\mame` on Windows, and `mame` in the home directory on all platforms.

When the database is parsed, FRIT runs `mame -noreadconfig -listxml`, optionally with the configured machine name
pattern, writes its output to a temporary file in the database's state directory, and removes the file once it has been
parsed. The database is parsed again when the MAME executable changes, such as when MAME is upgraded. Its files cannot
be exported, as its source is the MAME executable.
