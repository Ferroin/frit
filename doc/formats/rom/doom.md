# DOOM Engine ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `doom_doom` plugin

### Boom Extended DeHackEd patch

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Some headerless patches require the `.bex` extension.
- **Verified Against Real Dumps**: Yes
- **Detection**: Text structure and filename
- **File Extensions**: `.bex`
- **Format ID**: `doom-bex`
- **Converts From**: None

Detection recognizes Boom extensions such as `[STRINGS]`, `[PARS]`, `[CODEPTR]`, and `INCLUDE`, and accepts classic
DeHackEd syntax with the `.bex` extension. The parser reports the DeHackEd version if present and the recognized
sections in file order. Without the `.bex` suffix or a DeHackEd signature, autodetection requires a distinctive BEX
record within the first 16 KiB. Files must be no more than 1 MiB. Include targets remain unopened.

### DeHackEd patch

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Text signature
- **File Extensions**: `.deh`
- **Format ID**: `doom-deh`
- **Converts From**: None

Detection recognizes the versioned DeHackEd text signature. The parser reports the version and recognized sections in
file order and uses the declared lengths to skip classic `Text` records. Files must be no more than 1 MiB.

### DOOM engine mod archive in PK3 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: ZIP signature and resource paths
- **File Extensions**: `.pk3`
- **Format ID**: `doom-pk3`
- **Converts From**: None

Detection requires a readable ZIP directory with a recognized DOOM engine resource path, root lump name, or embedded
WAD filename. Engine-specific paths under `filter/<game>/` are also recognized. The parser lists file members from the
central directory. Member payloads are left unopened.

### DOOM engine WAD archive

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: File header and directory
- **File Extensions**: `.wad`
- **Format ID**: `doom-wad`
- **Converts From**: None

Detection recognizes the `IWAD` and `PWAD` signatures and checks that the directory and nonempty lumps fit in the
file. The parser reports the signature, lump count, directory offset, and lump names in file order, including duplicate
names and zero-length markers.
