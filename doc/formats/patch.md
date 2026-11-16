# Patch formats

File extensions are matched without regard to case.

## General behavior

Generation flags are set with `--flag NAME[=VALUE]` for `frit patch create` and `frit patch convert`, and are listed by
`frit patch format info FORMAT`.

Loaded patches use a temporary copy of the patch data. Default resource limits allow 1 GiB each of patch and decoded payload,
8 GiB of output, 64 MiB of normalization input, one million records/container chunks, and 1 MiB per metadata field.
Patches or sources exceeding an applicable limit are rejected before unbounded allocation or output.

## APS

- **Read Support**: No
- **Write Support**: No
- **Support Planned**: No

APS patches are not well documented outside of RomPatcher.JS and parsing is dependent on the format of the ROM being patched in a way that
can't be cleanly inferred from the patch file itself, which makes it almost impossible to cleanly implement with how frit handles patches. If
you are a patch author, _please_ just create BPS patches instead. If you are dealing with an APS patch, either pester the patch author to
provide a BPS patch instead, or use RomPatcher.JS to apply it and then generate a BPS patch for long-term usage.

## BSDiff

- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.bsdiff`, `.bdf`
- **Generation Flags**: None
- **Format ID**: `bsdiff`

Supports BSDIFF40, including signed source seeks and all three bzip2 streams. BSDIFF40 does not record a source checksum or size, so
`frit patch check` cannot confirm the source’s contents. Bounded transfers and disk-backed output staging are used when applying patches.

## BPS

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.bps`
- **Generation Flags**: None
- **Format ID**: `bps`

Generated patches contain no metadata.

## IPS / IPS32

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.ips`
- **Generation Flags**: `ips32`
- **Format ID**: `ips`

Patch generation automatically selects IPS32 when required, or always with `ips32`. Shrinking targets are rejected; truncation extensions
are not supported.

## Paper Mario Star Rod patch

- **Read Support**: No
- **Write Support**: No
- **Support Planned**: No

Unlike APS, PMSR patches are very well documented, but they’re dependent not just on the format of the ROM but the actual content, because
they’re specialized for patching only the original N64 version of Paper Mario. This inherently makes them completely incompatible with how
frit implements patch support. If you need to apply one of these, either use the official tooling or RomPatcher.JS.

## PPF 1.0, 2.0, and 3.0

- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.ppf`
- **Generation Flags**: None
- **Format ID**: `ppf`

Supports PPF 1.0, 2.0, and 3.0 patches, including `FILE_ID.DIZ` trailers, PPF 2.0 source size and BIN block checks, and PPF 3.0 64-bit offsets,
BIN (`0x9320`) and GI (`0x80a0`) block checks, and undo data (ignored during forward application). Records writing past the end of the source
extend the output with zero-filled gaps. Description and `FILE_ID.DIZ` metadata are decoded as Latin-1.

## RUP / NINJA 2.0

- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.rup`
- **Generation Flags**: None
- **Format ID**: `rup`

Supports reversible XOR, size changes, MD5 validation, metadata, multi-file entries, and ROM normalization.

Entries are matched by source size and MD5 in either direction; ambiguous matches require explicit entry selection. Embedded filenames
are exposed as metadata and never opened automatically. Multi-file patches require a separate application for each matching file.

Accepts raw and normalized input for all ten ROM type tags, including both SMD byte orders when MD5 confirms a match. NES, Lynx, UNIF,
and SNES NSRT headers are retained; other copier headers and interleaving are removed. Output MD5 is validated. Resizing a preserved
NES, Lynx, UNIF, or NSRT container is rejected because RUP does not describe the required metadata changes. UNIF bank boundaries are
preserved, bank checksums are validated, and existing checksum chunks are updated.

UTF-8 metadata is decoded strictly. System-codepage metadata is exposed as Latin-1 because the format does not identify the codepage.
The header is 2048 bytes. Platform normalization uses memory within the configured input size limit; patch transfers and output staging
use bounded transfers and temporary storage.

## SSP

- **Read Support**: No
- **Write Support**: No
- **Support Planned**: No

SSP (Sega Saturn Patcher) is a proprietary, undocumented format used by the closed-source Sega Saturn Patcher tool. Rather than operating on a
single flat binary stream, SSP packages disc-level modifications—such as ISO 9660 file replacements, multi-track layout handling, and disc
rebuilding—that are incompatible with how frit handles patches.

## UPS

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.ups`
- **Generation Flags**: None
- **Format ID**: `ups`

## VCDIFF / xdelta3

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.vcd`, `.vcdiff`, `.xdelta`, `.xdelta3`
- **Generation Flags**: `xdelta3`
- **Format ID**: `vcdiff`

Reads VCDIFF and xdelta3 patches, including compressed patches. Creates uncompressed VCDIFF patches, with per-window Adler-32 checksums
when `xdelta3` is set.
`frit patch check` cannot confirm source contents; checksummed patches validate output when applied.

## xdelta 1

- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.xdelta`
- **Generation Flags**: None
- **Format ID**: `xdelta1`

Reads the 1.0, 1.0.4, and 1.1/1.2 encodings supported by the restored xdelta 1 decoder, including gzip-compressed data and control
streams, sequential source offsets, and source/output MD5 validation. The no-verify flag disables checksum checks, but sizes are still checked.
Only single-input patches are supported. Historical normalized patches and obsolete instruction types rejected by the restored decoder are
unsupported. Patches with compressed-source or compressed-target flags are rejected. Filenames are Latin-1 metadata and are never opened
automatically.
