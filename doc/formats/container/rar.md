# `rar` plugin

This format is provided by the `rar` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## RAR

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[rars]` to detect and read RAR archives directly. When this extra is absent,
  FRIT uses the base `rarfile` dependency with a supported tool such as `unrar`. Supply passwords
  directly through the underlying RAR library. For multi-volume archives, open the first `.rar` file and
  keep the remaining `.partNN.rar` or legacy `.r00`, `.r01`, … files alongside it.
- **File Extensions**: `.rar`
- **Format IDs**: `rar-rars`, `rar`

## Self-extracting RAR

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[rars]` to detect and read these archives directly. When this extra is absent, FRIT
  uses the base `rarfile` dependency with a supported tool such as `unrar`.
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is. With rars, the archive starts at the first RAR signature within the
  first 8 MiB, and its headers must be readable. With `rarfile`, the signature must be within the first 2 MiB.
- **File Extensions**: `.exe`
- **Format IDs**: `rar-rars-sfx`, `rar-sfx`
