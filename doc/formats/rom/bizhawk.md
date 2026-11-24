# BizHawk ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `bizhawk_multidisk` plugin

### BizHawk Multidisk Bundler XML

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: File extension and XML structure
- **File Extensions**: `.xml`
- **Format ID**: `bizhawk-multidisk`
- **Converts From**: None

FRIT requires a `BizHawk-XMLGame` root with `System` and `Name` attributes and at least one nonblank
`LoadAssets/Asset` path in a `FileName` attribute. Document type declarations are rejected.
The ROM contains the original XML bytes, and its metadata lists the asset paths in document order.
FRIT leaves referenced files unopened and hashes the XML itself.
