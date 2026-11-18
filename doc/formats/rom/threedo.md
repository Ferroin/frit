# 3DO ROM formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../PLUGINS.md), with one section per plugin.

## `threedo_threedo` plugin

### 3DO Interactive Multiplayer disc image in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue`
- **Format ID**: `3do-3do-cue`

Detection requires track 1 to be a Mode 1 data track with a valid Opera filesystem volume header. Filename structure and volume header fields
are parsed.

### 3DO Interactive Multiplayer disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `3do-3do-chd`

Detection requires track 1 to be a Mode 1 data track with a valid Opera filesystem volume header. Filename structure and volume header fields
are parsed.
