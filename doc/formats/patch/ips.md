# `ips` plugin

This format is provided by the `ips` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## IPS / IPS32

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Conditions**: Shrinking the target requires the `truncate` flag. Patches that grow it by more than 65,535 bytes
  or produce a target larger than 4 GiB cannot be created. As the offsets of the format limit, patches cannot be
  applied to sources of 16 MiB or more (4 GiB or more for IPS32), and IPS32 patches cannot be created for sources larger
  than 4 GiB − 1.
- **File Extensions**: `.ips`
- **Generation Flags**: `ips32`, `truncate`
- **Format ID**: `ips`

FRIT recognizes optional big-endian output sizes after the end marker. IPS uses three bytes after `EOF`, and IPS32
uses four bytes after `EEOF`. Patch generation automatically selects IPS32 when required, or always with `ips32`.
