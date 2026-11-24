# ChaiLove ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `chailove_chailove` plugin

### ChaiLove game package

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: ZIP signature and entry script
- **File Extensions**: `.chailove`
- **Format ID**: `chailove-chailove`
- **Converts From**: None

ZIP packages contain a root file named `main.chai`. The parser lists file members from the central directory.
