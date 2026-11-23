# AGENTS.md

## Terminal Output

- CLI commands MUST display progress bars and other animations only when the output stream used to render them is
  attached to a terminal.
- CLI commands MUST use syntax highlighting and other colored styling only when the output stream receiving it is
  attached to a terminal. Commands MUST disable colored styling whenever the `NO_COLOR` environment variable has a
  non-empty value.
