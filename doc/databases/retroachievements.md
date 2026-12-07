# `retroachievements` plugin

This database is provided by the `retroachievements` plugin in the `frit.core.dat.databases`
[plugin module](../user/PLUGINS.md).

## RetroAchievements database

- **Fetch Support**: Conditional
- **Local Discovery**: Not Applicable
- **Remote Lookup**: Conditional
- **Conditions**: Refreshing expired or missing entries requires a
  [RetroAchievements Web API key](../user/CONFIG.md#database-options).
- **Database ID**: `retroachievements`
- **DAT Format**: Not Applicable (managed SQLite cache, described below)
- **Homepage**: <https://retroachievements.org/>

Fetch, parse, and ROM lookup share a cache with one SQLite database per console, stored under `retroachievements/dats/`
in a directory for each Web API origin, together with a catalog of the consoles. The cache also holds response freshness
and validation data. This database does not use a parsed directory. A refresh requests pages of up to 1,000 games,
including all compatible hashes, and commits the complete console inventory together. Match details such as filenames,
labels, and patch URLs are cached when requested. Parsing checks each selected database for reusable pages and runs
`VACUUM` when they account for at least 10% of its pages. The end of a fetch also compacts each updated console database
and, for regular fetches, the catalog.

Regular fetches publish the selected console IDs. A one-off selection such as `db update --match` refreshes only those
consoles and leaves the published selection in place. FRIT does not export the cache because it contains Web API data.
Remote lookup only uses consoles that RetroAchievements hashes can be computed for; the local collection includes every
selected console.
