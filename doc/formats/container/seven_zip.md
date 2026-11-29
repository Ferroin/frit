# `seven_zip` plugin

This format is provided by the `seven_zip` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## 7-Zip

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Conditional
- **Conditions**: Install `frit-core[7z]` to read and write through the official 7-Zip engine. When the native engine
  is unavailable, FRIT reads the subset supported by `py7zr`. Each installation exposes the format ID for its active
  backend. Both backends read numbered volumes.
  Open `.7z.001` and keep `.7z.002`, `.7z.003`, … alongside it. FRIT writes single-volume archives only.
- **File Extensions**: `.7z`, `.7z.001`
- **Format IDs**: `7z-native`, `7z-py7zr`

## Self-extracting 7-Zip

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to read through the official 7-Zip engine. When the native engine is
  unavailable, FRIT reads the subset supported by `py7zr`. Each installation exposes the format ID for its active
  backend. Self-extracting archives split into volumes are not supported.
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is. As in 7-Zip, the archive starts at the first 7-Zip signature header
  with a valid CRC within the first 8 MiB.
- **File Extensions**: `.exe`
- **Format IDs**: `7z-native-sfx`, `7z-py7zr-sfx`
