# Java ME ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `j2me_midp` plugin

### Java ME application descriptor in JAD format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Descriptors with late JAR attributes require the `.jad` extension.
- **Verified Against Real Dumps**: Yes
- **Detection**: Required MIDlet attributes
- **File Extensions**: `.jad`
- **Format ID**: `j2me-jad`
- **Converts From**: None

The parser reports the suite name, version, vendor, optional runtime and MIDlet declarations, and the URL and size
of the associated JAR. Without the `.jad` suffix, a JAR URL or size attribute must appear within the first 16 KiB.
Descriptors must be no more than 1 MiB. The URL is reported as stored. A descriptor next to its JAR file is
detected as an [application with JAD descriptor](#java-me-application-with-jad-descriptor) instead.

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

### Java ME application with JAD descriptor

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Descriptors without the `.jad` extension are detected as `j2me-jad` on their own.
- **Verified Against Real Dumps**: Yes
- **Detection**: `.jad` extension, required MIDlet attributes, and presence of the JAR file
- **File Extensions**: Descriptor `.jad`, application archive `.jar`
- **Format ID**: `j2me-jad-jar`
- **Converts From**: None

Both files are required, and must meet the requirements of the
[JAD](#java-me-application-descriptor-in-jad-format) and [JAR](#java-me-application-archive-in-jar-format) formats. The
JAR file must be in the same directory as the descriptor. It is the file named by `MIDlet-Jar-URL` if that is a plain
`.jar` file name, optionally percent-encoded or starting with `./`. Otherwise, or if that file is missing or not a
MIDlet suite, it is the file with the name of the descriptor and the extension `.jar` or `.JAR`.

Supply the path of the `.jad` file to select the ROM; FRIT locates the JAR file automatically. This can also be the
path of the `.jad` file within an archive that holds both files, or of the archive itself if it holds no other `.jad`
file and the format is given explicitly. Autodetection reports such an archive as an
[application archive](#java-me-application-archive-in-jar-format) instead.

The parser reports the metadata of both files and the combined attributes of the suite, in which the descriptor takes
precedence over the manifest. The name, version, and vendor of the suite and the size of the JAR file do not have to
match, but are listed as mismatches where they differ.
