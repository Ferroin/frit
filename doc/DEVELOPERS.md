# Using FRIT as a Python module

FRIT requires Python 3.15 or newer. Both standard and free-threaded CPython builds are supported.

This document introduces FRIT's distributions, package structure, runtime dependencies, and primary entry points for
Python callers. Detailed API documentation for modules, classes, and functions is maintained in the docstrings and
comments of the Python code.

For related topics, see:

- [Plugin development](PLUGIN_DEVELOPMENT.md) for writing format, naming, and database plugins.
- [Building a standalone executable](packaging.md) for building PEX executables.
- [Configuration](user/CONFIG.md) and [FRIT plugins](user/PLUGINS.md) for frontend configuration and built-in plugins.
- [File formats](formats/README.md) and [Managed databases](databases/README.md) for supported formats and databases.

## Distributions and namespace layout

FRIT is distributed as a set of independently publishable distributions that share the `frit` namespace package (along
with the nested `frit.frontend` and `frit.native` namespace packages). None of `frit`, `frit.frontend`, or `frit.native`
define an `__init__.py` module of their own. Every distribution shares the same version number, exposed as
`frit.core.__version__` and `frit.core.version.VERSION`, and cross-package dependencies within `frit` require matching
versions.

All packages ship `py.typed` markers (and `.pyi` stubs for compiled extensions) for static type checking.

| Distribution | Import package | Role |
| --- | --- | --- |
| [`frit-core`](../packages/frit-core/) | `frit.core` | Core library implementing format detection, ROM and header parsing, hashing, verification, conversion, containers, patching, filename parsing, DATs, and plugins. |
| [`frit-config`](../packages/frit-config/) | `frit.config` | Configuration file discovery, validation, and plugin loading for frontends; depends on `frit-core`. |
| [`frit-frontend-cli`](../packages/frit-frontend-cli/) | `frit.frontend.cli` | Command-line interface providing the `frit` command; depends on `frit-core`, `frit-config`, and `frit-frontend-common`. |
| [`frit-frontend-mcp`](../packages/frit-frontend-mcp/) | `frit.frontend.mcp` | Model Context Protocol server providing the `frit-mcp` command; depends on `frit-core`, `frit-config`, and `frit-frontend-common`. |
| [`frit-frontend-common`](../packages/frit-frontend-common/) | `frit.frontend._common` | Internal helpers shared by the frontends. Has no stable public interface; do not depend on it directly; depends on `frit-core` and `frit-config`. |
| [`frit-native-7z`](../packages/frit-native-7z/) | `frit.native.seven_zip` | Optional Cython bindings to the official 7-Zip archive engine for reading and writing 7-Zip archives and reading ARJ, CAB, and XAR archives. |
| [`frit-native-chd`](../packages/frit-native-chd/) | `frit.native.chd` | Optional Rust V3–V5 CHD reader and V5 CHD writer. |
| [`frit-native-dat`](../packages/frit-native-dat/) | `frit.native.dat` | Optional Rust parser for Logiqx and MAME `listxml` XML DAT files and FDAT files. |
| [`frit-native-dolphin`](../packages/frit-native-dolphin/) | `frit.native.dolphin` | Optional Rust helpers for RVZ packing, WIA PURGE decoding, Wii hash group and sector processing, and Wii NFS decryption. |
| [`frit-native-ecm`](../packages/frit-native-ecm/) | `frit.native.ecm` | Optional Rust Error Code Modeler (ECM) sector decoder and checksum calculator. |
| [`frit-native-lhasa`](../packages/frit-native-lhasa/) | `frit.native.lhasa` | Optional Cython bindings to `lhasa` for reading LHA/LZH, LArc, and PMarc archives. |
| [`frit-native-struct`](../packages/frit-native-struct/) | `frit.native.struct` | Optional Rust codecs for byte permutations, BEATS integer decoding, and compound binary fields. |
| [`frit-native-zip`](../packages/frit-native-zip/) | `frit.native.zip` | Optional Cython `zlib` 1.1.3 and `zstd` 1.5.5 compressors for reproducible TorrentZip and RVZSTD archives. |

Applications that only need FRIT's library functionality should depend on `frit-core` (with any desired optional extras)
and import from `frit.core`. Applications that also want to read FRIT's user configuration files and apply configured
plugin settings can additionally depend on `frit-config` and import from `frit.config`.

