# AGENTS.md for `frit-frontend-mcp`

These rules apply to the `frit-frontend-mcp` distribution in addition to the rules in the root `AGENTS.md`.

## File Access

- The MCP server MUST NOT support accessing local files directly. Tools MUST NOT accept local filesystem paths that
  identify files to operate on.
- Tools that require files to be specified MUST accept each file as Base64 encoded binary data holding the file
  contents, together with a mandatory filename for that file.
- Tools that return binary data SHOULD return it as Base64 encoded binary data.
