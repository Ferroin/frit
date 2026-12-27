# AGENTS.md

## Terminal Output

- By default, CLI commands MUST display progress bars and other animations only when the output stream used to render
  them is attached to a terminal. Options that explicitly select otherwise, such as `--progress`, MAY override this
  default.
- Every CLI command that may display a progress bar MUST accept `--progress/--no-progress` through
  `progress_option()`, and MUST decide whether to display it with `show_progress()`. `--no-progress` MUST suppress
  progress bars completely.
- Progress bars and other status displays MUST be rendered on stderr, so that they never mix with command output on
  stdout.
- Progress bars MUST extend across the full width of the terminal.
- Progress bars MUST include a time elapsed column and a time remaining column.
- CLI commands MUST use syntax highlighting and other colored styling only when the output stream receiving it is
  attached to a terminal. Commands MUST disable colored styling whenever the `NO_COLOR` environment variable has a
  non-empty value.

## Errors and Warnings

- Commands MUST report warnings and errors with `logging`, and MUST NOT write them to stderr themselves, so that
  `--log-file` and `--log-level` apply to them.
- Errors that end a command MUST be raised as `CLIError`, or logged before calling `ctx.exit()`, with the `ExitStatus` that
  describes them best. `CLIError` is a `FRITException`, so code that handles `FRITException` around code that may raise
  `CLIError` MUST let it pass.
- `click.UsageError` and its subclasses MUST only be used for problems with how a command was invoked, including the
  configuration file and log file. They are shown even if logging is disabled.
- Prompts and the text that explains them MUST be written to stderr directly.

## Concurrency

- As an exception to the thread reservation rule in the root `AGENTS.md`, a thread that is only responsible for
  redrawing a terminal display, such as the refresh thread Rich starts for a progress bar, MUST NOT be reserved with
  `frit.core.threads.reserve_threads()` and does not count towards the `concurrency.readers` limit. Such a thread MUST
  NOT do any other work, and the code that starts it MUST document that it is exempt.
