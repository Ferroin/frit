# `zip` plugin

This format is provided by the `zip` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## ZIP / ZIP64

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Conditional
- **Conditions**: Members compressed with Deflate64 or PPMd and encrypted members cannot be read. Writing TorrentZip and
  RVZSTD archives requires the optional `frit.native.zip` package; without it, only regular ZIP archives can be
  written.
- **Reading multi-volume archives**: Open the final `name.zip` with `name.z01`, `name.z02`, … beside it. For numbered
  byte splits, open `name.zip.001` with `name.zip.002`, `name.zip.003`, … beside it.
- **File Extensions**: `.zip`, `.zip.001`
- **Format ID**: `zip`

## Self-extracting ZIP / ZIP64

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Self-extracting archives split into volumes are not supported. Members compressed with Deflate64 or
  PPMd and encrypted members cannot be read.
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is. As in 7-Zip, the first local file header, or the end record of an
  empty archive, must start within the first 8 MiB. Members are then listed from the central directory.
- **File Extensions**: `.exe`
- **Format ID**: `zip-sfx`
