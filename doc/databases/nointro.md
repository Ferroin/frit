# `nointro` plugin

This database is provided by the `nointro` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## No-Intro database

- **Fetch Support**: Conditional
- **Local Discovery**: Conditional
- **Remote Lookup**: Not Applicable
- **Conditions**: Downloading requires manual acceptance of the current terms of use for DAT-o-MATIC.
  A local ZIP can be imported through `source_path`. Discovery of loose DATs requires user-configured `discover_paths`.
- **Database ID**: `nointro`
- **DAT Format**: [`logiqx-xml`](../formats/dat/logiqx.md#logiqx-xml-dat-file)
- **Homepage**: <https://datomatic.no-intro.org/>

FRIT fetches the selected XML DAT pack from DAT-o-MATIC by default and stores the selected DATs as a single
`nointro/dats/catalog.zip`, which is only rewritten when its members change. It can import a local ZIP or discover loose
DATs and matches ROMs locally. See [Database options](../user/CONFIG.md#database-options).
