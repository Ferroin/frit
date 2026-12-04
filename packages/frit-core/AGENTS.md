# AGENTS.md: frit-core

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

- Code in `frit.core` that uses a `frit.native` package as an accelerator MUST produce the same results and errors
  whether or not the package is installed, and its tests MUST run against both cases. Files it writes MAY differ in
  layout between the two cases only where the format allows several valid encodings of the same contents; they MUST
  then decode to the same data and metadata and have the same format-defined hashes, such as the SHA-1 hashes of a CHD.
  Both cases MUST be covered within a single run of the test suite in the primary development environment, where the
  package is installed, by making the package unavailable in the tests that cover the case where it is not installed; no
  separate run without the package is required.
- RetroAchievements hashing MUST follow the behavior established by RetroAchievements itself (such as `rcheevos`) or by
  emulators that are officially supported by RetroAchievements and approved for hardcore mode.
- `lr_crc` calculation MUST follow the behavior established by the latest version of libretro/RetroArch.