`frit.core` and `frit.native` never import from `frit.config` or `frit.frontend`, and `frit.config` never imports from
`frit.frontend` or `frit.native`. Every `frit.native` package is optional and tailored to `frit.core`; callers normally
enable them through `frit-core` extras rather than importing `frit.native` directly.

## Package structure

### `frit.core`

`frit.core` is organized into the following subpackages and modules:

- `frit.core.registry`: global autodetection registries (`FORMAT_REGISTRY`, `CONTAINER_REGISTRY`, and `PATCH_REGISTRY`).
- `frit.core.plugin`: plugin base classes (`FritPlugin`, `FormatPlugin`), `PluginManager`, `PLUGIN_MANAGER`, entry-point
  discovery (`discover_plugin_modules()`), and module-level plugin loading helpers.
- `frit.core.features`: `native_features()`, reporting which `frit.native` extensions are importable and any active
  CPU-specific hardware acceleration backends.
- `frit.core.threads`: process-wide cooperative thread limit (`set_max_threads()`, `get_max_threads()`,
  `reserve_threads()`, and `map_parallel()`).
- `frit.core.verify`: integrity and structure verification (`verify_rom()` and `verify_container()`).
- `frit.core.struct`: declarative binary structure definitions (`Data`, `CompoundData`) and byte-order transforms.
- `frit.core.file`: cached, thread-safe file opening with container and softpatch handling (`open_file()`,
  `FileObjectInfo`, `SharedFileView`, and `hold_open_files()`).
  - `frit.core.file.node`: `pathlib.Path`-like filesystem abstraction (`Node`, `File`, `Directory`, `Container`,
    `Archive`, `CompressedFile`, `WritableContainer`, and `get_node()`) providing transparent access to archives and
    compressed files.
  - `frit.core.file.container`: built-in container format implementations and plugin module (`REGISTRY` aliases
    `CONTAINER_REGISTRY`).
  - `frit.core.file.patch`: patch base classes (`PatchFormat`, `Patch`, `CreatablePatch`, `PatchLimits`), `load_patch()`,
    autopatch discovery and application (`autopatch_candidates()`, `autopatch_names()`, `apply_autopatches()`), and built-in patch plugins
    (`REGISTRY` aliases `PATCH_REGISTRY`).
  - `frit.core.file.naming`: filename convention parsers (`NameInfo`, `REGISTRY`) for No-Intro, Redump, and TOSEC names.
  - `frit.core.file.expansion`: process-wide decompressed size limit (`set_max_expanded_size()`,
    `get_max_expanded_size()`, and `ExpansionLimitError`).
  - `frit.core.file.tempfile`: compressed temporary storage (`CompressedTempFile`, `SpooledCompressedTempFile`) and
    their default memory rollover and compression settings.
