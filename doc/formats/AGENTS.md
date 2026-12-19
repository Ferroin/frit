# AGENTS.md: format documentation

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

They apply to `doc/formats/`. When it has to be kept in sync with the format implementations is set out in
`packages/frit-core/frit/core/formats/AGENTS.md`.

- Managed databases provided by database plugins MUST NOT be documented in `doc/formats/`; they are documented
  separately in `doc/databases/`. `doc/formats/dat/` documents only DAT file formats.
- Details of supported formats MUST be placed as follows, with plugin-provided format files starting by naming the
  plugin module that provides their formats:
  - ROM formats: in `doc/formats/rom/<manufacturer>.md`, named after the manufacturer package of the platform module,
    with one `##` section per plugin headed `` `<plugin ID>` plugin `` and sorted by plugin ID, holding one `###`
    section per format.
  - Patch, container, and DAT formats: in `doc/formats/patch/<plugin ID>.md`, `doc/formats/container/<plugin ID>.md`,
    and `doc/formats/dat/<plugin ID>.md` respectively, with one `##` section per format. DAT formats that are not
    provided by a plugin MUST use a file named after their module.
  - ROM filesystems: in `doc/formats/filesystem.md`, with one `##` section per filesystem, sorted alphabetically.
- Details of unsupported formats MUST be placed in `doc/formats/UNSUPPORTED.md`, with one `##` section per kind of
  format (`ROM formats`, `Patch formats`, `Container formats`, and `DAT formats`, omitting kinds without unsupported
  formats), one `###` section per platform within it, sorted alphabetically, and one `####` section per format. Formats
  used on several platforms MUST be placed in a section naming all of them, or `Multiple platforms`. When a format
  becomes supported, its details MUST be moved out of this file. Entries MUST NOT include a `- **Supported**: No` item.
- `doc/formats/README.md` MUST contain one summary table per `###` subsection under `## ROM formats`
  (`Cartridge Dump Formats`, `Optical Media Formats`, `Magnetic Disk Formats`, `Tape Formats`, `Digital Formats`,
  `Other Formats`, and `Fallback Formats` in that order), and one summary table in each of the
  `Filesystem Formats`, `Container Formats`, `Patch Formats`, and `DAT Formats`
  sections, with one row per documented format in that category, whether supported or not. The `Filesystem Formats`
  section MUST immediately follow the ROM formats section. The first column MUST be
  headed `Format`, left-aligned, and each cell MUST be a link to that format's heading in its detail file. The remaining
  columns MUST be centered, and each cell MUST be `✅` (supported), `❌` (not supported), `⚠️` (conditionally
  supported), `✴️` (requires a native extension for full functionality), `🔒` (requires user-supplied keys for full
  functionality), or `—` (not applicable). The columns MUST be:
  - ROM formats: `Format`, `Detect`, `Read`, `Write`, `Filesystem Access`, `Verified Against Real Dumps`.
    `Filesystem Access` MUST be `—` for formats without an internal filesystem structure and for unsupported formats.
    For formats with an internal filesystem structure, it MUST describe FRIT’s ability to list and read files in the
    ROM format’s supported filesystems. The requirement that a ROM contain a recognized filesystem MUST NOT make
    this rating conditional. Assess any restrictions imposed by the ROM format itself and disregard the directory
    structure of external containers and filesystems embedded as arbitrary payload data.
    `Verified Against Real Dumps` MUST be `—` for unsupported formats.
  - Filesystem formats: `Format`, `Detect`, `Read`, `Timestamps from Filesystem Metadata`, and
    `Verified Against Real Dumps`. The timestamps column MUST be `✅` if FRIT reports timestamps from the
    filesystem’s own metadata, including volume metadata, or `❌` otherwise. A filesystem’s initial real-dump
    verification MUST be `✅` if any ROM format listed for it is verified, or `❌` otherwise.
  - Container formats: `Format`, `Detect`, `Read`, `Write`. Both the `Write` column and the `Write Support` item in
    the format details MUST describe single-volume output. Support for multi-volume or multi-part archives MUST be
    considered only for detection and reading.
  - Patch formats: `Format`, `Detect`, `Read`, `Write`.
  - DAT formats: `Format`, `Detect`, `Read`, `Write`. Formats internal to FRIT MUST be marked `(internal)` in the
    `Format` column.
- The `Fallback Formats` table MUST list generic ROM formats used to match unrecognized ROMs. A short description
  above the table MUST explain that these formats provide as much functionality as FRIT can support for those ROMs.
- For documentation purposes, `Digital Formats` MUST include executables, programs, applications, and single-file
  packages. `Other Formats` MUST include snapshots, firmware, descriptor and configuration files, sound formats, and
  formats that are inherently folders or non-package archives.
