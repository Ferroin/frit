# Sharp ROM Formats

## Sharp X68000 disk image in XDF / HDM format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.xdf`, `.hdm`, `.2hd`

Headerless 1232 KiB images of 1024-byte sectors holding a Human68k FAT12 volume.

## Sharp X68000 disk image in DIM format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.dim`

Images carry a 256-byte header with the `DIFC HEADER` signature at offset 0xAB.

## Sharp X68000 disk image in D88 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.d88`, `.88d`

Images carry the D88 header with the media type and a track offset table.

## Sharp X68000 SASI hard disk image in HDF format

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.hdf`

Headerless images whose partition layout can only be confirmed against real images.

## Sharp X68000 SCSI hard disk image in HDS format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.hds`

Images start with the `X68SCSI1` signature followed by the Human68k partition table.
