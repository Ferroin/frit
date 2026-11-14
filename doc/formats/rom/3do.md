# 3DO ROM formats

## 3DO Interactive Multiplayer disc image in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue`
- **Format ID**: `3do-3do-cue`

Detection requires track 1 to be a Mode 1 data track with a valid Opera filesystem volume header. Filename structure and volume header fields
are parsed.

## 3DO Interactive Multiplayer disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `3do-3do-chd`

Detection requires track 1 to be a Mode 1 data track with a valid Opera filesystem volume header. Filename structure and volume header fields
are parsed.

## 3DO Interactive Multiplayer disc image in ISO format

- **Supported**: No
- **Support Planned**: No
- **File Extensions**: `.iso`

Single-track images cannot represent multi-track 3DO discs. The data track uses the Opera filesystem rather than ISO 9660.
