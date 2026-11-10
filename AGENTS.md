# AGENTS.md

## Requirement Language

This repository uses RFC-style requirement language. Durable AI-facing artifacts (instruction files, specs, skills) SHOULD use these words
when documenting enforceable rules:

- **MUST** / **REQUIRED**: mandatory. Violating work is not acceptable unless the user explicitly changes the requirement.
- **MUST NOT**: prohibited.
- **SHOULD** / **RECOMMENDED**: expected default. Deviation is only acceptable with clearly explained reasoning and documented evidence.
- **MAY** / **OPTIONAL**: allowed, not required.

## Scope of Work

- Individual commits SHOULD be concise logical groups of changes.
- Commit messages for commits authored by AI MUST include `Co-Authored-By:` lines recording the models used.
- Commits that modify code in a way that requires a change to tests SHOULD include the required changes to the tests.
- Commits that add new code that requires new tests MUST include those tests.
- Work SHOULD NOT be performed directly on the main branch unless the user explicitly asks for it. If necessary, a new branch SHOULD be created
  from the main branch to complete the requested work on. If a new branch is created this way, the user MUST be notified.
- If a branch other than the main branch is already checked out, that branch SHOULD be used for the requested work unless the user requests
  usage of a different branch.
- When making changes within the repository, changes to bring existing code into compliance with the requirements outlined in this document
  SHOULD only be made for lines of code that are already being modified unless the user has asked for such changes to be made in
  general. Supplementary changes which are required to cleanly bring lines that are already being modified into compliance with the requirements
  outlined in this document, such as modifying the indentation of surrounding code, MAY be made without explicitly being requested by the user.
- When making changes within the repository, comments and docstrings in the files being modified SHOULD be audited for spelling and grammar
  mistakes, and such mistakes SHOULD be fixed in a separate commit prior to other changes to the file being committed.
- When making changes within the repository, observed bugs that are not directly related to the requested changes SHOULD be brought to the
  attention of the user, but SHOULD NOT be fixed without their explicit approval for each individual bug. Such changes SHOULD be made as
  independent commits when possible.
- Fixes for preexisting failures of the checks and tests for the code MUST be handled as a separate commit prior to any other commits that
  modify code. Such fixes still require user approval, but MAY be treated collectively as a single ‘bug’ for the purposes of user approval
  and grouping of changes in commits. If user approval is not given, the work MAY be returned as done without committing it, but it MUST NOT
  be committed, and preexisting failures MUST be ignored for the purpose of determining if tests pass.

## Development Environment

- Developers MUST use `uv sync --all-extras` to set up a virtualenv with uv for running tests.
- Development work MUST be done using the newest release version of Python available in the system configured PATH that fits the version
  constraints for supported Python versions.
- The primary development environment is the `.venv` directory managed by uv at the root of the repository. It MUST be created with
  `uv sync --all-extras --python X.Y`, where `X.Y` is the Python version selected according to the rule above. An existing `.venv` that
  uses a different interpreter version MUST be recreated the same way.
- When utilizing an existing uv virtualenv, the installed packages SHOULD be made consistent with `uv.lock` prior to performing any
  work in that environment by running `uv sync --all-extras`.
- `uv.lock` MUST be kept consistent with `pyproject.toml`. This SHOULD be verified with `uv lock --check`.
- When testing multiple Python versions, each Python major/minor version MUST use its own virtualenv managed through uv.
  Compatibility tests MAY use older supported interpreters without changing the primary development interpreter.
- Compatibility tests with interpreters other than the one used for the primary development environment MUST be run with
  `uv run --isolated --python X.Y --all-extras`, which uses a temporary environment for that interpreter and leaves `.venv` unchanged.
- Tests MUST run using the target environment's interpreter and dependencies, either through `uv run` or by invoking its interpreter
  directly, for example `.venv/bin/python -m pytest`.
  The interpreter version MUST be verified before testing. Dependencies from another interpreter's environment MUST NOT be reused through
  `PYTHONPATH`, `sys.path` changes, or similar workarounds.
