# `ips` plugin

This format is provided by the `ips` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## IPS / IPS32

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Conditions**: Patches that shrink the target, grow it by more than 65,535 bytes, or produce a target larger than
  4 GiB cannot be created.
- **File Extensions**: `.ips`
- **Generation Flags**: `ips32`
- **Format ID**: `ips`

Patch generation automatically selects IPS32 when required, or always with `ips32`. Classic IPS patches that end with
the three-byte truncation extension are read and applied, but generated patches never use it.
