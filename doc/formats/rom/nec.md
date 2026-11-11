# NEC ROM Formats

## NEC PC Engine / TurboGrafx-16 raw card dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.pce`
- **Format ID**: `nec-pc-engine-raw`

Heuristic detection checks that the first part of a ROM looks like a valid first bank for a PC Engine / TurboGrafx-16 ROM. ROMs must be an
exact multiple of 1 kiB between 8 kiB and 8 MiB in size. Only filename structure is parsed.

## NEC PC Engine / TurboGrafx-16 card dump with copier header

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Copier header
- **File Extensions**: `.pce`
- **Format ID**: `nec-pc-engine-copier`

The copier header does not have a reliably consistent structure, so it is only detected by file size. ROMs must be exactly 512 bytes more
than a size that would be valid for raw card dumps. Filename structure is always parsed, copier header structure is only parsed if it appears
to be meaningful.

## NEC SuperGrafx raw card dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.sgx`
- **Format ID**: `nec-supergrafx-raw`

Heuristic detection checks that the first part of a ROM looks like a valid first bank for a SuperGrafx ROM. ROMs must be an exact multiple
of 1 kiB between 8 kiB and 8 MiB in size. Only filename structure is parsed.

## NEC SuperGrafx card dump with copier header

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Copier header
- **File Extensions**: `.sgx`
- **Format ID**: `nec-supergrafx-copier`

The copier header does not have a reliably consistent structure, so it is only detected by file size. ROMs must be exactly 512 bytes more
than a size that would be valid for raw card dumps. Filename structure is always parsed, copier header structure is only parsed if it appears
to be meaningful.

## NEC CD-ROM² / TurboGrafx-CD disc image in BIN/CUE format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cue`

## NEC CD-ROM² / TurboGrafx-CD disc image in CHD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.chd`
