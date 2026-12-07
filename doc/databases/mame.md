# `mame` plugin

This database is provided by the `mame` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## MAME database

- **Fetch Support**: No
- **Local Discovery**: Yes
- **Remote Lookup**: Not Applicable
- **Database ID**: `mame`
- **DAT Format**: [`mame-listxml`](../formats/dat/mame_listxml.md#mame-xml-machine-list)
- **Homepage**: <https://www.mamedev.org/>

Reads the machine list of a copy of MAME installed on your system. FRIT uses the first MAME executable (`mame`, or
`mame.exe` or `mame64.exe` on Windows) it finds in the directories on `PATH` and the usual install locations that are
not on it (or the configured [`discover_paths`](../user/CONFIG.md#database-options)): `/usr/games`, `/usr/games/bin`,
`/usr/local/games`, and `/opt/mame` on Linux and other Unix-like platforms, the Homebrew directories and
`/Applications/mame` on macOS, the Scoop install directory and `C:\mame` on Windows, and `mame` in the home directory on
all platforms. An entry of `discover_paths` can also name the executable itself. On platforms other than Windows and
macOS, FRIT also uses the `org.mamedev.MAME` command that Flatpak exports for MAME from the per-user and system Flatpak
installations, and on all platforms other than Windows it looks for an executable named `org.mamedev.MAME` in the
searched directories.

When the database is parsed or exported, FRIT runs `mame -noreadconfig -listxml`, optionally with the configured
machine name pattern, writes its output to a temporary file in the database's state directory, and removes the file
once it has been parsed or exported. Exporting writes the output as `mame.xml`. The database is parsed again when the
MAME executable or the pattern changes. Flatpak updates do not change the exported command, so for a Flatpak install
FRIT checks the last entry for MAME in `flatpak history` instead, or, if the history cannot be read (such as on systems
without the systemd journal), the commit of the active Flatpak deployment of MAME.
