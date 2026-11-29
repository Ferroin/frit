# AGENTS.md for `frit-frontend-mcp`

These rules apply to the `frit-frontend-mcp` distribution in addition to the rules in the root `AGENTS.md`.

## File Access

- MCP tools MUST accept server-local file paths only when `mcp.local_files` is `true`. When it is `false`, tools MUST
  reject local path submissions before accessing those paths. The `features` tool MUST report the effective setting
  as `local_files`.
- Tools that require files to be specified MUST also accept each file as Base64 encoded binary data holding the file
  contents, together with a mandatory filename for that file.
- Tools that return binary data SHOULD return it as Base64 encoded binary data.
