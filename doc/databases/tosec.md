# `tosec` plugin

This database is provided by the `tosec` plugin in the `frit.core.dat.databases` [plugin module](../user/PLUGINS.md).

## TOSEC database

- **Fetch Support**: Conditional
- **Local Discovery**: Conditional
- **Remote Lookup**: Not Applicable
- **Conditions**: Fetching requires the `remote` extra. Local discovery requires `discover_paths`.
- **Database ID**: `tosec`
- **DAT Format**: [`logiqx-xml`](../formats/dat/logiqx.md#logiqx-xml-dat-file)
- **Homepage**: <https://tosecdev.org/>

FRIT fetches the official complete DAT pack, including TOSEC, TOSEC-ISO, and TOSEC-PIX, and stores the selected DATs
as a single `tosec/dats/catalog.zip`, which is only rewritten when its members change. It can also discover local DATs
and matches ROMs locally. See [Database options](../user/CONFIG.md#database-options).