- `frit.core.rom`: ROM model classes and media helpers.
  - `frit.core.rom.base`: `ROM`, `CompoundROMFormat`, `ROMPart`, `ROMFile`, `ROMFSImage`, `ROMFSDir`, `ROMFSFile`,
    `ROMMedia`, `ROMView`, and `ViewDerivation`.
  - `frit.core.rom.flat`, `frit.core.rom.optical`, `frit.core.rom.magnetic`, `frit.core.rom.helpers.executable`, and
    `frit.core.rom.helpers.riff`: base classes and readers for cartridge/flat images, optical disc images (including
    CHD, RVZ, WIA, ISO, BIN/CUE, GDI, CDI, MDS/MDF, NRG, TOC, CloneCD, and ECM), magnetic disk images, executables, and
    RIFF containers.
  - `frit.core.rom.trim`: `TrimRules`, with which a format says how to restore the padding that was trimmed from its ROMs,
    `Padding`, `PaddedPart`, and `padded_crc32()`. `ROM.padding_candidates()` returns what the padding of a ROM could be, and
    `ROM.untrimmed_view()` the full data for one of these candidates.
  - `frit.core.rom.cartridge.rom_weaver`: `read_footer()` and `Footer` for the footer that Rom Weaver adds to the ROMs it
    trims, and `RomWeaverFlatROM`, the base class for the formats of such files.
  - `frit.core.rom.optical.sheet`: `referenced_names()`, which returns the names of the files that a CUE, GDI, TOC, CCD, or
    MDS file refers to without opening them.
  - `frit.core.rom.optical.block`, `frit.core.rom.optical.isz`, `frit.core.rom.optical.bootable_cd`, and
    `frit.core.rom.optical.retroarch`: shared readers for disc images stored as decoded blocks and UltraISO ISZ
    images, loading of bootable CD images, and the disc identification of RetroArch's database scanner.
  - `frit.core.rom.systems`: system-specific data and identification shared by the ROM formats of several
    manufacturers.
  - `frit.core.rom.magnetic.disk` and `frit.core.rom.magnetic.tape`: shared readers for magnetic disk images (D88,
    CPCEMU DSK, HxC MFM, and TeleDisk) and tape images and recordings (CSW, TZX, and Creative Voice File).
  - `frit.core.rom.helpers`: shared readers for other kinds of files found in ROMs, including executables
    (`frit.core.rom.helpers.executable`), RIFF containers, PARAM.SFO files, sound rips, ZIP game packages, and playlists.
  - `frit.core.rom.heuristics`: shared heuristics for detecting ROM images without a recognizable header.
  - `frit.core.rom.header`: header parsing primitives and validation exceptions.
  - `frit.core.rom.validated`: `ValidatedImage`, the base class for flat images whose layout is validated within bounds.
  - `frit.core.rom.fs`: embedded filesystem implementations (ISO 9660, UDF, FAT, Nitro, CTR, XDVDFS, OperaFS, CD-RTOS,
    CP/M, and N88-BASIC) and virtual-root path resolution (`frit.core.rom.fs.access`).
  - `frit.core.rom.hash`: `Hashes`, `FullHash`, `DeferredHash`, `select_hashes()`, and `available_hashes()`.
    `verify_recorded_hashes()` verifies the checksums recorded by archives for one block of code, and
    `set_verify_recorded_hashes()` for the whole process.
    `Hashes.known()` returns the hashes computed so far as `HashValue` objects, and `Hashes.preload()` uses such values
    for the same data instead of computing them again.
    `Hashes.match_digests()` returns the digests of one of `ROM.match_views`, or of a view from
    `ROM.untrimmed_view()`, and keeps them with the others. `Hashes.compute_within()` runs all computations in a given
    context manager while it is active, for example to record the files that they read.
  - `frit.core.rom.convert`: `ROMConverter`, `ConversionOption`, and conversion helpers.
  - `frit.core.rom.cache`: `ROMDiskCache`, a disk cache of the formats, hashes, and metadata of ROMs that threads and
    processes can share. `lookup()` and `lookup_many()` return a `LookupResult` for each `LookupRequest`, and `store()`
    takes `ROMResult` objects, which `flush()` writes. `commit()` writes synchronously and reports how many results
    were committed. A cached `HashValue` has a size of `None`, while a newly computed hash records the actual byte count.
    The caller builds the keys, and decides with an
    `EnvironmentCheck` whether an entry made in another `RecordEnvironment` can still be used. If the cache grows to 105%
    of its limit, it is cleaned up before anything else is stored, which the `on_cleanup` callback is told about.
    `stat()` returns a `ROMCacheStats` with the number of entries and the size. `prune()` removes entries of files that
    were changed or deleted, brings the cache below its limit, compacts the database, and returns a
    `ROMCachePruneResult`. With `check`, it also looks for damage. The frontends use it through
    `frit.frontend._common.rom_cache`, where `LoadSettings` builds the keys, `cached_rom()` loads a ROM if needed, and
    `cached_roms()` does this for several ROMs that are used together. Scans use it through `cached_scan()` and
    `scan_batch()` in `frit.frontend._common.scan`.
- `frit.core.formats`: built-in ROM format implementations organized by manufacturer or category, and the built-in ROM
  format plugin module (`REGISTRY` aliases `FORMAT_REGISTRY`).
  - `frit.core.formats.platform`: the `Platform` enumeration that identifies the platforms of the built-in ROM formats.
  - `frit.core.formats._plugin`: the plugin classes and configuration of the built-in ROM format plugins that take
    configuration (CHD, DS, NeoSD, PSP, RVZ, and Wii).
