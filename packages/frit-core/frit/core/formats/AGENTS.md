# AGENTS.md: format implementations

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

They apply to every module defining formats: the ROM formats under `frit.core.formats`, the patch formats under
`frit.core.file.patch`, the container formats under `frit.core.file.container`, the filename parsers under
`frit.core.file.naming`, and the DAT formats under `frit.core.dat.formats`. The `AGENTS.md` files in the directories
of the packages other than `frit.core.formats` are symbolic links to `packages/frit-core/frit/core/formats/AGENTS.md`.

## Registration

- Formats are registered only by the plugins providing them, never when they are defined. Every module defining formats
  MUST list all of them, including compound formats, in a `FORMATS` tuple and MUST be provided by a plugin in the
  `FRIT_PLUGINS` mapping of its built-in plugin module (`frit.core.formats`,
  `frit.core.file.patch`, `frit.core.file.container`, `frit.core.file.naming`, or `frit.core.dat.formats`), except for the
  frit DAT cache format, which `frit.core.dat.formats` registers directly as a required format so that it cannot be disabled.
- With the same file, successfully loaded plugins, and configuration, file autodetection MUST return the same set of matching
  formats regardless of plugin load or format registration order. Multiple formats MAY match equally well at the same
  priority, and their relative order in the results MAY vary.
- New formats of every kind (ROM, patch, container, and DAT) MUST be defined as plugins: they MUST be listed in the
  `FORMATS` tuple of the module defining them, and that module MUST be provided by a plugin in the `FRIT_PLUGINS`
  mapping of the built-in plugin module for that kind of format. New formats MUST NOT be registered directly or as
  required formats. A new ROM platform module MUST get a plugin whose ID is the manufacturer package and the module name
  joined with an underscore, and a new patch, container, or DAT format module MUST get a plugin whose ID is the module
  name. New formats added to an existing module are provided by that module's existing plugin. Format modules MUST NOT
  be imported eagerly by the packages containing them. `tests/data/builtin-formats.json` MUST be updated when built-in
  formats or their recorded metadata change.
- ROM formats should be sorted into modules by manufacturer and platform, such as `frit.core.formats.nintendo.nes` or
  `frit.core.formats.sony.psx`. A new format manufacturer MUST get a new label in the labeling configuration.

## Extensions

- Every format that can be written and has more than one output extension MUST declare `preferred_extension`, which SHOULD
  be the extension that is most specific to the format and in common use. Extensions that are wrong for the files FRIT
  writes MUST be left out of `output_extensions`.

## Priorities

- Every format, including compound formats and filename parsers, MUST have the default priority of the first of the
  following tiers that applies to it, written with the matching `PRIORITY_*` constant from `frit.core.types.format`
  rather than as a literal number:
  1. Final fallback: 9999 (`PRIORITY_LAST_RESORT`). Only `unknown-raw` may use this priority by default.
  2. Fallback formats: 1000 (`PRIORITY_FALLBACK`).
  3. Formats that never return a match better than `FormatMatch.EXTENSION_MATCH`: 900 (`PRIORITY_EXTENSION`).
  4. Formats that never return a match better than `FormatMatch.HEURISTIC_MATCH`: 800 (`PRIORITY_HEURISTIC`).
  5. Media formats, those under `frit.core.formats.media` and others with a `media-` ID: 700 (`PRIORITY_MEDIA`).
  6. Multi-file formats: 400 (`PRIORITY_MULTI_FILE`).
  7. Formats that inherently consist of a directory or archive, including all container formats: 300
     (`PRIORITY_DIRECTORY`).
  8. All other formats: 500 (`PRIORITY_DEFAULT`).
- When formats in the same tier have to be disambiguated, the level holding the largest number of formats in that tier
  MUST use the tier's priority. Each level that is more preferred MUST subtract `PRIORITY_STEP` (10) once more, and each
  level that is less preferred MUST add it once more, such as `PRIORITY_DEFAULT - PRIORITY_STEP` for the level just
  above the largest one. The levels SHOULD be kept as few as possible, and the reason for each format that is not at the
  tier's priority SHOULD be recorded in a comment or docstring.
- A change to a format's priority that changes which formats autodetection reports for some file, including making
  formats that used to tie no longer tie, MUST be confirmed with the user before it is made.

## RetroAchievements and libretro Hashes

- Every ROM format whose metadata defines a RetroAchievements hash (`ra_hash`) other than `RANotSupported` or
  `RARequiresEncryptionKey` MUST have a test in the test suite that confirms that the value it computes for that format
  matches the hash RetroAchievements computes for the same data with `rc_hash` from rcheevos.
- Every ROM format whose metadata defines a libretro CRC (`lr_crc`) MUST have a test in the test suite that confirms that
  the value it computes for that format matches the CRC or serial the RetroArch database scanner computes for the same
  data.
- These tests MUST exercise each format individually, even when it shares its hash class with other formats, and their
  expected values MUST be derived from the behavior of rcheevos or RetroArch respectively, not from the output of frit.
- The source of truth for RetroAchievements and libretro behavior, in these tests and wherever else frit is compared
  against them, is the current `master` branch of [rcheevos](https://github.com/RetroAchievements/rcheevos) and of
  [RetroArch](https://github.com/libretro/RetroArch) respectively, not their releases or their documentation.

## Documentation

- `doc/formats/` MUST be kept in sync with the non-compound formats implemented in `frit.core`, including `frit.core.dat`.
  Any commit that adds, removes, or changes a non-compound format's support, detection, ability to be read or written,
  the formats ROMs can be converted to it from, file extensions, format ID, size constraints, or parsed data MUST update
  both the format's entry in `doc/formats/` and its row in the appropriate summary table in `doc/formats/README.md` to
  match, following the rules in `doc/formats/AGENTS.md`.
- Changes to filesystem detection, reading, metadata, or limitations MUST update the filesystem entry and its summary
  row in `doc/formats/` as applicable. Changes to which filesystems a ROM format exposes MUST also update the ROM
  entry’s supported filesystem links and the affected filesystem entries’ ROM format ID lists.
