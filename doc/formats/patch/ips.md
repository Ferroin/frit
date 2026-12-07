# `ips` plugin

This format is provided by the `ips` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## IPS / IPS32

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.ips`
- **Generation Flags**: `ips32`, `truncate`
- **Format ID**: `ips`

FRIT recognizes optional big-endian output sizes after the end marker. IPS uses three bytes after `EOF`, and IPS32
uses four bytes after `EEOF`. Patch generation automatically selects IPS32 when required, or always with `ips32`.

The format itself limits what patches can do. Plain IPS cannot shrink the target, so a shrinking patch is only created
with the `truncate` flag, which adds an output size. The offsets of IPS records address at most 16 MiB (4 GiB for
IPS32), so patches cannot be applied to larger sources, and patches for sources larger than 4 GiB − 1 or producing
targets larger than 4 GiB cannot be created.