- `frit.core.dat`: ROM database parsing, caching, and matching (`REMOTE_AVAILABLE`).
  - `frit.core.dat.base` and `frit.core.dat.types`: `ROMDatabase`, `FileDatabase`, `MemoryDatabase` for databases made
    from entries in memory, `DatabaseEntry`, `EntryItem`, and metadata types.
  - `frit.core.dat.registry`: `DATABASE_REGISTRY` for DAT format detection and lookup.
  - `frit.core.dat.filter` and `frit.core.dat.intl`: `EntryFilter`, which selects entries of ROM databases with lists of
    patterns to include and to exclude, the `FieldPattern`, `AnyOf`, `AllOf`, and `Not` patterns it is built from, and
    helpers that build the patterns of the ROM filtering options of igir (`parse_regex()`, `parse_regexes()`,
    `name_pattern()`, `category_pattern()`, `region_pattern()`, and `language_pattern()`). `entry_regions()` and
    `entry_languages()` return the regions and languages of an entry.
  - `frit.core.dat.write`: `WritableDatabase`, `WriteReport`, `convert_database()`, `convert_collection()`, and
    `filter_entries()` for writing ROM databases as DAT files, optionally only the entries an `EntryFilter` selects, and
    converting them between DAT formats.
  - `frit.core.dat.match`: `MatchSubject`, `ROMMatcher`, `DatabaseMatch`, `MatchKind`, `required_items()`, and
    `is_checkable()`, which returns whether a file of an entry can match any data by the selected hashes.
  - `frit.core.dat.assembly`: `GameAssembler`, `match_records()`, `MatchRecord`, and `AssembledGame` for finding the DAT
    entries that several ROMs complete together, and `EntryCoverage` for the files that are missing from each entry.
  - `frit.core.dat.collection` and `frit.core.dat.diskcache`: `DatabaseCollection` (scanning directories or archives of
    DATs and matching against them together, optionally only against the entries an `EntryFilter` selects, with
    `FilteredMatches` holding the matches it leaves out) and `DiskCache` (persistent `frit-dat-cache-v1` cache, with an
    SQLite index that threads and processes can share). `load()` and `load_cached()` mark databases as used right away,
    and `delete_old_cache()` deletes the cache of versions without that index.
  - `frit.core.dat.plugin`: `DatabasePlugin` and `database_plugins()` for managed databases.
  - `frit.core.dat.formats` and `frit.core.dat.databases`: built-in DAT format plugins and managed database plugins.
  - `frit.core.dat.retroachievements` and `frit.core.dat.libretro`: RetroAchievements lookup/SQLite cache support and
    libretro database helpers.
- `frit.core.types`: foundational base classes and types, including `FRITException` (`frit.core.types.exceptions`),
  `FRITWarning` and its subclasses (`frit.core.types.warnings`), `FormatBase`, `FormatMatch`, `AutodetectionRegistry`,
  and `PRIORITY_*` constants (`frit.core.types.format`), and `ObjectInfo` (`frit.core.types.info`).
- `frit.core.sqlite`: `connect()` and `set_sqlite_settings()` for SQLite databases with the journal mode the user chose
  or the default of each database, which `get_journal_mode()` returns, and `clock_scan()`, which decides which rows of a
  cache to remove with the CLOCK rule.
- `frit.core.filelock` and `frit.core.util`: cross-process advisory `FileLock`, which can be acquired with a timeout and
  abandoned by a child process after a fork (`abandon()`), stream locking (`stream_lock()`), atomic
  output helpers, bounded reads of binary records (`read_bounded()`, `skip_bounded()`, `le_int()`, and `iter_chunks()`), and
  `raise_open_file_limit()`.

### `frit.config`

`frit.config` re-exports its public interface at the package root from four submodules, with feature reporting in a
fifth:

- `frit.config.model`: immutable Pydantic configuration models (`Config` and section models).
- `frit.config.loader`: `config_dir()`, `find_config_file()`, `load_config()`, `load_config_file()`, and `ConfigError`.
- `frit.config.keys`: Python/JSON-style configuration key path parsing, model alias canonicalization, formatting, and
  read-only lookup (`parse_config_key()`, `canonicalize_config_key()`, `format_config_key()`, `resolve_config_key()`,
  `ListWriteOp`, and `ConfigKeyError`).
- `frit.config.plugins`: `load_plugin_modules()` and `reload_plugin_modules()`, applying a `Config`'s `plugins`,
  `state_dir`, and DAT cache settings to a `PluginManager`.
- `frit.config.features`: `feature_report()`, summarizing native extensions, DAT configuration, available hashes, and
  plugin configuration requirements.

## Dependencies

### Required dependencies

`frit-core` depends on Python's standard library (including Python 3.15's `compression.zstd` and builtin `frozendict`)
and the following third-party packages:

- `cryptography`: cryptographic primitives used by encrypted ROM and container formats.
- `defusedxml`: safe XML parsing for XML-based DAT and metadata formats when the native DAT parser is absent or falls
  back to Python.