- `Detect`, `Read`, and `Write` in the summary tables MUST be `✅` exactly when FRIT can, respectively, identify files in
  that format, extract data from or otherwise process them, and create them in every form of the format, without
  configuration options or optional packages, and `❌` when it cannot. They MUST be `✴️` when optional native
  extensions are the only requirement for full functionality. They MUST be `🔒` when decryption or encryption keys
  supplied by the user in the configuration are the only requirement for full functionality; keys needed only to read
  an encrypted source format while converting to the format MUST NOT be considered for `Write`. They MUST be `⚠️`
  when full functionality needs specific configuration options or other optional packages, or only some forms of the
  format are supported with all optional packages installed. Inherent limitations of a format itself, such as the
  largest source that the offsets of IPS patches can address, MUST NOT be considered when choosing between these values;
  they MAY be described in the format details. Files that FRIT cannot tell apart from other formats without their
  extension or a header are an exception: their detection MUST still make `Detect` `⚠️`.
  Filesystem `Detect` and `Read` MUST be assessed with the ROM data already available. Keys required by the ROM
  format MUST NOT affect these ratings. Use `🔒` only for additional keys required by the filesystem itself.
  `Filesystem Access` follows the same rules as other ROM ratings, with the exception above for filesystem presence.
  For ROM formats, `Write` MUST be `✅`, `✴️`, `🔒`, or `⚠️` exactly when ROMs in at least one other format can be
  converted to that format. For CHD formats, the `Write` column and the
  `Write Support` item MUST describe standalone output. The `Detect` and `Read` columns and their corresponding
  support items MUST assess detection and reading with all required parent CHDs available.
- Rows in each summary table in `doc/formats/README.md` MUST be sorted alphabetically by the text of the `Format`
  column.
- Format details in `doc/formats/` MUST NOT include format ID aliases; only the canonical format ID MUST be given. A
  specific alias MAY be given its own separate entry in the format details only with explicit authorization from the
  user for that alias.
- Details of each supported ROM, patch, container, and DAT format MUST list `- **Detect Support**:`,
  `- **Read Support**:`, and `- **Write Support**:` items, in that order, directly after the heading, instead of a
  `- **Supported**:` item. Details of each supported ROM format MUST also list a `- **Filesystem Access**:` item directly
  after them. These items MUST use `Yes`, `No`, or `Conditional` as their value, matching `✅`, `❌`, and any of `⚠️`,
  `✴️`, or `🔒` in the summary table, and `- **Filesystem Access**:` MUST use `Not Applicable` for `—`. Any item that is
  `Conditional` MUST be explained in a `- **Conditions**:` item directly after these items, naming the
  configuration options or
  optional packages that are needed, or the unsupported forms of the format, and what is unavailable without them.
  Naming convention details keep a `- **Supported**:` item.
- ROM entries with filesystem access MUST include a `- **Supported Filesystems**:` item after the support and conditions
  items. It MUST link to every supported filesystem entry and identify any that are exposed only as nested filesystems.
- Filesystem entries MUST include `- **Detect Support**:`, `- **Read Support**:`,
  `- **Timestamps from Filesystem Metadata**:`, and `- **Verified Against Real Dumps**:` items matching the summary table.
  Detect and Read MUST use the same values as the corresponding ROM support items. A `- **Conditions**:` item MUST
  explain any conditional rating. Each entry MUST list the canonical ROM format IDs in a
  `- **ROM Format IDs**:` item, sorted lexically and each in backticks, and describe detection and reading requirements
  and unsupported features. The ROM format IDs and the supported filesystem links MUST agree.
- Format details for any layout consisting of multiple files MUST identify each required and optional file or file role.
  The `- **File Extensions**:` item MUST give the extensions for each role, including extensionless files,
  variable extensions, and common conventions when the format imposes no extension.
  The details MUST describe how the files are named and located, including fixed names, shared stems, numbering,
  directory layout, or paths recorded by a descriptor. Rules shared by several entries MAY be documented once and linked
  from each applicable entry or described in a shared section that names the formats it covers.
- Multi-file ROM format details MUST state which file, directory, archive, or archive member paths a user must supply
  to select the ROM, including which paths must be supplied together and which files FRIT locates automatically.
  Unsupported multi-file ROM entries MUST state that FRIT has no selection path for that format.
  Multi-volume container details MUST identify the volume path used to open the complete archive.
- Other items in format details that give a yes/no indication, such as `- **Verified Against Real Dumps**:`, MUST use
  `Yes` or `No` as their value.
- Details of each supported ROM format MUST include a `- **Converts From**:` item directly after its
  `- **Format ID**:` item, listing the canonical format IDs of every format that ROMs can be converted to it from,
  sorted lexically and each in backticks, or `None` if there are none.
- Notes in format details for supported formats MUST be terse but descriptive, covering only identification,
  constraints, parsed data, and limitations. They MUST NOT describe conversions beyond the `Converts From` item,
  RetroAchievements hashing, or libretro ID calculation.
