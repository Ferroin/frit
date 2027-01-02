# Using the FRIT MCP server

Install `frit-frontend-mcp` in a Python 3.15 or newer environment. Configure your MCP client to start the `frit-mcp` executable
with no arguments for the default stdio transport. Use `frit-mcp --help` for startup options.
The server provides ROM inspection, patching, conversion, container access, and database tools.
Command-line help and usage errors are formatted with rich-click.

## Startup and configuration

```sh
frit-mcp
frit-mcp --config-file config.yaml
frit-mcp --transport http --host 127.0.0.1 --port 8000
```

The default transport is `stdio`. The `http` and `streamable-http` CLI choices both select streamable HTTP; `sse`
selects SSE. The default HTTP host is `127.0.0.1` and port is `8000`. `--config-file` selects a configuration file.
`--transport`, `--host`, `--port`, `--log-file`, and `--log-level` override configuration settings. The log level
defaults to `INFO`. Messages are written to stderr, so that stdio protocol output stays separate, or only to the log
file if one is configured. When the server is started with `frit mcp`, the options of the same names given before `mcp`
are used as well. The short options are `-c`
(`--config-file`), `-t` (`--transport`), `-h` (`--host`, not help), `-p` (`--port`), and `-l` (`--log-level`).

The server uses the [same configuration file as the CLI](../CONFIG.md), including the
[`mcp` section](../CONFIG.md#mcp-server-options) for server-specific options such as disabled tools and the size limit
for returned file data. Plugin modules selected by the [`plugins` section](../CONFIG.md#plugins) are loaded when the server starts;
the server does not start if a listed module cannot be loaded. The server
[reloads its configuration](../CONFIG.md#reloading) when the configuration file changes or on `SIGUSR1`, and reopens its
log file on `SIGHUP`.

Each worker process handles one complete tool call at a time, including input preparation and database operations.
With multiple workers, tool calls can run in parallel. [`concurrency.workers`](../CONFIG.md#concurrency) sets the number
of worker processes. Set it to `0` to handle calls in the server process. Worker processes start when first needed.
They load the same plugins as the server and send messages to its log. If a worker process stops unexpectedly,
the calls running in it fail with a tool error, and new worker processes are started for later calls.

When the [`dats`](../CONFIG.md#dats) path is configured, the server stores its DAT files in
the [DAT cache](../cli/README.md#dat-cache) in the background when it starts and after each configuration reload. Calls
to `dat_match` that use the configured path wait for this to finish, so that they load the DATs from the cache, while
all other calls are handled right away. A directory of DAT files is processed in parallel by the worker processes, and a
single DAT file, or any DATs when `concurrency.workers` is `0`, by a background thread of the server process. A reload or
shutdown skips the DAT files that have not been started yet. Failures are logged as warnings, and reported again by
`dat_match` calls using the DATs.

When no tools are listed as disabled in the configuration, then all available tools will be registered.

## Run with Docker

Configure your MCP client to launch Docker over stdio. Use `-i` to keep stdin open and omit `-t` so Docker keeps stdout
and stderr as separate pipes. Bind-mount existing host directories for the ROMs and any files the server will create.

```sh
docker run --rm -i \
  --mount "type=bind,src=$PWD/roms,dst=/roms,readonly" \
  --mount "type=bind,src=$PWD/output,dst=/output" \
  ahferroin7/frit:latest mcp --transport stdio
```

For a client that accepts `mcpServers` configuration, substitute the absolute paths of your host directories.

```json
{
  "mcpServers": {
    "frit": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "--mount", "type=bind,src=/home/user/roms,dst=/roms,readonly",
        "--mount", "type=bind,src=/home/user/output,dst=/output",
        "ahferroin7/frit:latest", "mcp", "--transport", "stdio"
      ]
    }
  }
}
```

Call `rom_info` with `{"file_path": "/roms/game.nes"}`. To write a report into the output mount, call `rom_report` with
`{"directory": "/roms", "output_path": "/output/report.json"}`. See the [shared Docker instructions](../cli/README.md#run-with-docker)
for image tags, registries, persistence, and file ownership.

## Submitting files and reading results

When `features` reports `local_files: true`, pass `file_path` to open a file on the server. Relative paths
are interpreted from the server's working directory. For example, call `rom_info` with
`{"file_path": "/roms/game.nes"}`. The server reads the file in place using its own filesystem permissions. Tools
that take a ROM also accept a local directory, for ROMs stored as a directory such as extracted arcade sets.

To upload a file, pass `data` (the complete file bytes encoded as Base64) and `filename` (a nonempty name that
supplies identification context such as the extension). Provide exactly one of these two submission forms.
The server stores the decoded file under its basename in a disk cache, and rejects files larger than
`mcp.max-submission-size`. The cache keeps recently submitted files, as configured by
[`mcp.submission-cache`](../CONFIG.md#mcp-server-options), so repeated calls with the same `data` and `filename` reuse
the stored file and, where possible, the work already done for it. For example, prepare Base64 locally in Python:

```python
import base64
from pathlib import Path

data = base64.b64encode(Path('game.nes').read_bytes()).decode('ascii')
arguments = {'data': data, 'filename': 'game.nes'}
```

Send `arguments` to `rom_info` using your MCP client's tool-call interface.
Successful tool results contain a `result` field in structured content. Invalid Base64, unknown selected formats,
and failed loading produce tool errors. If loading finds multiple candidate formats, specify `format` and retry;
the server never prompts interactively. ROM loading disables automatic patch discovery and inspects the submitted bytes,
except in the [report tools](#reports), which scan a directory on the server.
There is no `--output-format` equivalent for MCP tools.

Each Base64 upload has its own cache directory. A child CHD submitted on its own needs a sibling parent, which
is unavailable even if the parent was submitted in a separate call. With `file_path`, the server can find sibling
files alongside the submitted file. See [CHD format support](../../formats/README.md#optical-media-formats).

Tools that take a ROM also accept a ROM made of several files, such as a CUE sheet and its track files, as one
submission: pass `files`, mapping each filename to its Base64 data, in place of `data`, and name the primary file of
the set, such as the CUE sheet, in `filename`. The files are stored together in one cache directory under their names,
so each name must be a plain filename that the other files refer to, without directory parts or surrounding
whitespace. `mcp.max-submission-size` applies to each file of the set.

```python
files = {name: base64.b64encode(Path(name).read_bytes()).decode('ascii') for name in ('game.cue', 'game.bin')}
arguments = {'files': files, 'filename': 'game.cue'}
```

## ROM cache

`rom_info`, `dat_match`, `lr_crc`, `lr_lookup`, `ra_hash`, `ra_lookup`, the report tools (`rom_report`, `dat_report`,
`lr_report`, and `ra_report`), `manage`, `dat_generate`, and `dat_fixdat` take the formats and hashes of files on the
server from the [ROM cache](../CONFIG.md#rom-cache), which they share with the CLI, and add what is missing. Nothing is
stored there about files that a client submits as Base64 data. `rom_verify` and the `hash_<algorithm>` tools always read
the files.

## Tools

In the table, `file_path` can replace the pair `data` and `filename` when local file submissions are enabled, and
`files` can replace `data` for tools that take a ROM.

| Tool | Main arguments | `result` |
| --- | --- | --- |
| `features` | None | Local file support, native extension, DAT, supported hash, and plugin configuration status. |
| `rom_format_list` | None | Sorted ROM format IDs. |
| `rom_format_info` | `format_id` | ROM format metadata. |
| `rom_format_detect` | `data`, `filename` | Format ID to `{match, name}` mapping. |
| `lr_crc` | `data`, `filename` | Libretro CRC identifier, or the derived one with `derived`. |
| `lr_lookup` | `data`, `filename` | Local libretro match results (`matched`, `matches`, `filtered`, `errors`). Accepts [`filters`](#filtering-database-entries). |
| `db_list` | None | The databases that FRIT manages, keyed by database ID, with the state of their local copies. |
| `db_update` | `db_id` (one ID or a list) | Fetch a database and parse it for matching; optional `force` and `match`. Returns whether the parsed data was updated, how many databases it holds, whether it is `incomplete`, and the files that could not be parsed. |
| `hash_<algorithm>` | `data`, `filename` | Lowercase hexadecimal digest of the file bytes. |
| `ra_hash` | `data`, `filename` | RetroAchievements hash string. |
| `ra_lookup` | `data`, `filename` | RetroAchievements match results (`matched`, `matches`, `filtered`, `errors`). Accepts name [`filters`](#filtering-database-entries). |
| `rom_info` | `data`, `filename` | ROM metadata. |
| `rom_verify` | `data`, `filename` | ROM and container verification results. |
| `rom_fs_list` | `data`, `filename`, `path` | List of `{name, type}` entries, with `target` added for symbolic links. |
| `rom_fs_stat` | `data`, `filename`, `path` | Entry metadata. |
| `rom_fs_cat` | `data`, `filename`, `path` | Exact file contents, or the range selected by `offset` and `length`, as a Base64 string. |
| `patch_format_list` | None | Sorted patch format IDs. |
| `patch_format_info` | `format_id` | Patch format metadata, including whether the format can be read and created. |
| `patch_format_detect` | `data`, `filename` | Format ID to `{match, name}` mapping. |
| `patch_info` | `data`, `filename` | Patch metadata; fails for formats that can be detected but not read. |
| `container_format_list` | None | Sorted container format IDs. |
| `container_format_info` | `format_id` | Container format metadata. |
| `container_format_detect` | `data`, `filename` | Format ID to `{match, name}` mapping. |
| `container_info` | `data`, `filename` | Container metadata. |
| `container_verify` | `data`, `filename` | Container verification results. |
| `dat_format_list` | None | Sorted DAT format IDs. |
| `dat_format_info` | `format_id` | DAT format metadata. |
| `dat_format_detect` | `data`, `filename` | Format ID to `{match, name}` mapping. |
| `dat_info` | `data`, `filename` | DAT metadata. |
| `dat_match` | `data`, `filename` | Match results (`matched`, `matches`, `filtered`, `errors`), optionally [filtered](#filtering-database-entries), against a submitted DAT (`dat_path` or `dat_data` and `dat_filename`), managed databases (`db_ids`), or configured `dats` path. DATs from the configured path use the [DAT cache](../cli/README.md#dat-cache). When several entries match the ROM, the order of `matches` is not guaranteed. |
| `dat_convert` | DAT submission or `db_id`, `output_format` | Converted DAT file, with its `format`, `name`, `entries`, `filtered`, and `losses`. See [DAT conversion](#dat-conversion). |
| `plugins` | None | Plugin modules, versions, enabled status, and configuration requirements. |
| `config_dump` | Optional `format` (`json` by default, `toml`, or `yaml`) | Effective configuration text with plugin option values omitted. YAML output starts with a `---` document marker. |
| `config_get` | `key`, optional `source` (`effective` by default, `file`, or `default`) | Configuration value or section selected by a Python/JSON-style key path, with plugin option values omitted as in `config_dump`. |
| `config_set` | `key`, `value` (unless `unset`), optional `unset` (`false` by default) | Set, append (`key[]`), extend (`key[+]`), or unset a configuration value in the server configuration file; returns `{status, path, warnings}`. |
| `config_setup` | None | Save configuration changes entered through MCP form elicitation. |
| `cache_stat` | None | Entries, size in bytes, and path of the DAT cache (`dat`), the ROM cache (`rom`), and the submission cache (`submission`). The other keys of `rom` are those of [`frit cache stat`](../cli/README.md#rom-cache). |
| `cache_prune` | Optional `check` (`false` by default) to also look for damaged entries of the ROM cache | Number of stale or excess entries removed and bytes freed, in total and for the DAT cache (`dat`), the ROM cache (`rom`), and the submission cache (`submission`). The other keys of `rom` are those of [`frit cache prune`](../cli/README.md#rom-cache), and so is [`old-directory`](../cli/README.md#dat-cache) of `dat`. |
| `rom_convert` | ROM submission, `output_format` | Converted ROM. Output formats made of several files return `{primary, files}`, mapping each filename to Base64 data, in the same form as a `files` submission. With `output_path`, the other files are written beside it, `files` lists the path and size of each, and no file is written unless all can be. |
| `rom_fs_cp` | ROM submission, `path`, `destination` | Local path of the extracted file or directory. |
| `patch_check` | Original and patch submissions | Whether the original file verifies against the patch. |
| `patch_apply` | Original and patch submissions | Patched file. |
| `patch_create` | Original and target submissions, `output_format` | Generated patch. |
| `patch_convert` | Original and patch submissions, `output_format` | Converted patch. |
| `patch_auto_list` | `file_path` | Discovered patches in application order. |
| `patch_auto_apply` | `file_path`, `output_path` | Path and size of the patched file. |
| `container_create` | File submission or local directory, `output_format` | Created container. |
| `container_convert` | Container submission, `output_format` | Converted container. |
| `container_ls` | Container submission, optional `path` | Entries and their types. |
| `container_stat` | Container submission, optional `path` | Entry type and file size in bytes. |
| `container_cat` | Container submission, `path` | Base64 file contents, optionally limited by offset and length. |
| `container_cp` | Container submission, `path`, `destination` | Local path of the extracted file or directory. |
| `dat_cache` | Optional DAT submission or local directory | Counts and parse errors from DAT cache population. |
| `db_status` | `db_id` (one ID or a list) | Database status, paths, and on-disk sizes. |
| `db_clean` | `db_id` (one ID or a list), optional `parsed` | Database ID and whether parsed data was also removed. |
| `db_export` | `db_id` (one ID or a list), `destination` or `archive_format` | Exported directory or archive, or a Base64 archive. Available without local files, but `destination` requires them; without `destination`, `archive_format` is required and the archive is limited by `mcp.max-cat-size`. |
| `rom_report`, `dat_report`, `lr_report`, `ra_report` | Local `directory` | Scan summary and report text (`json`, `yaml`, or `csv`), or the selected `output_path`. JSON and YAML reports hold the rows under `rows`. `lr_report` and `ra_report` include a row for each ROM without matches, as the CLI does, while `dat_report` counts such ROMs as `ignored`. Each report scans its directory in the worker handling the call, one file at a time. The other files of a ROM made up of several files, such as the tracks named by a CUE sheet, are not reported or counted on their own. |
| `manage` | Local `source` and `target` directories | Status of a new job that [organizes a collection](#organizing-collections). |
| `dat_generate` | Local `source` and new local `output_path` | Status of a new job that [writes a DAT listing the ROMs in `source`](#generating-dats). |
| `dat_fixdat` | Local `source` and `output_path` directories | Status of a new job that [writes DATs of the files that `source` lacks](#listing-missing-files). |
| `job_status` | `job_id` | Status of the job, with its summary once it has ended. |
| `job_cancel` | `job_id` | Status of the job after telling it to stop. |

The server registers `cache_prune`, `config_get`, `config_set`, `config_setup`, `container_cp`, `dat_fixdat`,
`dat_generate`, `db_clean`, `db_update`, `job_cancel`, `job_status`, `manage`, both `patch_auto` tools, `rom_fs_cp`, and
the four report tools only when local files are enabled. The tool list updates when the configuration reloads. When
local files are disabled, `cache_stat` and `db_status` leave out the paths of files on the server, and `dat_match`
against the configured `dats` shows the paths of DAT files relative to the configured directory, or only the file name
when `dats` names a file.

For patch operations with multiple inputs, the original uses `data` and `filename` or `file_path`. The patch uses
`patch_data` and `patch_filename` or `patch_path`. The modified file for `patch_create` uses `target_data` and
`target_filename` or `target_path`. Choosing the `xdelta3` alias of VCDIFF as `output_format` sets its `xdelta3` flag
unless `flags` gives it, as in the CLI. Binary outputs are Base64, limited by `mcp.max-cat-size`, unless you provide a new
server-local `output_path` where supported. Both automatic patch tools require a local input, and `patch_auto_apply`
also requires a local output. With `output_path`, tools that write a single file return its `path` and `size`.

`rom_convert` accepts `format`, `exclude_rom_formats`, `exclude_container_formats`, `patches`, `patch_format`, and
`exclude_patch_formats`, as `rom_verify` does. It also accepts `options`, an object with the [conversion
options](../CONFIG.md#conversion-options) of the output format, such as `{"bin-layout": "rom"}`, which `rom_format_info`
lists. A `null` value selects the default of an option instead of the configured one. `patch_check`, `patch_apply`, and
`patch_convert` accept `format` and `exclude_patch_formats` for the patch, and `patch_auto_list` and `patch_auto_apply`
accept `exclude_patch_formats` and `exclude_container_formats`. `container_ls`, `container_stat`, `container_cat`,
`container_cp`, and `container_convert` accept `format` and `exclude_container_formats`. `patch_create`,
`patch_convert`, `container_create`, `container_convert`, and `db_export` accept `flags`, which set format-specific
options of the output format writer as the CLI `--flags` option does. `dat_cache` accepts `formats`,
`exclude_dat_formats`, `exclude_container_formats`, `recursive` (default `true`), `strict` (default `false`), and
`force` (default `false`).

Files written to an `output_path` appear only once complete, and existing files are preserved.
On filesystems without hard links, FRIT uses an exclusive rename when available.
If the filesystem supports neither operation, FRIT checks that the destination is free and then renames the completed
file. Another program that creates the destination between those steps can have its file replaced.

`config_get` and `config_set` read and update individual configuration keys or sections using the same
Python/JSON-style key paths as [`frit config get` and `frit config set`](../cli/README.md#output-and-configuration):
dot-separated identifiers (accepting both hyphenated configuration keys and underscored Python field names), quoted
mapping keys in brackets, and signed integer list indices. Both tools require `mcp.local-files`. `config_get` accepts
`source` (`effective` by default, `file`, or `default`) and omits plugin option values in the same way as
`config_dump`. `config_set` accepts `key[]` to append a single element in `value`, `key[+]` to extend a list with an
array in `value` (starting from the option's default list when unset), and `unset: true` without `value` to remove
`key` from the file. `value` is otherwise required, and `null` sets a nullable option to `null`. Secret plugin options
(such as API keys and encryption keys) are rejected, including within values given for the keys that contain them.

`config_setup` asks for a JSON object of changes using MCP form elicitation. It preserves omitted settings and validates
changes before writing them. Use a client that supports form elicitation and keep credentials out of the form.
For TOML files, both `config_set` and `config_setup` clear a nullable setting given `null` when omitting it preserves
the same value, and write a `null` plugin or module selector as `false`.
With no explicit path or existing configuration file, they create `config.yaml` in the user configuration directory.

The `features` result contains `native`, `dat`, and `plugins` mappings, a `hashes` list, and a `local_files`
boolean. The `hashes` list gives the names accepted by the `rom_info` argument `hashes` and the
[`hashes` configuration option](../CONFIG.md#hashes). The list includes `blake3`, `xxh3_64`, and `xxh3_128`
when their extras are installed.
Native entries include an availability flag and describe the functionality each extension provides. Extensions that
pick implementations for the features of the processor at runtime also have an `acceleration` mapping from each
operation to the implementation in use, as described for [`frit features`](../cli/README.md#feature-availability):
`generic` means that no hardware acceleration is used. The DAT mapping reports whether the default source was configured
and is readable and whether remote database access is installed. Plugin entries give the configured `status` and
runtime `state`. Each requirement has a `status` of `specified` or `unspecified` and a `specified` boolean. An option
explicitly set to `null` counts as specified. The result omits API keys, plugin option values, and local filesystem paths.

List tools accept `aliases` (default `false`). Info tools for formats take a single format ID. Format IDs and aliases
given to any tool are matched ignoring case, as in the CLI. File info and filesystem tools accept optional `format` to
select a format directly. Detection tools instead take optional `formats` (a list of IDs to check), `include_all`
(default `false`), and `ignore_extensions` (default `false`). Empty or omitted `formats`
checks the normal set. `include_all: true` includes detection statuses beyond the best matches; a normal detection with
no matches returns an empty mapping.

The `rom_info`, `dat_match`, and `dat_report` tools accept `raw_fallback`. Omit it to use the
[raw-fallback setting](../CONFIG.md#raw-fallback), which is enabled by default. When enabled, `rom_info` returns a
successful report with `Unrecognized file` in the `format` field, including for the sole file of an archive.
Set `raw_fallback` to `false` when checking whether a file has a recognized ROM format.

Set the optional `rom_info` argument `skip_hashes` to `true` to skip computing hashes. The result contains an empty
`hashes` mapping, including for any arcade set members. The default is `false`.
The optional `rom_info` argument `hashes` selects the hashes to compute with a list of strings, such as
`["crc32", "sha1"]`. Each item is a hash name as described for the [CLI `--hashes` option](../cli/README.md#commands),
and items are applied in the same way: `+` and `-` prefixes add hashes to and remove them from the selection, which
starts from the [`hashes` configuration option](../CONFIG.md#hashes) unless the first item has no prefix, `default`
selects the default hashes, and `all` selects every available hash. Pass `[]` to select no hashes, and omit it or pass
`null` to use the configuration option. Unknown hash names, including empty strings, and hashes whose extra is not
installed produce a tool error. `skip_hashes` takes precedence over `hashes`.
The result always includes the [derived libretro ID](../cli/README.md#derived-libretro-id) as `libretro_derived_id`, even
if it is the same as `libretro_crc`. It is `Skipped` if it is not selected.
With hashing enabled, the top-level standard digests, such as CRC32 and SHA256, cover the whole ROM file or
reconstructed disc image when available. The `components` mapping holds hashes for headerless data, tracks, companion
files, or chip files as applicable. The `container` mapping reports supported stored checksums and their verification
results.

ROM detection, info, and filesystem tools accept `exclude_rom_formats` and `exclude_container_formats`. Patch detection
and info accept `exclude_patch_formats`. Container detection and info accept `exclude_container_formats`. DAT detection
and info accept `exclude_dat_formats` and `exclude_container_formats`. `dat_match` accepts `dat_path` for a
server-local DAT or `dat_data` and `dat_filename` for a Base64 upload. To match against
[managed databases](#databases), pass their IDs in `db_ids`. The tool uses the configured `dats` path when you omit
these options. It also accepts `format`, `exclude_rom_formats`, `exclude_container_formats`, `dat_formats`,
`exclude_dat_formats`, `min_match` (default `'DERIVED_IDENTIFIER'`, see
[match strengths](../cli/README.md#match-strengths)), `recursive` (default `true`), and `strict` (default `false`).
Omit these exclusion lists or pass `null` to use the [configured defaults](../CONFIG.md#exclude-formats); pass `[]` to
clear a configured exclusion. Excluded IDs and aliases are matched ignoring case, and unknown IDs are logged as a
warning and ignored. ROM format exclusions filter autodetection, not the explicit `format` selection. Tool argument
names use underscores, while configuration keys such as `exclude-formats` and `disabled-tools` use hyphens.

See the [filesystem tools guide](rom-fs.md) for virtual paths and complete request/result examples, the
[format catalog](../../formats/README.md) for supported data formats and limitations, and the
[database catalog](../../databases/README.md) for managed databases.

## File hashes

Use tools such as `hash_sha256` or `hash_crc32` to hash the bytes of one file. Pass Base64 `data` and `filename`, or
pass `file_path` when `features.local_files` is true. The `result` field contains the lowercase hexadecimal digest
string. The server registers a tool for each available whole-file algorithm. The `ra_hash` and `lr_crc` tools
compute the corresponding ROM identifiers.

## Verification

`container_verify` accepts the same format options as `container_info`. It checks container structure and
payload integrity, including stored checksums supported by the format reader.

`rom_verify` accepts the format and exclusion options of `rom_info`. It checks the containers that store the
ROM and verifies the internal checks supported by its format. An optional `patches` array supplies patches in
application order. Each entry is an object with `file_path` or with Base64 `data` and a `filename`. Use
`patch_format` to specify the format of the submitted patches or `exclude_patch_formats` to restrict their
autodetection. Automatic patch
discovery is disabled. The ROM checks use the patched data and container checks use the original stored data.

Both tools return `format`, `passed`, and `checks` under `result`. Each check has a `target`, a `check` name, a
`passed` result, and a `detail` string. An individual result can be `null` if the check could not be performed or did
not apply to the input. Any failed check sets the overall result to `false`.

## Organizing collections

`manage` copies the ROMs found under the server-local directory `source` into the directory `target`, sorted and named
as [`frit manage`](../cli/manage.md) does. That page describes which files are copied and how they are named. The files
in `source` are never changed.

The copy runs as a job in the server, as it can take longer than clients wait for a tool call. There are two ways to use
it:

- By default, `manage` returns at once. Pass the `job_id` in its result to `job_status` to follow the job.
- With `wait` set to `true`, the call returns once the job has ended, and sends progress notifications until then to
  clients that ask for them. If the client stops waiting, the job continues.

Problems with the arguments, such as a `target` inside `source`, are errors of the `manage` call. `manage`,
`job_status`, and `job_cancel` return the status of the job:

| Key | Value |
| --- | --- |
| `job_id` | the ID of the job |
| `state` | `running`, `cancelling`, `cancelled`, `failed`, or `done` |
| `reason` | why the job was cancelled (`job-cancel`, `reload`, or `shutdown`), or an error message if it failed; otherwise null |
| `phase` | `scan` while the DATs are loaded and `source` is scanned, and then `write` |
| `completed` | the number of paths scanned, or of files finished, in this phase |
| `total` | the number of files to write, or null during the scan |
| `summary` | once the job has ended, the summary that `frit manage` gives as JSON, or null if an error left none |

A job is `done` when it ended by itself, even if some files could not be read or written. Check `errors` and `stopped` in
the summary for these.

One job runs at a time, counting those of [`dat_generate`](#generating-dats) and
[`dat_fixdat`](#listing-missing-files) too. The server keeps the status of the last
job until another one is started, and loses it when it stops. `manage` accepts these arguments:

- `dats` lists DAT files or directories, `db:ID` for a [managed database](#databases), `db:all` for all of them,
  `default` for the configured DATs, or only `none` to use no DATs. `db_ids` lists IDs of managed databases instead. If
  both are omitted, the configured DATs are used if there are any, and otherwise none.
- `match_hashes`, `match_headered`, `filters`, and `autopatch` work as for [`dat_report`](#reports).
- `overwrite` is `never` (the default), `always`, `mismatch`, or `invalid`, as for the
  [CLI option](../cli/manage.md#existing-files).
- `reflink` is `auto` (the default), `always`, or `never`, as for the [CLI option](../cli/manage.md#reflinks). It selects
  whether unchanged files share their storage with those in `source`.
- `portable_names` (default `false`) and `space_check` (default `true`) work as the CLI options do.
- The arguments that start with `dir` choose the folders between `target` and the files of a game. They are listed
  [below](#folders).
- `container`, and the arguments that belong to it, write games to archives. They are listed [below](#archives).
- `convert` maps IDs of ROM formats to those of the formats that ROMs in them are converted to, such as
  `{"sega-dreamcast-cue": "sega-dreamcast-chd"}`, as the [CLI option](../cli/manage.md#converting-roms) `--convert`
  does. `rom_format_info` lists the supported conversions. Converted files usually do not match the DAT any more.
- `convert_options` maps IDs of formats converted to, or pairs of formats as `FROM=TO`, to
  [options of the conversions](../cli/manage.md#conversion-options), such as
  `{"sega-dreamcast-chd": {"codecs": ["cdzs", "cdfl"]}}`. Options for a pair take precedence. A `null` value selects the
  default of an option instead of the configured one.
- `strip_headers` controls writes for ROMs matched by headerless data. `safe` (default) strips redundant headers and
  keeps required headers, `always` strips all matched headers, and `never` keeps all headers. An exact headerless
  source takes precedence in every mode. Conversion uses the selected bytes. A kept header uses the DAT extension
  (for example, `.lyx` for a headered Lynx file), which can affect emulator detection. The summary counts
  `files_header_stripped` and `files_header_kept`.
- `untrim` (default `true`) writes [trimmed ROMs](../cli/manage.md#trimmed-roms) that match a DAT as their full dump, and
  prefers ROMs that are not trimmed. With `false`, they are kept trimmed, and trimmed ROMs are preferred. To trim full
  dumps, use `convert` with a format whose ID ends with `-rwt`, such as `{"gba": "gba-rwt"}`.
- `auxiliary_files` lists the [auxiliary files](../cli/manage.md#auxiliary-files) to copy with their ROMs, with the same
  items as the CLI option, such as `["+autopatch"]` or `["none"]`. If omitted, all that are not patches are copied. The
  summary counts them in fields of their own, and `auxiliary_warnings` in it says why any were left out.
- `raw_fallback` also copies unrecognized files. If omitted, the [raw-fallback setting](../CONFIG.md#raw-fallback)
  applies with DATs, and it is off without them.
- `exclude_rom_formats`, `exclude_patch_formats`, `exclude_container_formats`, and `exclude_dat_formats` work as for
  other tools.

If several formats match a file equally well, the one whose ID sorts first is used where the CLI asks.

### Folders

These arguments of `manage` have the effect of the [CLI options](../cli/manage.md#folders) of the same names, and are
combined in this order:

| Argument | Default | Adds | Example |
| --- | --- | --- | --- |
| `dir_template` | null | the folders that a template gives, such as `{region}` | `USA/Zelda.gb` |
| `dir_mirror` | `false` | the folder in `source` that holds the first file of the game | `rpg/new/No-Intro/Zelda.gb` |
| `dir_dat_mirror` | `false` | the folder of the DAT in the directory given in `dats` | `Nintendo/No-Intro/Zelda.gb` |
| `dir_dat_name` | null, for `true` without `dir_template` | the name of the DAT, or the platform without DATs | `No-Intro/Zelda.gb` |
| `dir_dat_description` | `false` | the description of the DAT, if it has one | `No-Intro/Game Boy games/Zelda.gb` |
| `dir_letter` | `false` | the first letter of the name, or `#` if it is not `A` to `Z` | `No-Intro/Z/Zelda.gb` |
| `dir_letter_count` | null | with `dir_letter`, the number of letters to use instead of one, such as 3 | `No-Intro/ZEL/Zelda.gb` |
| `dir_game_subdir` | `multiple` | the name of the game: `never`, for games with `multiple` files, `multi-aux` to count auxiliary files as well, or `always` | `No-Intro/Zelda/Zelda.gb` |

`dir_mirror` and `dir_dat_mirror` cannot be given together, `dir_letter_count` needs `dir_letter`, and `dir_dat_mirror`
and `dir_dat_description` need a DAT.

[Templates](../cli/manage.md#templates) describes the tokens for `dir_template`, some of which need a DAT. A game with
several regions, languages, or categories gets a copy for each combination of those that the template uses.

### Archives

These arguments of `manage` have the effect of the [CLI options](../cli/manage.md#archives) of the same names. All
others need `container`:

| Argument | Default | Meaning |
| --- | --- | --- |
| `container` | null | the format of the archives, such as `zip`, `7z`, `torrentzip`, or `rvzstd`; null writes loose files |
| `container_flags` | none | creation flags as an object, such as `{"type": "zip"}`; `container_format_info` lists them |
| `copy_containers` | `valid` | which archives in `source` are copied unchanged: `none`, `always`, or `valid` |
| `container_exclude` | none | globs for the names of files whose games are written as loose files |
| `container_exclude_regex` | none | the same with regular expressions |

### ROM cache pre-loading

The `manage` tool accepts `cache_preload` with `none`, `reuse`, or `full` to override `cache.rom.preload`.
During the `cache` job phase, `job_status` reports progress scanning newly written outputs in full mode.
The summary reports `cache_preloaded` and `cache_reused` as counts of ROMs cached and ROMs that reused known results.

### Stopping a job

`job_cancel` returns before the job has stopped. DATs that are being loaded and files that are being scanned are finished
first, and so is an archive that is being created or a ROM that is being converted, which can take a while for a large
game. Copies stop early. Files that
are finished are kept, a copy that was not finished is deleted, and the old files of a game that was being replaced are
put back. A job is also cancelled when the server [reloads its configuration](../CONFIG.md#reloading) or is stopped.
Call `manage` again with the same arguments to complete the work: files that are already in `target` are not written
again, unless `overwrite` is `always`.

If a worker process stops unexpectedly, the job fails, and `stopped` in its summary is `worker-lost`. The file it was
writing may be left in `target` under a temporary name.

## Generating DATs

`dat_generate` writes a DAT that lists the ROMs in the server-local `source`, which is a directory or an archive, as
[`frit dat generate`](../cli/dat-generate.md) does. That page describes which ROMs are listed, how games are named, and
what the values in the summary mean.

It runs as a job, like [`manage`](#organizing-collections). It accepts `wait` as well, and `job_status` and `job_cancel`
work in the same way, with these differences:

- `phase` is `scan`, `hash`, and then `write`. `completed` and `total` count ROMs in the second phase, and DATs in the
  third.
- `summary` is the one that `frit dat generate` gives as JSON. No DAT was written if `reports` in it is empty, for
  example if there was nothing to list.
- If the DAT cannot be written, or would lose data with `strict`, the job is `failed`, and `reason` says why.
- Nothing is written if the job is cancelled during the first two phases. DATs that are already being written are
  finished, and the job is then `done`. A ROM that is being hashed is finished first, so cancelling the job or stopping
  the server can take a while if it is large.

These arguments are accepted:

- `output_path` is a file that does not exist yet, or an existing directory. With `split_by_platform`, it is a directory,
  which is created if it does not exist.
- `dat_format` is `fdat` (the default), `logiqx-xml`, or `clrmamepro-txt`. `flags` and `strict` work as for
  [`dat_convert`](#dat-conversion).
- `hashes` selects the hashes to record, with the same items as `match_hashes` of [`dat_report`](#reports).
- `archives` is `contents` (the default) or `files`, which lists
  [archives as files](../cli/dat-generate.md#archives-as-files).
- `form` is `stored` (the default) or `canonical`, which lists ROMs in
  [canonical form](../cli/dat-generate.md#canonical-form), for example without copier headers, or with the
  tracks of a CHD file. `without_data` in the summary names games with a
  [sheet without data](../cli/dat-generate.md#sheets-without-data).
- `header` maps `name`, `description`, `version`, `date`, `author`, `homepage`, `url`, `comment`, and `category` to values
  for the header of the DAT.
- `include_extensions` and `exclude_extensions` list extensions of primary files, such as `["nes", "sfc"]`.
- [`filters`](#filtering-database-entries) selects ROMs by name. `filter_category_regex`, `no_device`, and `only_device`
  cannot be used.
- `autopatch` (default `true`) and `raw_fallback` (default `false`) work as the CLI options do.
- `exclude_rom_formats`, `exclude_patch_formats`, and `exclude_container_formats` work as for other tools.

`dat_report` and `manage` match the DAT with the arguments given by `match_options` in the summary. `dat_match` does not
apply patches, and so does not match games that `patched` lists.

## Listing missing files

`dat_fixdat` compares the collection in the server-local directory `source` with one or more DATs. For each DAT that
lists files which `source` lacks, it writes a DAT with only these files to the directory `output_path`, as [`frit dat
fixdat`](../cli/dat-fixdat.md) does. That page describes how to use such a fixdat, which files count as present, and
what the values in the summary mean. Give the `path` of a fixdat as `dat_path` to [`dat_report`](#reports) or
`dat_match` to check files that were found.

It runs as a job, like [`manage`](#organizing-collections). It accepts `wait` as well, and `job_status` and `job_cancel`
work in the same way, with these differences:

- `completed` and `total` count DATs in the `write` phase.
- `summary` is the one that `frit dat fixdat` gives as JSON, except that `games_uncheckable` is the number of games, and
  not a list of their names. Missing files are only listed in the fixdats.
- If a DAT cannot be loaded, `source` cannot be read, or a fixdat cannot be written, the job is `failed`, `reason` says
  why, and there are no fixdats.
- If none of the DATs can be checked, the job is `done`, and the status of each of them in the summary is `unchecked`.
- Nothing is written if the job is cancelled during the `scan` phase. Fixdats that are already being written are
  finished, and the job is then `done`.

These arguments are accepted:

- `output_path` is a directory, which is created if it does not exist. It may be inside `source`, but may not be `source`
  or contain it, and may not be inside a directory of source DATs.
- `dats` and `db_ids` select the DATs, as for [`manage`](#organizing-collections). If both are omitted, the configured
  DATs are used, and it is an error if there are none.
- `dat_format` is `fdat` (the default), `logiqx-xml`, or `clrmamepro-txt`. `flags` works as for
  [`dat_convert`](#dat-conversion).
- `skip_absent_dats` (default `false`) writes nothing for a DAT if no file in `source` matched it.
- `match_hashes`, `match_headered`, `filters`, and `autopatch` work as for [`dat_report`](#reports).
- `raw_fallback` defaults to the [`raw-fallback`](../CONFIG.md#raw-fallback) configuration key.
- `exclude_rom_formats`, `exclude_patch_formats`, `exclude_container_formats`, and `exclude_dat_formats` work as for
  other tools.

## Reports

`rom_report`, `dat_report`, `lr_report`, and `ra_report` scan a server-local `directory` and report on the ROMs in it,
as the [CLI report commands](../cli/README.md) do. `report_format` selects `json` (the default, unlike the CLI's
`csv`), `yaml`, or `csv`. Set `output_path` to write the report to a new server-local file instead of returning it.
Every report accepts `min_match`, which defaults to `'DERIVED_IDENTIFIER'` for `dat_report` and to `'POSSIBLE_MATCH'` for the
others.

- `rom_report` accepts `hashes`, selected as for `rom_info`.
- `dat_report` matches against a submitted DAT (`dat_path`, or `dat_data` and `dat_filename`), managed databases
  (`db_ids`), or the configured `dats` path when neither is given, as `dat_match` does. It accepts `dat_formats`,
  `exclude_dat_formats`, `recursive` (default `true`), and `strict` (default `false`). With `min_match` set to
  `'MISSING'`, it adds a row with an empty `path`, `kind: MISSING`, and the `database` and `entry` names for each DAT
  entry that no ROM matched.
- `lr_report` accepts `database_path`, a server-local directory of RDB files used in place of the managed `libretro`
  database.
- `ra_report` accepts `api_key` and `console`, which work as for `ra_lookup`. The CLI `ra report` command has no
  equivalent of `console`.

The report tools scan in the same way as the CLI commands:

- A directory is scanned level by level: the files in it are reported before those in its subdirectories and archives.
- Broken symbolic links are left out, with a warning in the log of the server. This also applies to `manage`,
  `dat_generate`, and `dat_fixdat`.
- If a ROM cannot be loaded as the format that matches it best, the next format that matches it equally well is tried, in
  order of priority. If none of them can load it, `dat_report` uses the `unknown-raw` format when `raw_fallback` is
  enabled, and reports a `format_match` of `POSSIBLE_MATCH`. Otherwise, it is listed in `errors`.
- If several formats with the same priority match a ROM equally well, the format whose ID sorts first is used, where the
  CLI asks which one to use.
- A fallback format, such as a generic disc image, is only used for a file that no other format matches. A file that another
  format matches less well than `min_match` is ignored, even if a fallback format matches it better.
- The first file that a playlist names is opened to compute the RetroAchievements hash of the playlist.

The report tools also find the patches stored beside a ROM and apply them, as `patch_auto_list` and `patch_auto_apply`
do. The report then describes the patched ROM. Set `autopatch` to `false` to report on the ROMs as they are stored.
Patches in the formats listed in [`exclude-formats`](../CONFIG.md#exclude-formats) are not applied. Finding patches needs
access to the files on the server, so it is only available in tools that need
[`mcp.local-files`](../CONFIG.md#mcp-server-options). Files that a client sends are never patched automatically, and
neither are ROMs that other tools, such as `rom_info` and `dat_match`, load with `file_path`. Send the patches together
with the ROM to the tools that accept them instead.

`dat_match` and `dat_report` compare a patched ROM using only its patched data.

Both tools match a file by its SHA256, SHA1, MD5, and CRC32. Set `match_hashes` to select other hashes, as a list of
items with the names and prefixes accepted by the CLI option
[`--match-hashes`](../cli/README.md#report-on-a-directory-of-roms-against-dats), such as `["crc32"]` or `["+blake3"]`. A
file matches if every selected hash that the DAT records for it is equal, and the DAT records at least one of them. An
empty selection is an error. The `warnings` list in the result has a message for each DAT that records none of the
selected hashes, in which no file can match by hash.

The companion files loaded with a disc in separate files are compared as well: the `.sub` file of a CloneCD image, and
the `.sbi` file and CD-TEXT files of a BIN/CUE image. An entry that lists such a file is only matched completely if the
file matches too. A track that FRIT decodes from another format, such as a CBN image named by a CUE sheet, gives at most a
`DERIVED` match.

A sheet, such as a CUE sheet, cannot always be checked. A disc image such as a CHD does not contain the original, and some
DATs list a sheet without a size and hashes, for example with a size of `-` and hashes made of `x`. Such a file does not
make a match `PARTIAL` if the ROM is an image, or has a sheet of its own with the same extension, but the match is at most
`DERIVED`. The matches of `dat_match`, `dat_report`, `lr_report`, and `ra_report` list these files in `unverified`, and
files that the ROM does not have, or has with other data, in `missing`.

A DAT `disk` item matches the overall SHA-1 recorded in the header of a stored CHD. A complete entry matched this
way is reported as `DERIVED`. FRIT reads only the header for this match, so a damaged CHD can still match.
Use `frit rom verify` to check the data of a CHD FRIT can decode. Disk items cannot match if `match_hashes` leaves out
`sha1`.

`dat_match`, `dat_report`, `dat_fixdat`, `manage`, `lr_lookup`, and `lr_report` accept `match_headered`
(default `true`). With it enabled, FRIT tries header-stripped data when no database finds a match of `PARTIAL` or
stronger. Set it to `false` to disable that fallback. The `dat_fixdat` summary counts files only supplied by
header-stripped matches as `files_headered`.

Both tools and `lr_lookup` also find [trimmed ROMs](../cli/README.md#trimmed-roms) of some formats by the full dump that a
DAT lists, as `DERIVED` matches. The view of such a match gives the size of the data that is present as `stored_size`, that
of the full dump as `full_size`, and the value of the byte that pads it as `padding_byte`.

`dat_report`, `lr_report`, and `ra_report` also accept [`filters`](#filtering-database-entries).

The result holds the number of `reported` rows, the number of `ignored` ROMs, the `errors` for files that could not be
read, and the report text in `report`, or the `path` written. The results of `dat_report`, `lr_report`, and `ra_report`
also hold the number of ROMs whose only matches were of entries left out by the filters as `filtered`; `dat_report`
counts these ROMs there instead of in `ignored`, and also gives the number of DAT entries the filters left out as
`filtered_entries`. Each row has the `path` of the ROM relative to
`directory`, its `format`, and the `format_match` level of its detection. `rom_report` rows hold the ROM metadata
under `rom`, and match rows hold the match results under `matches`, rather than the flat columns of the CLI reports.
`lr_report` rows also give the `libretro_id` and the `libretro_derived_id`.

## Libretro

`lr_crc` and `lr_lookup` accept the same ROM data and format options as `rom_info`. `lr_crc` returns the
same identifier as `frit lr crc`, or as `frit lr crc --derived` if `derived` is true.

`lr_lookup` matches against the `libretro` [database](../cli/README.md#databases), as fetched by `db_update`, or kept
by RetroArch on the server if it has not been fetched, parsing its files first if needed. If there is no copy of
the database, the tool returns an error. If the database loads and the ROM has no match, the tool returns
`matched: false`.

## Databases

See the [database catalog](../../databases/README.md) for the built-in database IDs and the capabilities of each database.

`db_list` lists the databases that FRIT manages, as `frit db list` does, including whether their files can be
exported and whether they can be fetched, without the paths of their files on the server. `db_update` fetches the
database with the given `db_id` and parses it, as `frit db update` does; set `match` to a list of values that select
part of the database, as for the [`--match` option](../cli/README.md#databases) of `frit db update`, and set `force` to
fetch every file again and parse the files even if they did not change. Fetching can take a long time, and needs the
`remote` extra (`frit-frontend-mcp[remote]`). Databases that cannot be fetched are only parsed from the local copy
found on the server. For Libretro, give one case-sensitive archive basename glob, such as `match=["Nintendo*.rdb"]`.
`db_update` has no arguments for the other update options of `frit db update`, such as those of `nointro` and
`lost_level_archive`; set them through the options of the database plugins in the [configuration](../CONFIG.md#plugins).
It cannot ask you to accept the DAT-o-MATIC terms for `nointro`, and fails until they have been accepted by running
`frit db update nointro` interactively.
Parsing follows the same rules as `frit db update`: if some files cannot be parsed, the result reports `incomplete`
and lists them in `errors`, `db_status` and `db_list` report the parsed data as `incomplete`, `db_status` lists the
files in `parse_errors`, and each later `db_update` parses the files again; if none can be parsed, `db_update` fails
and the previous parsed data stays in use. Tools that parse a database's changed files before using it, such as
`lr_lookup`, log a warning in both cases, and use the previously parsed data when none of the files can be parsed.

`db_update`, `db_status`, `db_clean`, and `db_export` also accept a list of database IDs in `db_id`. They then work on
all of the databases in parallel, within the [`concurrency.readers`](../CONFIG.md#concurrency) limit, and return their
results keyed by database ID; a database that fails has `{"error": "..."}` in place of its result, and does not stop
the others. `db_update` applies `match` to each database in the list. `db_export` needs a local `destination`
directory for a list, which it creates if it does not exist, and exports each database inside it under its own name.
`dat_match` and `dat_report` load the databases listed in `db_ids` in parallel.

## DAT conversion

`dat_convert` converts a DAT file to a Logiqx XML (`logiqx-xml`), ClrMamePro (`clrmamepro-txt`), or FRIT FDAT (`fdat`) DAT file, as
[`frit dat convert`](../cli/README.md#convert-dat-files) does. Submit the DAT file with `data` and `filename` or
`file_path`; `format`, `exclude_dat_formats`, and `exclude_container_formats` work as for `dat_info`. `flags` sets the
write flags of the output format, listed by `dat_format_info`, such as `{"doctype": false}` for Logiqx XML. The result
holds the converted file as Base64 `data`, or with a new server-local `output_path`, its `path` and `size`; if
`output_path` is an existing directory, the file is written inside it, named after the DAT.

Give the ID of a managed database as `db_id` instead to convert its DATs. They are written to the new local directory
`output_path`, which is created if it does not exist, one file each named after the DAT, and the result is a list with
one entry for each DAT. With `dat_name`, only the DAT with that name is converted, as for a submitted file.

The result lists the data the output format cannot hold where it was read from in `losses`, each with its `kind`,
`field`, `detail`, and the `entry` and `item` it belongs to. Set `strict` to fail instead, without writing anything,
even when only one of the DATs of a database would lose data. [Converting DAT files](../dat-conversion.md) describes
what conversions keep and lose, and where to find conversions that FRIT does not support.

With [`filters`](#filtering-database-entries), only the entries they select are written, and the result gives the number
of entries left out as `filtered`. Clones of a parent that is left out get the first of them as their new parent, and the
`merge` attributes of their files that named files of the old parent are removed and listed in `losses`.

## Filtering database entries

`dat_match`, `dat_report`, `dat_convert`, `lr_lookup`, `lr_report`, `ra_lookup`, and `ra_report` accept `filters`, an
object selecting the database entries to use, as the [ROM filtering options](../cli/README.md#filter-dat-entries) of the
CLI and of [igir](https://igir.io/roms/filtering/) do. Its keys are the names of those options in snake case, without
their leading dashes, and an entry is used only if every filter given accepts it:

```json
{"filter_region": ["USA", "EUR"], "filter_language": ["en"], "no_bios": true, "filter_regex_exclude": ["/\\(proto\\)/i"]}
```

| Keys | Values |
| --- | --- |
| `filter_regex`, `filter_regex_exclude`, `filter_category_regex` | Lists of regular expressions. |
| `filter_language`, `filter_region` | Lists of language or region codes, compared without regard to case, each of which may hold several codes separated by commas. |
| `only_retail`, `no_KIND`, `only_KIND` | `true` or `false`, where `KIND` is a kind of release accepted by the CLI options. |

The regions and languages of an entry are found as described for the
[CLI](../cli/README.md#filter-dat-entries), which differs from igir for some regions. `SCA` is the code for Scandinavia.

Regular expressions use [Python syntax](https://docs.python.org/3/library/re.html), not the JavaScript syntax igir uses,
and may be written as `/PATTERN/FLAGS` as for the CLI options. Unlike the CLI options, values are never read from files.
`lr_lookup` and `lr_report` do not accept `filter_category_regex`, `no_device`, or `only_device`, and `ra_lookup` and
`ra_report` accept only `filter_regex` and `filter_regex_exclude`, which select RetroAchievements games by title.
Unknown keys, values of the wrong type, invalid regular expressions, unknown codes, and `no_KIND` and `only_KIND` both
set for the same kind are tool errors. Matches of entries left out by the filters are counted as described for each
tool.

## RetroAchievements

`ra_hash` and `ra_lookup` accept the same `data`, `filename`, `format`, `exclude_rom_formats`, and
`exclude_container_formats` arguments as `rom_info`. They inspect the submitted bytes with automatic patch
discovery disabled. `ra_hash` returns a hash string and reports a tool error for unsupported formats.

`ra_lookup` also accepts `api_key` to override the plugin's Web API key and `console` to restrict matching to one
console ID, such as 59 for ZX Spectrum DSK images. Lookup and reports share the SQLite cache with the
[CLI](../cli/README.md#retroachievements). A missing or expired entry requires Web API access.
For an M3U playlist submitted as Base64 data, submit the media named by its first entry to `ra_hash` or `ra_lookup`
instead; the server does not open the files that a submitted playlist names. A playlist given with `file_path`, and
playlists found by the report tools, are followed as the CLI does. `ra_hash` reports a tool error when no hash can be
computed for a playlist.
Use `db_update` with the `retroachievements` database ID to revalidate selected console inventories ahead of lookup.
