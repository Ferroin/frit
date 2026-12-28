# AGENTS.md for `frit-frontend-mcp`

These rules apply to the `frit-frontend-mcp` distribution in addition to the rules in the root `AGENTS.md`.

## File Access

- MCP tools MUST accept server-local file paths only when `mcp.local_files` is `true`. When it is `false`, tools MUST
  reject local path submissions before accessing those paths. The `features` tool MUST report the effective setting
  as `local_files`.
- Tools that require files to be specified MUST also accept each file as Base64 encoded binary data holding the file
  contents, together with a mandatory filename for that file. This does not apply to tools that work on whole
  directories on the server, such as the report tools, `manage`, `dat_generate`, and `dat_fixdat`, which MUST be listed
  in `LOCAL_ONLY_TOOLS`.
- Tools that return binary data SHOULD return it as Base64 encoded binary data.

## Logging

- The root logger MUST only be configured through `LogManager`, which MUST NOT remove handlers that it did not add.
- Log messages and Python warnings MUST NOT be written to stdout, which carries the protocol of the `stdio` transport.

## Jobs

- Work that can take longer than a client waits for a tool call MUST run as a job of `ToolState.jobs`, started with
  `ToolState.start_job()`.
- Tools that start a job MUST use `start_job()` and `job_result()` of `tools/_job.py`.
- Tools that report on or cancel jobs MUST NOT wait for `ToolState.read_lock()`, so that they answer during a reload.
- A job MUST check whether it was cancelled between its tasks and in tasks that copy large files. Hashing a
  single ROM is not interrupted. Reloading the configuration and stopping the server both wait for the job to stop.
- Exceptions of a task MUST NOT leave it unless they can be pickled and unpickled, as others break the process pool.
