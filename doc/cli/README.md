# Using the FRIT CLI

Install `frit-cli` in a Python 3.15 or newer environment. Run `frit --help` to see command groups,
`frit rom --help` for ROM operations, or `frit rom fs ls --help` for a specific command.
Groups also provide a `help` subcommand, such as `frit rom help info`.

## Inspect a ROM

```sh
frit version
frit rom format detect game.nes
frit --output-format json rom info dump --no-autopatch game.nes
frit rom info sha256 --no-autopatch game.nes
```

Format detection returns a mapping keyed by format ID; each value contains `match` (the detection level) and `name`.
For supported formats and their limitations, see the [format catalog](../formats/README.md).
`frit rom format info FORMAT_ID` describes one format, including available conversion information.
When loading a ROM, ambiguous detection may prompt you to choose a format; supply `--format FORMAT_ID` to avoid that prompt.

ROM information, conversion, and filesystem commands support softpatching. Automatic patch discovery is enabled by default.
Use `--no-autopatch` to inspect the original image, and repeat `--patch FILE` to apply patches explicitly.
`--patch-format FORMAT_ID` selects a supplied patch's format. Explicit patches still apply with `--no-autopatch`.

## Output and configuration

Global options precede the command group, for example `frit --output-format json rom info dump game.nes`.
`--output-format` accepts `human` (default), `yaml`, `json`, and `json-terse`.
Human output is intended for interactive use and is not stable across versions; scripts should select another format.
YAML includes document markers, JSON is indented, and JSON-terse is compact. Mapping key order is not guaranteed.
Filesystem `cat` always emits raw bytes; configuration dump commands always emit their named format.
Commands that write files generally print nothing on success. Check the exit status; errors are reported on stderr.

`--config-file FILE` selects a YAML, TOML, or JSON configuration file. Otherwise FRIT searches its platform-specific user configuration
folder for `config.yaml`, `config.yml`, `config.toml`, then `config.json`, using the first found file; without one it uses defaults.
Command-line options override configuration values. Relative paths in a configuration resolve against that file's directory.
`--log-level` and `--log-file` control logging; the default log level is `NONE`.

```yaml
version: 0
max-threads: 4
cli:
  autopatch: false
exclude-formats:
  rom: []
  patch: []
  container: []
  dat: []
limits:
  patch:
    max-patch-size: 1GiB
    max-decoded-size: 1GiB
    max-output-size: 8GiB
    max-normalization-size: 64MiB
    max-records: 1000000
    max-metadata-size: 1MiB
```

`limits.patch` configures resource budgets for patch handling; byte-size fields accept nonnegative integers or size strings (such as `64MiB`),
and `-1` or `null` disables any limit.

`max-threads` limits the number of threads used for parallel processing, such as decompressing CHD hunks. It accepts a positive integer,
and `-1` or `null`, the default, uses one thread for each CPU FRIT may run on.

`keys.wii-common-key` accepts a 32-character hexadecimal string (16 bytes) used to decrypt Wii Optical Disc image partitions.

`plugins` selects plugin modules, which can provide additional ROM, patch, container, and DAT formats. It maps absolute Python module
names to the settings for the plugins in that module, keyed by plugin ID:

```yaml
plugins:
  example_package.frit_plugins:
    some-plugin:
      option: value
    other-plugin: false
  unwanted_package.frit_plugins: false
```

A plugin set to a mapping receives it as its configuration, and plugins that are not listed, or are set to `true` or `{}`, are loaded
without configuration. Setting a module or plugin to `false` or `null` prevents it from being loaded. A module set to `true` or `{}` has
all of its plugins loaded without configuration. Plugin modules advertised by installed packages are also loaded unless disabled here.
Plugin modules are loaded at startup, and FRIT exits with a configuration error if a listed module cannot be loaded; failures to load
advertised modules that are not listed are logged as warnings. Formats provided by plugins can be used anywhere format IDs are accepted.

FRIT's built-in formats are also provided by plugins, which are loaded unless disabled in the same way:

| Plugin module | Formats | Plugin IDs |
|---------------|---------|------------|
| `frit.core.formats` | ROM | One per platform module, named `<manufacturer>_<module>`, such as `nintendo_nes` or `sony_ps1` |
| `frit.core.file.patch` | Patch | One per format module: `bps`, `bsdiff`, `ips`, `ppf`, `rup`, `ups`, `vcdiff`, `xdelta1` |
| `frit.core.file.container` | Container | One per format module: `bzip2`, `gzip`, `rar`, `seven_zip`, `xz`, `zip`, `zstd` |
| `frit.dat.formats` | DAT | One per format module: `clrmamepro`, `logiqx`, `ra_json`, `libretro_rdb` |

