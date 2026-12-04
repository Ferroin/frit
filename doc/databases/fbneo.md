# `fbneo` plugin

This database is provided by the `fbneo` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## FinalBurn Neo database

- **Fetch Support**: Conditional
- **Local Discovery**: Conditional
- **Remote Lookup**: Not Applicable
- **Conditions**: Fetching requires the `remote` extra (`frit-core[remote]`). Local discovery requires `discover_paths`.
- **Database ID**: `fbneo`
- **DAT Format**: [`logiqx-xml`](../formats/dat/logiqx.md#logiqx-xml-dat-file)
- **Homepage**: <https://github.com/libretro/FBNeo>

Fetches the DAT files that the FinalBurn Neo libretro core used by RetroArch publishes in the `dats` directory of its
repository on GitHub, one per supported system, using the GitHub contents API listing of that directory to find them,
and stores them in the database's `dats` directory. Only DATs whose filenames match the configured `pattern` are
fetched. Files whose Git blob ID matches the listing are left untouched unless a forced update is requested, and
fetched DATs that are no longer listed or no longer match the pattern are removed. A fetch only replaces the stored DATs once every
DAT has been downloaded, so a failed fetch leaves the previous DATs in place.

When no files have been fetched, FRIT uses the DATs matching the pattern in the configured
[`discover_paths`](../user/CONFIG.md#database-options); there are none by default.
