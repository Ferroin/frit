# `bizhawk` plugin

This database is provided by the `bizhawk` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## BizHawk game database

- **Fetch Support**: Conditional
- **Local Discovery**: Yes
- **Remote Lookup**: Not Applicable
- **Conditions**: Fetching requires the `remote` extra (`frit-core[remote]`).
- **Database ID**: `bizhawk`
- **DAT Format**: [`bizhawk-gamedb`](../formats/dat/bizhawk_gamedb.md#bizhawk-game-database)
- **Homepage**: <https://github.com/TASEmulators/BizHawk>

Fetches the `gamedb*.txt` files from the `Assets/gamedb` directory of the BizHawk repository on GitHub, using the
GitHub contents API listing of that directory to find them, and stores them in the database's `dats` directory. Files
whose Git blob ID matches the listing are left untouched unless a forced update is requested, and fetched files that
are no longer listed are removed. All files are fetched, as `gamedb.txt` includes the files of every system. A fetch
only replaces the stored files once every file has been downloaded, so a failed fetch leaves the previous files in
place.

When no files have been fetched, FRIT searches the `gamedb` directories of the usual BizHawk installs (or the configured
[`discover_paths`](../user/CONFIG.md#database-options)) and uses the first that contains `gamedb.txt`: the winget and
Scoop install directories and `C:\BizHawk` on Windows, `/opt/bizhawk` (as used by the Arch Linux packages) on other
platforms, and `BizHawk` in the home directory on all platforms.

Only `gamedb.txt` is parsed, as in BizHawk, and the files it includes are read through it, so the database is parsed as
a single DAT. When a game database file is configured in `discover_paths` instead of a directory, the files it
includes are still checked for changes, including optional files that do not exist yet, and are exported with it at
their paths relative to it.
