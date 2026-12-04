# `libretro` plugin

This database is provided by the `libretro` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## libretro database

- **Fetch Support**: Conditional
- **Local Discovery**: Yes
- **Remote Lookup**: Not Applicable
- **Conditions**: Fetching requires the `remote` extra (`frit-core[remote]`).
- **Database ID**: `libretro`
- **DAT Format**: [`libretro-rdb`](../formats/dat/libretro_rdb.md#libretro-rdb-database)
- **Homepage**: <https://github.com/libretro/libretro-database>

Fetches RetroArch's RDB ZIP archive (`https://buildbot.libretro.com/assets/frontend/database-rdb.zip` by default) and
extracts `.rdb` files into the database's `dats` directory. Existing files whose size and CRC32 match the archive
members are left untouched unless a forced update is requested, and fetches can restrict extracted members with a
case-sensitive shell glob matched against member basenames. The glob can be configured in
[Database options](../user/CONFIG.md#database-options) or selected for one update with `--match`. A fetch removes
stored `.rdb` files that are no longer in the archive or no longer selected, and only replaces the stored files once
every member has been extracted, so a failed fetch leaves the previous files in place.

When no files have been fetched, FRIT searches RetroArch's default database directories on the current platform (or the
configured [`discover_paths`](../user/CONFIG.md#database-options)) and uses the first directory that contains `.rdb`
files.