Plugins that provide formats, including all of the built-in ones, accept a `priorities` option mapping the IDs of formats provided by
the plugin to the autodetection priorities they use instead of the priority they normally have. Formats must be given by their
canonical ID, not an alias, and the plugin fails to load if an ID it does not provide is listed. Formats with a lower priority are
checked first, are preferred when several formats match a file equally well, and take precedence when several formats share an ID or
alias. If formats sharing an ID or alias end up with the same priority, the plugin that is loaded later fails to load. For example:

```yaml
plugins:
  frit.core.formats:
    nintendo_nes:
      priorities:
        nintendo-entertainment-system-ines: 10
```

For example, this disables the Sony PlayStation 2 formats and all built-in patch formats:

```yaml
plugins:
  frit.core.formats:
    sony_ps2: false
  frit.core.file.patch: false
```

The `frit-dat-cache-v0` DAT format used by the DAT cache cannot be disabled. A warning is logged when a kind of format is first used if
no formats of that kind, other than ones that cannot be disabled, are available. Patch files whose format is disabled are ignored when
looking for softpatches.

`dats` specifies a default DAT file or directory of DAT files used by `dat match` when `DATPATH` is omitted. Relative paths resolve
against the configuration file's directory.

`cache.path` sets the directory holding FRIT's caches. It defaults to the user cache directory returned by `platformdirs` for FRIT,
and relative paths resolve against the configuration file's directory. `cache.dat` configures the [DAT cache](#dat-cache):

```yaml
cache:
  path: /var/cache/frit
  dat:
    disk-entries: 1000
    mem-entries: 16
```

`frit config dump yaml`, `toml`, or `json` prints the effective configuration, including applicable global overrides.
Where offered, `--exclude-rom-formats`, `--exclude-patch-formats`, `--exclude-container-formats`, and `--exclude-dat-formats`
take comma-separated IDs.
They default to the corresponding configuration lists; `none` clears the list. IDs and aliases are matched ignoring case, and unknown IDs,
whether given on the command line or in the configuration, are logged as a warning and ignored. ROM exclusions filter detection rather than an explicitly
selected input format. Use each command's help to see which exclusions it accepts.

## Commands

Arguments in capitals are values you supply; options are omitted here for readability.

| Command | Purpose |
| --- | --- |
| `version` | Print the installed version. |
| `rom format list` | List ROM format IDs; `--aliases` includes aliases. |
| `rom format info FORMAT_ID` | Describe a ROM format. |
| `rom format detect ROMFILE` | Detect ROM formats. |
| `rom info dump ROMFILE` | Dump ROM metadata. |
| `rom info crc ROMFILE` | Print CRC32. |
| `rom info md5 ROMFILE` | Print MD5. |
| `rom info sha1 ROMFILE` | Print SHA-1. |
| `rom info sha256 ROMFILE` | Print SHA-256. |
| `rom info rahash ROMFILE` | Print the RetroAchievements hash; unsupported formats fail. |
| `rom info lrid ROMFILE` | Print the libretro ID. |
| `rom convert INPUTFILE OUTPUTFORMAT OUTPUTFILE` | Convert a supported input to a supported output format. |
| `rom fs ls ROMFILE PATH` | List a directory or the specified file. |
| `rom fs stat ROMFILE PATH` | Report entry metadata. |
| `rom fs cat ROMFILE PATH` | Write raw file bytes to stdout. |
| `rom fs cp ROMFILE PATH DESTINATION` | Copy files or trees without overwriting existing files. |
| `patch format list` | List patch format IDs; `--aliases` includes aliases. |
| `patch format info FORMAT_ID` | Describe a patch format and generation flags. |
| `patch format detect PATCHFILE` | Detect patch formats. |
| `patch info PATCHFILE` | Dump patch metadata. |
| `patch check INPUTFILE PATCHFILE` | Verify the input using information embedded in the patch. |
| `patch apply INPUTFILE PATCHFILE OUTPUTFILE` | Apply a patch to a new output file. |
| `patch create FORMAT INPUTFILE OUTPUTFILE PATCHFILE` | Compare original and modified files and create a new patch. |
| `patch convert FORMAT INPUTFILE PATCHFILE OUTPUTFILE` | Convert a patch for the given input into a new patch file. |
| `patch auto list INPUTFILE` | List discovered patches in application order. |
| `patch auto apply INPUTFILE OUTPUTFILE` | Apply discovered patches to a new output; fail if none can be applied. |
| `container format list` | List container format IDs; `--aliases` includes aliases. |
| `container format info FORMAT_ID` | Describe a container format. |
| `container format detect CONTAINERFILE` | Detect container formats. |
| `container info CONTAINERFILE` | Dump container metadata. |
| `dat format list` | List DAT format IDs; `--aliases` includes aliases (when `frit.dat` is installed). |
| `dat format info FORMAT_ID` | Describe a DAT format (when `frit.dat` is installed). |
| `dat format detect DATFILE` | Detect DAT formats (when `frit.dat` is installed). |
| `dat info DATFILE` | Dump DAT metadata (when `frit.dat` is installed). |
| `dat match [DATPATH] ROMFILE` | Match a ROM against a DAT file or directory of DAT files (when `frit.dat` is installed). |
| `config dump yaml` / `toml` / `json` | Print effective configuration in the named format. |
| `cache stat` | Report the number of entries and total apparent size in bytes of each cache (when `frit.dat` is installed). |
| `cache prune` | Remove outdated and excess cache entries and report how many were removed and how many bytes were freed (when `frit.dat` is installed). |

