# Sinclair ROM Formats

ZX Spectrum +3 disk images in DSK and extended DSK formats are shared with the Amstrad CPC and are documented under
[Amstrad CPC disk image in DSK format](./amstrad.md#amstrad-cpc-disk-image-in-dsk-format) and
[Amstrad CPC disk image in extended DSK format](./amstrad.md#amstrad-cpc-disk-image-in-extended-dsk-format).

## Sinclair ZX Spectrum Interface 2 cartridge dump

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`

Raw 16 KiB headerless ROMs mapped at `$0000-$3FFF` require real ROMs to establish detection heuristics.

## Timex Sinclair 2068 / TC2068 Dock cartridge dump

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.dck`

## Sinclair ZX Spectrum Beta 128 / TR-DOS disk image in SCL format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.scl`

## Sinclair ZX Spectrum Beta 128 / TR-DOS disk image in TRD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.trd`

## Sinclair ZX Spectrum +D / DISCiPLE disk image in MGT / IMG format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.mgt`, `.img`

## Sinclair ZX Spectrum Opus Discovery disk image in OPD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.opd`, `.opu`

## Sinclair ZX Spectrum Didaktik disk image in D40 / D80 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.d40`, `.d80`

## Sinclair ZX Spectrum disk image in FDI format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.fdi`

## Sinclair ZX Spectrum disk image in UDI format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.udi`

## Sinclair ZX Spectrum disk image in SAD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.sad`

## Sinclair ZX Spectrum disk image in TeleDisk (TD0) format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.td0`

## Sinclair ZX Spectrum IDE hard disk image in HDF format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.hdf`

## Sinclair ZX Spectrum Microdrive cartridge image in MDR format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.mdr`

## Sinclair ZX Spectrum cassette image in TAP format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.tap`

## Sinclair ZX Spectrum cassette image in Warajevo TAP format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.tap`

## Sinclair ZX Spectrum cassette image in TZX format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.tzx`

## Sinclair ZX Spectrum cassette image in PZX format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.pzx`

## Sinclair ZX Spectrum cassette image in CSW format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.csw`

## Sinclair ZX Spectrum cassette image in SPC format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.spc`

## Sinclair ZX Spectrum cassette image in STA format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.sta`

## Sinclair ZX Spectrum cassette image in LTP format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.ltp`

## Sinclair ZX Spectrum cassette image in Z80Em format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.tap`

## Sinclair ZX Spectrum snapshot in SNA format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.sna`

## Sinclair ZX Spectrum snapshot in Z80 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.z80`

## Sinclair ZX Spectrum snapshot in SZX format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.szx`

## Sinclair ZX Spectrum multi-load snapshot in SLT format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.slt`

## Sinclair ZX Spectrum snapshot in SP format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.sp`

## Sinclair ZX Spectrum snapshot in SNP format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.snp`

## Sinclair ZX Spectrum snapshot in ZXS format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.zxs`

## Timex Sinclair 1510 Command Cartridge dump

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`, `.bin`

Headerless dumps require real ROMs to establish detection heuristics.

## Sinclair ZX80 program in O format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.o`, `.80`

Headerless dumps of memory from 0x4000; the system variables provide pointers that are used for heuristic detection.

## Sinclair ZX81 program in P format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.p`, `.81`

Headerless dumps of memory from 0x4009; the system variables provide pointers that are used for heuristic detection. Also used by the
TS1000, TS1500, Lambda 8300, and Ringo R470.

## Sinclair ZX81 program in P81 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.p81`

P format programs prefixed by the program name in the ZX81 character set, terminated by a byte with bit 7 set.

## Sinclair ZX80 / ZX81 cassette image in TZX format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.tzx`

Images start with the `ZXTape!` signature and hold ZX81 program blocks (block 0x19 or 0x35).
