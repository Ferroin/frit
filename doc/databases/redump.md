# `redump` plugin

This database is provided by the `redump` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## Redump database

- **Fetch Support**: Conditional
- **Local Discovery**: Conditional
- **Remote Lookup**: Not Applicable
- **Conditions**: Fetching requires the `remote` extra. Local discovery requires `discover_paths`; while it is set,
  fetching also requires `systems` or `source_url`, or systems selected with `--match`.
- **Database ID**: `redump`
- **DAT Format**: [`logiqx-xml`](../formats/dat/logiqx.md#logiqx-xml-dat-file)
- **Homepage**: <https://redump.info/>

FRIT downloads the DAT of each selected system from <https://redump.info/downloads> unless only local discovery is
configured, or downloads a ZIP of DATs from `source_url`. It matches ROMs locally against these DATs or against DATs
discovered on disk. Selected DATs are stored together as a single `redump/dats/catalog.zip`, which is only rewritten
when its members change. See [Database options](../user/CONFIG.md#database-options).
