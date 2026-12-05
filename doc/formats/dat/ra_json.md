# `ra_json` plugin

This format is provided by the `ra_json` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## RetroAchievements snapshot

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Detection**: Index header
- **File Extensions**: `.json`
- **Format ID**: `frit-ra-json`

A FRIT snapshot format holding the RetroAchievements games for one console. FRIT loads a standalone snapshot from its
`index.json` file, which must
start with a `format` key set to `frit-ra-json`, and its entries are read from compressed chunk files in the same
directory as they are needed. At most [`cache.dat.mem-entries`](../../user/CONFIG.md#cache) chunks are kept in memory at once. A file matches
fully when both its content and its extension match, and partially when only its content matches. Each hash of a game
is one entry, with that hash as its only file. The database is named after the console, with the console ID and the
time the snapshot was created as extra metadata.

## Managed RetroAchievements cache

The RetroAchievements database plugin stores each console's games and hashes in a SQLite database. The cache also holds
response freshness and validation data. FRIT manages these files through the database plugin and its
[configuration](../../user/CONFIG.md#database-options).