- `lz4`: LZ4 decompression used by compressed disc and container formats.
- `msgpack`: compact serialization used by internal caches.
- `py7zr`: pure-Python fallback for reading 7-Zip archives when `frit-native-7z` is not installed.
- `pycountry`: ISO country and language lookups for header and naming metadata.
- `pyyaml`: YAML serialization for `ObjectInfo.yaml` and YAML-based metadata.
- `rarfile`: fallback RAR archive reader when `rars` is not installed (extracting RAR payloads through `rarfile` also
  requires an external backend tool such as `unrar`, `unar`, or `bsdtar` on `PATH`).

`frit-config` additionally requires `platformdirs`, `pydantic`, and `pyyaml`.

The frontends add interface-specific dependencies:

- `frit-frontend-common` requires `pyyaml` and `tomli-w`.
- `frit-frontend-cli` requires `osc7501`, `pyyaml`, `rich`, `rich-click`, and `tomli-w`. Its optional `mount` extra
  installs `mfusepy` on non-Windows platforms for FUSE mounting (Windows uses Dokany 2.x through `ctypes`), and its
  `native` and `remote` extras install `frit-core[native]` and `frit-core[remote]`.
- `frit-frontend-mcp` requires `mcp`, `pyyaml`, `rich-click`, `starlette`, `tomli-w`, `uvicorn`, and `watchfiles`, and
  provides `native` and `remote` extras that install `frit-core[native]` and `frit-core[remote]`.

### Optional extras of `frit-core`

Every native extension and optional library used by `frit-core` is exposed as an extra on `frit-core`. `frit.core`
remains functional without them, falling back to Python implementations where available or omitting features that
require an extra:

| Extra | Installs | Effect and behavior when absent |
| --- | --- | --- |
| `7z` | `frit-native-7z` | Reads and writes 7-Zip archives and reads ARJ, CAB, and XAR archives with the official 7-Zip engine. Without it, 7-Zip archives are read-only via `py7zr`, and ARJ, CAB, and XAR archives are detected but cannot be read. |
| `blake3` | `blake3` | Enables `blake3` digest calculation in `frit.core.rom.hash`. |
| `chd` | `frit-native-chd` | Accelerates V3–V5 CHD reading, V5 CHD writing, and CD sector processing in Rust. Python implementations are used when absent. |
| `dat` | `frit-native-dat` | Accelerates Logiqx and MAME `listxml` XML DAT parsing and FDAT parsing in Rust. Falls back to the Python parsers when absent, when XML features outside the native subset are used, and for FDAT files that are invalid or outside the native subset, so that errors are reported the same way. |
| `dolphin` | `frit-native-dolphin` | Accelerates RVZ reading and writing, WIA PURGE decoding, Wii partition hash group and sector processing, and Wii NFS decryption in Rust. Python implementations are used when absent. |
| `ecm` | `frit-native-ecm` | Accelerates ECM disc image sector reconstruction and checksums in Rust. Python implementations are used when absent. |
| `lha` | `frit-native-lhasa` | Enables reading LHA/LZH, LArc, and PMarc archives, which are detected but cannot be read when absent. |
| `native` | Every `frit-native` distribution | Combines the `7z`, `chd`, `dat`, `dolphin`, `ecm`, `lha`, `struct`, and `zip` extras. |
| `rars` | `rars` | Reads RAR archives in process via `rars`. Falls back to `rarfile` when absent. |
| `remote` | `niquests` | Enables HTTP/HTTPS access for fetching managed databases and querying the RetroAchievements web API (`frit.core.dat.REMOTE_AVAILABLE`). |
| `struct` | `frit-native-struct` | Accelerates byte permutations, BEATS integer decoding, and compound binary field packing/unpacking in Rust. Python codecs are used when absent. |
| `xxhash` | `xxhash` | Enables `xxh3_64` and `xxh3_128` digest calculation in `frit.core.rom.hash`. |
| `zip` | `frit-native-zip` | Provides pinned `zlib` 1.1.3 and `zstd` 1.5.5 compressors required to write deterministic TorrentZip and RVZSTD archives and compute canonical TorrentZip CRCs for non-TorrentZip inputs. |

Note on free-threaded CPython (`3.15t` and newer): the Rust extensions (`chd`, `dat`, `dolphin`, `ecm`, `struct`) ship
dual-tagged Limited API wheels (`abi3.abi3t`) that load on both regular and free-threaded interpreters without
re-enabling the GIL, though PyO3 currently restricts `chd`, `dat`, `ecm`, and `struct` to the main interpreter. The
Cython extensions (`7z`, `lha`, `zip`) publish `abi3` wheels for regular builds and build version-specific
free-threaded extensions from source (requiring a C/C++ compiler, CMake 3.26+, and initialized Git submodules when
building from a repository checkout).

