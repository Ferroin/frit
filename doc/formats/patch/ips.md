# `ips` plugin

This format is provided by the `ips` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## IPS / IPS32

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Conditions**: Truncation extensions are not supported, so patches that shrink the target cannot be created.
- **File Extensions**: `.ips`
- **Generation Flags**: `ips32`
- **Format ID**: `ips`

Patch generation automatically selects IPS32 when required, or always with `ips32`. Shrinking targets are rejected;
truncation extensions are not supported.
