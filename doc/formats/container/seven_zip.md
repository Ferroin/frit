# `seven_zip` plugin

This format is provided by the `seven_zip` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## 7-Zip

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Conditional
- **Conditions**: Install `frit-core[7z]` to read and write through the official 7-Zip engine. When the native engine
  is unavailable, FRIT reads the subset supported by `py7zr` and cannot write 7-Zip archives. Encrypted archives are not
  supported, and written archives use a single compression method, without filters such as BCJ2, from those the 7-Zip
  engine provides, which do not include Zstandard. The native engine reads Zstandard-compressed archives.
- **Reading multi-volume archives**: Both backends read numbered volumes. Open `name.7z.001` with `name.7z.002`,
  `name.7z.003`, … alongside it.
- **Detection**: Without `frit-core[7z]`, FRIT identifies numbered archives without decoding their headers; with it, the
  headers of `.7z.001` volume sets are decoded, so incomplete sets and archives with encrypted headers are not detected.
- **File Extensions**: `.7z`, `.7z.001`
- **Format ID**: `7z`

## Self-extracting 7-Zip

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to read through the official 7-Zip engine. When the native engine is
  unavailable, FRIT reads the subset supported by `py7zr`, which is also used to detect the archive, so archives using
  methods it cannot decode are not detected. Self-extracting archives split into volumes are not supported.
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is. As in 7-Zip, the archive starts at the first 7-Zip signature header
  with a valid CRC within the first 8 MiB.
- **File Extensions**: `.exe`
- **Format ID**: `7z-sfx`
