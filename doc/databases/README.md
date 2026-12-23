# Managed databases

Database plugins let FRIT manage local copies of ROM databases and query remote database APIs directly, so that you do
not need to supply DAT files by hand. They are provided by the `frit.core.dat.databases`
[plugin module](../user/PLUGINS.md) and third-party plugins, and are separate from the
[file and DAT format catalog](../formats/README.md). The database ID `all` is reserved for the `db:all` selection.

Each managed database has an ID used to select it in commands and tools such as [`frit db`](../user/cli/README.md#databases),
[`frit dat match --db`](../user/cli/README.md#report-on-a-directory-of-roms-against-dats),
[`db_list`](../user/mcp/README.md#databases), and [`dat_match`](../user/mcp/README.md#tools). Fetched files and parsed
DAT caches are kept in a subdirectory named after the database ID inside [`state-dir`](../user/CONFIG.md#state-dir):
fetched files are stored under `<db_id>/dats/`, and parsed [`frit-dat-cache-v0`](../formats/dat/frit_cache.md#frit-dat-cache)
generations are stored under `<db_id>/parsed/`. Databases whose files must be used together, such as `bizhawk`,
`fbneo`, and `libretro`, store their fetched files under `<db_id>/fetched/` instead, in a new generation directory for
each fetch, of which the one named by `current.json` there is used, so that the files can be replaced while they are
open on any platform. Files fetched by earlier versions of FRIT into `<db_id>/dats/` are moved there automatically the
next time the database is updated, exported, or cleaned, and are used until then. Plugins may store their data differently; for example,
`retroachievements` keeps SQLite caches under `retroachievements/dats/` and has no parsed directory. When a database
has not been fetched yet, FRIT can use a local copy found on the system if the plugin supports local discovery. See
[Database options](../user/CONFIG.md#database-options) for how managed databases are configured.

In the summary table below, `Remote Fetch` means FRIT can download a local copy of the database, `Local Discovery` means FRIT
can use an existing local copy outside its state directory when nothing has been fetched, and `Remote Lookup` means FRIT
can query the database over the network without fetching a local copy first. These columns describe what the
managed database interface can do with each database.

The table uses these symbols:

- ✅: supported.
- ❌: not supported.
- ⚠️: conditionally supported. The functionality needs specific configuration options or optional packages. The
  `Conditions` item in the database's details says what is needed and what is unavailable without it.
- —: not applicable.

Details of each database can be found by following the link for that database in the table below. Supported built-in
databases are documented in a file named after the plugin providing them, and databases that are not supported yet are
documented in [UNSUPPORTED.md](./UNSUPPORTED.md).

Remote operations require the `remote` extra (`frit-core[remote]`).

| Database | Remote Fetch | Local Discovery | Remote Lookup |
|:--- |:---:|:---:|:---:|
| [BizHawk game database](./bizhawk.md#bizhawk-game-database) | ✅ | ✅ | — |
| [FinalBurn Neo database](./fbneo.md#finalburn-neo-database) | ✅ | ⚠️ | — |
| [libretro database](./libretro.md#libretro-database) | ✅ | ✅ | — |
| [Lost Level Archive database](./lost_level_archive.md#lost-level-archive-database) | ✅ | ⚠️ | — |
| [MAME database](./mame.md#mame-database) | ❌ | ✅ | — |
| [No-Intro database](./nointro.md#no-intro-database) | ⚠️ | ⚠️ | — |
| [Redump database](./redump.md#redump-database) | ✅ | ⚠️ | — |
| [RetroAchievements database](./retroachievements.md#retroachievements-database) | ⚠️ | — | ⚠️ |
| [TOSEC database](./tosec.md#tosec-database) | ✅ | ⚠️ | — |
