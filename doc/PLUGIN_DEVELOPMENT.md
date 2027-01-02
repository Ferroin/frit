# Developing FRIT plugins

This guide is for developers who want to add formats, filename parsers, or managed databases to FRIT from their own
Python package. It assumes you are comfortable with Python packaging and dataclasses, but not that you know FRIT's
concepts. For what plugins are and how users configure them, see the [plugin overview](user/PLUGINS.md) and the
[configuration guide](user/CONFIG.md#plugins). For the formats and managed databases FRIT already supports, see the
[format catalog](formats/README.md) and the [database catalog](databases/README.md).

## Plugin modules

A plugin module is an ordinary Python module that defines the following names:

- `FRIT_PLUGIN_API_MIN_VERSION`: the minimum required plugin API version.
- `FRIT_PLUGIN_API_MAX_VERSION`: the optional maximum supported plugin API version.
- `FRIT_PLUGINS`: a mapping of plugin IDs to plugin classes, or a function taking the host API major and minor as two
  positional arguments and returning that mapping.
- `FRIT_PLUGIN_MODULE_NAME`: the display name of the module.
- `FRIT_PLUGIN_VERSION`: the version of the module.

Declare each bound as a `(major, minor)` tuple or a bare major integer. The major must be positive, and the minor must
be between 0 and `2**32 - 1`. A bare major implies minor 0 for the minimum and the largest minor for the maximum. If the
maximum is omitted, it uses the minimum's major and the largest minor. Both bounds are inclusive, in major-minor
order. For example, `FRIT_PLUGIN_API_MIN_VERSION = 1` with no maximum accepts every 1.x release.

FRIT checks the version bounds after import and before calling the factory. The factory receives the version provided
by the host, which is also available as `frit.core.plugin.PLUGIN_API_VERSION`. Keep imports of version-specific APIs
inside the appropriate factory branch if those imports would fail on another supported version. Factories may be
called during configuration inspection and during module loading, so keep registration and other side effects in plugin
lifecycle hooks.

The plugin API starts at 1.0. Breaking changes increment the API major, reset its minor to 0, and require a
`frit.core` major release. Backwards-compatible additions increment the API minor and require at least a
`frit.core` minor release. Patch releases preserve the plugin API version.

Starting with plugin API 1.1, format plugins can override
`FritPlugin.rom_info_cache_action(format_id, previous_version, current_version)` to control reuse of persistent ROM
reports across a change in the module's `FRIT_PLUGIN_VERSION`. Return `ROMInfoCacheAction.KEEP` if the format's detection,
metadata and hash inputs are unchanged. Return `REFRESH_METADATA` if metadata changed while detection, hash inputs and
component identities stayed the same. Return `REFRESH_ALL` if detection or the input bytes may have changed. This last
action also applies to container and patch changes that can affect downstream ROM bytes. Built-in plugins default
to `KEEP` and declare the transitions that require a refresh. Third-party plugins default to `REFRESH_ALL`.

Starting with plugin API 1.2, format classes accept the `preferred_extension` and `output_extensions` class parameters,
format plugins accept the `preferred_extensions` option, and format registries have an `output_extension()` method. See
[Extensions of written files](#extensions-of-written-files). Earlier versions refuse unknown class parameters, so a plugin
module that uses these parameters must set `FRIT_PLUGIN_API_MIN_VERSION = (1, 2)`, or only define the classes that use
them if the factory receives version 1.2 or later.

Starting with plugin API 1.3, ROM format classes report their auxiliary files with the `_auxiliary_files()` hook. See
[ROM auxiliary files](#rom-auxiliary-files). Earlier versions never call the hook, so a plugin module that relies on it
must set `FRIT_PLUGIN_API_MIN_VERSION = (1, 3)`, or override `auxiliary_paths` if the factory receives an earlier version.

Packages advertise plugin modules with entry points in the `frit.plugins` group, whose values are module names:

```toml
[project.entry-points."frit.plugins"]
my-plugins = "my_package.frit_plugins"
```

Advertised modules are loaded automatically unless a user disables them in their configuration. Users can also load
modules that are not advertised by listing them in the `plugins` configuration section.

FRIT prepares plugin and format module declarations before it registers them. During module initialization, a registry
lookup may only see formats whose declarations are already available. Use the plugin's load hook or later application
code for work that needs formats from the module being initialized.

## The plugin API

The plugin API is documented in the docstrings of `frit.core.plugin`, which are the authoritative reference for plugin
base classes, the plugin lifecycle, dependencies between plugins, and how a plugin reports that it is unavailable.

Plugins that accept configuration declare it as a dataclass. Describe each field for users with the `doc` argument of
`dataclasses.field()`, which `frit config setup` shows when the plugin is configured.

Make the dataclass frozen, use only immutable values in it, such as tuples, `frozendict` and other frozen dataclasses,
and do not replace `self.config` once the plugin is initialized. Values nested in others must be immutable too. This
matters for plugins that provide ROM, container, or patch formats or filename parsers, and for plugins they require.
FRIT then only describes the installed plugins once to look up cached ROM reports. If the configuration could change
unnoticed, FRIT has to do this again for each lookup, which makes each of them slower by tens of milliseconds.

Give fields that hold a path, or a sequence of paths, `metadata=frit.core.plugin.PATH_OPTION`. Frontends resolve
relative paths given for them in a configuration file against the directory of that file, and pass on paths starting
with `~` unchanged for the plugin to expand.

When omitting an option leaves part of the plugin's functionality unavailable, give the option a default and declare it
in `config_requirements` on the plugin class. Describe the functionality users will lose when they omit the option.
Frontends can read each description and check whether the option was explicitly supplied through
`PluginInfo.config_requirements`, returned by `PluginManager.plugins()`.

### Exceptions and warnings

Exceptions defined by a plugin should be subclasses of `frit.core.types.exceptions.FRITException`, or of one of its more
specific subclasses, so that frontends can report them like those of the built-in plugins, and should be picklable, as
plugins also run in worker processes. Problems with the code of a plugin, such as a plugin module that cannot be loaded,
are reported as a `frit.core.types.warnings.PluginWarning`. Run Python with `-W error::UserWarning` while developing a
plugin to turn them into errors. Plugins should use the `logging` module to report problems with the files they read.

## File format detection

With the same file, plugins, and configuration, autodetection must return the same set of matching formats regardless
of plugin load or format registration order. Keep each format's detection independent of which matcher runs first.
Several formats can match equally well at the same priority, and their relative order in the results can vary.
Choose a format's `priority` from the `PRIORITY_*` constants in `frit.core.types.format`, following the tiers described
in [Format priorities](user/CONFIG.md#format-priorities).

`PRIORITY_LAST_RESORT` (9999) is reserved for the built-in raw fallback. This is also the largest priority accepted by
the registry or plugin configuration. For a format with no declared extensions, use the `any_extension=True` class
parameter and leave `file_extensions` empty. All other formats must declare at least one extension.

## Extensions of written files

`file_extensions` lists every extension that a format is recognized by. When FRIT chooses the name of a file that it writes,
such as for a ROM that `frit manage` converts, it needs one of them. If a format can be written and has several extensions,
say which one to use with `preferred_extension`:

```python
file_extensions=frozenset({'.abc', '.bin'}),
preferred_extension='.abc',
```

If some of the extensions are wrong for files that FRIT writes, such as `.zip.001` for the first part of a split archive,
list the others in `output_extensions`. It defaults to all of `file_extensions`. A format with a single output extension
does not need `preferred_extension`.

Without `preferred_extension`, FRIT uses the shortest output extension, or the first one by name if several are equally
short, and logs a warning the first time it does so. Users can choose another output extension with the
[`preferred_extensions` option](user/CONFIG.md#preferred-extensions). Plugins that declare their own configuration support it
if their dataclass inherits from `FormatPluginConfig`, or has a `preferred_extensions` field of its own.

Code that names files should call `output_extension()` of the registry of the format, which takes all of this into account,
instead of reading the metadata of the format.

## Conversion options

Starting with plugin API 1.8, a ROM format class can declare options for converting other formats to it, such as the
compression to use. Pass `ConversionOption` objects by name as the `options` of the `ROMConverter` given as the
`converter` class parameter. The conversion functions then get a mapping of options as a third argument:

```python
from frit.core.rom.convert import LINE_ENDING_OPTION, ConversionOption, ROMConverter, resolve_line_ending

def convert(source, target, options):
    newline = resolve_line_ending(options['line-ending'])
    level = options.get('compression-level', 9)
    ...

def validate(options):
    if not 1 <= options.get('compression-level', 1) <= 9:
        raise ValueError('compression-level must be from 1 to 9')

converter=ROMConverter(
    {'example-raw': convert},
    options={
        'line-ending': LINE_ENDING_OPTION,
        'compression-level': ConversionOption(type=int, doc='Compression level from 1 to 9. Defaults to 9.'),
    },
    validate_options=validate,
)
```

- `type` is `bool`, `int`, `str`, or `tuple`, which stands for a tuple of strings. `choices` lists the accepted strings,
  if they are limited to a fixed set.
- `default` should give a widely compatible result. Leave it as `None` if the default depends on the source ROM or on other
  options, and describe it in `doc`. The option is then missing from the mapping if it is not given. Options with a default
  are always in the mapping.
- `validate_options` is optional. It is called with the same mapping, before any file is read, to check ranges and
  combinations of options. Raise `ValueError` for options that are not valid. Conversion functions have to check anything
  that depends on the source ROM themselves, before they write any output.

Conversion functions of a converter without `options` are called with two arguments, as in earlier versions.

The options appear as `conversion_options` in the format information, and can be given to `ROM.convert()`:

```python
ExampleFormat.convert(rom, target, {'compression-level': 5})
```

Users can set other defaults with the `conversion` option of the plugin, which `ROM.convert()` applies unless it is called
with `use_plugin_defaults=False`. Plugins that are subclasses of `FormatPlugin` support it if their configuration dataclass
inherits from `FormatPluginConfig`, or has a `conversion` field of its own. A dataclass that inherits from
`FormatPluginConfig` can also override `conversion_defaults()` to choose defaults based on the source ROM.

Earlier versions do not have these classes and arguments, so a plugin module that uses them must set
`FRIT_PLUGIN_API_MIN_VERSION = (1, 8)`.

## ROM structure probes

Formats based on `frit.core.rom.flat.FlatROM` can override
[`FlatROM._probe_structure()`](../packages/frit-core/frit/core/rom/flat.py)
to screen files cheaply before parsing headers during autodetection without a matching extension.

## libretro identifiers

Starting with plugin API 1.5, a ROM format class can say which libretro ID its data would have in another format. The
`lr_crc` class parameter of a ROM format is the hash class for the ID that RetroArch's database scanner records for a
file in that format. RetroArch goes by the extension of the file, so for a format it does not know, this is the CRC32 of
the file, even if it identifies the same data by a serial number in other formats.

For such a format, set `libretro_derived_id` to the hash class for the ID that the data would have in a format RetroArch
knows. Leave it out if it cannot differ from `lr_crc`, which is then used for both and only computed once:

```python
class ExampleCompressedDisc(ExampleDisc, ..., lr_crc=LibRetroDescriptorCRC, libretro_derived_id=ExampleSerial):
    @property
    def libretro_derived_id_first(self):
        return True
```

The parameter is not inherited, so repeat it for each subclass that needs it. Databases are searched for only one of the
two IDs if it is found. `ROM.libretro_derived_id_first` is `False` by default, so that `lr_crc` is tried first. Return
`True` if `lr_crc` has to read all of a large file, and the databases of libretro are not expected to list the result.

Earlier versions refuse the class parameter, so a plugin module with such a format must set
`FRIT_PLUGIN_API_MIN_VERSION = (1, 5)`.

## ROM match views

`frit.core.rom.base.ROM.match_views` lists the data of a ROM that can be compared with the files recorded in a DAT, as
`ROMView` objects. The default implementation suits most formats. A format that overrides it should fill in two fields
that say where the data of each view comes from:

- `derivations` holds the `ViewDerivation` values that say how the data differs from the stored files: `PATCHED`,
  `HEADER_REMOVED`, `EXTRACTED`, or `DECOMPRESSED`. A `DERIVED` view should always state at least one, and states several
  if several apply, such as for patched data without its header. Leave it empty for `STORED` views. FRIT adds
  `PADDING_RESTORED` itself, as described in [Trimmed ROMs](#trimmed-roms).
- `path` is the path of the file whose whole contents the view presents unchanged. Leave it as `None` for `DERIVED`
  views, and for data that FRIT decompresses from a file, such as a gzip file.

```python
ROMView(
    name=data.name,
    role=ROMViewRole.DERIVED,
    data=data,
    part='data',
    derivations=frozenset({ViewDerivation.HEADER_REMOVED}),
)
```

`frit manage` needs to know how matching data relates to the files it would copy. It does not use a `DERIVED` view that
states no derivation, and counts its files as skipped for the reason `unsupported`.

The default implementation gives the `data` part the derivation `EXTRACTED`. Override `match_views` if the part differs
from the stored files in another way.

If a format overrides `match_views` and returns `HEADER_REMOVED` views, it should also set their `header_required` field, as
described in [Required and redundant headers](#required-and-redundant-headers).

An optical format that loads its image as a `frit.core.rom.optical.base.DiscSource` gets its views from it. Name
separate files whose data is decoded rather than presented as stored in `decoded_files`, and companion files such as
subchannel data in `auxiliary_files`.

## Required and redundant headers

Starting with plugin API 1.7, a ROM format class can say whether its header is needed to use the ROM. If a ROM only
matches a DAT by its data without the header, `frit manage` removes redundant headers by default, and keeps required ones.

Headers are required unless the format says otherwise, so that no information is lost. Set the class parameter
`header_required` to `False` only if emulators do not need anything in the header, as for the headers that copiers add
to SNES ROMs. Keep the default for headers that describe the hardware of a cartridge, such as iNES headers:

```python
class ExampleCopierDump(HeaderROM, ..., header_required=False):
    ...
```

Like the other class parameters, it is not inherited by subclasses. Formats based on `FlatROM` or `HeaderROM` pass the
value on to the view of their data without the header. A format that creates such a view itself has to do this with the
field of the same name, which is also `True` by default:

```python
ROMView(
    name=data.name,
    role=ROMViewRole.DERIVED,
    data=data,
    part='data',
    derivations=frozenset({ViewDerivation.HEADER_REMOVED}),
    header_required=self.META.header_required,
)
```

Set `part` to the name of the part that holds the data, as `frit manage` uses it to write the file without the header.

Earlier versions refuse both the class parameter and the field, so a plugin module that uses either must set
`FRIT_PLUGIN_API_MIN_VERSION = (1, 7)`.

## Trimmed ROMs

Dumps of cartridges often end with a run of one repeated byte, which many tools remove to save space. If full dumps of a
platform have known sizes, a format can say how to restore such a file with the `trimming` class parameter, which takes a
`frit.core.rom.trim.TrimRules` object:

```python
class ExampleCartridge(
    FlatROM,
    ...,
    trimming=TrimRules(sizes=(1024 * 1024, 2 * 1024 * 1024, 4 * 1024 * 1024)),
):
```

- `sizes` holds the sizes in bytes that a full dump can have.
- `padding_bytes` holds the values that the removed bytes can have. The default is `b'\x00\xff'`.
- `declared_size` is a function that takes the ROM, and returns the size of the full dump that its header states, or `None`.
  FRIT then tries only this size, even if it is not in `sizes`, as long as it is not smaller than the smallest of them
  or larger than twice the largest. Use it if the platform has such a header field, as fewer sizes are faster to check.

`ROM.padding_candidates()` returns every combination of a size and a padding byte that is possible for a ROM, and
`ROM.untrimmed_view()` returns the full data for one of them. A candidate does not mean that the ROM was trimmed. Only the
hashes of a known full dump can show that. ROMs with patches applied have no candidates.

The rules only cover bytes that were removed from the end of a ROM and that all had the same value. Leave `trimming` out
if the tools for a platform remove anything else. Like the other class parameters, it is not inherited by subclasses.

The other parameters of `TrimRules`, and the names of the ROM parts that hold the full data, are provisional. Version 2 of
the plugin API is planned to replace those parts with an argument for loading a ROM with its padding.

Earlier versions refuse the class parameter, so a plugin module with such a format must set
`FRIT_PLUGIN_API_MIN_VERSION = (1, 6)`.

## Files that can be renamed together

`frit.core.rom.base.ROM.renamable_files` says which files of a ROM made up of several files can be renamed without
breaking the ROM, so that tools can give them the name of a game. It maps the path of each such file to the end of its
name, which is what follows the part of the name that these files share:

- Include files that the format finds by the name of another file, such as the parts of a split image, and files that no
  other file refers to, such as a CUE sheet.
- Leave out files whose names are recorded in another file, such as the tracks named by a CUE sheet.

```python
@property
def renamable_files(self) -> Mapping[Path, str]:
    # For example, `Game.abc` and `Game.ab2`, whose shared part is `Game`.
    return frozendict((path, path.suffix) for path in (self.primary_path, *self.secondary_paths))
```

The default is an empty mapping, which means that every file has to keep its name. This is always safe, so formats whose
ROMs are single files do not have to override it. The function that loads a `DiscSource` can give the same information
in its `shared_names` field.

`frit.core.rom.base.ROM.unmovable_paths` says which of the `secondary_paths` would not be found in a copy of the ROM,
because another of its files gives them by an absolute path, or by a path through a folder that is not part of the copy.
`frit manage` does not copy such a ROM. The default checks the names in `match_views`. Override it if the ROM refers to
files that have no view with their name, such as the backing files of a disk image.

## ROM auxiliary files

Auxiliary files belong beside a ROM without being part of it, such as softpatches or a configuration overlay. A format
that has such files overrides the `frit.core.rom.base.ROM._auxiliary_files()` hook, which returns an `AuxiliaryFile` for
each of them. Its `role` is one of the `AuxiliaryRole` values:

- `APPLIED_PATCH` for a softpatch that was applied to the data of the loaded ROM.
- `UNAPPLIED_PATCH` for a softpatch that was found for the ROM, but not applied.
- `OTHER` for any file that is not a patch.

`frit manage` copies files with the role `OTHER` beside the ROM by default, only copies unapplied patches if the user asks
for it, and never copies applied ones. Formats based on `FlatROM` report softpatches themselves, so add your files to
those of the base class:

```python
from frit.core.rom import AuxiliaryFile, AuxiliaryRole

def _auxiliary_files(self):
    return (*super()._auxiliary_files(), AuxiliaryFile(path=self._settings_path, role=AuxiliaryRole.OTHER))
```

Only report files that exist. `ROM.auxiliary_files` returns the files with their roles, and `ROM.auxiliary_paths` only
their paths. Formats that override `auxiliary_paths`, as was necessary before plugin API 1.3, still work, and the files
that only this property returns get the role `OTHER`.

## Canonical data of a ROM

Starting with plugin API 1.4, a ROM format class can say what the files of a ROM are in their canonical form: without
copier and emulator headers, or unpacked from a disc image or compressed file. `frit dat generate --form canonical`
lists these files. The `canonical_data` property returns a `CanonicalData`, or `None`, which is the default and means
that the format makes no promise:

```python
from frit.core.rom import CanonicalData, CanonicalFile

@property
def canonical_data(self):
    if not self._is_exact:
        return None
    view = next(view for view in self.match_views if view.part == 'data')
    return CanonicalData(files=(CanonicalFile(view=view, ending='.sfc'),))
```

- `view` MUST be equal to one of the views in `match_views`, so keep the objects that hold the data instead of creating
  new ones each time.
- `ending` is what follows the name of the ROM in the name of the file.
- The data MUST be that of the original file, byte by byte. Return `None` for every ROM for which this is not certain,
  and for one that is stored in this form already. **No check finds a wrong promise**, because the wrong data still
  matches the ROM that it was made from. Test each format against known original data.

Formats based on `HeaderROM` can set the class parameter `canonical_extension` instead, for example to `'.sfc'`. The
data after the header is then the canonical data.

Formats based on `OpticalROM` that load a `DiscSource` can set its field `exact` instead, and `sheet` to the extension of
the sheet that the image was made from, such as `'.cue'`. Each track is then a BIN file. Without `sheet`, the only track
is an ISO image. `load_chd()` sets both. In your own `canonical_data`, name sheets that the image does not hold with the
argument `sheets` of `CanonicalData`, for example `sheets=('.cue',)`. They are listed without a size and hashes.

A plugin module with such a format must set `FRIT_PLUGIN_API_MIN_VERSION = (1, 4)`.

## ROM format tuning

ROM format classes can declare a `tuning` metadata key with a `frit.core.rom.base.ROMTuning` value. For a
CHD-backed format, pass `cls.META.tuning.chd` as `tuning` to the CHD loader used by the format, such as
`frit.core.rom.optical.base.load_chd()` or `frit.core.rom.optical.chd.content.open_chd_file()`.

For example, a class can declare:

```python
tuning=ROMTuning(chd=CHDTuning(hash_window_bytes=4 * 1024 * 1024, hunks_per_thread=128)),
```

`CHDTuning` is defined in `frit.core.rom.optical.chd.file`. Python callers can also pass it directly
to `CHDFile()`, or to `open_chd()` in `frit.core.rom.optical.chd.content`, to tune an individual reader. The defaults are a 32 MiB hash window
and 64 compressed hunks per decode thread. See `CHDTuning` for the effective window and thread limits.

## Container formats that can be written

Archive formats that FRIT can create subclass `frit.core.file.node.WritableArchive`, implement its `_new_archive()` and
`_new_member()` methods, and declare the creation flags they accept with the `create_flags` class parameter. The
docstrings of the class describe these methods. `frit manage --container` accepts every such format, and uses two public
class methods:

- `create_from_members(members, target, flags)` creates an archive from pairs of a member name and a function that opens
  the data of the member. `create()` uses it as well. It calls `_new_archive()` and `_write_members()`, so formats do
  not override it. A format that overrides `_write_members()`, for example to add several members at once, has to use
  what each function returns as a context manager, and only read from the stream that it gives. The stream does not have
  to be a file on disk.
- `is_valid_output(path, flags)` returns whether an existing archive is a valid example of what `create()` writes with
  the given flags. `frit manage` then copies the archive instead of creating it again. The default only checks that the
  file is in the format, as `check_structure()` does. Override it if a flag selects a variant of the format that can be
  recognized:

```python
@classmethod
def is_valid_output(cls, path: Path, flags: Mapping[str, CreateFlagValue] = frozendict()) -> bool:
    # check_flags() adds the defaults of the flags that were not given, and refuses invalid ones.
    variant = cls.check_flags(flags)['type']
    return cls.check_structure(path) and (variant == 'plain' or has_variant_marker(path, variant))
```

The method should be fast, as it is called for each archive that might be copied. It does not have to check the members,
or flags that leave no trace in the archive, such as a compression level.

## Paths of archive members

Plugins that open archive members by path MUST create the path with `frit.core.file.node.join_archive_member()`, and
plugins that open files named by another file MUST use `join_sibling()` from the same module. The `/` operator of `Path`
MUST NOT be used for this, as names that start with a slash or have `..` components can give the path of a file
outside of the archive, and Windows takes the start of a name such as `x:y.bin` for a drive letter. Within an archive,
`join_sibling()` raises `InvalidPath` for absolute paths, and does not let `..` components lead out of the archive.

## DAT formats

DAT format classes subclass `frit.core.dat.base.FileDatabase`, whose docstrings describe the methods to implement. A format
that reads its entries from files other than the one it was loaded from, such as files it includes, overrides
`FileDatabase.dependencies` to list them, so that the DAT disk cache parses the database again when one of them changes.
A format that can be written also subclasses `frit.core.dat.write.WritableDatabase` and implements its `_write()`
method, declaring any flags it accepts with the `write_flags` class parameter. It may override `_writable_entry()` to
change which entries are written, which by default are those with a file that has a size or a CRC32, MD5, SHA-1, or
SHA-256 hash. A format that only FRIT itself writes and reads passes `internal=True`, so that its databases are not
converted to other formats.

The default `match_subject()` compares files by the hashes that the user selected. A database that implements its own
lookup should read them from the `hashes` property of the `frit.core.dat.match.MatchSubject` it is given, and must not
match files by any other hashes. If it creates a `MatchSubject` for another ROM, it should pass them on. If finding the
recorded hashes from its entries is slow, it should also override `recorded_hashes`.

## Database plugins

Database plugins let FRIT manage a ROM database itself, so that users do not need to supply their own DAT files. They
subclass `frit.core.dat.plugin.DatabasePlugin`, whose docstrings describe the class parameters to give, such as the ID of
the database and the DAT format its files are in, and the methods to implement. A database plugin only has to implement
`_fetch()`, which downloads the files of the database into the directory it is given. `populate()` then parses the
fetched files into FRIT's own DAT caches, which `collection` matches against. The database ID `all` is reserved for
selecting every available managed database.

Plugins that fetch a set of files that must be used together, such as files that include each other, give
`staged_fetch=True` among the class parameters. `fetch()` then runs `_fetch()` on a new generation directory under
`fetch_path` holding a copy of the current files, and only publishes it if `_fetch()` succeeds, so that a failed fetch
never leaves a mix of old and new files. Readers get the published directory from `sources()`; plugins MUST NOT read
`fetch_path` directly.
It cannot be combined with `fetchable=False`.

A database that cannot be fetched, such as one generated by a program installed on the system, gives `fetchable=False`
among the class parameters and implements `_discover()` instead of `_fetch()`. `fetch()` then raises
`frit.core.dat.plugin.DatabaseError`, and frontends only parse the local copy that `_discover()` finds.

A database plugin accepts the options of `frit.core.dat.plugin.DatabasePluginConfig`, including `source_url` to replace
the URL the database is fetched from and `discover_paths` to replace the places searched for a local copy of it. Plugins
that need options of their own subclass that dataclass. Override `_discover()` and `_default_discover_paths()` only when
local copies of the database, such as one kept by an emulator, can be found reliably. Override `_parse_paths()` when
only some of the source files are read directly, such as a file that includes the others, and `_parse_sources()` when
the files that are parsed have to be generated from the sources first, such as the output of a program, and removed once
they have been parsed. Override `_export_sources()` in the same way when the files that are exported have to be
generated. Override `_parse_options()` to pass extra keyword arguments to
`frit.core.dat.collection.DatabaseCollection.scan()` when the sources are parsed. Override `_source_key()` when the
parsed data also depends on state that the size and modification time of the source files do not reflect, such as an
option that changes what is parsed or the version of a program. Override `_match_options()` to map the values that users
give to select part of the database for one update, such as with the `--match` option of `frit db update`, to the
options of the plugin that filter it. Override `_remote_collection()` for databases that can also be queried remotely,
and give `remote=True` among the class parameters. Give `exportable=False` for databases whose files must not be copied
out of FRIT with `DatabasePlugin.export()`, such as those whose data may not be redistributed.

Report progress from `_fetch()` through the `frit.core.dat.plugin.FetchProgress` callback, with one step for each
download or batch of work. Raise `frit.core.dat.plugin.DatabaseConfigError` if configuration needed to fetch the
database, such as an API key, is missing.

## Filename parsers

Filename parser classes, their parsing hooks, and their registry are documented in `frit.core.file.naming`. Naming
plugins use `PluginKind.NAMING`; parser modules list their `NameInfo` subclasses in `FORMATS` tuples for use with
`FormatPlugin`. Parsers can use a regular expression or implement their own parsing mechanism. Importing a parser does
not register it; plugins register parsers when loaded, and their registrations are removed on unloading or a failed
load.