At runtime, callers can inspect optional feature availability with `frit.core.features.native_features()`,
`frit.core.rom.hash.available_hashes()`, and `frit.core.dat.REMOTE_AVAILABLE`.

## Basic usage

### Plugins and registries

Built-in ROM, container, patch, filename, and DAT formats, along with managed databases, are provided by the plugin
modules listed in `frit.core.plugin.BUILTIN_MODULES` and registered as default modules on
`frit.core.plugin.PLUGIN_MANAGER`. Plugins are loaded lazily the first time a registry of the corresponding
`PluginKind` is read, so basic usage requires no explicit initialization.

Third-party plugin modules advertised via `frit.plugins` entry points are not loaded automatically by `frit.core` on its
own. Library callers can discover and load them, or supply plugin options (such as encryption keys or API keys), in two
ways:

- Without `frit-config`, call `discover_plugin_modules()` and `load_plugin_module()` in `frit.core.plugin` (or create
  a separate `PluginManager` and make its plugin configuration active for the current context with
  `with manager.activate():`; the format registries always use `PLUGIN_MANAGER`).
- With `frit-config`, load a `Config` with `frit.config.load_config()` and pass it to
  `frit.config.load_plugin_modules()` before reading registries.

### Paths, containers, and softpatching

Library APIs take `pathlib.Path` objects rather than the CLI's `archive.zip#member` syntax. A member inside an archive
is addressed by joining its path inside the archive onto the archive's `Path` (for example,
`Path('archive.zip') / 'game.nes'`).

- `frit.core.file.node.get_node(path)` resolves a `Path` to a `Node` (`File`, `Directory`, `Archive`, `CompressedFile`,
  `ArchiveMemberFile`, or `ArchiveMemberDirectory`) using `CONTAINER_REGISTRY`.
- `frit.core.file.open_file(path, patches=..., autopatch=...)` opens a regular file, compressed file, or archive member,
  optionally applying explicit patches or libretro-style automatic softpatches, and returns a `FileObjectInfo` context
  manager with independent `SharedFileView` streams (`file` and `unpatched_file`).
- Wrap batch scans that open many archive members or files repeatedly in `with frit.core.file.hold_open_files():` to
  keep opened streams reusable across calls for the duration of the block.

### Identifying and inspecting ROMs

ROM format classes and compound formats are registered in `frit.core.registry.FORMAT_REGISTRY` (also exposed as
`frit.core.formats.REGISTRY`):

```python
from pathlib import Path
from frit.core.registry import FORMAT_REGISTRY

path = Path('game.nes')
matches = FORMAT_REGISTRY.detect_format(path)
if len(matches) == 1:
    rom_cls, match_level = matches[0]
    rom = rom_cls(path)
    metadata = rom.serializable_info_without_hashes()
    ra_hash = rom.hashes['retroachievements_hash']
```

- `FORMAT_REGISTRY.detect_format(path)` returns `(rom_cls, FormatMatch)` pairs for the best matching formats at the
  highest priority (lowest numeric priority value). Pass `return_all=True` to inspect all checked formats,
  `formats=(...)` or `skip_formats=(...)` to restrict candidates, `ignore_extensions=True` to ignore filenames, or
  `autopatch=True` / `patches=(...)` when softpatching.
- Specific formats or compound formats can also be looked up by ID or alias with `FORMAT_REGISTRY['nes']` and
  instantiated directly with a `Path`. Passing an archive path as a whole to a single-file or multi-file `ROM` class
  resolves the matching member inside the archive automatically.
- The path of an archive member is the path of the archive followed by the name of the member, without any slashes that
  the name starts with, repeated slashes, or `.` and `..` components. Use
  `frit.core.file.node.join_archive_member()` to create it from a member name, as the `/` operator of `Path` can return
  a path outside of the archive.
- `ROM` inherits from `ObjectInfo` (`rom.info`, `rom.serializable_info`, `rom.json`, `rom.to_json()`, `rom.yaml`) and
  implements `Mapping[str, ROMPart]` for reading raw, patched, headerless, track, or chip streams (`rom['patched']`,
  `rom['data']`, and format-specific parts). Use `rom.serializable_info_without_hashes()` or
  `rom.serializable_info_with_hashes(names)` when full digest calculation is not needed.
