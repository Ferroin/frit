# `retroachievements` plugin

This database is provided by the `retroachievements` plugin in the `frit.core.dat.databases`
[plugin module](../user/PLUGINS.md).

## RetroAchievements database

- **Fetch Support**: Conditional
- **Local Discovery**: Conditional
- **Remote Lookup**: Conditional
- **Conditions**: Fetching and remote lookups require the `remote` extra (`frit-core[remote]`) and a RetroAchievements
  web API key configured on the plugin (see [Database options](../user/CONFIG.md#database-options)) or passed to the
  frontend. Local discovery searches no paths by default and requires [`discover_paths`](../user/CONFIG.md#database-options)
  to be configured.
- **Database ID**: `retroachievements`
- **DAT Format**: [`frit-ra-json`](../formats/dat/ra_json.md#retroachievements-snapshot)
- **Homepage**: <https://retroachievements.org/>

Fetches game lists and per-game hash details (including patch requirements and labels) from the RetroAchievements web
API and writes one [`frit-ra-json`](../formats/dat/ra_json.md#retroachievements-snapshot) snapshot directory per
console, named after the numeric console ID. Fetches can be restricted to specific console ID ranges, pipeline game hash
requests within the configured rate and concurrency limits, and resume from saved progress if interrupted. A successful
regular fetch publishes the active console set for local lookup and parsing. Old snapshot directories remain available to
existing readers. One-off selections such as `db update --match` refresh files without replacing the published set.

When no snapshots have been fetched, FRIT uses the first directory in
[`discover_paths`](../user/CONFIG.md#database-options) that contains numeric console snapshot directories with
`index.json` files. Remote lookups query the web API on demand for consoles that map to the ROM's platform, fetching
game hash details when a game matches. The plugin’s live collection honors the configured console filter described in
[Database options](../user/CONFIG.md#database-options).

The plugin is declared with `exportable=False`, because the snapshots are built from web API data, so `frit db export`
refuses to export this database.
