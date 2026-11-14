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

While a number of 3DO emulators technically support loading ROMs that claim to be ‘ISO’ images, this naming is deceptive, as the 3DO
did not actually use the ISO 9660 filesystem format for the data track on it’s game discs. Such dumps also cannot accurately represent
multi-track discs (which account for a vast majority of commercial games for the 3DO), and thus this format is not recommended for general
usage and Frit will specifically _NOT_ support it.
