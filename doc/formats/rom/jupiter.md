# Jupiter Cantab ROM Formats

## Jupiter Cantab Jupiter Ace cassette image in TAP format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.tap`

Images hold length-prefixed blocks; header blocks are 25 bytes and describe dictionary or byte files.

## Jupiter Cantab Jupiter Ace cassette image in TZX format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.tzx`

Images start with the `ZXTape!` signature and hold Jupiter Ace header and data blocks.

## Jupiter Cantab Jupiter Ace snapshot in ACE format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.ace`

Snapshots are run-length compressed RAM dumps whose register block layout is only described by emulator source code.
