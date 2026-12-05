# `retroachievements` plugin

This database is provided by the `retroachievements` plugin in the `frit.core.dat.databases`
[plugin module](../user/PLUGINS.md).

## RetroAchievements database

- **Fetch Support**: Conditional
- **Local Discovery**: Not Applicable
- **Remote Lookup**: Conditional
- **Conditions**: Refreshing expired or missing entries requires the `remote` extra (`frit-core[remote]`) and a
  [RetroAchievements Web API key](../user/CONFIG.md#database-options).
- **Database ID**: `retroachievements`
- **DAT Format**: [Managed SQLite cache](../formats/dat/ra_json.md#managed-retroachievements-cache)
- **Homepage**: <https://retroachievements.org/>

Fetch, parse, and ROM lookup share a cache with one SQLite database per console. A refresh requests pages of up to
1,000 games, including all compatible hashes, and commits the complete console inventory together. Match details such
as filenames, labels, and patch URLs are cached when requested. Parsing checks each selected database for reusable pages
and runs `VACUUM` when they account for at least 10% of its pages.

Regular fetches publish the selected console IDs. A one-off selection such as `db update --match` refreshes only those
consoles and leaves the published selection in place. An upgrade starts with an empty SQLite cache. FRIT does not export
the cache because it contains Web API data.
