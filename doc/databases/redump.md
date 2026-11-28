# `redump` plugin

This database is provided by the `redump` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## Redump database

- **Fetch Support**: Conditional
- **Local Discovery**: Conditional
- **Remote Lookup**: Not Applicable
- **Conditions**: Fetching requires the `remote` extra and a ZIP archive URL in `source_url`. Local discovery requires
  `discover_paths`.
- **Database ID**: `redump`
- **DAT Format**: [Logiqx](../formats/dat/logiqx.md#logiqx-xml-dat-file)
- **Homepage**: <http://redump.org/>

FRIT matches ROMs locally against the DATs discovered on disk or selected from a downloaded ZIP. Selected archive DATs
are stored together under `redump/dats/`. See [Database options](../user/CONFIG.md#database-options).
