# AGENTS.md: frit-core

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

- Code in `frit.core` that uses a `frit.native` package as an accelerator MUST produce the same results and errors whether or not the
  package is installed, and its tests MUST run against both cases.
- Formats should be sorted into modules by manufacturer and platform, such as `frit.core.formats.nintendo.nes` or `frit.core.formats.sony.psx`. A
  new format manufacturer MUST get a new label in the labeling configuration.
- `doc/formats/` MUST be kept in sync with the formats implemented in `frit.core`. Any commit that adds, removes, or changes a format's
  support, detection, file extensions, format ID, size constraints, parsed data, or conversions MUST update both the format's entry in
  `doc/formats/` and its row in the summary table in `doc/formats/README.md` to match.
