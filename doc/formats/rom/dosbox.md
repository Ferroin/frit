# DOSBox ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `dosbox_pure` plugin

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

Select the `.dosz` package. An emulator can pair it with a same-stem `.dosc` overlay.
FRIT exposes the files stored in the selected archive as `fs0` and hashes the archive bytes.

[DOSBox Pure documentation](https://docs.libretro.com/library/dosbox_pure/)
