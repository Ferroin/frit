# `lost_level_archive` plugin

This database is provided by the `lost_level_archive` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## Lost Level Archive database

- **Fetch Support**: Conditional
- **Local Discovery**: Conditional
- **Remote Lookup**: Not Applicable
- **Conditions**: Fetching requires Git or the `remote` extra. ZIP downloads specifically require the `remote` extra.
  Local discovery requires `discover_paths`.
- **Database ID**: `lost_level_archive`
- **DAT Format**: [`logiqx-xml`](../formats/dat/logiqx.md#logiqx-xml-dat-file)
- **Homepage**: <https://github.com/televandalist/lost-level-archive>

FRIT fetches the current DATs through a sparse Git checkout or from the repository ZIP. It can include legacy DATs,
discover loose DATs, and match ROMs locally. Fetched DATs are stored together as a single
`lost_level_archive/dats/catalog.zip`, which is only rewritten when its members change.
See [Database options](../user/CONFIG.md#database-options).
