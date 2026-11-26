# AGENTS.md

## Terminal Output

- CLI commands MUST display progress bars and other animations only when the output stream used to render them is
  attached to a terminal.
- Progress bars MUST extend across the full width of the terminal.
- Progress bars MUST include a time elapsed column and a time remaining column.
- CLI commands MUST use syntax highlighting and other colored styling only when the output stream receiving it is
  attached to a terminal. Commands MUST disable colored styling whenever the `NO_COLOR` environment variable has a
  non-empty value.

## Concurrency

- As an exception to the thread reservation rule in the root `AGENTS.md`, a thread that is only responsible for
  redrawing a terminal display, such as the refresh thread Rich starts for a progress bar, MUST NOT be reserved with
  `frit.core.threads.reserve_threads()` and does not count towards the `concurrency.readers` limit. Such a thread MUST
  NOT do any other work, and the code that starts it MUST document that it is exempt.
