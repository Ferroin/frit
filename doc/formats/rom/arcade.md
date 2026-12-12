# Arcade ROM Formats

These formats are provided by the `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `arcade_arcade` plugin

### Arcade ROM set in FinalBurn Neo / MAME format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Member filenames
- **File Extensions**: Set archives are commonly `.zip` or `.7z`. Chip files can be extensionless or use extensions
  identifying banks, socket positions, or chip roles. Numbered banks use `.bin` or `.rom`.
- **File Naming**: Keep the chips for a set together in one directory. The detection patterns below describe how their
  filenames identify the set.
- **ROM Selection**: Supply the set archive or the directory containing the set, including a directory path within
  an archive. Set archives nested within another archive are unsupported.
- **Format ID**: `arcade`
- **Converts From**: `snk-neo-geo-aes-neosd`

Three different socket positions within one directory indicate an arcade set. A directory holding nothing but a single
subdirectory is checked by the files of that subdirectory. Three consecutively numbered banks with a
common prefix and a `.bin` or `.rom` extension give a possible match. A shared prefix and matching Neo Geo program,
graphics, and sound or fixed-layer chip roles identify the Neo Geo family, as do the `000-lo.lo`, `sfix.sfix`, and
`sm1.sm1` Neo Geo BIOS files within one directory. Each file is available as a separate part
under its relative path. Information includes the file count, sizes, and per-file hashes.
