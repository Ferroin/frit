# `rar` plugin

These formats are provided by the `rar` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).
RAR archives are read through `rars` when the `frit-core[rars]` extra is installed, and otherwise through the base
`rarfile` dependency, which needs an external tool such as `unrar`. Encrypted archives are not supported.

## RAR (rars)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Requires `frit-core[rars]`. Without it, RAR archives are handled as [RAR (rarfile)](#rar-rarfile).
  Encrypted archives are not supported, and archives with encrypted headers are not detected.
- **Reading multi-volume archives**: Open the lowest-numbered `name.partNN.rar` and keep the remaining parts
  with the same prefix and numbering width beside it. For legacy sets, open `name.rar` with `name.r00`,
  `name.r01`, … beside it. Opening a later `name.partNN.rar` is an error. When a folder is scanned, the later parts are
  ignored if the archive is read from its first part, which may also be a self-extracting `name.partNN.exe`. The files
  `name.r00`, `name.r01`, … are not detected as archives, so scans ignore them even if `name.rar` is missing.
- **File Extensions**: `.rar`
- **Format ID**: `rar-rars`

`rars` must recognize the file as a RAR archive. This format is preferred to `rar` when both are available.

## RAR (rarfile)

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Reading compressed members requires an external tool that `rarfile` supports, such as `unrar`.
  Encrypted archives are not supported, and archives with encrypted headers are not detected.
- **Reading multi-volume archives**: Open the lowest-numbered `name.partNN.rar` and keep the remaining parts
  with the same prefix and numbering width beside it. For legacy sets, open `name.rar` with `name.r00`,
  `name.r01`, … beside it. Opening a later `name.partNN.rar` is an error. When a folder is scanned, the later parts are
  ignored if the archive is read from its first part, which may also be a self-extracting `name.partNN.exe`. The files
  `name.r00`, `name.r01`, … are not detected as archives, so scans ignore them even if `name.rar` is missing.
- **File Extensions**: `.rar`
- **Format ID**: `rar`

The file must start with a RAR 1.5–4.x or RAR 5.0 signature.

Members with names that start with `@`, and copies of or hard links to them, are listed, but cannot be read, as `unrar`
would read another file on the host instead. Install `frit-core[rars]` to read them.

## Self-extracting RAR (rars)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Requires `frit-core[rars]`. Without it, these archives are handled as
  [Self-extracting RAR (rarfile)](#self-extracting-rar-rarfile). Encrypted archives are not supported, and archives with encrypted headers are not detected.
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is. The archive starts at the first RAR signature within the first
  8 MiB, and its headers must be readable, so executables that only contain the signature are not matched.
- **File Extensions**: `.exe`
- **Format ID**: `rar-rars-sfx`

## Self-extracting RAR (rarfile)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Requires an external tool that `rarfile` supports, such as `unrar`. Without one, files are not
  detected as self-extracting RAR archives. Encrypted archives are not supported, and archives with encrypted headers are not detected.
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is, and the RAR signature must be within the first 2 MiB.
- **File Extensions**: `.exe`
- **Format ID**: `rar-sfx`

As for [RAR (rarfile)](#rar-rarfile), members with names that start with `@` cannot be read.
