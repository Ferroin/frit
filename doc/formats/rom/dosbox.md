# DOSBox ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `dosbox_pure` plugin

### DOSBox Pure configuration overlay in DOSC format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Automatic detection requires the `.dosc` extension. Member reads require a supported ZIP compression method
  and an unencrypted member.
- **Supported Filesystems**: [DOSBox Pure ZIP contents](../filesystem.md#dosbox-pure-zip-contents)
- **Verified Against Real Dumps**: No
- **Detection**: File extension and a valid ZIP directory
- **File Extensions**: `.dosc` overlay and corresponding `.dosz` game package
- **Format ID**: `dosbox-pure-dosc`
- **Converts From**: None

Select the `.dosc` file to inspect its members and named launch configurations. The overlay shares its filename stem with
the DOSZ game package and can contain replacement files, binary patches, and `DOS.YML` settings. The files stored in the
selected overlay are exposed as `fs0`. ZIP entries may use forward slashes or backslashes as path separators.

[PureDOS DOSZ and DOSC specification](https://github.com/PureDOS/Specs/blob/8833d76c2f532f570bac7f290c6fddd1d5a07a2c/DOSZ-and-DOSC.md#dosc-files)

### DOSBox Pure game package in DOSZ format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Automatic detection requires the `.dosz` extension. Member reads require a supported ZIP compression method
  and an unencrypted member.
- **Supported Filesystems**: [DOSBox Pure ZIP contents](../filesystem.md#dosbox-pure-zip-contents)
- **Verified Against Real Dumps**: No
- **Detection**: File extension and a valid ZIP directory
- **File Extensions**: `.dosz` game package and optional `.dosc` overlay
- **Format ID**: `dosbox-pure-dosz`
- **Converts From**: None

Select the `.dosz` package to inspect its files in `fs0`. A readable same-stem `.dosc` is listed as an auxiliary path and
exposed as `overlay` with its stored files in `fs1`. Softpatches of the package are listed as auxiliary paths as well.

[DOSBox Pure documentation](https://docs.libretro.com/library/dosbox_pure/)