- If environment selection changes during compatibility testing, the primary development environment SHOULD be restored afterward.
- If the newest installed supported Python release cannot install the locked development dependencies, development MAY use the newest
  installed release that can. The incompatibility MUST be reported, and dependency versions and package Python constraints MUST NOT be
  changed without authorization.
- Mypy MAY target the approved development interpreter when checking an older target would require dependencies intentionally absent
  from that interpreter’s environment. This choice MUST be disclosed and MUST NOT be represented as verification of older supported
  Python versions.
- When a new top level package within the `frit` namespace is added, a `package/` label for it MUST be added to the automatic labeling configuration.
- When a new sub-package under `frit.core` is added, a `component/` label for it SHOULD be added to the automatic labeling configuration.

## Repository structure

- The repository is a uv workspace. The root `pyproject.toml` is not a package; it holds the workspace definition, the development
  dependencies, and the shared linting and testing configuration.
- The code is split into two independently publishable distributions which share the `frit` namespace package. Each distribution has
  its own `pyproject.toml`, which holds only its packaging metadata and its own dependencies.
- The `frit-core` distribution is located under `packages/frit-core/`, with the code for the `frit.core` package under
  `packages/frit-core/frit/core/`. It contains all package code other than the CLI code.
- The `frit-cli` distribution is located under `packages/frit-cli/`, with the code for the `frit.cli` package under
  `packages/frit-cli/frit/cli/`. It contains the CLI code and depends on `frit-core`. Code in `frit.core` MUST NOT import from `frit.cli`.
- The `frit` namespace package MUST NOT contain an `__init__.py` or any other files directly, as it is shared by both distributions.
- Dependencies MUST be declared by each distribution that imports them directly.
- Both distributions MUST use the same version, which MUST match `frit.core.version.VERSION`, and `frit-cli` MUST depend on exactly
  that version of `frit-core`.
- ROM format implementations are located under `packages/frit-core/frit/core/formats`. Formats should be sorted into modules based on the
  manufacturer and the associated platform, such as `frit.core.formats.nintendo.nes` for NES/Famicom formats, or `frit.core.formats.sony.psx`
  for PlayStation 1 formats. When a new format manufacturer is added, the labeling configuration MUST be updated to add a new label for it.
- The test suite is located under `tests/`, and is shared by both distributions. Tests for `frit.core` are located under `tests/core/`,
  and tests for `frit.cli` are located under `tests/cli/`.
- Documentation for user-facing APIs is located under `doc/`.
- The only current user-facing API is the CLI interface.
- Documentation for developer-facing APIs is located within docstrings and comments in the Python code itself.
- Automatic labeling configuration for GitHub is stored in `.github/labels.yml` and `.github/labeler.yml`.

## Licensing

