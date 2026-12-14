# Palm OS ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `palm_palmos` plugin

### Palm OS record database in PDB format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Database header and record directory
- **File Extensions**: `.pdb`
- **Format ID**: `palm-pdb`
- **Converts From**: None

The resource bit in the Palm OS database header is clear. The parser reports the database name, version, type,
creator, offsets for optional information blocks, and record IDs. Detection checks the bounds of the directory and
record offsets. At least one of the type and creator identifiers must be set.

### Palm OS resource database in PRC format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Database header and resource directory
- **File Extensions**: `.prc`
- **Format ID**: `palm-prc`
- **Converts From**: None

The resource bit in the Palm OS database header is set. The parser reports the database name, version, type,
creator, offsets for optional information blocks, and resource types and IDs. Detection checks the bounds of the
directory and resource offsets. At least one of the type and creator identifiers must be set.

### Palm OS web clipping application in PQA format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Database header with `pqa` (space-padded) type and `clpr` creator, and record directory
- **File Extensions**: `.pqa`
- **Format ID**: `palm-pqa`
- **Converts From**: None

A Palm OS record database with the resource bit clear, type `pqa` (space-padded), and creator `clpr`. The parser reports the
database name, version, type, creator, offsets for optional information blocks, and record IDs. Detection checks the
bounds of the directory and record offsets.
