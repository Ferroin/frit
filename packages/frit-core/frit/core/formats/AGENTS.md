# AGENTS.md: format implementations

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

They apply to every module defining formats: the ROM formats under `frit.core.formats`, the patch formats under
`frit.core.file.patch`, the container formats under `frit.core.file.container`, the filename parsers under
`frit.core.file.naming`, and the DAT formats under `frit.dat.formats`. The `AGENTS.md` files in the directories of the
packages other than `frit.core.formats` are symbolic links to `packages/frit-core/frit/core/formats/AGENTS.md`.

## Registration

- Formats are registered only by the plugins providing them, never when they are defined. Every module defining formats
  MUST list all of them, including compound formats, in a `FORMATS` tuple in the order they are registered, and MUST be
  provided by a plugin in the `FRIT_PLUGINS` mapping of its built-in plugin module (`frit.core.formats`,
  `frit.core.file.patch`, `frit.core.file.container`, `frit.core.file.naming`, or `frit.dat.formats`), except for the
  frit DAT cache format, which `frit.dat.formats` registers directly as a required format so that it cannot be disabled.
- Formats within each plugin MUST be registered in lexical order of their primary format IDs (`META.id`, or `ID` for
  filename parsers), ignoring aliases. Compound formats MUST be sorted together with the other formats, not listed
  separately. Each `FORMATS` tuple MUST therefore be sorted in this order.
- New formats of every kind (ROM, patch, container, and DAT) MUST be defined as plugins: they MUST be listed in the
  `FORMATS` tuple of the module defining them, and that module MUST be provided by a plugin in the `FRIT_PLUGINS`
  mapping of the built-in plugin module for that kind of format. New formats MUST NOT be registered directly or as
  required formats. A new ROM platform module MUST get a plugin whose ID is the manufacturer package and the module name
  joined with an underscore, and a new patch, container, or DAT format module MUST get a plugin whose ID is the module
  name. New formats added to an existing module are provided by that module's existing plugin. Format modules MUST NOT
  be imported eagerly by the packages containing them. `tests/data/builtin-formats.json` MUST be updated when built-in
  formats are added, removed, or reordered.
- ROM formats should be sorted into modules by manufacturer and platform, such as `frit.core.formats.nintendo.nes` or
  `frit.core.formats.sony.psx`. A new format manufacturer MUST get a new label in the labeling configuration.

## Documentation

- `doc/formats/` MUST be kept in sync with the non-compound formats implemented in `frit.core` and `frit.dat`. Any
  commit that adds, removes, or changes a non-compound format's support, detection, ability to be read or written, the
  formats ROMs can be converted to it from, file extensions, format ID, size constraints, or parsed data MUST update
  both the format's entry in `doc/formats/` and its row in the appropriate summary table in `doc/formats/README.md` to
  match, following the rules in `doc/formats/AGENTS.md`.
