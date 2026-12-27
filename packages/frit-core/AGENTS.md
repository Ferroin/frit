# AGENTS.md: frit-core

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

- Code in `frit.core` that uses a `frit.native` package as an accelerator MUST produce the same results and errors
  whether or not the package is installed, and its tests MUST run against both cases. Files it writes MAY differ in
  layout between the two cases only where the format allows several valid encodings of the same contents; they MUST
  then decode to the same data and metadata and have the same format-defined hashes, such as the SHA-1 hashes of a CHD.
  Both cases MUST be covered within a single run of the test suite in the primary development environment, where the
  package is installed, by making the package unavailable in the tests that cover the case where it is not installed; no
  separate run without the package is required.
- Exceptions defined by a `frit.native` package MUST NOT leave `frit.core`. They MUST be raised as a subclass of
  `FRITException` with `raise ... from`, using the same type as when the package is not installed, unless they are handled
  by falling back to Python code. Only the exceptions that the package defines may be converted this way, as other
  exceptions, such as `TypeError`, indicate a bug in the calling code.
- RetroAchievements hashing MUST follow the behavior established by RetroAchievements itself (such as `rcheevos`) or by
  emulators that are officially supported by RetroAchievements and approved for hardcore mode.
- `lr_crc` calculation MUST follow the behavior established by the latest version of libretro/RetroArch.

## Shared code of built-in plugins

These rules cover the modules of the built-in plugin modules `frit.core.formats`, `frit.core.file.container`,
`frit.core.file.naming`, `frit.core.file.patch`, `frit.core.dat.formats`, and `frit.core.dat.databases`. A plugin's
module is the module providing a plugin in the `FRIT_PLUGINS` mapping of one of them, such as
`frit.core.formats.nintendo.snes` or `frit.core.file.patch.bps`. A manufacturer directory is a manufacturer package
under `frit.core.formats`, such as `frit.core.formats.nintendo`. Each of the other built-in plugin modules counts as a
single manufacturer directory for these rules.

- The modules of built-in plugins MUST NOT depend on code in plugins' modules or helper modules located in another
  manufacturer directory. The only exception is `frit.core.formats.platform`, which any module MAY use.
- Code shared by several plugins located in the same manufacturer directory MAY remain in that directory.
- A helper used by only a single plugin MUST be located in that plugin's module.
- Shared helpers for the plugin classes and configuration of built-in plugins, such as those used both by the plugin
  module and by the formats of a plugin, MUST be located in a top-level `_plugin` module within the package for the
  associated plugin type, such as `frit.core.formats._plugin`.
- Shared helpers for ROM formats MUST be located in the following packages, chosen by what they cover:
  - System-specific data: `frit.core.rom.systems`.
  - Filesystems: `frit.core.rom.fs`.
  - Optical media formats: `frit.core.rom.optical`.
  - Magnetic disk formats: `frit.core.rom.magnetic.disk`.
  - Magnetic tape formats: `frit.core.rom.magnetic.tape`.
  - Cartridge formats: `frit.core.rom.cartridge`.
  - Executable formats: `frit.core.rom.helpers.executable`, with one module per executable format.
  - Other file formats: `frit.core.rom.helpers`.
  - Heuristic detection: `frit.core.rom.heuristics`.
  - Flat ROM images validated against a bounded layout: `frit.core.rom.validated`.
- Bounded reads of binary records shared by formats MUST be located in `frit.core.util`.
- Shared helpers for container, DAT, database, filename parsing, and patch plugins and formats MUST be located in the
  package for the associated plugin type: `frit.core.file.container`, `frit.core.dat.formats`,
  `frit.core.dat.databases`, `frit.core.file.naming`, or `frit.core.file.patch` respectively. Plugins MAY use the
  shared helper modules of another plugin type, but MUST NOT use code in the modules of that type's plugins.
- Shared helper modules located under `frit.core.rom` are public API, and their module names MUST NOT start with an
  underscore.
- If a shared module needs to be added that is not covered by the above rules, the user MUST be asked to categorize it
  and to define a rule for where that category of shared helper lives.
