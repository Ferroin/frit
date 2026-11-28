# AGENTS.md: database plugin implementations

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

They apply to the built-in database plugins under `frit.core.dat.databases`.

## Registration

- Built-in database plugins MUST subclass `frit.core.dat.plugin.DatabasePlugin` and MUST be provided in the
  `FRIT_PLUGINS` mapping of `frit.core.dat.databases`, keyed by a plugin ID matching the plugin module name (such as
  `libretro` for `frit.core.dat.databases.libretro`).
- `tests/core/test_builtin_formats.py` MUST be kept in sync when built-in database plugins are added, removed, or
  renamed.

## Updates

- Every update option supported by a database plugin MUST be configurable through that plugin's configuration.
- Database plugins SHOULD provide a way to filter which consoles, platforms, or files are fetched, as appropriate
  for the database.

## Documentation

- `doc/databases/` MUST be kept in sync with the database plugins implemented in `frit.core.dat.databases`. Any commit
  that adds, removes, or changes a built-in database plugin's support, fetch behavior, local discovery, remote lookup
  support, conditions, database ID, DAT format, or homepage MUST update both its entry in `doc/databases/` and its row
  in the summary table in `doc/databases/README.md` to match, following the rules in `doc/databases/AGENTS.md`, in
  addition to `doc/user/PLUGINS.md` and `doc/user/CONFIG.md` when applicable.
