# Configuring FRIT

The FRIT frontends, the [CLI](cli/README.md) and the [MCP server](mcp/README.md), share one configuration file, handled
by the `frit-config` package. This document describes how that file is found and loaded, and every option it accepts.

## Configuration files

`--config-file FILE` selects a configuration file explicitly. Otherwise FRIT searches its platform-specific user
configuration folder (as returned by `platformdirs`) for `config.yaml`, `config.yml`, `config.toml`, then `config.json`,
and uses the first one found. Without a configuration file, the defaults described below are used.

The file format is selected by the extension: `.yaml` or `.yml` for YAML, `.toml` for TOML, and `.json` for JSON.
The examples in this document use YAML. The other formats use the same structure. FRIT logs a warning for each
unrecognized key and ignores it. Invalid values for recognized keys cause a configuration error.

Relative paths in a configuration file resolve against the directory containing that file, including those in plugin
options that hold paths.

Command-line options override configuration values. `frit config dump yaml`, `toml`, or `json` prints the effective
configuration, including applicable global overrides from the command line.
`frit config get` and `frit config set` (and the MCP `config_get` and `config_set` tools when `mcp.local-files` is
enabled) read and update individual configuration keys or sections using Python/JSON-style key paths, and
`frit config setup` (or MCP `config_setup`) edits a configuration file interactively; see the
[CLI guide](cli/README.md#output-and-configuration) and [MCP guide](mcp/README.md#tools).
`frit config check` loads and validates the configuration file, including its [plugin settings](#plugins), without
running any other command.

The CLI only loads the configuration file for commands that use it. Help, `frit version`, `frit config get --raw`,
`frit config get --default`, `frit config set`, and `frit config setup` do not load it, and `frit config check` only
validates it, so they work even when it is invalid, and the configured logging settings and plugin modules do not apply
to them.

Configuration options that are only used by one frontend are kept in a section named after it (`cli` or `mcp`). All
other options apply to every frontend that uses them.

## Example

This example sets every option other than `plugins` to its default, except where a default depends on the platform:

```yaml
version: 1
concurrency:
  readers: -1
  workers: -1
dats: null
logging:
  file: null
  level: null
exclude-formats:
  rom: []
  patch: []
  container: []
  dat: []
limits:
  max-expanded-size: 16GiB
  patch:
    max-patch-size: 1GiB
    max-decoded-size: 1GiB
    max-output-size: 8GiB
    max-normalization-size: 64MiB
    max-records: 1000000
    max-metadata-size: 1MiB
hashes: [crc32, md5, sha1, sha256, ra_hash, lr_crc, libretro_derived_id]
verify-container-hashes: false
cache:
  path: /var/cache/frit
  dat:
    disk-entries: 1000
    mem-entries: 16
  rom:
    max-size: 512MiB
    min-hash-size: 64KiB
    compression: auto
  file-check-interval: 10
temp-files:
  compression-level: -16
  max-memory-size: 128MiB
state-dir: /var/lib/frit
cli:
  autopatch: true
  units: iec
mcp:
  transport: stdio
  host: 127.0.0.1
  port: 8000
  disabled-tools: []
  max-cat-size: 16MiB
  local-files: true
  max-submission-size: 16GiB
  submission-cache:
    path: null
    max-entries: -1
    max-disk-usage: -1
```

## Value types

- Byte sizes accept nonnegative integers or size strings consisting of a number and an optional unit, such as `64MiB` or
  `1.5GB`. Units are matched ignoring case: `K`, `Ki`, `KiB`, `M`, `Mi`, `MiB`, and so on up to `E`, `Ei`, and `EiB` are
  binary multiples, while `KB`, `MB`, `GB`, `TB`, `PB`, and `EB` are decimal multiples. `B` or no unit means bytes.
- Where an option is described as a limit, `-1` or `null` disables the limit.

## Top-level options

### `version`

Required. The configuration schema version must be the integer `1`. FRIT increases this version only for
backwards-incompatible changes to the configuration schema.

### `concurrency`

Limits on the threads and processes FRIT uses to process data in parallel. Both options accept `-1`, the default, which
selects a default derived from the number of CPUs FRIT may run on, or any nonnegative integer, including values outside
of the range of those defaults.

- `concurrency.readers`: the largest number of threads used for operations such as decompressing CHD hunks, computing
  several ROM digests in one pass, and compressing TorrentZip members, counting the thread that started the operation.
  Hashing RVZ, WIA, GCZ and NFS can use some of those threads to compute digests while the next block is decoded.
  Sequential RVZ and WIA scans can also use available readers to decode groups ahead of the current position.
  Hashing keeps part of the reader budget available for digest workers.
  The default is half the number of CPUs, but at least `2` and at most `8`. `0` and `1` both keep this work on the thread
  that started it. When several operations run at once in one process, such as concurrent MCP tool calls handled in that
  process, they share the threads beyond their own. Together they use at most one less than this many threads in
  addition to the threads running them. Operations started while the others hold all of these threads run on their
  own thread alone.
- `concurrency.workers`: the largest number of worker processes used to process requests and files in parallel, such
  as the DAT files in a directory given to the CLI `dat match`, `dat report`, and `dat cache` commands, the files
  scanned by the CLI `rom report`, `dat report`, `lr report`, and `ra report` commands, and MCP tool calls. The
  default is the number of CPUs, but at most `4`. `0` does this work in the FRIT process itself, while `1` still hands
  it to a single worker process. Each worker process applies `concurrency.readers` on its own.

### `dats`

A default DAT file or directory of DAT files, used by the CLI `dat match` and `dat cache` commands when `DATPATH` is
omitted and by `dat report` as described in the [CLI documentation](cli/README.md#report-on-a-directory-of-roms-against-dats),
by `dat fixdat`, and by the MCP `dat_match`, `dat_cache`, and `dat_report` tools when no DAT is given. The MCP server caches it
in the background when it starts and after each reload, as described in the [MCP documentation](mcp/README.md). Defaults to `null` (unset).

### `logging`

- `logging.file`: a file to write log messages to, including warnings and errors, instead of the console. Defaults to
  `null`, which logs to the console. The `--log-file` option overrides it. Missing directories leading to the file are created when logging
  is enabled, and a file or directory that cannot be created or opened is reported as a usage error.
  Errors about how a command was invoked, including those about the configuration file, are always shown on the console.
- `logging.level`: the lowest level of log messages to emit (`DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`), or
  `NONE` to disable logging, which also hides warnings and errors. Matched ignoring case. Defaults to `null`, which uses
  `WARNING` for the CLI and `INFO` for the MCP server. The `--log-level` option overrides it.

### `exclude-formats`

Lists of format IDs or aliases that are never used, one list for each kind of format: `rom`, `patch`, `container`, and
`dat`. All of them default to empty lists. IDs and aliases are matched ignoring case, and unknown IDs are logged as a
warning and ignored. ROM exclusions filter detection rather than an explicitly selected input format.

These lists are the defaults for the CLI `--exclude-rom-formats`, `--exclude-patch-formats`,
`--exclude-container-formats`, and `--exclude-dat-formats` options and for the corresponding `exclude_*_formats`
arguments of MCP tools.

### `limits`

`limits.max-expanded-size` limits decoded data to 16 GiB by default in both the CLI and the MCP server,
including worker processes. It applies to compressed streams, archive members, and compressed ROM data such as
disc images and compressed files inside disc filesystems. Set it to a byte count or a size string such as `8GiB`.
Use `-1` or `null` to disable the limit.

`limits.patch` configures resource budgets for patch handling. Each option is a limit:

| Option | Default | Limits |
|--------|---------|--------|
| `max-patch-size` | `1GiB` | Size of a patch file |
| `max-decoded-size` | `1GiB` | Size of a decoded patch payload |
| `max-output-size` | `8GiB` | Size of a patched output file |
| `max-normalization-size` | `64MiB` | Size of a ROM normalized before patching |
| `max-records` | `1000000` | Number of records, entries, or windows in a patch; only accepts an integer, not a size string |
| `max-metadata-size` | `1MiB` | Size of a metadata field in a patch |

### `hashes`

A list of the hashes that ROM information reports, from the standard digests `crc32`, `md5`, `sha1`, `sha224`,
`sha256`, `sha384`, `sha512`, `sha3_224`, `sha3_256`, `sha3_384`, `sha3_512`, `blake2b`, `blake2b_256`, `blake2s`, `blake3`,
`shake_128`, `shake_256`, `xxh3_64`, and `xxh3_128`, and the identifiers `ra_hash` (the RetroAchievements hash),
`lr_crc` (the libretro ID), and `libretro_derived_id` (the derived libretro ID).
`crc32` and the digests that Python's `hashlib` module always provides need nothing else.
`blake3` needs the `frit-core[blake3]` extra, and `xxh3_64` and `xxh3_128` need the `frit-core[xxhash]` extra; listing
one of them without its extra installed is an error. `shake_128` and `shake_256` digests are 256 and 512 bits long,
`blake3` digests are 256 bits long, and `xxh3_64` and `xxh3_128` digests are 64 and 128 bits long. Names are matched
ignoring case, and unknown names are an error. Defaults to
`crc32`, `md5`, `sha1`, `sha256`, `ra_hash`, `lr_crc`, and `libretro_derived_id`. Standard digests that are not listed
are neither computed nor reported, for the ROM as a whole and for its components, while the identifiers are
reported as `Skipped`. Container checksums are always reported. The `features` CLI command and MCP tool list the
hash names that can be used with the extras that are installed.

The libretro ID is what RetroArch's database scanner records for the file as it is. RetroArch goes by the extension of
the file, so for a format it does not know, such as an ISZ or GCZ disc image, this is only the CRC32 of the file. The
derived libretro ID is what it would record if the same data were stored in a format it knows, such as the serial number
of the disc. It is the same as the libretro ID for all other formats, and is then not computed separately.

This list is the default for the CLI `rom info --hashes` option and for the `hashes` argument of the MCP `rom_info` and
`rom_report` tools, which can add hashes to it, remove hashes from it, select the default hashes with `default`, or select all
available hashes with `all`. Unlike those, this option does not accept `+` or `-` prefixes, `default`, or `all`.

### `raw-fallback`

Defaults to `true`. Use the `unknown-raw` format for unrecognized files in the CLI commands `rom info`, `dat match`,
`dat report`, and `dat fixdat` and the corresponding MCP tools. A command's explicit option overrides this setting. Disabling it
excludes `unknown-raw` from autodetection even if its plugin priority was lowered. `dat generate`, and `manage` without a
DAT, only use it if their option is given.

### `verify-container-hashes`

Whether digests that a container records for the data it stores are verified before they are used. ZIP and 7-Zip
archives record a CRC32 for each member. When a ROM is stored unchanged as a single archive member, with no patches
applied, its `crc32` is the one the archive records. The same applies to each component of a ROM made of several files,
such as the cue sheet and the tracks of a BIN/CUE disc image in a ZIP archive, if the component is a whole member. The
container checksums list each such CRC32 under the member name.

When this is `false`, the default, the recorded CRC32 is used without reading the member, and its container checksum is
reported with `valid` set to `null`, because it was not checked. A damaged member can then report the CRC32 it should
have instead of the one it has. When this is `true`, the CRC32 is computed from the member data, in the same pass as
the other digests of the ROM, and the container checksum reports whether the two match.

`dat generate` and `dat fixdat` always verify the recorded digests, whatever this option is set to.

Set this option to the boolean `true` or `false`.

### `cache`

`cache.path` sets the directory holding FRIT's caches. It defaults to the user cache directory returned by
`platformdirs` for FRIT. The DAT cache is kept in its `dat-v1` subdirectory. Older versions of FRIT use the `dats`
subdirectory instead, which [`frit cache prune`](cli/README.md#dat-cache) deletes.

`cache.dat` configures the [DAT cache](cli/README.md#dat-cache):

- `cache.dat.disk-entries`: the largest number of DATs kept in the disk cache. When a new DAT would exceed it, DATs that
  were not used lately are removed until 95% of it is left. A nonnegative integer; defaults to `1000`. A warning is
  logged when a directory of DAT files that is matched against or cached, including the `dats` path by the MCP server,
  holds more DATs than this, as they cannot all stay cached and some are parsed again each time they are used.
- `cache.dat.mem-entries`: limits memory use while matching. Each DAT in the `frit-dat-cache-v1` format, including DATs
  from the disk cache and the parsed data of managed databases, and each RetroAchievements snapshot in the
  `frit-ra-json` format keeps at most this many chunks of up to 100 entries in memory, and at most this many other DATs
  have their entries loaded at once. It is also the default of the `mem_entries` option of every database plugin (see
  [Database options](#database-options)). A positive integer; defaults to `16`.

`cache.rom` configures the [ROM cache](#rom-cache):

- `cache.rom.preload` controls how `manage` warms the cache for new outputs. Use `none` to skip pre-loading,
  `reuse` (the default) to transfer known results, or `full` to scan outputs that need more results.
- `cache.rom.max-size`: the size at which FRIT starts to remove old entries, given like the sizes under
  [`limits`](#limits). `0` turns the cache off. By default, or with `-1` or `null`, it is 1% of the size of the
  filesystem holding the cache, but at least 256 MiB and at most 1 GiB.
- `cache.rom.min-hash-size`: hashes of data smaller than this are not stored, as computing them again takes about as long
  as looking them up. `0` stores all hashes. Defaults to `64KiB`.
- `cache.rom.compression`: whether the metadata of ROMs is compressed. The default, `auto`, uses Zstd level 1 for
  metadata larger than 512 bytes if this saves at least 1% of its size. `always` compresses all metadata, and `never`
  none. Entries that are already stored can be read with any setting.

`cache.rom-info` has the settings of the ROM info cache, which the ROM cache has replaced. `cache.rom-info.disk-entries: 0`
still turns the ROM cache off, unless `cache.rom.max-size` is set. Other values of `disk-entries` have no effect, and FRIT
logs a warning about them. `cache.rom-info.compression` is only used if `cache.rom.compression` is not set.

`cache.file-check-interval` sets the smallest interval, in milliseconds, between checks of whether a file that FRIT
keeps open in memory for reuse, or a patch file applied to it, has changed on disk. Within this time of the last check,
the data already in memory is reused without looking at the file again, so a change made in that time may not be
noticed until it passes. A nonnegative number; `0` checks the file every time it is used. Defaults to `10`.

#### ROM cache

FRIT keeps what it finds out about local ROMs in the `rom` subdirectory of `cache.path`: the format, the archive member
and the patches that belong to a path, and the hashes, including those of tracks and patched data that are matched against
DATs. `rom info` and the `rom_info` tool of the MCP server also keep the metadata. The next time, FRIT neither detects the
format nor computes a hash again, unless it is missing. Hashes are shared by all commands that load the same data, for
example `dat report` and `manage`. The [CLI](cli/README.md#rom-cache) and [MCP](mcp/README.md#rom-cache) documentation
lists the commands and tools that use the cache.

- **Size.** Without metadata, 256 MiB holds about 240,000 ROMs with four hashes each. Metadata takes about as much space
  again for each ROM, and is limited to half of the cache. If the cache is full, FRIT mostly removes entries that were
  not used for a long time. If a collection is larger than the cache, only a part of it is found there each time, so
  raise the limit if you use such a collection often. If the cache is far above its limit, for example after the limit
  was lowered, FRIT logs a warning and cleans it up, which can take a few seconds. The file only gets smaller when
  `frit cache prune` is run.
- **Changed files.** An entry is used as long as the ROM, the other files that it needs, and the patches found next to
  it have the same size, modification time, and inode. A change that keeps all three is not noticed, and FRIT then
  uses the old results, so `manage` can copy the file under the wrong name. Set a new modification time in this case.
  `rom verify` never uses the cache.
- **Moved files.** Entries belong to the path of a file, so files that were moved or renamed are hashed again.
- **Changed settings.** Changes to the configuration of a plugin, including its decryption keys, make the entries of all
  ROMs outdated. If only priorities are changed, the hashes are kept, and preferred extensions make no difference. The
  cache holds a digest of the configuration, and not the configuration.
- **Network filesystems.** By default, the database of the cache uses the `WAL` journal mode, which does not work if
  several systems use the same database, and SQLite does not always notice this. If the cache directory is on a network
  filesystem, set [`sqlite.journal_mode`](#sqlite) to another mode, such as `DELETE`, or set `cache.path` to a local
  directory.
- **Problems.** If the cache cannot be read or written, FRIT logs a warning, and works without it.

### `sqlite`

A mapping of journaling settings for SQLite databases created by FRIT.

- `journal_mode` accepts `null`, `DELETE`, `TRUNCATE`, `PERSIST`, `MEMORY`, and `WAL`. It defaults to `null`, which lets
  each database use its own default mode. That is `WAL` for the [ROM cache](#rom-cache), and `TRUNCATE` on Windows and
  `DELETE` on other platforms for all others. Any other value applies to all databases. `MEMORY` keeps the rollback journal in memory, so it cannot
  be used for recovery after a crash. `WAL` may improve performance, but it does not work on some filesystems, including
  network filesystems. If SQLite reports that `WAL` is not available, FRIT logs a warning and uses the platform's mode
  listed above instead. SQLite does not always notice this on network filesystems, so choose another mode for them.
  If another process is using a database when FRIT tries to change its mode, the database keeps the mode it has. See
  [SQLite's WAL documentation](https://sqlite.org/wal.html).
- `journal_size_limit` sets the size in bytes to which SQLite trims a retained rollback journal or WAL file when it resets
  the file. It defaults to `0`, which trims the file to zero bytes. Use `-1` to leave its size unlimited.

### `temp-files`

FRIT stores intermediate data, such as decompressed archive members and the output of patches, in temporary files.
Each one is kept in memory until it grows larger than `temp-files.max-memory-size`, and then spills over to a
temporary directory on disk, where its data is compressed with zstd.

- `temp-files.compression-level`: the zstd compression level of the data stored on disk. Higher levels use less disk
  space and more CPU time, negative levels trade more disk space for speed, and `0` selects the default level of zstd.
  An integer within the range that zstd accepts; defaults to `-16`.
- `temp-files.max-memory-size`: the largest size of a temporary file kept in memory before it spills over to disk. A
  byte count or size string; `0` stores every temporary file on disk. Defaults to `128MiB`. A few operations that
  know how much memory their data needs use a limit of their own instead.

Each temporary file uses the values in effect when it is created, so when the MCP server reloads its configuration,
temporary files that are already open keep their old values.

### `state-dir`

The directory holding the databases that FRIT manages with [database plugins](../databases/README.md), each in a
subdirectory named after its ID. Defaults to the user state directory returned by `platformdirs` for FRIT. It is the
default of the `state_dir` option of every database plugin, as described in [Database options](#database-options).

### `plugins`

Selects the plugin modules to load and configures their plugins. See [the plugin documentation](PLUGINS.md) for what
plugins are.

`plugins` maps absolute Python module names to the settings for the plugins in that module, keyed by plugin ID:

```yaml
plugins:
  example_package.frit_plugins:
    some-plugin:
      option: value
    other-plugin: false
  unwanted_package.frit_plugins: false
```

A plugin set to a mapping receives it as its configuration, and plugins that are not listed, or are set to `true` or
`{}`, are loaded without configuration. Setting a module or plugin to `false` or `null` prevents it from being loaded. A
module set to `true` or `{}` has all of its plugins loaded without configuration. Plugin modules advertised by installed
packages are also loaded unless disabled here. Plugin modules are loaded when the configuration is loaded, and the
frontend exits with a configuration error if a listed module cannot be loaded; failures to load advertised modules that
are not listed are logged as warnings. A plugin whose options it does not accept fails to load, which is logged as an
error. A plugin that its module does not provide, or that fails because of a problem in its code, is logged as a
warning. `frit plugins` does not load plugin modules, so it lists modules that cannot be loaded instead of failing.

`frit config check` reports listed modules that cannot be loaded and plugin options that are not accepted as errors, and
plugins that their module does not provide as warnings. It imports the modules that are not disabled to check them, and
checks that the [format priorities](#format-priorities) and [preferred extensions](#preferred-extensions) of each plugin
only list formats that the plugin provides, and that these formats can use the extensions, but
does not load the plugins, so problems that plugins only find when they are loaded, such as formats of different plugins
that share an ID or alias and are given the same priority, are not reported.

FRIT's [built-in plugins](PLUGINS.md#built-in-plugins) are configured and disabled in the same way. For example, this
disables the Sony PlayStation 2 formats and all built-in patch formats:

```yaml
plugins:
  frit.core.formats:
    sony_ps2: false
  frit.core.file.patch: false
```

The `frit-dat-cache-v1` DAT format used by the DAT cache cannot be disabled. A warning is logged when a kind of format
is first used if no formats of that kind, other than ones that cannot be disabled, are available. Patch files whose
format is disabled are ignored when looking for softpatches.

#### Database options

Every [database plugin](PLUGINS.md#databases) accepts the following options (see the
[database catalog](../databases/README.md) for the supported databases):

- `state_dir`: the directory holding the data of the database, in a subdirectory named after its ID. Defaults to
  [`state-dir`](#state-dir).
- `source_url`: the URL the database is fetched from, replacing its default URL. Defaults to `null`, which uses the
  default URL.
- `discover_paths`: a list of paths searched for a local copy of the database when it has not been fetched, replacing
  the default locations. Defaults to `null`, which searches the default locations.
- `mem_entries`: the largest number of chunks of up to 100 entries that each DAT in the parsed data of the database keeps
  in memory while matching. A positive integer, or `null` for the built-in default of `16`. Defaults to
  [`cache.dat.mem-entries`](#cache).

The built-in `bizhawk` plugin of `frit.core.dat.databases` is fetched from the GitHub contents API listing of the game
database directory of the BizHawk repository,
`https://api.github.com/repos/TASEmulators/BizHawk/contents/Assets/gamedb?ref=master`, by default; a `source_url` must
return a listing in the same form. Before it is fetched, it uses the first of its `discover_paths` that is a game
database file or a directory holding `gamedb.txt`, which by default are the `gamedb` directories of the usual BizHawk
installs.

The built-in `fbneo` plugin of `frit.core.dat.databases` reads the Logiqx DATs of the FinalBurn Neo libretro core. It
is fetched from the GitHub contents API listing of the `dats` directory of its repository,
`https://api.github.com/repos/libretro/FBNeo/contents/dats?ref=master`, by default; a `source_url` must return a
listing in the same form. Before it is fetched, it uses the DATs in its `discover_paths`, files or directories searched
recursively; there are none by default. It also accepts this option:

- `pattern`: a case-sensitive shell glob matched against each DAT filename, such as
  `'FinalBurn Neo (ClrMame Pro XML, Arcade only).dat'`. Defaults to `'*'`. The pattern applies to local discovery and
  fetches, and fetching removes previously fetched DATs that no longer match it.

The built-in `libretro` plugin of `frit.core.dat.databases` is fetched from RetroArch's default database archive,
`https://buildbot.libretro.com/assets/frontend/database-rdb.zip`, by default. Before it is fetched, it uses the first of
its `discover_paths` that holds RDB files, which by default are the directories where RetroArch keeps its database.

- `pattern`: a case-sensitive shell glob matched against archive member basenames during extraction. Defaults to `null`,
  which extracts every file. CLI `db update --match` and MCP `db_update` with `match` override it for one update.
  Local discovery is unaffected by this filter, but previously extracted RDB files that it excludes are removed when
  the database is fetched.

The built-in `lost_level_archive` plugin of `frit.core.dat.databases` reads Logiqx DATs from the
[Lost Level Archive repository](https://github.com/televandalist/lost-level-archive). By default it uses a sparse Git
checkout when `git` is available and downloads the repository ZIP otherwise. ZIP downloads require the `remote` extra.
A configured `source_url` selects a different repository ZIP and uses the ZIP download path. Before the first fetch,
the plugin can discover loose DATs under configured `discover_paths`.

- `pattern`: a case-sensitive shell glob matched against each DAT filename. Defaults to `'*'`.
- `include_legacy`: include DATs under `Legacy DATs` as well as the current DATs. Defaults to `false`.
- `force_zip`: download the repository ZIP even when Git is available. Defaults to `false`.

The built-in `mame` plugin of `frit.core.dat.databases` reads the machine list of a locally installed copy of MAME by
running `mame -listxml`, so it cannot be fetched and does not accept `source_url`. It uses the first of its
`discover_paths` that is a MAME executable or a directory holding one, which by default are the directories on `PATH`
followed by the usual MAME install locations, including the commands that Flatpak exports on Linux. It also accepts
this option:

- `pattern`: a MAME shell glob matched against short machine names, such as `'pacman*'`, passed to `mame -listxml` to
  list only the matching machines, or `null` for every machine. Defaults to `null`. Patterns cannot start with `-`.
  The database is parsed again when the pattern changes.

The built-in `nointro` plugin of `frit.core.dat.databases` reads No-Intro's Regular and Parent/Clone XML DATs.
It downloads the selected pack from [DAT-o-MATIC](https://datomatic.no-intro.org/index.php?page=download&s=64&op=daily).
An interactive CLI update asks you to review and accept DAT-o-MATIC's published terms. FRIT records acceptance in
the database state directory and asks again when the published terms change. Non-interactive updates can use a
current acceptance recorded by the CLI in the same state directory.

Use `source_url` for another HTTP or HTTPS ZIP, or `source_path` for a local ZIP. Before importing a ZIP,
the plugin can use matching loose DATs from files or directories in `discover_paths`.

- `pattern`: a case-sensitive shell glob matched against each DAT filename. Defaults to `'*'`.
- `parent_clone`: selects Parent/Clone XML DATs when `true` (the default) or Regular XML DATs when `false`.
- `include_source_code`: include DATs in No-Intro's Source Code category. Defaults to `false`.
- `include_unofficial`: include DATs in the Unofficial category. Defaults to `true`.
- `include_non_redump`: include DATs in the Non-Redump category. Defaults to `true`.
- `include_non_game`: include DATs in the Non-Game category if the source contains them. Defaults to `false`.
- `source_path`: path to a local ZIP to import, or `null` to download the DAT pack. Defaults to `null`.
  Use either `source_path` or `source_url`.

The variant, category, and filename filters apply to imported ZIPs and loose DATs, using No-Intro's original
filenames. After changing the selection, update a previously imported archive to apply the change.

The built-in `redump` and `tosec` plugins of `frit.core.dat.databases` read Logiqx DATs. Both accept the following
options:

- `discover_paths`: DAT files or directories searched recursively when no archive has been fetched. There are no
  default discovery paths.
- `source_url`: an HTTP or HTTPS URL for a ZIP containing DAT files. When neither `source_url` nor `discover_paths`
  is set, or when `systems` is set, Redump downloads each selected system's DAT linked from
  <https://redump.info/downloads>. TOSEC defaults to the official 2025-03-13 complete DAT pack.
- `pattern`: a case-sensitive shell glob matched against each DAT's filename, without its directory. Defaults to
  `'*'`, which includes all DAT files. The pattern applies to local discovery and archive updates. After changing
  the pattern, update a previously fetched archive to apply the change.

The `redump` plugin also accepts `systems`, a list of Redump system codes, such as `PSX` for the Sony PlayStation,
whose DATs are downloaded from redump.info. The codes are the last part of each system's DAT link on the downloads
page and are not case-sensitive. Defaults to `null`, which downloads every system. Use either `systems` or
`source_url`.

For example, this downloads only the Sony PlayStation and PlayStation 2 DATs:

```yaml
plugins:
  frit.core.dat.databases:
    redump:
      systems: ['PSX', 'PS2']
```

This uses local Redump DATs and includes only Sony PlayStation DATs:

```yaml
plugins:
  frit.core.dat.databases:
    redump:
      discover_paths: ['/path/to/redump']
      pattern: 'Sony - PlayStation - Datfile*.dat'
```

The built-in `retroachievements` plugin of `frit.core.dat.databases` caches RetroAchievements Web API data in SQLite.
Its `source_url` replaces the API base URL, `https://retroachievements.org`. Each API origin has its own cache.
The plugin accepts these options:

- `api_key` is the RetroAchievements Web API key used to refresh the cache. Obtain a key from
  <https://retroachievements.org/settings?tab=applications>. CLI `--api-key` and MCP `api_key` override it for lookups and reports.
- `max_outstanding_requests` limits concurrent API requests through the plugin. It defaults to `4` and must be at least `1`.
- `requests_per_second` limits the rate of API requests. It defaults to `4` and must be greater than zero and at most 64.
- `consoles` selects the IDs to fetch, parse, and query, such as `[4, 10, 11]`. It defaults to `null` for no filter.
  The CLI `db update --match` option and MCP `db_update` `match` argument select consoles for one update.
- `max_cache_ttl_seconds` caps the lifetime of cached responses in seconds. It defaults to `null` for no cap.
  FRIT honors a response's `Cache-Control: max-age`. Without that directive, the console catalog and inventory pages
  expire after seven days and per-game hash details expire after 24 hours. A cap of `0` revalidates entries on every use.

FRIT sends `If-Modified-Since` when an endpoint supplies `Last-Modified` and logs an INFO message when it receives HTTP 429.

Relative paths in the `state_dir` and `discover_paths` options of database plugins, and in the `source_path` option of
`nointro`, resolve against the directory of the configuration file.
See the [CLI database documentation](cli/README.md#databases) for how the databases are used.

For example, this sets the API key and fetches the libretro database from a mirror:

```yaml
plugins:
  frit.core.dat.databases:
    retroachievements:
      api_key: your-api-key
    libretro:
      source_url: https://mirror.example/database-rdb.zip
```

#### Neo Geo layout catalog

The `snk_neosd` plugin accepts `layout_dat`, a path to a local DAT, which may be relative to the directory of the
configuration file. The default is `null`, which uses the bundled
MAME chip layouts. The configured DAT replaces the recognized set list in both directions.

```yaml
plugins:
  frit.core.formats:
    snk_neosd:
      layout_dat: /data/neo-geo.dat
```

The DAT must use an enabled DAT format and contain complete game entries with chip names, sizes and CRC32 or SHA-1.
Entries matching a bundled chip set can rename its files while retaining its board wiring. Other entries use conventional
numbered socket labels and linear banks with paired C lanes. FRIT skips unusable entries. A missing dependency, unreadable
DAT or catalog with no usable layouts causes conversion to fail. Reload the plugin to reread an edited DAT.

#### DSi Common Key

The built-in `frit.core.formats` plugin `nintendo_ds` accepts `dsi_common_key`, an optional hexadecimal string encoding
16 bytes. It defaults to `null`. Set it to the common key corresponding to the installable TAD files you want to read.
The title metadata remains available without a key. Whitespace and uppercase hexadecimal digits are accepted.
Invalid values are logged at `WARNING` level and treated as `null`.
Reopen a TAD after changing the configured key.

```yaml
plugins:
  frit.core.formats:
    nintendo_ds:
      dsi_common_key: null
```

#### Wii Common Key

The built-in `frit.core.formats` plugin `nintendo_wii` accepts `wii_common_key`, an optional hexadecimal string encoding
16 bytes, defaulting to `null`. It enables decryption of the encrypted partitions of Wii ISO, GCZ, CISO, and WBFS
images. RVZ, WIA, and NFS images store their partitions decrypted, so they do not require this key.
Whitespace and uppercase hexadecimal digits are accepted. Invalid values are logged at `WARNING` level and treated as
`null`; the plugin and its formats remain available. The supplied key is not included in the warning.

```yaml
plugins:
  frit.core.formats:
    nintendo_wii:
      wii_common_key: null
      wii_korean_common_key: null
      vwii_common_key: null
```

For WAD archives, ticket indices 0, 1, and 2 select `wii_common_key`, `wii_korean_common_key`, and `vwii_common_key`
respectively. All three settings accept the same hexadecimal encoding. Reopen a WAD to use updated keys.

FRIT resolves Wii keys from the active plugin manager when opening a ROM. Configuration reloads update the keys used
for subsequent opens in that manager.

Key changes affect only newly constructed ROM objects. An existing ISO object opened without a key does not gain
decrypted partitions when a key is added. Objects opened with a key retain their partition streams and derived title
keys when the key changes, is removed, or the plugin is unloaded; their already computed hashes and filesystem views are
not refreshed. Reopen the ROM to apply a new key. Removing the configured key does not revoke access through existing
objects.

#### PSP NPDRM keys

The built-in `sony_psp` plugin can decrypt fixed-key NPUMDIMG archives inside PSP PBP disc images. Supply all six KIRK
and AMCTRL values as 32-digit hexadecimal strings. Each defaults to `null`. Whitespace and uppercase hexadecimal digits are accepted.
Incomplete or invalid settings produce a warning without exposing the supplied values. Reopen an image to apply changed keys.

```yaml
plugins:
  frit.core.formats:
    sony_psp:
      kirk_38: null
      kirk_39: null
      kirk_63: null
      amctrl_1cd4: null
      amctrl_1ce4: null
      amctrl_1cf4: null
```

#### Conversion options

Some ROM formats have options that control how files in them are written, such as the compression. `frit rom format info`
lists them as `conversion_options`, with their types, defaults, and descriptions. Plugins that provide ROM formats,
including all of the built-in ones, accept a `conversion` option that sets other defaults for the formats that they
provide:

```yaml
plugins:
  frit.core.formats:
    sega_saturn:
      conversion:
        sega-saturn-cue:
          line-ending: crlf
          bin-layout: rom
```

The options apply to all conversions to the format, whichever format the source has, unless another value is given for a
conversion with `frit rom convert --flag`, `frit manage --convert-option`, or the arguments of the MCP tools. Formats
must be given by their canonical ID, not an alias. The plugin fails to load if an ID it does not provide, an unknown
option, or a value that is not valid is given, and `frit config check` reports it. Options that take a list of strings
also accept an empty list.

The built-in formats have these options:

- CUE sheets and GDI sheets have `line-ending`, which is `lf`, `crlf`, or `native` for the line ending of the system
  that FRIT runs on. It defaults to `lf`.
- CUE sheets have `bin-layout`, which is `track` for a BIN file for each track, `session` for each session of the disc,
  or `rom` for a single BIN file. The two areas of a GD-ROM count as sessions. FRIT only
  knows the sessions of CDI and NRG images, and treats other discs as a single session. It defaults to `track`.
- GDI sheets have `bin-layout`, which is `track`, `area` for a file for each area of the GD-ROM, or `rom`. It defaults
  to `track`. MAME and `chdman` ignore the offsets in GDI sheets that the other layouts need, and cannot use the
  result. Those layouts also omit the data of pregaps between tracks in the same file, which GDI sheets cannot describe.
- CHD images have `codecs`, which is a list of up to four compression codecs, or `[]` for an uncompressed image, and
  `hunk-size`, which is the size in bytes of the parts of the image that are compressed independently. CDs and GD-ROMs
  use `["cdlz", "cdzl", "cdfl"]` and `19584` by default, and need a multiple of 2448 bytes. DVDs, hard disks, and raw
  images use `["lzma", "zlib", "huff", "flac"]` and `4096`. They need a multiple of 2048 bytes for DVDs and 512 bytes
  for the others, and cannot use the codecs with names starting with `cd`.
- The generic CHD format (`unknown-chd`) also has `chd-type`, which is `cd`, `gd`, `dvd`, `hd`, or `raw`. It defaults to
  the type matching the source. The size and codecs are then checked for each conversion instead of when the
  configuration is loaded, unless this is set as well.
- RVZ images have `compression`, which is `none`, `bzip2`, `lzma`, `lzma2`, or `zstd` and defaults to `zstd`,
  `compression-level`, which is 1 to 9 for `bzip2`, 0 to 9 for `lzma` and `lzma2`, or 1 to 22 for `zstd`, and
  `block-size`, which is a power of two of at least `32768` below 2 MiB (`2097152`), or a multiple of 2 MiB. The block
  size defaults to `131072`, as in Dolphin.
- Compressed 3DS images, such as ZCCI, have `compression`, which can only be `zstd`, `compression-level`, which is 1 to
  22, and `block-size`, which is a power of two of at most 1 GiB (`1073741824`) and defaults to `262144`.
- QCOW2 images have `compression`, which is `none`, `zlib`, or `zstd` and defaults to `zstd`, `compression-level`, which
  is 1 to 9 for `zlib` or 1 to 22 for `zstd`, and `cluster-size`, which is a power of two from `512` to `2097152` and
  defaults to `65536`. Images using `zstd` need QEMU 5.1 or later.
- TeleDisk (TD0) images have `compression`, which is `none`, or `advanced` for the advanced compression of
  TeleDisk 2.x. It defaults to `none`.

Compression levels default to that of the algorithm, and cannot be set for images without compression.

```yaml
plugins:
  frit.core.formats:
    sony_ps2:
      conversion:
        sony-playstation-2-chd:
          codecs: ["zstd"]
          hunk-size: 8192
    nintendo_wii:
      conversion:
        nintendo-wii-rvz:
          compression: lzma2
          compression-level: 9
```

#### Deprecated conversion options

Earlier versions of FRIT had separate plugin options for CHD and RVZ images. They still work, but log a warning if they
are set to anything but their default. The options in `conversion` take precedence over them:

| Deprecated option | Replacement in `conversion` |
|-------------------|-----------------------------|
| `chd_cd_compression` | `codecs` for the formats that hold a CD or GD-ROM |
| `chd_cd_hunk_size` | `hunk-size` for the formats that hold a CD or GD-ROM |
| `chd_dvd_compression` | `codecs` for the formats that hold a DVD |
| `chd_dvd_hunk_size` | `hunk-size` for the formats that hold a DVD |
| `rvz_compression` | `compression` for the RVZ format |
| `rvz_block_size` | `block-size` for the RVZ format |

#### Format priorities

Plugins that provide formats, including all of the built-in ones, accept a `priorities` option mapping the IDs of
formats provided by the plugin to the autodetection priorities they use instead of the priority they normally have.
Formats must be given by their canonical ID, not an alias, and the plugin fails to load if an ID it does not provide is
listed. Lower numeric priorities are preferred when several formats match a file equally well and take precedence when
several formats share an ID or alias. When distinct formats tie for the best match at the same priority, autodetection
reports each of them. Their relative order may depend on plugin load order. If formats sharing an ID or alias end up
with the same priority, the plugin that is loaded later fails to load.

The default priorities of the built-in formats follow these tiers. Most formats use the tier's value; formats that need
to be told apart from the others in their tier use values 10, 20, and so on above or below it:

| Priority | Formats |
|----------|---------|
| 300 | Formats that inherently consist of a directory or archive, including all container formats |
| 400 | Multi-file formats, such as CUE sheets |
| 500 | Formats that none of the other tiers apply to |
| 700 | Generic media formats, such as audio and video discs |
| 800 | Formats that are only ever detected by heuristics |
| 900 | Formats that are only ever detected by their file extension |
| 1000 | Fallback formats |
| 9999 | Final fallback, used by `unknown-raw` |

9999 is the highest allowed priority. Setting a format to 9999 puts it in the final tier. For ROM formats, commands with
the raw fallback enabled check this tier when no earlier format reports `POSSIBLE_MATCH` or better and the input, if an
archive, has exactly one file. Container, patch, and DAT formats in this tier are never autodetected. Explicitly naming
a format in this tier checks it regardless of these conditions. Lowering the priority of `unknown-raw` below 9999 makes
it eligible for autodetection in every command unless excluded.

When more than one tier applies to a format, it uses the tier with the highest value. For example:

```yaml
plugins:
  frit.core.formats:
    nintendo_nes:
      priorities:
        nintendo-entertainment-system-ines: 10
```

Filename parsing plugins also accept `priorities`, keyed by naming format ID. The built-in plugin IDs `nointro`,
`redump`, and `tosec` provide the naming format IDs `no-intro`, `redump`, and `tosec`, respectively. Their default
priorities are 500, 490, and 500. Every enabled parser is tried, and the ROM's `filename` information lists the
results of all parsers that match, in ascending numeric priority order and then by naming format ID. The highest allowed
priority is also 9999, but parsers with that priority are still tried. Parsers sharing an ID use the lowest numeric
priority; equal-priority duplicate IDs fail the later plugin load. For example, this lists No-Intro results before Redump
results:

```yaml
plugins:
  frit.core.file.naming:
    nointro:
      priorities:
        no-intro: 10
```

Disabling an individual naming plugin removes that naming convention from detection. Disabling the whole
`frit.core.file.naming` module removes all built-in naming conventions; third-party naming plugins can still provide
filename information. If no enabled parser matches, the ROM's `filename` information is an empty list.

#### Preferred extensions

Some formats have several file extensions. When FRIT chooses the name of a file that it writes, such as for a ROM that
`frit manage` converts, it uses the preferred extension of the format. Plugins that provide ROM, patch, container, or DAT
formats, including all of the built-in ones, accept a `preferred_extensions` option that maps the IDs of formats provided by
the plugin to the extensions to use instead. For example, this gives big-endian Nintendo 64 ROMs the extension `.n64`:

```yaml
plugins:
  frit.core.formats:
    nintendo_n64:
      preferred_extensions:
        nintendo-64-native: .n64
```

Formats must be given by their canonical ID, not an alias, and extensions with their leading dot. `frit rom format info`, and
the same command for the other kinds of formats, lists the extensions that can be used as `output_extensions`, and shows the
one in use as `preferred_extension`. The plugin fails to load if an ID it does not provide or another extension is given. The
option has no effect for formats that FRIT cannot write, and it does not change which files are recognized. Names that you
give yourself are always used as they are.

If a format of a third-party plugin has several extensions but no preferred one, FRIT uses the shortest, or the first one by
name if several are equally short, and logs a warning. Setting the option for the format avoids the warning.

## CLI options

The `cli` section only applies to the CLI.

- `cli.autopatch`: whether ROMs are automatically softpatched with discovered patches. Only `true` (the default) or
  `false` are accepted. The `--autopatch` and `--no-autopatch` options override it.
- `cli.units` controls the units used for sizes in human CLI output. `iec` (the default) chooses automatically between
  bytes and powers of 1024, up to TiB. `iso` chooses automatically between bytes and powers of 1000, up to TB.
  Set `bytes`, `kiB`, `MiB`, `GiB`, `TiB`, `kB`, `MB`, `GB`, or `TB` to use a fixed unit. The global `--units`
  option overrides this setting.

## MCP server options

The `mcp` section only applies to the MCP server.

- `mcp.transport`: the default transport, `stdio` (the default) or `http`, which selects streamable HTTP. The
  `--transport` option overrides it, and also accepts `streamable-http` (the same as `http`) and `sse`.
- `mcp.host`: the host the HTTP transports listen on. Defaults to `127.0.0.1`. The `--host` option overrides it.
- `mcp.port` sets the HTTP listening port to an integer from 1 through 65535. It defaults to `8000`. The `--port`
  option overrides it within the same range.
- `mcp.disabled-tools`: names of tools to disable. Disabled tools are omitted from discovery and cannot be called.
  Defaults to an empty list. Names are matched exactly. Names that are not tools of the MCP server are ignored, and are
  logged as a warning when the server starts or reloads its configuration and reported as warnings by
  `frit config check`.
- `mcp.max-cat-size`: a limit on how many bytes of file data a tool returns in one call, which applies to `rom_fs_cat`,
  `container_cat`, and every tool that returns a file as Base64 data, such as `rom_convert`, `container_create`,
  `container_convert`, `patch_apply`, `patch_create`, `patch_convert`, and `db_export`. Defaults to `16MiB`.
- `mcp.local-files` (`mcp.local_files` in Python) allows tools to open files on the server by path.
  It defaults to `true` for stdio and `false` for network transports, including when `--transport` overrides the configuration.
  Enabling it for a network transport logs a warning because anyone with access to the MCP server socket can access
  any files that the account running the server can access.
  Set it to `false` for clients that should only submit Base64 uploads. The `features` tool reports it as `local_files`.
  While it is `false`, tools that only work with server-local files, such as `rom_report` and `db_update`, are
  disabled; see the [MCP documentation](mcp/README.md).
- `mcp.max-submission-size`: a limit on the size of each file submitted to a tool, after Base64 decoding. Larger files
  are rejected before they are decoded. Defaults to `16GiB`.
- `mcp.submission-cache` configures the disk cache of
  [submitted files](mcp/README.md#submitting-files-and-reading-results). Files are kept after the calls using them, so
  later calls with the same file reuse it, and the least recently used files are deleted once the cache exceeds either
  of its limits. Files in use are never deleted, even while the cache exceeds its limits. The cache may be shared by
  several MCP servers.
  - `mcp.submission-cache.path`: the directory holding the cache. Defaults to `null`, which uses the `mcp-submission`
    subdirectory of `cache.path`.
  - `mcp.submission-cache.max-entries`: the largest number of files kept. A nonnegative integer, or `-1` or `null`, the
    default, for twice the number of worker processes set by `concurrency.workers`, or `2` when it is `0`.
  - `mcp.submission-cache.max-disk-usage`: a byte size limiting the total size of the files kept. `-1` or `null`, the
    default, uses 10% of the size of the filesystem holding the cache, but at most `64GiB`.

### Reloading

The MCP server watches its configuration file, or each file it would search for when none was given, and reloads the
configuration and plugins when one changes. On platforms that support it, `SIGUSR1` also triggers a reload, and `SIGHUP`
reopens the log file, for use with log rotation.

A reload loads the configuration and applies the changes to the `plugins` section, loading, unloading, and reloading
plugin modules and plugins as needed. If either step fails, the error is logged and the server keeps running. Otherwise,
the new configuration takes effect, including changes to logging, to disabled tools, and to the submission cache, and
connected clients are notified when the list of tools changes. Files already in the submission cache are kept, and the
worker processes are replaced once the calls running in them finish, so that new ones use the new configuration. A
running [job](mcp/README.md#organizing-collections) is cancelled as soon as the new configuration has been loaded, and
has to be started again. Changes to `mcp.transport`, `mcp.host`, and `mcp.port` only take effect when the server is
restarted, which is logged as a warning.