Detection commands accept repeatable `--format FORMAT_ID`, `--all` to show all detection statuses,
`--ignore-extensions`, and `--quiet` to use only the exit status. Detection failure is nonzero.
Unlike loading commands, detection commands do not select a format interactively.
Hash commands print raw strings in human mode and strings in structured modes.

Patch apply, create, convert, and auto apply require their destination file not to exist.
Patch create and convert support repeatable `--flag NAME[=VALUE]` generation options; consult the target format information.
ROM conversion availability depends on the input and output format pair.

See the [filesystem guide](rom-fs.md) for virtual paths, extraction examples, metadata, and copy behavior.


## DAT cache

DAT files loaded from the filesystem by `dat info` and `dat match` are stored in a disk cache in the `dats` subdirectory of
`cache.path`, in the `frit-dat-cache-v0` format. Later commands load them from the cache, which is much faster than parsing the
original files. DATs inside archives are cached by their path within the archive. A cached DAT is only used while the file it was
loaded from (or the archive holding it) is no newer than the cache entry; an outdated entry is removed and the DAT is parsed again.
The cache index records, for each entry, the path and format of the DAT and when the entry was written and last used.

Before a new DAT is cached, space is freed: entries for DAT files that no longer exist are removed first, then entries that are missing
any of their files, and then the least recently used entries, until no more than `cache.dat.disk-entries` DATs (default 1000) remain.
`cache prune` runs the same steps without making room for a new entry.

`cache.dat.mem-entries` (default 16) limits memory use while matching. Each DAT in the `frit-dat-cache-v0` format, including DATs from
the disk cache, keeps at most that many chunks of up to 100 entries in memory, and at most that many other DATs have their entries
loaded at once. Matching against a cached DAT only reads the chunks that can hold a match, checking chunks already in memory first.

```sh
frit --output-format json cache stat
frit cache prune
```

## RetroAchievements

Install the `dat` extra (`frit-cli[dat]`) to enable `ra lookup` and `ra offline`.
`ra hash ROMFILE` is equivalent to `rom info rahash ROMFILE` and is available without the extra.

```sh
frit ra hash game.nes
frit ra lookup --source remote --api-key YOUR_KEY game.nes
frit ra offline --api-key YOUR_KEY
frit ra lookup --source local game.nes
frit ra offline /path/to/ra_db --api-key YOUR_KEY
```

`ra lookup` accepts all ROM loading, softpatching, and format exclusion options of `rom info dump`.
It returns the `dat match` structure: `matched`, `matches`, and `errors`. Match records include game ID,
achievements, leaderboards, points, hash details, and support status. No match returns `matched: false` with a successful exit status.
Lookup failures return a nonzero status.

```yaml
version: 0
retroachievements:
  api-key: YOUR_KEY
  local-db: ra_db
```

`retroachievements.api-key` supplies the web API key; `--api-key` overrides it for either lookup or offline dumping.
Obtain a key from <https://retroachievements.org/settings?tab=applications>.
Remote lookup and offline dumping require a key; local lookup does not.

`retroachievements.local-db` defaults to `ra_db` beneath the user state directory returned by `platformdirs` for FRIT.
Configured relative paths resolve against the configuration file's directory.
`ra offline [PATH]` uses this configured directory when PATH is omitted; an explicit relative PATH resolves against the working directory.
Dumping refreshes per-console snapshots and includes hash details, making additional rate-limited requests for individual games.
A full dump can take a long time. The command prints nothing on success.

Without `--source`, lookup uses `local` when the configured database contains at least one numerical console directory;
otherwise it uses `remote`. Explicit `--source local` never falls back to the network. A missing console snapshot returns no matches;
an absent database directory or invalid snapshot produces an error.
