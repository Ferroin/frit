# Java ME ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `j2me_midp` plugin

### Java ME application descriptor in JAD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Required MIDlet attributes
- **File Extensions**: `.jad`
- **Format ID**: `j2me-jad`
- **Converts From**: None

The parser reports the suite name, version, vendor, optional runtime and MIDlet declarations, and the URL and size
of the associated JAR. Descriptors must be no more than 1 MiB. The URL is reported as stored.

### Java ME application archive in JAR format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: ZIP signature and MIDlet manifest
- **File Extensions**: `.jar`
- **Format ID**: `j2me-jar`
- **Converts From**: None

The parser reads the main manifest section, including continuation lines, and reports suite metadata, MIDlet
declarations, and runtime requirements. The manifest must be no more than 1 MiB. The corresponding class entries
must exist in the archive.
