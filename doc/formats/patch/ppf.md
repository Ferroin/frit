# `ppf` plugin

These formats are provided by the `ppf` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## PPF 1.0

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.ppf`
- **Generation Flags**: None
- **Format ID**: `ppf-1`

Matches the `PPF10` signature and encoding method 0. Reads the 50-byte header description, reported as `description`.
Records can extend the output with zero-filled gaps.

## PPF 2.0

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.ppf`
- **Generation Flags**: None
- **Format ID**: `ppf-2`

Matches the `PPF20` signature and encoding method 1. Reads the 50-byte header description, reported as `description`.
Validates the source size and the BIN block at `0x9320` and reads optional `FILE_ID.DIZ` metadata.

## PPF 3.0

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.ppf`
- **Generation Flags**: `block-check`, `gi`, `undo`
- **Format ID**: `ppf-3`

Matches the `PPF30` signature and encoding method 2. Reads the 50-byte header description, reported as `description`.
Supports 64-bit offsets, optional BIN (`0x9320`) and GI (`0x80a0`) block checks, and optional `FILE_ID.DIZ` metadata.
Reads undo data and ignores it during forward application.

PPF 3.0 cannot shrink the target, so patch generation requires the target to be at least as large as the source.
Setting `block-check` requires the source to be large enough to contain the 1024-byte block check region for the
selected image type (`BIN` by default, or `GI` with `gi`). Setting `undo` includes original source bytes in each
record.
