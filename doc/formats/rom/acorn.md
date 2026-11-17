# Acorn ROM Formats

## Acorn BBC Micro / Master sideways ROM dump

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.rom`, `.bin`

Language and service ROMs carry a type byte at offset 6 and a copyright offset at offset 7 that must point to a `\0(C)` string.

## Acorn BBC Micro / Master single-sided DFS disk image in SSD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.ssd`

Headerless; the DFS catalogue in sectors 0 and 1 provides the title, file count, and sector count used for heuristic detection.

## Acorn BBC Micro / Master double-sided DFS disk image in DSD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.dsd`

Headerless interleaved sides; each side carries a DFS catalogue in sectors 0 and 1.

## Acorn BBC Micro / Master ADFS disk image in ADF / ADL / ADM format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.adf`, `.adl`, `.adm`

Old map ADFS images carry the `Hugo` directory signature at offset 0x201 and offset 0x5FA.

## Acorn BBC Micro / Master double-density disk image in SDD / DDD format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.sdd`, `.ddd`

Catalogue layouts differ between the Watford, Opus, and Solidisk double-density DFS variants, and no consolidated description of them is
available.

## Acorn BBC Micro / Electron cassette image in UEF format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.uef`

Images start with the `UEF File!` signature and may be GZip-compressed.
