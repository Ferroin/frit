# AGENTS.md: database documentation

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

They apply to `doc/databases/`. When it has to be kept in sync with the database plugin implementations is set out in
`packages/frit-core/frit/core/dat/databases/AGENTS.md`.

- Details of supported databases MUST be placed in `doc/databases/<plugin ID>.md`, named after the ID of the plugin in
  `frit.core.dat.databases`, starting by naming the plugin module and plugin that provide the database, with one `##`
  section for the database.
- Details of unsupported databases MUST be placed in `doc/databases/UNSUPPORTED.md`, with one `##` section per
  database, sorted alphabetically. When a database becomes supported, its details MUST be moved out of this file.
  Entries MUST NOT include a `- **Supported**: No` item.
- `doc/databases/README.md` MUST contain one summary table with one row per documented database, whether supported or
  not, sorted alphabetically by the text of the `Database` column. The first column MUST be headed `Database`,
  left-aligned, and each cell MUST be a link to that database's heading in its detail file. The remaining columns MUST
  be centered, and each cell MUST be `✅` (supported), `❌` (not supported), `⚠️` (conditionally supported), or `—`
  (not applicable). The columns MUST be `Database`, `Remote Fetch`, `Local Discovery`, and `Remote Lookup`:
  - `Remote Fetch` MUST be `✅` when FRIT can fetch the database without configuration options or optional packages
    other than the `remote` extra, `⚠️` when fetching requires configuration options (such as an API key), other
    optional packages, or other user action, and `❌` when FRIT cannot fetch it, including for unsupported databases.
  - `Local Discovery` MUST be `✅` when FRIT searches default system paths for an existing copy of the database without
    configuration options or optional packages, `⚠️` when local discovery requires configuration options (such as
    `discover_paths`) or optional packages, `—` when the database does not support local discovery and for unsupported
    databases, and `❌` when local discovery is not supported where applicable.
  - `Remote Lookup` MUST be `✅` when FRIT can query the database remotely without configuration options or optional
    packages other than the `remote` extra, `⚠️` when remote lookup requires other optional packages or configuration
    options, and `—` when the database has no remote lookup interface and for unsupported databases.
  - `doc/databases/README.md` MUST state once that remote operations require the `remote` extra (`frit-core[remote]`).
    The need for the `remote` extra MUST NOT make an item `Conditional`, and MUST NOT be repeated in the
    `- **Conditions**:` items of database details.
- Details of each supported database MUST list `- **Fetch Support**:`, `- **Local Discovery**:`, and
  `- **Remote Lookup**:` items, in that order, directly after the heading. These items MUST use `Yes`, `No`, or
  `Conditional` as their value, matching `✅`, `❌`, and `⚠️` in the summary table, except that `- **Local Discovery**:`
  and `- **Remote Lookup**:` MAY be `Not Applicable` (`—`). Any item that is `Conditional` MUST be explained in a
  `- **Conditions**:` item directly after these items, naming the configuration options or optional packages that are
  needed and what is unavailable without them.
- Details of each supported database MUST also list `- **Database ID**:`, `- **DAT Format**:` (linking to the format's
  heading in `doc/formats/`, or `Not Applicable` followed by a parenthetical description when the database uses no DAT
  file format), and `- **Homepage**:` items, in that order, after the support and conditions items.
- Notes in database details for supported databases MUST be terse and cover how the database is fetched, discovered,
  stored, and queried. Configuration options MUST NOT be described in detail here; link to `doc/user/CONFIG.md`
  instead.
