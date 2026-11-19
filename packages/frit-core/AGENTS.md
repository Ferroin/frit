# AGENTS.md: frit-core

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

- Code in `frit.core` that uses a `frit.native` package as an accelerator MUST produce the same results and errors
  whether or not the package is installed, and its tests MUST run against both cases. Both cases MUST be covered
  within a single run of the test suite in the primary development environment, where the package is installed, by
  making the package unavailable in the tests that cover the case where it is not installed; no separate run without
  the package is required.
- Formats should be sorted into modules by manufacturer and platform, such as `frit.core.formats.nintendo.nes` or
  `frit.core.formats.sony.psx`. A new format manufacturer MUST get a new label in the labeling configuration.
- Compound formats MUST NOT be included in `doc/formats/`, including its detail files and summary tables.
- `doc/formats/` MUST be kept in sync with the non-compound formats implemented in `frit.core` and `frit.dat`. Any
  commit that adds, removes, or changes a non-compound format's support, detection, file extensions, format ID, size
  constraints, or parsed data MUST update both the format's entry in `doc/formats/` and its row in the appropriate
  summary table in `doc/formats/README.md` to match.
- Details of supported formats MUST be placed as follows, with each file starting by naming the plugin module that
  provides its formats:
  - ROM formats: in `doc/formats/rom/<manufacturer>.md`, named after the manufacturer package of the platform module,
    with one `##` section per plugin headed `` `<plugin ID>` plugin `` and sorted by plugin ID, holding one `###`
    section per format.
  - Patch, container, and DAT formats: in `doc/formats/patch/<plugin ID>.md`, `doc/formats/container/<plugin ID>.md`,
    and `doc/formats/dat/<plugin ID>.md` respectively, with one `##` section per format. DAT formats that are not
    provided by a plugin MUST use a file named after their module.
- Details of unsupported formats MUST be placed in `doc/formats/UNSUPPORTED.md`, with one `##` section per kind of
  format (`ROM formats`, `Patch formats`, `Container formats`, and `DAT formats`, omitting kinds without unsupported
  formats), one `###` section per platform within it, sorted alphabetically, and one `####` section per format. Formats
  used on several platforms MUST be placed in a section naming all of them, or `Multiple platforms`. When a format
  becomes supported, its details MUST be moved out of this file.
- `doc/formats/README.md` MUST contain one summary table per `###` subsection under `## ROM formats`
  (`Cartridge Dump Formats`, `Optical Media Formats`, `Magnetic Disk Formats`, `Tape Formats`, `Digital Formats`, and
  `Other Formats`), and one summary table in each of the `Container Formats`, `Patch Formats`, and `DAT Formats`
  sections, with one row per documented format in that category, whether supported or not. The first column MUST be
  headed `Format`, left-aligned, and each cell MUST be a link to that format's heading in its detail file. The remaining
  columns MUST be centered, and each cell MUST be `✔`, `❌`, or `—`. The columns MUST be:
  - ROM formats: `Format`, `Supported`, `Verified Against Real Dumps`. `Verified Against Real Dumps` MUST be `—` for
    unsupported formats.
  - Container formats: `Format`, `Read`, `Write`.
  - Patch formats: `Format`, `Read`, `Write`.
  - DAT formats: `Format`, `Supported`. Formats internal to FRIT MUST be marked `(internal)` in the `Format` column.
- Rows in each summary table in `doc/formats/README.md` MUST be sorted alphabetically by the text of the `Format`
  column.
- Format details in `doc/formats/` MUST NOT include format ID aliases; only the canonical format ID MUST be given. A
  specific alias MAY be given its own separate entry in the format details only with explicit authorization from the
  user for that alias.
- Notes in format details for supported formats MUST be terse but descriptive, covering only identification,
  constraints, parsed data, and limitations. They MUST NOT describe conversions, RetroAchievements hashing, or libretro
  ID calculation.
- RetroAchievements hashing MUST follow the behavior established by RetroAchievements itself (such as `rcheevos`) or by
  emulators that are officially supported by RetroAchievements and approved for hardcore mode.
- `lr_crc` calculation MUST follow the behavior established by the latest version of libretro/RetroArch.