- The repository MUST comply with version 3.3 of the [REUSE Specification](https://reuse.software/spec-3.3/). Every file tracked in
  the repository, other than empty files and the license texts themselves, MUST have both copyright and licensing information.
- Files that support comments MUST carry their copyright and licensing information in a comment header at the top of the file, after any
  shebang line, consisting of a copyright notice of the form `Copyright (c) <years> <copyright holder>` followed by an
  `SPDX-License-Identifier:` tag containing a valid SPDX license expression.
- Files that cannot carry a comment header, including binary files, JSON files, Markdown files, and programmatically generated files such
  as `uv.lock`, MUST instead be covered by an annotation in `REUSE.toml` at the root of the repository. Annotations for files that share
  the same copyright holder, years, and license SHOULD be grouped together.
- The text of every license used in the repository MUST be present as `LICENSES/<SPDX identifier>.txt`, and license texts that are no longer
  used by any file MUST be removed. License texts for SPDX-listed licenses SHOULD be added with `uv run reuse download --all` and MUST
  NOT be modified.
- New files authored for this project MUST use the following licenses unless the user explicitly specifies otherwise:
  - `GPL-3.0-or-later` for code, including the code of the test suite.
  - `CC-BY-SA-4.0` for documentation, including this file.
  - `CC0-1.0` for configuration files, lockfiles, empty files, and self-generated test fixtures.
- The license of an existing file MUST NOT be changed without explicit approval from the user.
- Files which originate from third parties MUST record the copyright holders and license given by their original source. Third-party files
  whose license cannot be expressed as an SPDX license expression using SPDX-listed licenses MUST NOT be added to the repository.
- If the copyright holder or license of a file is unclear, the user MUST be asked for the correct information for that specific file.
  Copyright and licensing information MUST NOT be guessed.
- The `LICENSE.md` file at the root of the repository and the symbolic links to it from each distribution are retained for packaging, and
  MUST contain the text of the license used for the code.
- The rules for updating copyright notices in the Coding Style section also apply to the copyright notices in `REUSE.toml` annotations
  whenever the files covered by those annotations are modified.

## Coding Style

- Copyright notices at the top of code files MUST be updated whenever those files are modified. Existing start years MUST be preserved,
  and the ending year MUST include the year of the modification. Historical corrections MUST use Git history, following renames,
  to determine the years in which each file was modified.
- Lines MUST NOT exceed 150 characters in length, including the newline, unless it is impossible to enforce this constraint due to excessively
  long character sequences that cannot be broken across multiple lines. This applies to all textual file types. When calculating line lengths,
  assume a single line feed as a line ending unless the file format explicitly requires a different line ending.
- Markdown table rows MAY exceed the line-length limit.
- License texts under `LICENSES/` and programmatically generated text files, including `uv.lock`, MAY exceed the line-length limit.
  Hand-maintained source files remain subject to the limit except as explicitly allowed above.
- Inline documentation MUST accurately describe the behavior of the current implementation of the code.
- Supplementary documentation MUST be kept in sync with the state of the current implementation of the code.
- Hexadecimal literals SHOULD be used when hard-coding integer offsets within binary data, except for zero. Zero offsets MAY be written
  as `0`.
- All code not covered by a more specific subsection below SHOULD follow standard formatting and style rules for that language except where
  overridden by the above rules.

### Python Code

- All Python code MUST utilize a PEP 8 compliant coding style except where otherwise specified in this document.
- Imports MUST be sorted in a manner consistent with the isort configuration in `pyproject.toml`. Once a development environment is set up,
  `uv run isort .` can be run from the root of the repository to ensure all imports conform with this requirement.
- Single quotes MUST be used instead of double quotes for strings except in cases where using double quotes would avoid the need to escape characters
  in the string.
- Double-quoted literals MAY be used inside f-string expressions when required by the configured quote linter’s delimiter or
  escape-avoidance rules.
- Digit grouping with `_` in integer and float literals is OPTIONAL. When used, it MUST follow the group sizes specified below.
- Grouped decimal integer literals MUST use groups of 3 digits.
- Float literals MAY group their integral and fractional parts independently. Each grouped part MUST use groups of 3 digits. These rules
  do not apply to the exponent in literals written using scientific notation.
- Grouped hexadecimal literals MUST use groups of 4 digits after the `0x` prefix.
- Grouped binary literals MUST use groups of 8 digits after the `0b` prefix.
- Grouped octal literals MUST use groups of 3 digits after the `0o` prefix.
- Integral digit groups MUST be counted from the right, and the leading group MAY contain fewer digits. Fractional digit groups MUST be
  counted from the left, and the trailing group MAY contain fewer digits.
- `_` MUST NOT be utilized between a base prefix and a number.
- Inline ternary if/else assignments SHOULD be utilized for conditional assignments where the possible assigned values consist of single
  variables or literals and the condition consists of a single variable, a single function invocation with no more than two arguments, or a single
  expression using a single comparison operator unless doing so would violate the max line length limit.
- When filtering or performing bulk modification of all values of a sequence where in-place mutation is not required, `map()` and `filter()`
  with lambda expressions SHOULD be used when the modification can be expressed as a lambda expression that fits on a single line within the
  other constraints outlined here and the result is not directly returned from the function in which the modification is happening. Otherwise,
  a list comprehension SHOULD be used instead of an explicit loop unless the comprehension would be required to span more than one line as a
  result of the other formatting rules outlined here.
- When filtering or performing bulk modification of all keys or values of a mapping where in-place mutation is not required, a dictionary
  comprehension SHOULD be utilized instead of an explicit loop unless the comprehension would be required to span more than one line as a
  result of the other formatting rules outlined here.
- When filtering or performing bulk modification of all values of a set where in-place mutation is not required, a set comprehension SHOULD
  be utilized instead of an explicit loop unless the comprehension would be required to span more than one line as a result of the other
  formatting rules outlined here.
- Type hints MUST be provided for all function parameters and function return types, including the `self` and `cls` parameters that are
  normally inferred for instance and class methods.
- Definitions of variables at the module level other than type declarations which are not expected to be rebound at runtime MUST be flagged
  with a `Final` annotation, and MUST have a name in all-caps.
- Module-level type declarations, including type aliases and type variables, MUST instead follow PEP8 class naming conventions
  (`CapWords`, with a leading underscore permitted for nonpublic declarations).
- Python-defined special names, such as `__all__` and `__version__`, MUST retain their prescribed spelling. Immutable module-level
  definitions using these names MUST still use `Final` where applicable.
- Sequences that are not mutated at runtime SHOULD be tuples unless some other sequence type is specifically required.
- Temporary list results from APIs such as `sorted()` MAY remain lists when converting them would add an otherwise unnecessary copy.
  Persistent read-only sequence state SHOULD use tuples.
- Mappings that are not mutated at runtime SHOULD be frozendict.frozendict instances unless some other mapping type is specifically required.
- Type hints other than `Final` MUST NOT be provided for variables unless they are required to ensure correct analysis by type checkers.
- `Any` typing in type hints SHOULD be avoided, even if it means using `cast()` to correctly flag types for variables.
- `Any` MAY be used when the only valid alternative type annotation would be `object`.
- `Any` MAY be used for forwarded metadata keyword arguments whose accepted types vary by subclass when precise typing would require
  redesigning the metadata interface. The boundary and reason MUST be documented.
- Variadic plugin interfaces MAY retain `Any` where concrete subclass signatures require gradual typing to remain valid overrides.
  Other parameters and return values MUST retain precise annotations.
- Arity-checking type guards MAY use `Any` for callback parameter types when inspection establishes parameter count but cannot establish
  parameter domains. Callback return types SHOULD remain generic or concrete.
- Imports from a module MUST be covered by an `if TYPE_CHECKING:` guard when all imports from that module are used only for type checking.
- The import of `TYPE_CHECKING` from the typing module explicitly counts as a runtime import.
- If any import from a module is used at runtime, all imports from that module MUST remain outside `if TYPE_CHECKING:` guards in that file.
- Runtime imports at module scope MUST be flagged as lazy using `__lazy_modules__`, except imports required to register formats,
  containers, or patches. Registration imports MUST remain eager, including imports that transitively populate those registries.
  `__lazy_modules__` MUST be a tuple of fully qualified module names, resolving relative imports and using the source module for
  `from` imports. Future imports and imports inside functions, class bodies, or `try`/`except`/`finally` blocks are exempt because
  Python does not support lazy imports in those contexts. Imports guarded by `if TYPE_CHECKING:` MUST NOT be listed solely for typing.
- Classes MUST utilize `__slots__` unless doing so would prevent the code from working correctly. Dataclasses SHOULD implement this requirement
  by specifying `slots=True` in the keyword configuration of the decorator.
- Classes MAY include `__dict__` in `__slots__` when required by cached properties or another demonstrated runtime requirement. The
  reason MUST be documented.
- Dataclasses SHOULD use `frozen=True` in the keywords of the decorator unless there is a specific need for the class to be mutable.
- Dataclass protocols MAY omit `frozen=True` when freezing the protocol would prevent it from recognizing supported mutable dataclasses.
  Tests MUST cover both mutable and frozen implementations.
- Dataclasses SHOULD use `kw_only=True`.
- New and modified code SHOULD have 100% branch coverage in tests. Cases explicitly excluded from coverage checking in the `tool.coverage`
  configuration in `pyproject.toml` SHOULD be ignored for the purposes of this rule.
- Behavior-preserving mechanical edits MAY retain preexisting uncovered branches. The affected scope, justification, and measured coverage
  MUST be documented in the commit description. New or behavior-changing branches SHOULD still have 100% branch coverage.
- Suppression comments to override static typing errors SHOULD only be used after confirmation from the user on a case-by-case basis.

## Tests

- The internal test suite MUST run successfully without any external network access. Tests that require network access SHOULD be avoided when
  possible. If a dependency on external network services cannot be avoided for a test, it MUST be marked with the custom `network` mark for
  pytest, and MUST be automatically skipped if the required external services cannot be accessed for any reason.
- Tests for parsing of externally documented file formats and file name conventions MUST be based on external documentation of the format, not on the
  implementation of the standard in the project. In cases where the external documentation is ambiguous or incomplete, tests covering those
  parts that are ambiguous or incomplete MAY be based on the implementation within the project. When sources for this documentation conflict,
  the user MUST be asked to confirm which sources take precedence.
- When testing parsing of ROM files and headers, legally redistributable homebrew ROM files of the required type SHOULD be used when available
  for public download instead of synthetic data, unless the individual required ROM files are larger than 8 MiB in size uncompressed.
- Third-party ROM files and other third-party test data MUST have their source, authors, and license recorded in `tests/data/roms.json`,
  and MUST comply with the requirements for third-party files in the Licensing section. When no ROM file of the required type with an
  acceptable license is available, synthetic data MUST be used instead.
- Marking tests as skipped or as expected failures when not explicitly required by the other requirements MUST be approved by the user.
- Tests SHOULD be grouped into modules based on which module they are testing. The individual test modules SHOULD be named `test_*.py`, where
  the `*` is replaced with the base name of the file containing the module the test file contains tests for. The directory structure under
  `tests/` SHOULD mirror that of the `frit` namespace package so that test modules are organized hierarchically in the same manner as the
  package code.
- All binary test data files that are larger than or equal to 512 KiB in size uncompressed MUST be compressed using `zstd --ultra --long -22`.
  Smaller binary test data SHOULD be similarly compressed unless the compressed file is larger than the original uncompressed file or the original
  uncompressed file is less than 16 KiB in size. If the data is already compressed, it should be decompressed or recompressed as required to comply
  with this requirement. This requirement does not apply to container files such as ZIP or TAR archives.
- Binary files MUST be marked for Git LFS storage in `.gitattributes` prior to being staged or committed. Matching for this purpose in
  `.gitattributes` SHOULD be performed by file extension if possible, and by full file path within the repository if not.
- When temporary storage of data in a file-like object is required, `frit.core.file.tempfile.SpooledCompressedTempFile()` SHOULD be
  used.
- When copying data between two file-like objects, `frit.core.util.copy_file_data()` SHOULD be used.
- Test modules SHOULD NOT import other test modules. Shared helpers should be defined either using conftest.py, or in a dedicated file for shared helper code.

## Handling dependencies and version compatibility

- The minimum required Python version MUST NOT be altered without direct instructions from the user allowing it.
- New dependencies added as part of changes to the Python code or the test suite MUST only be added with confirmation from the user.
- New dependencies on modules which are part of the Python standard library MAY be added without requiring user confirmation.
- New dependencies which are backports of modules from the Python standard library MAY be added without requiring user confirmation. Such
  dependencies SHOULD be utilized when possible to ensure the minimum required Python version is still supported, and such usage MUST be
  conditional on the version of Python the code is running on such that the official module in the Python standard library is used when available.
- Existing dependencies SHOULD only be upgraded when the user explicitly requests it, or when the requested work requires a newer version of
  the existing dependency.
- Transitive dependencies SHOULD be ignored for the constraints outlined above.
- The above constraints apply to both tooling and runtime dependencies.

## Testing

- All testing instructions assume a development environment has been configured and that the commands are being run from the root of the repository.
- If changes have been made to the code, configuration, or included data, then all tests outlined here MUST be checked prior to each commit
  and before handing back uncommitted work.
- The internal test suite run by `uv run pytest` MUST NOT have any failures. Skipped tests MUST
  not be treated as a case of failure.
- Static type checking with `uv run mypy` MUST pass.
- General linting with `uv run flake8` MUST pass.
- Security scanning with `uv run bandit -r .` MUST pass.
- YAML linting with `uv run yamllint .` MUST pass.
- REUSE compliance checking with `uv run reuse lint` MUST pass.
