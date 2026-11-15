# AGENTS.md: frit-core

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

- Code in `frit.core` that uses a `frit.native` package as an accelerator MUST produce the same results and errors whether or not the
  package is installed, and its tests MUST run against both cases.
- Formats should be sorted into modules by manufacturer and platform, such as `frit.core.formats.nintendo.nes` or `frit.core.formats.sony.psx`. A
  new format manufacturer MUST get a new label in the labeling configuration.
- Compound formats MUST NOT be included in `doc/formats/`, including its detail files and summary tables.
- `doc/formats/` MUST be kept in sync with the non-compound formats implemented in `frit.core`. Any commit that adds, removes, or changes
  a non-compound format's support, detection, file extensions, format ID, size constraints, or parsed data MUST update both the format's entry in
  `doc/formats/` and its row in the appropriate summary table in `doc/formats/README.md` to match.
- `doc/formats/README.md` MUST contain one summary table per `###` subsection under `## ROM formats` (`Cartridge Dump Formats`,
  `Optical Media Formats`, `Magnetic Disk Formats`, `Tape Formats`, `Digital Formats`, and `Other Formats`), and one summary table in each of the
  `Container Formats` and `Patch Formats` sections, with one row per documented format in that category. The first column MUST be headed
  `Format`, left-aligned, and each cell MUST be a link to that format's heading in its detail file. The remaining columns MUST be centered, and
  each cell MUST be `✔`, `❌`, or `—`. The columns MUST be:
  - ROM formats: `Format`, `Supported`, `Verified Against Real Dumps`. `Verified Against Real Dumps` MUST be `—` for unsupported formats.
  - Container formats: `Format`, `Read`, `Write`.
  - Patch formats: `Format`, `Read`, `Write`.
- Rows in each summary table in `doc/formats/README.md` MUST be sorted alphabetically by the text of the `Format` column.
- Format details in `doc/formats/` MUST NOT include format ID aliases; only the canonical format ID MUST be given.
  A specific alias MAY be given its own separate entry in the format details only with explicit authorization from the user for that alias.
- Notes in format details for supported formats MUST be terse but descriptive, covering only identification, constraints, parsed data, and
  limitations. They MUST NOT describe conversions, RetroAchievements hashing, or libretro ID calculation.
- RetroAchievements hashing MUST follow the behavior established by RetroAchievements itself (such as `rcheevos`) or by emulators that are
  officially supported by RetroAchievements and approved for hardcore mode.
- `lr_crc` calculation MUST follow the behavior established by the latest version of libretro/RetroArch.