- Recognized top-level embedded filesystems are exposed as `ROMFSImage` parts named `fs0`, `fs1`, and so on. Use their
  `children` mappings directly or resolve POSIX paths across the virtual root with `frit.core.rom.fs.access`
  (`resolve_path()`, `list_entries()`, `stat_entry()`).
- Call `frit.core.verify.verify_rom(rom)` or `verify_container(container)` to validate container payloads and internal
  ROM checksums/headers, and `target_cls.convert(rom, output_path)` to convert a loaded `ROM` to another format whose
  `META.converter` supports it. `convert()` also takes a mapping of the options described by
  `target_cls.META.info['conversion_options']`. Options that are not given have the values configured for the plugin that
  provides the format, unless `use_plugin_defaults=False` is passed.

### Containers, patches, and filename parsing

- **Containers**: detect formats with `CONTAINER_REGISTRY.detect_format(path)` or inspect via `get_node(path)`. Extract
  containers with `container.extract_all(dest)` and create or convert writable formats via `WritableContainer.create()`
  or `container.convert()`.
- **Patches**: detect patch files with `PATCH_REGISTRY.detect_format(path)`, load a readable patch with
  `frit.core.file.patch.load_patch(path, patch_cls)` (closing it when done), apply it with `patch.apply(source, target)`,
  and generate or convert patches on `CreatablePatch` subclasses with `generate()` and `convert()`.
- **Filenames**: parse filename stems against all active naming conventions with
  `frit.core.file.naming.REGISTRY.parse_names(stem)`, or a single convention with `REGISTRY.parse_name(stem, parser_id)`.

### DATs and managed databases

DAT file formats are registered in `frit.core.dat.registry.DATABASE_REGISTRY`:

```python
from pathlib import Path
from frit.core.dat.collection import DatabaseCollection
from frit.core.dat.diskcache import DiskCache
from frit.core.dat.match import MatchKind
from frit.core.registry import FORMAT_REGISTRY

rom = FORMAT_REGISTRY['nes'](Path('game.nes'))
cache = DiskCache(Path('/tmp/frit-dat-cache'))
collection = DatabaseCollection.scan(Path('/path/to/dats'), disk_cache=cache)
matches = collection.match(rom, minimum=MatchKind.PARTIAL)
```

- `DatabaseCollection.scan()` discovers and loads DAT files from a file, directory, or archive, optionally caching
  parsed databases in a `DiskCache`. When matching a single `ROM` against several databases or collections separately,
  wrap it in `frit.core.dat.match.MatchSubject(rom)` so its digests and identifiers are computed at most once.
- Without `minimum`, matches at least as strong as `frit.core.dat.match.DEFAULT_MIN_MATCH` are returned. This includes
  `DERIVED_IDENTIFIER` matches, for which the libretro ID that the ROM would have in a format known to RetroArch was found.
  Pass `MatchKind.IDENTIFIER` to leave them out.
- `MatchSubject(rom, hashes)` matches files by the given hashes from `frit.core.dat.types.MATCH_HASHES` instead of the
  default `FILE_HASHES`. `DatabaseCollection.without_hashes()` returns the databases that record none of them.
- If no database in a `DatabaseCollection` matches the data of a ROM at `PARTIAL` or stronger, the collection also looks for
  its data without the header. Such matches have the derivation `HEADER_REMOVED`. Matching against a single `ROMDatabase`
  does not do this. `MatchSubject(rom, match_headered=False)` turns it off.
- DAT matching uses only the patched data of a patched ROM, including any match views derived from that data.
- The `view` of each `ItemMatch` says where the matched data came from: `derivations` holds the `ViewDerivation` values
  that describe how it differs from the stored files, and `path` is the file it presents unchanged, if there is one.
  Format plugins should state the derivations of every derived view they provide.
- If a database does not have the data of a ROM whose format defines `trim_rules`, the full dumps that the ROM may have
  been trimmed from are looked up as well. Such a match is `DERIVED`, its view has the derivation `PADDING_RESTORED`, and
  `SubjectView.padding` holds the size of the full dump and the byte that pads it. It needs the size of the file and a
  hash that is not in `WEAK_HASHES`. Patched ROMs are never searched for this way.
