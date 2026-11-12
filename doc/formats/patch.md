# Patch formats

File extensions are matched without regard to case.

## General behavior

Generation flags are set with `--flag NAME[=VALUE]` for `frit patch create` and `frit patch convert`, and are listed by
`frit patch format info FORMAT`.

Every patch format copies the patch data into temporary storage owned by the patch object when the patch is loaded, and reads only
that copy afterwards. The patch file is closed, or the read position of a borrowed `open_file()` result is restored, once the copy
is made, so a loaded patch does not depend on the original file. Patch objects MUST be closed to release their storage.

Every patch format accepts `limits=PatchLimits(...)`, imported from `frit.core.file.patch`. The patch size limit applies to every format;
the other limits apply to the formats that use the corresponding resource. Defaults allow 1 GiB each of patch and decoded payload,
8 GiB of output, 64 MiB of normalization input, one million records/container chunks, and 1 MiB per metadata field.
Each limit MAY be increased or set to `None` to disable it. Limit violations reject the patch or source before the corresponding
unbounded allocation or output. For example, `PatchLimits(max_output_size=16 << 30)` permits outputs up to 16 GiB.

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

- **Read Support**: No
- **Write Support**: No
- **Support Planned**: Yes

## RUP / NINJA 2.0

- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.rup`
- **Generation Flags**: None
- **Format ID**: `rup`

Supports reversible XOR, size changes, MD5 validation, metadata, multi-file entries, and ROM normalization.

RUP uses the single-stream patch API: each source is matched to an entry by size and MD5, in either direction.
Embedded filenames are exposed as metadata and never opened automatically. Apply a directory patch once per matching file.
Automatic selection rejects ambiguous matches. Use `RUPPatch(path, source, entry=1)` or `entry='relative/name'` to select explicitly;
indices are zero-based, and duplicate entry names require an index.

The reader accepts raw and normalized input for all ten ROM type tags. It normalizes NES/Famicom (iNES, Famtasia, UNIF),
SNES (including 20/24/48-Mbit copier layouts), N64 byte order, Game Boy, SMS/Game Gear, Mega Drive, PC Engine, and Lynx images.
Both SMD byte orders used by NINJA and LibRUP are accepted when MD5 confirms a match.
FDS and raw entries use unmodified bytes. Normalized output retains NES and Lynx headers, UNIF chunks, and SNES NSRT headers;
other copier headers and interleaving are removed, following NINJA. Output MD5 is checked before restoring container headers.
Resizing a preserved NES, Lynx, UNIF, or NSRT container is rejected because RUP does not describe the required metadata changes.
Supply normalized raw ROM data to apply a resizing patch. UNIF bank boundaries are preserved, source bank checksums are validated,
and existing `PCKn`/`CCKn` checksum chunks are updated after patching.

UTF-8 metadata is decoded strictly; system-codepage metadata is exposed losslessly as Latin-1 because RUP does not identify
which system codepage was used. The format’s 2048-byte header follows the original implementation and documented field lengths.

Bounded transfers and disk-backed output staging are used when applying patches. Raw sources are matched with streaming MD5.
Platform normalization is limited to a configurable input size and uses memory; normalized data and container metadata stay in memory
only within those limits. Record `.data` and file `.overflow` properties materialize payload bytes only when explicitly requested; the
patch MUST remain open. A bound patch reader snapshots its output on the first nonempty read. RUP then reads that snapshot without
rescanning the source; `verify(file)` and `apply()` always validate the supplied source again.

## SSP

- **Read Support**: No
- **Write Support**: No
- **Support Planned**: Yes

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
when `xdelta3` is set. Creating a patch with the `xdelta3` format alias sets the `xdelta3` flag unless it is given explicitly.
`frit patch check` cannot confirm source contents; checksummed patches validate output when applied.

## xdelta

- **Read Support**: No
- **Write Support**: No
- **Support Planned**: Yes
