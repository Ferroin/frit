# Interton ROM Formats

## Interton VC 4000 cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.bin`
- **Format ID**: `interton-vc4000`

ROMs must be between 2 kiB and 6 kiB, without an alignment requirement. The heuristic checks for a plausible S2650 startup instruction and
at least 32 absolute loads or stores targeting the PVI register areas at $1700-$17FF or $1F00-$1FFF. Only filename metadata is parsed.

## Interton VC 4000 program in PGM format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.pgm`

## Interton VC 4000 program in TVC format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.tvc`
