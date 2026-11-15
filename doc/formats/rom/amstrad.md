# Amstrad ROM Formats

## Amstrad CPC disk image in DSK format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.dsk`
- **Format ID**: `amstrad-cpc-dsk`

Images must start with the `MV - CPC` disk information block. Tracks and sectors are parsed. CP/M filesystems in the AMSDOS data, system, and IBM
formats are parsed from the first side, chosen by the sector numbers of the first track; AMSDOS file headers are left in file data.

## Amstrad CPC disk image in extended DSK format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.dsk`
- **Format ID**: `amstrad-cpc-edsk`

Images must start with the `EXTENDED CPC DSK File` disk information block. Tracks, including unformatted ones, and sectors with their recorded
sizes are parsed. CP/M filesystems are parsed as for DSK images.
