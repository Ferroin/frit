---
name: libretro-format-audit
description: >-
  Audit FRIT's ROM format coverage, documented format support status, and libretro CRC or serial calculations against
  libretro's officially documented cores and RetroArch's database scanner.
---

# Audit libretro ROM format coverage and CRC handling

Compare the current FRIT checkout against libretro's officially documented cores and RetroArch's database scanner.
Return a Markdown report in the conversation by default. If the user requests a file, write the report to the requested
destination. Do not modify repository files during the audit.

If the user names specific platforms or cores, scope the audit to those targets and state the scope in the report;
otherwise audit all officially documented libretro cores.

## Build the libretro core and format inventory

- Start with the official [libretro documentation](https://docs.libretro.com/) and its source repository
  [libretro/docs](https://github.com/libretro/docs) (`docs/library/` and `mkdocs.yml`, as well as the
  [Core List](https://docs.libretro.com/library/all/)). Enumerate the officially documented cores and inspect each
  core's **Extensions** and content-format sections.
- Cross-check each documented core against its `.info` file in
  [libretro-core-info](https://github.com/libretro/libretro-core-info) (`supported_extensions`, `systemname`,
  `systemid`, `database`, `categories`, and `notes`). Record discrepancies between `libretro/docs` and
  `libretro-core-info` (for example, extensions present in `.info` but omitted from docs, or vice versa).
- Separate ROM and media formats from non-ROM inputs:
  - Distinguish generic archive containers handled by RetroArch or cores (such as `.zip`, `.7z`, `.gz`) from
    platform-specific compressed or container ROM formats (such as `.chd`, `.rvz`, `.wia`, `.cso`, `.pbp`, `.cia`).
  - Exclude non-ROM auxiliary files (such as `.cfg`, `.ini`, `.srm`, `.txt`, BIOS-only files, or launch
    scripts) unless a core uses them as a primary game package or descriptor (such as `.m3u` multi-disc playlists or
    `.cue`/`.gdi`/`.ccd`/`.mds` disc descriptors).
  - Note non-ROM cores (media players, standalone game engines without ROM formats, or utilities) in the coverage
    limits rather than silently omitting them.
- Resolve ambiguous extensions (such as `.bin`, `.rom`, `.img`, `.iso`, `.dsk`, `.tap`, `.cas`, `.chd`, `.cue`,
  `.ccd`, `.mds`) using the core's documentation, `.info` metadata, and upstream core source code where needed so that
  each entry identifies an actual format and media layout rather than a bare extension string.
- Record the upstream revisions (commit SHAs, and release tags where applicable) consulted for `libretro/docs`,
  `libretro/libretro-core-info`, `libretro/RetroArch`, and `libretro/libretro-database`.

## Check FRIT format coverage and documented status

- Check `doc/formats/README.md` and its linked detail pages under `doc/formats/rom/` (and `doc/formats/container/`
  where relevant) for Detect, Read, Write, Filesystem Access, and Conditions or constraints.
- Check `doc/formats/UNSUPPORTED.md` for explicit unsupported entries and their exact documented `Support Planned`
  value.
- Verify documented status against the registered implementations under `packages/frit-core/frit/core/formats/` (and
  `packages/frit-core/frit/core/file/container/` where relevant) and the searchable index in
  `tests/data/builtin-formats.json` (built-in IDs, aliases, extensions, and compound formats).
- Always use the code to verify documented status and record every **Documentation mismatch** separately, including:
  - formats implemented in code that are missing from `doc/formats/README.md` or `doc/formats/rom/`, or still listed
    in `doc/formats/UNSUPPORTED.md`;
  - disagreements between documented Detect, Read, Filesystem Access, or Conditions flags and actual implementation
    behavior;
  - extensions or format aliases supported by code that are omitted from or misrepresented in documentation (or vice
    versa).
- Match on platform, media layout, and variant. Group equivalent aliases and extensions. Keep materially different
  encodings, containers, and layouts distinct when their coverage differs. Check whether format-specific support exists
  beyond generic fallback (`packages/frit-core/frit/core/formats/fallback/`) or generic container access, and whether
  optional native extensions, encryption keys, or input restrictions limit support.
- Classify each format coverage gap as:
  - **Unsupported** (with the exact documented `Support Planned` value from `doc/formats/UNSUPPORTED.md`);
  - **No FRIT entry found** (absent from docs and code; plan unknown);
  - **Partial support** (state precisely what can be detected or read, whether only a generic fallback applies, and
    what variant or input is missing).
- Cite any project policy that explicitly rules out support (such as the `Current Generation Support` policy in
  `doc/formats/README.md`). Lack of write support alone is outside this audit.

## Verify libretro CRC and identifier handling

For every format from the audited cores that FRIT supports (including partial support that can read ROM data), verify
how FRIT computes `lr_crc` and matches against libretro RDB files compared to RetroArch's database scanner:

- Inspect upstream [RetroArch](https://github.com/libretro/RetroArch) at its current revision:
  - `tasks/task_database.c` for scanner dispatch, archive handling, file extension routing, whole-file or track CRC32
    calculation (`<CRC32>|crc`), serial lookup (`<serial>|serial`), and fallback behavior;
  - `tasks/task_database_cue.c` for `MAGIC_NUMBERS`, `detect_system()`, `intfstream_get_serial()`, `detect_*_game()`,
    CUE/GDI/ISO/CHD/PBP track selection and CRC/serial extraction, and multi-disc suffix rules;
  - `libretro-common/streams/chd_stream.c` (`chdstream_find_special_track()` and CHD data track reading) and
    `libretro-common/streams/interface_stream.c` or other stream helpers invoked by the scanner.
- Cross-check [libretro-database](https://github.com/libretro/libretro-database) when needed to confirm whether a
  system's RDB records match by `crc`, by `serial`, or are absent, and whether RDB entries expect headered or
  headerless CRC32 values.
- Inspect FRIT's `lr_crc` assignment and implementation for each supported format under
  `packages/frit-core/frit/core/formats/`, along with the shared helpers in:
  - `packages/frit-core/frit/core/rom/hash.py` (`LibRetroCRC`, `RANotSupported`);
  - `packages/frit-core/frit/core/rom/base.py`, `flat.py`, and `magnetic/base.py` (default `_hash_data` vs raw bytes,
    header stripping, or byte-order normalization);
  - `packages/frit-core/frit/core/rom/optical/base.py` (`LibRetroSerial`, `LibRetroDescriptorCRC`,
    `libretro_disc_suffix()`) and `packages/frit-core/frit/core/rom/optical/retroarch.py` (`MAGIC_NUMBERS`,
    `detect_system()`, `serial()`, `LibRetroBareImage`, CUE/GDI/CHD helpers);
  - `packages/frit-core/frit/core/rom/helpers/playlist.py` (`LibRetroPlaylistCRC`) and format-specific `LibRetro*`
    classes;
  - `packages/frit-core/frit/core/dat/formats/libretro_rdb.py` and `packages/frit-core/frit/core/dat/match.py` for RDB
    identifier normalization and matching.
- Check for and classify each finding:
  - **Missing / Unsupported**: FRIT supports reading the format but sets `lr_crc` to `RANotSupported` or omits a
    working `lr_crc` path where RetroArch computes a CRC32 or serial.
  - **Incorrect / Divergent**: FRIT computes an `lr_crc` value that differs from RetroArch in hashed byte range
    (such as headered vs headerless or unswapped vs raw bytes), track selection, magic offset or scan span, serial
    extraction or formatting, disc suffix, case/suffix formatting (`|crc` vs `|serial`), or fallback behavior when no
    serial is found.
  - **Matching gap**: FRIT computes an identifier that does not match how `libretro_rdb.py` or `match.py` indexes or
    matches libretro RDB entries.
  - **Unverified**: upstream RetroArch or database behavior could not be established from the inspected sources; state
    what evidence is missing.

## Report the results

Include the audit date, FRIT commit and any relevant local changes, scope of cores audited, upstream revisions or
release versions consulted, and any limits on coverage (including excluded non-ROM cores and incomplete source
coverage).

Use separate sections for:

1. **Format coverage gaps** (sorted by platform then format):

| Platform | Core(s) | Format and extensions | Libretro evidence | FRIT status and support plan | FRIT evidence |
| --- | --- | --- | --- | --- | --- |

2. **FRIT documentation mismatches** (sorted by platform then format):

| Platform | Format and extensions | Documented status | Actual implementation | FRIT evidence |
| --- | --- | --- | --- | --- |

3. **Libretro CRC and identifier handling gaps** (sorted by platform then format):

| Platform | Format and extensions | RetroArch behavior | FRIT `lr_crc` behavior | Gap type | Evidence |
| --- | --- | --- | --- | --- | --- |

Link to evidence for each row, using commit-pinned upstream source links where available and repository-relative paths
for FRIT evidence. Summarize counts per category and state explicitly when a section has no confirmed gaps.