- Managed databases configured on a `PluginManager` are returned by `frit.core.dat.plugin.database_plugins()`, keyed by
  database ID; each `DatabasePlugin` exposes `fetch()`, `populate()`, `status()`, `export()`, and `collection`
  and `remote_collection` properties returning a `DatabaseCollection` for the local copy and for remote lookups, or
  `None` when unavailable.

`frit.core.dat.assembly` finds the entries whose files are supplied by several ROMs together, such as an arcade game
spread over several files. `match_records()` reduces the matches of one ROM to records that can be pickled, so that ROMs
can be matched in worker processes, and a `GameAssembler` combines them:

```python
from frit.core.dat.assembly import GameAssembler, match_records
from frit.core.dat.match import MatchSubject
from frit.core.rom.base import ViewDerivation

assembler = GameAssembler(collection, {ViewDerivation.PATCHED, ViewDerivation.EXTRACTED})

for rom in roms:
    subject = MatchSubject(rom)
    assembler.add(match_records(subject, collection.match_subject(subject), collection, str(rom.path)))

for game in assembler.games():
    print(collection[game.database][game.entry].name)
```

`AssembledGame.items` lists the records that can supply each file on its own, and `AssembledGame.images` the ROMs, such
as disc images, that supply the whole game but only as a whole. The value passed as the source of the records, here the
path, identifies the ROM in the results.

`GameAssembler.coverage(hashes)` instead yields an `EntryCoverage` for every entry that passes the filter of the
collection, with the positions of the files that are missing. It only asks whether the data is present, so unlike the
other results, it does not depend on the accepted derivations, and also counts the tracks of a disc image that lacks
others. `hashes` are those that the ROMs were matched by. Files that record none of them cannot be checked, and are
listed separately. `trimmed_only` and `headered_only` are the positions of the files that only trimmed ROMs or only ROMs
with a header supply. If some files of a ROM cannot be read, `MatchSubject.readable()` returns a subject with only the
others, and the errors.

### Concurrency, resource limits, exceptions, and warnings

- Public registries, caches, and `open_file()` views are safe for concurrent use across threads, including on
  free-threaded builds. Individual stream-like instances with a read position (`SharedFileView`, `ROMPart`, `ROMFile`)
  are not meant to be shared across threads simultaneously; open separate views or synchronize access with
  `frit.core.util.stream_lock()`.
- Parallel operations in `frit.core` honor the cooperative thread limit in `frit.core.threads` (`set_max_threads()`).
  Process-wide resource limits for untrusted inputs can be configured with
  `frit.core.file.expansion.set_max_expanded_size()` and `frit.core.file.tempfile` (`set_max_memory_size()`,
  `set_compression_level()`), and per-call patch budgets with `frit.core.file.patch.PatchLimits`. Long-running processes
  that open many cached DAT files at once on POSIX systems can call `frit.core.util.raise_open_file_limit()` at startup.
- `frit.core.util.track_path_dependencies()` records the files that the code in a `with` block depends on, and
  `frit.core.util.track_read_errors()` notes whether the system reported an error while a file was opened or read. Many
  formats handle such errors by not matching, so results from a block with an error should not be cached. Plugins should
  open files with `frit.core.util.open_shared()`, or use `frit.core.util.note_read_errors()` around code that opens files
  or lists directories in other ways. Both kinds of blocks only cover other threads that run in a copy of the context, as
  those of `map_parallel()` do.
- Domain-specific exceptions raised by every package other than those in `frit.native` inherit from
  `frit.core.types.exceptions.FRITException`, which is never raised itself. They can be pickled, so they can be raised
  in worker processes. Their `__cause__` is pickled with them, but `ProcessPoolExecutor` replaces it with the traceback
  from the worker process, so it is also available as their `__context__`. Exceptions that report that an operation was
  cancelled are the only others, and derive from `BaseException` so that code handling errors does not catch them.
- Problems that can be fixed in Python code are reported with `warnings.warn()`, using subclasses of
  `frit.core.types.warnings.FRITWarning`: `PluginWarning` for broken plugins, and `APIWarning` for incorrect use of the
  API. They can be filtered, or turned into errors, with the `warnings` module. Problems with the environment,
  configuration files, or user data, such as damaged ROMs, are logged with the `logging` module instead. The frontends
  log Python warnings as well, as messages of the `py.warnings` logger, including those of their worker processes, with
  the traceback of the `__cause__` of a warning if it has one.

`ROM.info` now reports an absolute, normalized primary path. Secondary paths, auxiliary paths, and applied patch
paths are relative to the primary file or its archive where possible.
