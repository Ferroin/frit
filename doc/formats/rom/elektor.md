# Elektor ROM Formats

## Elektor TV Games Computer program in PGM format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.pgm`

## Elektor TV Games Computer program in TVC format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Header
- **File Extensions**: `.tvc`
- **Format ID**: `elektor-tv-games-computer`

Detection requires the `.tvc` extension. The five-byte header starts with $02, followed by big-endian load and execution addresses. Both
addresses are parsed. The payload must be nonempty, fit within the 15-bit address space, and contain the execution address. Expanded memory
configurations are accepted, including files extending into the PVI area. The data part excludes the header.
