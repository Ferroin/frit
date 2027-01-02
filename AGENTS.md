# AGENTS.md

## Requirement Language

Durable AI-facing artifacts (instruction files, specs, skills) SHOULD state enforceable rules with these words:

- **MUST** / **REQUIRED** / **MUST NOT**: mandatory or prohibited. Violating work is not acceptable unless the user
  explicitly changes the requirement.
- **SHOULD** / **RECOMMENDED**: expected default. Deviation is only acceptable with clearly explained reasoning and
  documented evidence.
- **MAY** / **OPTIONAL**: allowed, not required.

## Local Rules

- If an `AGENTS.local.md` file exists at the root of the repository, it MUST be read before any other work is done, and
  its rules MUST be followed as extensions of the rules in this file. It is not tracked by Git and holds rules specific
  to a local environment or user.

## Encryption Keys

- Any encryption or decryption keys (such as console common keys or proprietary master keys) MUST NOT be included in any
  part of the repository or the built packages.

## Directory-specific Rules

- Rules that only apply to a specific subset of the repository MUST be placed in an `AGENTS.md` file in the deepest
  directory that contains everything they apply to, so that they are only loaded when changing files they apply to.
  Rules that apply throughout the repository, or that must be known before files in the affected directory are touched,
  MUST remain in this file.
- Every `AGENTS.md` file MUST be listed in the index below. `AGENTS.md` files inside Git submodules belong to the
  vendored projects, are not part of this repository, and MUST NOT be listed or followed.
- When rules apply equally to several directories without a common parent other than one that is too broad, they MUST be
  kept in one canonical file, and the `AGENTS.md` in each of the other directories MUST be a symbolic link to it.
- Before changing files under a directory listed below, the listed file MUST be read if it has not already been loaded.

| File | Applies to |
|------|------------|
| `doc/databases/AGENTS.md` | Managed database documentation in `doc/databases/` |
| `doc/formats/AGENTS.md` | Format documentation in `doc/formats/` |
| `native/AGENTS.md` | `native/` and every `frit.native` distribution; `packages/frit-native-*/AGENTS.md` are symbolic links to it |
| `packages/frit-core/AGENTS.md` | `frit-core` |
| `packages/frit-core/frit/core/dat/databases/AGENTS.md` | Built-in database plugins in `frit.core.dat.databases` |
| `packages/frit-core/frit/core/formats/AGENTS.md` | Format implementations in `frit-core`, including DAT formats; `AGENTS.md` in `packages/frit-core/frit/core/file/container/`, `packages/frit-core/frit/core/file/naming/`, `packages/frit-core/frit/core/file/patch/`, and `packages/frit-core/frit/core/dat/formats/` are symbolic links to it |
| `packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md` | `frit.frontend.cli` command output |
| `packages/frit-frontend-mcp/AGENTS.md` | `frit-frontend-mcp`, including the MCP server and its tools |
| `tests/AGENTS.md` | The test suite and its data |
| `tests/native/AGENTS.md` | Tests for `frit.native` packages |

## Scope of Work

- All new commit messages MUST follow [Conventional Commits v1.0.0](https://www.conventionalcommits.org/en/v1.0.0/).
- Individual commits SHOULD be concise logical groups of changes.
- Commit messages for commits authored by AI MUST include `Co-Authored-By:` lines recording the models used.
- Commits that modify code in a way that requires a change to tests SHOULD include the required changes to the tests.
- Commits that add new code that requires new tests MUST include those tests.
- Work SHOULD NOT be performed directly on the main branch unless the user explicitly asks for it. If necessary, a new
  branch SHOULD be created from the main branch to complete the requested work on. If a new branch is created this way,
  the user MUST be notified.
- If a branch other than the main branch is already checked out, that branch SHOULD be used for the requested work
  unless the user requests usage of a different branch.
- Existing code SHOULD only be brought into compliance with this document on lines already being modified, unless the
  user asks for such changes in general. Supplementary changes required to do this cleanly, such as reindenting
  surrounding code, MAY be made without being requested.
- Comments and docstrings in modified files SHOULD be audited for spelling and grammar mistakes, which SHOULD be fixed
  in a separate commit before other changes to the file are committed.
- Observed bugs unrelated to the requested changes SHOULD be reported to the user, SHOULD NOT be fixed without explicit
  approval for each bug, and SHOULD be fixed as independent commits when possible.
- Fixes for preexisting check or test failures MUST be a separate commit before any other commit that modifies code.
  They still require user approval, but MAY be treated collectively as a single ‘bug’ for approval and commit grouping.
  Without approval the work MAY be returned as done uncommitted, the fixes MUST NOT be committed, and preexisting
  failures MUST be ignored when determining if the required checks, including tests, pass.

## Development Environment

- The primary development environment is the uv-managed `.venv` at the repository root. It MUST be created with
  `uv sync --no-group pex-bootstrap --all-extras --python X.Y`, where `X.Y` is the newest Python release on the system PATH that fits the
  supported version constraints, and MUST be recreated the same way if it uses a different version. Development work
  MUST use that Python version.
- An existing uv virtualenv SHOULD be made consistent with `uv.lock` by running `uv sync --no-group pex-bootstrap --all-extras` before any work
  is done in it.
- `uv.lock` MUST be kept consistent with `pyproject.toml`, which the required `uv lock --check` check verifies.
- Each Python major/minor version under test MUST use its own uv-managed virtualenv. Compatibility tests MAY use older
  supported interpreters without changing the primary interpreter, and tests with any interpreter other than the primary
  one MUST be run with `uv run --no-group pex-bootstrap --isolated --python X.Y --all-extras`, which leaves `.venv` unchanged. Use `X.Yt`
  to select a free-threaded build.
- Tests MUST run with the target environment's interpreter and dependencies, through `uv run` or its interpreter
  directly (for example `.venv/bin/python -m pytest`). The interpreter version MUST be verified before testing. Another
  interpreter's dependencies MUST NOT be reused through `PYTHONPATH`, `sys.path` changes, or similar workarounds.
- If environment selection changes during compatibility testing, the primary development environment SHOULD be restored
  afterward.
- If the newest installed supported Python release cannot install the locked development dependencies, development MAY
  use the newest installed release that can. The incompatibility MUST be reported, and dependency versions and package
  Python constraints MUST NOT be changed without authorization.
- Mypy MAY target the approved development interpreter when checking an older target would require dependencies
  intentionally absent from that interpreter’s environment. This choice MUST be disclosed and MUST NOT be represented as
  verification of older supported Python versions.
- When a native extension package is added, removed, or renamed, the same change MUST update the native feature inventory
  in `packages/frit-core/frit/core/features.py` and its tests, and update or verify the package discovery in
  `.agents/skills/test-suite-stress/scripts/run.py` and the examples in `.agents/skills/test-suite-stress/SKILL.md` so
  the no-native run blocks every current native extension package.
- In the automatic labeling configuration, a new top-level package in the `frit` namespace MUST get a `package/` label,
  and a new sub-package under `frit.core` SHOULD get a `component/` label. The `frit.native` namespace is exempt and
  MUST NOT get a label of its own; instead, each new package under it MUST get a `package/native/` label, such as
  `package/native/lhasa` for `frit.native.lhasa`. The `frit.frontend` namespace is exempt in the same way, and each
  new package under it MUST get a `package/frontend/` label, such as `package/frontend/cli` for `frit.frontend.cli`.
- The platforms, distributions, tool versions, and job matrices of the CI workflows MUST be configured in
  `.github/ci.yml`, which the workflows read through `.github/scripts/ci-config.py`, and MUST NOT be listed in the
  workflows themselves. Action versions are exempt, as the workflows MUST fix them. `.github/ci.yml` MUST be updated in
  the same change whenever a `frit.native` distribution is added, removed, or renamed, or a property that it lists
  changes, such as whether a distribution is built with Rust or has wheels tagged `abi3t` that free-threaded builds
  can load.

## ROM info cache compatibility

- Built-in plugins MUST default to `ROMInfoCacheAction.KEEP`. A change that affects cached results MUST update the
  responsible plugin's `rom_info_cache_action()` for each affected format and every supported transition across the
  change, including upgrades that skip releases. A transition crossing several changes MUST return the strongest
  action required by any of them.
- A ROM format plugin MUST return `REFRESH_ALL` when format detection, hash computation, hash input bytes, or
  component identities can change. It MUST return `REFRESH_METADATA` for changes limited to report metadata.
- A container or patch format plugin MUST return `REFRESH_ALL` when detection, container member selection, patch
  discovery or application, or bytes supplied to the ROM can change. It MUST return `REFRESH_METADATA` for changes
  limited to container or patch information in the report.
- A filename parsing plugin MUST return `REFRESH_METADATA` when the set, order, or contents of parsed filename
  results in the report can change.
- DAT format and database plugins MUST return `KEEP` for changes limited to DAT parsing, database contents, or
  matching. If a plugin also contributes to ROM info (including as another plugin's dependency), the required
  action MUST follow the rules for the affected contribution.
- For incompatible changes to core-owned report, detection, or hash semantics that no plugin hook covers, the ROM
  report compatibility revision in `frit.frontend._common.rom_environment` MUST be incremented.

## Repository structure

The repository is a uv workspace containing independently publishable distributions that share the `frit` namespace
package.

| Path | Contents |
|------|----------|
| `pyproject.toml` | Not a package; workspace definition, development dependencies, shared linting and testing configuration |
| `packages/frit-core/` | `frit-core` distribution, with `frit.core` under `frit/core/`; the core library used by every frontend |
| `packages/frit-config/` | `frit-config` distribution, with `frit.config` under `frit/config/`; configuration parsing for `frit.frontend.cli` and `frit.frontend.mcp`; depends on `frit-core` |
| `packages/frit-frontend-cli/` | `frit-frontend-cli` distribution, with `frit.frontend.cli` under `frit/frontend/cli/`; the CLI; depends on `frit-core`, `frit-config`, and `frit-frontend-common` |
| `packages/frit-frontend-common/` | `frit-frontend-common` distribution, with `frit.frontend._common` under `frit/frontend/_common/`; code shared by the frontends, with no stable public interface; depends on `frit-core` and `frit-config` |
| `packages/frit-frontend-mcp/` | `frit-frontend-mcp` distribution, with `frit.frontend.mcp` under `frit/frontend/mcp/`; the MCP server; depends on `frit-core`, `frit-config`, and `frit-frontend-common` |
| `packages/frit-core/frit/core/formats/` | ROM format implementations |
| `packages/frit-core/frit/core/dat/` | `frit.core.dat`; DAT parsing and matching ROMs against DAT files and other data sources |
| `packages/frit-native-7z/` | `frit-native-7z` distribution with bindings to the official 7-Zip archive engine |
| `packages/frit-native-lhasa/` | `frit-native-lhasa` distribution with bindings to lhasa |
| `packages/frit-native-7z/vendor/7zip/`, `packages/frit-native-lhasa/vendor/lhasa/` | Git submodules pinning the 7-Zip and lhasa releases linked into `frit.native.seven_zip` and `frit.native.lhasa` |
| `packages/frit-native-chd/` | `frit-native-chd` distribution, with `frit.native.chd` under `frit/native/chd/`; Rust CHD encoder and decoder |
| `packages/frit-native-dat/` | `frit-native-dat` distribution with the Rust XML and FDAT DAT parsers in `frit.native.dat` |
| `packages/frit-native-dolphin/` | `frit-native-dolphin` distribution, with `frit.native.dolphin` under `frit/native/dolphin/`; Rust RVZ packing, WIA PURGE decoding, Wii hash group and sector processing, and NFS decryption |
| `packages/frit-native-ecm/` | `frit-native-ecm` distribution, providing Rust ECM sector reconstruction and checksums in `frit.native.ecm` under `frit/native/ecm/` |
| `packages/frit-native-struct/` | `frit-native-struct` distribution with Rust binary structure codecs in `frit.native.struct` |
| `packages/frit-native-zip/` | `frit-native-zip` distribution, with `frit.native.zip` under `frit/native/zip/`; Cython zlib and zstd compressors for deterministic ZIP archives |
| `packages/frit-native-zip/vendor/zlib/`, `packages/frit-native-zip/vendor/zstd/` | Git submodules pinning the zlib and zstd releases that TorrentZip and RVZSTD archives require, which are linked into `frit.native.zip` |
| `native/` | Not a package; build support shared by all `frit.native` distributions (see `native/README.md`) |
| `native/cmake/` | CMake modules that build the shared vendored libraries and Cython extension modules, and build files for vendored libraries that lack a usable one |
| `tests/` | Test suite shared by all distributions: `tests/core/` for `frit.core`, `tests/frontend/_common/` for `frit.frontend._common`, `tests/frontend/cli/` for `frit.frontend.cli`, `tests/frontend/mcp/` for `frit.frontend.mcp`, `tests/config/` for `frit.config`, `tests/native/` for `frit.native` |
| `doc/` | Documentation outside of the Python code (see [Documentation](#documentation)) |
| `.github/labels.yml`, `.github/labeler.yml` | Automatic labeling configuration |
| `.github/ci.yml` | CI configuration: tool versions, build platforms, and native distributions, read by `.github/scripts/ci-config.py` |
| `.agents/skills/` | Agent skills shared by all coding agents, one directory per skill |
| `.claude/skills/` | Symbolic links to the skills in `.agents/skills/`, for agents that only look there |

- Each distribution's `pyproject.toml` holds only its packaging metadata and its own dependencies.
- Code in any package outside of the `frit.frontend` namespace MUST NOT import from any package within it, and the
  distributions of such packages MUST NOT declare a dependency on any `frit.frontend` distribution.
- Code in `frit.native` MUST NOT import from `frit.core`.
- Code in `frit.config` MUST NOT import from, or declare a dependency on, any package in the `frit` namespace other than
  `frit.core`.
- Configuration options that are exclusive to a single frontend MUST be placed in a section of the `frit.config`
  configuration named after that frontend, such as `cli` for `frit.frontend.cli`. Options that are, or could be, used by
  more than one frontend MUST be placed outside of frontend sections.
- Frontends that process data in parallel MUST honor the `concurrency.readers` configuration option: they MUST apply
  its effective value, `ConcurrencyConfig.reader_threads`, with `frit.core.threads.set_max_threads()` in every process
  they process data in, and MUST NOT use more threads than `frit.core.threads.get_max_threads()` returns, counting the
  calling thread. Parallel processing in `frit.core` MUST honor the same limit.
- Frontends that process requests or files in worker processes MUST honor the `concurrency.workers` configuration
  option: they MUST NOT use more worker processes than its effective value, `ConcurrencyConfig.worker_processes`, and
  MUST do the work in their own process when it is 0.
- Code that uses threads in addition to the calling thread MUST reserve them with `frit.core.threads.reserve_threads()`
  for as long as they are used, and MUST use only as many as were reserved, doing the work on the calling thread alone
  when none were, so that operations running at once share the limit instead of each using it in full. Code that
  cannot work correctly with fewer threads, such as code whose output depends on the number of threads, MUST document
  why, and MUST count the calling thread as one of the threads it uses without reserving it.
- Code in `frit.core` and `frit.native` MUST NOT import from `frit.config`, and their distributions MUST NOT declare a
  dependency on `frit-config`.
- The `frit` namespace package MUST NOT contain an `__init__.py` or any other files directly, as it is shared by all
  distributions.
- `frit.frontend` is a namespace package nested in the `frit` namespace. Every end-user facing frontend interface for
  FRIT, such as a command-line interface or a server, MUST live under it, in a package named after the frontend and
  distributed as its own independently publishable distribution named `frit-frontend-<name>`, from
  `packages/frit-frontend-<name>/`. `frit.frontend` itself MUST NOT contain an `__init__.py` or any other files directly.
- `frit.frontend._common` is the one package under `frit.frontend` that is not a frontend. It holds code shared by more
  than one frontend, is distributed as `frit-frontend-common` from `packages/frit-frontend-common/`, and has no stable
  public interface. Code that two or more frontends need SHOULD be placed in it instead of being duplicated, and code
  specific to a single frontend, or to the way a frontend reports errors or presents output, MUST NOT be. It MUST NOT
  import from any other package under `frit.frontend`, and MUST NOT depend on libraries used only to implement a
  particular kind of interface, such as `click`, `rich`, or `mcp`.
- Frontends MUST capture Python warnings with `frit.frontend._common.logging`, and MUST NOT use
  `logging.captureWarnings()` or replace `warnings.showwarning()` themselves.
- `frit.native` is a namespace package nested in the `frit` namespace. It is reserved for packages that provide native
  extensions, written in C, C++, or Rust, that accelerate specific parts of frit. Each package under it MUST be its own
  independently publishable distribution, and `frit.native` itself MUST NOT contain an `__init__.py` or any other files
  directly.
- Packages under `frit.native` MUST be optional: code in `frit.core`, `frit.frontend.cli`, and `frit.frontend.mcp` MUST keep
  working, with reduced
  performance or reduced functionality where unavoidable, when they are not installed.
- Dependencies MUST be declared by each distribution that imports them directly.
- All distributions MUST use the same version, which MUST match `frit.core.version.VERSION`. `frit-frontend-cli` and
  `frit-frontend-mcp` MUST each depend on exactly that version of `frit-core`, `frit-config`, and
  `frit-frontend-common`, `frit-frontend-common` MUST depend on exactly that version of `frit-core` and
  `frit-config`, `frit-config` MUST depend on exactly that version of `frit-core`, and any dependency of `frit-core` on
  a `frit.native` distribution MUST be on exactly that version and MUST be an optional extra.
- Submodules MUST be initialized (`git submodule update --init --recursive`) before the development environment is
  created.
- Project skills MUST be discoverable from the repository root by Claude Code, Codex, Antigravity, and GitHub Copilot.
  Each skill MUST be stored in `.agents/skills/<name>/SKILL.md` for Codex, Antigravity, and GitHub Copilot, with `<name>`
  matching the skill's `name` field. For Claude Code, each skill MUST have a tracked relative symbolic link at
  `.claude/skills/<name>` pointing to `../../.agents/skills/<name>`.
  Paths in a skill MUST be relative to the repository root or the skill directory,
  never through `.claude/skills/`.

## Documentation

- Documentation MUST be grouped into the following categories, each with the primary sources and target audience given:
  - **Python Developer Documentation**: for developers using or developing FRIT as a Python module. The primary sources
    are the module, class, and function docstrings and the comments in the Python code, and `doc/DEVELOPERS.md`.
  - **Plugin Developer Documentation**: for developers writing plugins. The primary source is
    `doc/PLUGIN_DEVELOPMENT.md`.
  - **CLI User Documentation**: for end users of `frit.frontend.cli`. The primary sources are the help text exposed by
    Click and the documents in `doc/user/cli/`.
  - **MCP User Documentation**: for end users of `frit.frontend.mcp`. The primary sources are the in-band
    documentation provided by the MCP server itself and the documents in `doc/user/mcp/`. The in-band documentation
    MUST be written for consumption by AI agents.
  - **Common Frontend Documentation**: for behavior common to all frontend interfaces. The primary sources are the
    documents in `doc/user/` outside of `doc/user/cli/` and `doc/user/mcp/`.
  - **Common Documentation**: for behavior relevant to both end users and developers. The primary sources are the
    documents in `doc/` outside of `doc/user/`, other than `doc/DEVELOPERS.md` and `doc/PLUGIN_DEVELOPMENT.md`.
- The documents outside of source code MUST be split between the following files by topic:
  - `doc/user/CONFIG.md`: how configuration files are found and loaded, and every configuration option, including the
    options of the `cli` and `mcp` sections. Configuration options MUST NOT be described in detail in other documents,
    which SHOULD link to `doc/user/CONFIG.md` instead.
  - `doc/user/PLUGINS.md`: high-level information about plugins and the list of built-in plugin modules and plugins.
    How plugins are configured MUST be described in `doc/user/CONFIG.md`, and `doc/user/PLUGINS.md` MUST link to it
    instead. How plugins are written MUST be described in `doc/PLUGIN_DEVELOPMENT.md`, and `doc/user/PLUGINS.md` MUST
    link to it instead.
  - `doc/DEVELOPERS.md`: high-level overview of using FRIT as a Python module, including the distributions, package
    structure, runtime dependencies, and optional extras. Details of developer-facing APIs MUST be in the docstrings of
    the code, and this document SHOULD name them instead of repeating them.
  - `doc/PLUGIN_DEVELOPMENT.md`: how to write plugins and plugin modules. Details of the plugin API MUST be in the
    docstrings of the code, and this document SHOULD link to or name them instead of repeating them.
  - `doc/user/cli/README.md` and the other files in `doc/user/cli/`: usage of `frit.frontend.cli`.
  - `doc/user/mcp/README.md` and the other files in `doc/user/mcp/`: usage of `frit.frontend.mcp`.
  - `doc/databases/`: the ROM databases FRIT manages with database plugins or does not yet support, structured as
    described in `doc/databases/AGENTS.md` and separate from the format documentation in `doc/formats/`.
  - `doc/formats/`: the ROM, patch, container, and DAT formats FRIT supports or does not support, structured as
    described in `doc/formats/AGENTS.md`.
  - `doc/packaging.md`: building standalone executables.
  - `doc/designs/<feature>.md`: design documents, one per feature.
  - `doc/specs/<format>/v<major>.<minor>.md`: normative specifications of file formats defined by FRIT, one file per
    version of each format.
- Detailed documentation for developer-facing APIs MUST be in docstrings and comments in the Python code, not in
  separate files.
- The writing style for developer-facing AI generated documentation SHOULD mirror the style of the official Python
  standard library documentation and language specifications.
- The writing style for user-facing AI generated documentation SHOULD mirror the style of the tutorials and
  ‘cookbooks’ found in the official Python documentation.
- Any commit that makes a user-facing or developer-facing change MUST update the documents above that describe the
  changed behavior in the same commit. This includes adding, removing, or changing distributions, packages, runtime
  dependencies, or optional extras (`doc/DEVELOPERS.md`); adding, removing, or changing configuration options, their
  defaults, or their semantics (`doc/user/CONFIG.md`); adding, removing, or renaming built-in plugin modules or plugins,
  or changing how plugins are found, loaded, or configured (`doc/user/PLUGINS.md`, `doc/databases/` for built-in
  database plugins, and, for configuration, `doc/user/CONFIG.md`); changing the plugin API or how plugins are written
  (`doc/PLUGIN_DEVELOPMENT.md` and the docstrings); changing commands, options, tools, arguments, or output of the CLI
  (`doc/user/cli/` and the Click help text); and changing tools, arguments, or output of the MCP server
  (`doc/user/mcp/` and the in-band documentation).

## Licensing

- The repository MUST comply with version 3.3 of the [REUSE Specification](https://reuse.software/spec-3.3/): every
  tracked file other than empty files and the license texts MUST have both copyright and licensing information.
- Files that support comments MUST carry a comment header at the top, after any shebang line:
  `Copyright (c) <years> <copyright holder>` followed by an `SPDX-License-Identifier:` tag with a valid SPDX license
  expression. Files that cannot (binary, JSON, Markdown, and generated files such as `uv.lock`) MUST instead be covered
  by an annotation in the root `REUSE.toml`; annotations sharing copyright holder, years, and license SHOULD be grouped.
- Every license in use MUST have its text at `LICENSES/<SPDX identifier>.txt`, and unused license texts MUST be removed.
  SPDX-listed license texts SHOULD be added with `uv run --no-group pex-bootstrap reuse download --all` and MUST NOT be modified.
- New files authored for this project MUST use the following licenses unless the user explicitly specifies otherwise:
  - `GPL-3.0-or-later` for code, including the code of the test suite.
  - `CC-BY-SA-4.0` for documentation, including this file.
  - `CC0-1.0` for configuration files, lockfiles, empty files, and self-generated test fixtures.
- The license of an existing file MUST NOT be changed without explicit approval from the user.
- Third-party files MUST record the copyright holders and license given by their original source, and MUST NOT be added
  if that license cannot be expressed as an SPDX expression of SPDX-listed licenses. If a file's copyright holder or
  license is unclear, the user MUST be asked about that specific file; this information MUST NOT be guessed.
- `LICENSE.md` at the repository root, and the symbolic links to it from each distribution, MUST contain the text of the
  license used for the code. `frit.native` distributions have additional licensing rules in `native/AGENTS.md`.

## Coding Style

- Copyright notices at the top of code files, and in `REUSE.toml` annotations for the files they cover, MUST be updated
  whenever those files are modified. Existing start years MUST be preserved, and the ending year MUST include the year
  of the modification. Historical corrections MUST use Git history, following renames, to determine the years in which
  each file was modified.
- Lines in all textual file types MUST NOT exceed 150 characters including the newline (assume a single line feed unless
  the file format explicitly requires another line ending), except:
  - character sequences that cannot be broken across multiple lines;
  - Markdown table rows;
  - license texts under `LICENSES/` and programmatically generated text files, including `uv.lock`.
- Inline documentation MUST accurately describe, and supplementary documentation MUST be kept in sync with, the current
  implementation of the code.
- Hexadecimal literals SHOULD be used when hard-coding integer offsets within binary data, except for zero. Zero offsets
  MAY be written as `0`.
- All code not covered by a more specific subsection below SHOULD follow standard formatting and style rules for that
  language except where overridden by the above rules.

### Python Code

- All Python code MUST utilize a PEP 8 compliant coding style except where otherwise specified in this document.
- Imports MUST be sorted consistently with the ruff isort configuration in `pyproject.toml`;
  `uv run --no-group pex-bootstrap ruff check --select I --fix .` from the repository root does this.
- Strings MUST use single quotes unless double quotes avoid the need to escape characters. Double-quoted literals MAY be
  used inside f-string expressions when required by the configured quote linter’s delimiter or escape-avoidance rules.
- String formatting SHOULD use f-strings rather than `%`-formatting or `str.format()`, except where deferred formatting
  or dynamic templates are required.
- Digit grouping with `_` in integer and float literals is OPTIONAL. When used:
  - groups MUST be 3 digits for decimal and octal, 4 for hexadecimal, and 8 for binary;
  - integral groups MUST be counted from the right and fractional groups from the left; the leading integral group and
    trailing fractional group MAY contain fewer digits;
  - floats MAY group their integral and fractional parts independently, and exponents are exempt;
  - `_` MUST NOT be used between a base prefix and the digits.
- Inline ternary if/else assignments SHOULD be utilized for conditional assignments where the possible assigned values
  consist of single variables or literals and the condition consists of a single variable, a single function invocation
  with no more than two arguments, or a single expression using a single comparison operator unless doing so would
  violate the max line length limit.
- When filtering or bulk-modifying all values of a sequence or set, or all keys or values of a mapping, where in-place
  mutation is not required, a list, set, or dictionary comprehension respectively SHOULD be used instead of an explicit
  loop, unless it would have to span more than one line under the other formatting rules. For sequences, `map()` and
  `filter()` with a lambda SHOULD be used instead when the lambda fits on a single line within the other constraints and
  the result is not directly returned from the enclosing function.
- Type hints MUST be provided for all function parameters and function return types, including the `self` and `cls`
  parameters that are normally inferred for instance and class methods.
- Definitions of variables at the module level other than type declarations which are not expected to be rebound at
  runtime MUST be flagged with a `Final` annotation, and MUST have a name in all-caps.
- Module-level type declarations, including type aliases and type variables, MUST instead follow PEP8 class naming
  conventions (`CapWords`, with a leading underscore permitted for nonpublic declarations).
- Python-defined special names, such as `__all__` and `__version__`, MUST retain their prescribed spelling. Immutable
  module-level definitions using these names MUST still use `Final` where applicable.
- Sequences that are not mutated at runtime SHOULD be tuples unless some other sequence type is specifically required.
  Temporary list results from APIs such as `sorted()` MAY remain lists when converting them would add an otherwise
  unnecessary copy.
- Mappings that are not mutated at runtime SHOULD be instances of the builtin `frozendict` type unless some other
  mapping type is specifically required.
- Type hints other than `Final` MUST NOT be provided for variables unless they are required to ensure correct analysis
  by type checkers.
- `Any` in type hints SHOULD be avoided, even if it means using `cast()`. It MAY be used:
  - when the only valid alternative annotation would be `object`;
  - for forwarded metadata keyword arguments whose accepted types vary by subclass, when precise typing would require
    redesigning the metadata interface; the boundary and reason MUST be documented;
  - in variadic plugin interfaces where concrete subclass signatures require gradual typing to remain valid overrides;
    other parameters and return values MUST retain precise annotations;
  - for callback parameter types in arity-checking type guards, when inspection establishes parameter count but not
    parameter domains; callback return types SHOULD remain generic or concrete.
- Imports from a module MUST be under an `if TYPE_CHECKING:` guard when all of them are used only for type checking, and
  MUST all remain outside it in that file if any is used at runtime. The `typing` module MUST be treated as a runtime import.
- Runtime imports at module scope MUST use explicit Python 3.15 lazy imports (`lazy import` or `lazy from ... import`),
  except imports used immediately during module initialization. Imports used by module-level expressions, decorators,
  base classes, or runtime guards MUST remain eager. Future imports and imports inside functions, class bodies, or
  `try`/`except`/`finally` blocks are exempt because Python does not support lazy imports in those contexts. Imports
  guarded by `if TYPE_CHECKING:` MUST remain ordinary imports.
- Classes MUST use `__slots__` unless they are exception or warning classes (subclasses of `Exception` or `Warning`)
  or using slots would prevent the code from working correctly. `__dict__` MAY be included in `__slots__` when required
  by cached properties or another demonstrated runtime requirement. The reason MUST be documented.
- Custom exception classes outside of `frit.native` MUST be subclasses of `frit.core.types.exceptions.FRITException`,
  and MAY also derive from a built-in exception for compatibility. `FRITException` itself MUST NOT be raised. The only
  exemptions are exceptions that report that an operation was cancelled, and private types that are used only for
  control flow and do not represent errors. Those MUST derive directly from `BaseException`, so that `except Exception:`
  does not catch them. `tests/core/test_exceptions_and_warnings.py` checks these rules.
- Exceptions MUST round-trip through `pickle`. Exception classes with additional attributes, or whose `__init__()` takes
  anything other than positional arguments passed on unchanged, MUST implement `__reduce__()`, and MUST return
  `self.__dict__ or None` as the state, which preserves notes. `FRITException` adds the `__cause__` to the state itself.
- Custom warning classes MUST be subclasses of `frit.core.types.warnings.FRITWarning`, which itself MUST NOT be emitted.
- `frit.core` and `frit.config` MUST report problems that can be fixed by changing Python code, such as those in plugins
  or in how the API is used, with a subclass of `FRITWarning`, using `frit.core.util.warn_with_cause()` or
  `warnings.warn()` with `skip_file_prefixes` set to the directory of the package. An exception that caused the problem
  MUST be attached as `__cause__`. As a warning can be raised as an error, it MUST only be emitted once the state of the
  program is consistent. They MUST report problems with the environment, configuration files, user data, or missing
  optional packages with `logging`.
- Dataclasses SHOULD use `slots=True` to meet the `__slots__` rule, `kw_only=True`, and `frozen=True` unless there is a
  specific need for mutability. Dataclass protocols MAY omit `frozen=True` when freezing would prevent recognizing
  supported mutable dataclasses; tests MUST cover both mutable and frozen implementations.
- Suppression comments to override static typing errors SHOULD only be used after confirmation from the user on a
  case-by-case basis.
- `frit.core.file.tempfile.SpooledCompressedTempFile()` SHOULD be used for temporary storage in a file-like object, and
  `frit.core.util.copy_file_data()` SHOULD be used to copy data between file-like objects.
- Code that makes HTTP or HTTPS requests SHOULD use `niquests` instead of `http.client`, `urllib.request`, or any other
  HTTP client library.

### JSON

- All object keys in JSON files MUST be sorted lexically, except in the FDAT fixtures `tests/data/fdat/*.fdat`, whose key order
  is fixed by the FDAT format, which requires `$fdat` first and `header` second.
- All items in arrays of scalar values (strings, numbers, booleans) in JSON files MUST be sorted lexically, except where
  array order is semantically significant (such as compound format member precedence and positional alias pairs in
  `tests/data/builtin-formats.json` or positional/chunked test vectors in `tests/core/file/patch/`).
- Arrays of objects SHOULD be sorted lexically by a natural primary key (such as `path` in `tests/data/roms.json` or
  `name` in `*_vectors.json`) unless array order is semantically significant.

## Concurrency

- All newly written code MUST be thread safe: it MUST behave correctly when called concurrently from multiple threads,
  both with the GIL and on free-threaded Python builds, without relying on the GIL to make sequences of operations
  atomic. In particular:
  - Module-level and class-level state, caches, and registries MUST be synchronized, including check-then-act
    sequences, which MUST read shared state once or hold a lock across the whole sequence.
  - Objects shared by other objects, such as streams read by several views, MUST be synchronized wherever they are
    used. Code that seeks a stream it does not own exclusively and then reads or writes at that position MUST hold
    `frit.core.util.stream_lock()` for that stream across both steps.
  - Classes whose individual instances are not meant to be used from several threads at once, such as file-like
    objects with their own position, MAY leave their instance state unsynchronized, but MUST document this, and MUST
    still be safe when different instances are used from different threads at once.
  - Locks MUST be acquired in a consistent order, and code MUST NOT wait for a lock while holding one that the holder
    of the other may wait for, including Python's import locks when importing modules while holding a lock.
- All persistent on-disk structures that frit creates or modifies, such as caches, their indexes, and snapshots, MUST be
  safe for concurrent access by multiple threads and multiple processes, on every platform frit supports. In
  particular:
  - Readers MUST never observe partially written data. Files MUST be written under a temporary or otherwise unused
    name, closed, and moved into place with a single atomic `frit.core.util.replace_file()`, or published by atomically
    replacing the file that refers to them.
  - Persistent SQLite databases MAY publish changes in place through SQLite transaction commits, including transactions
    managed internally by SQLite. Each logical update MUST commit atomically. All connections MUST use SQLite's concurrency
    controls, and SQLite MUST manage its own journal and WAL files. FRIT MUST hold the applicable cross-process advisory
    lock while writing or running maintenance that modifies the database.
  - Concurrent modifications MUST be serialized with advisory file locks that work across processes on every
    supported platform, such as `frit.core.filelock.FileLock`, in addition to any locks used within
    the process.
  - Data MUST NOT be deleted or overwritten while another thread or process may still be reading it. Deletion MUST be
    deferred until no reader holds a lock on it, or the data MUST be kept until readers that started before it was
    replaced can no longer need it.
  - Names, paths, and other values read back from on-disk structures MUST be validated before they are used to access
    or delete files, so that damaged or edited structures cannot make frit access or delete anything outside them.
- On Windows, an open file cannot be renamed, replaced, or deleted unless every handle to it allows this, and a rename
  cannot replace a file that is open at all unless it uses POSIX semantics. So that frit behaves as it does on POSIX
  systems, frit code MUST access files as follows on every platform, using the helpers in `frit.core.util`, which do
  the right thing on each platform:
  - Files that frit reads by path, including files of persistent on-disk structures and user files that frit may keep
    open, MUST be opened with `open_shared()`, or read with `read_shared_bytes()` or `read_shared_text()`, which on
    Windows open them sharing read, write, and delete access (`FILE_SHARE_READ | FILE_SHARE_WRITE |
    FILE_SHARE_DELETE`). `open()`, `Path.open()`, `Path.read_bytes()`, and `Path.read_text()` MUST NOT be used to read
    such files. Libraries that open files by path themselves MAY be used where they cannot be given an open file.
  - Files and directories MUST be moved into place with `replace_file()` where an existing target is replaced, and
    renamed with `rename_path()` where it is not, which on Windows rename with POSIX semantics
    (`FILE_RENAME_FLAG_POSIX_SEMANTICS`), so that the rename succeeds while the renamed file or the target is open with
    shared delete access. `os.replace()`, `os.rename()`, `Path.replace()`, and `Path.rename()` MUST NOT be used for
    this.
  - Windows does not allow a directory to be renamed while any file in it is open, however it was opened. Directories
    that readers or other code may hold files open in MUST NOT be renamed or swapped to publish or replace them.
    Changes to such sets of files MUST instead be published by atomically replacing a file that names the directory
    holding the current set, as is done for the parsed and fetched files of databases.
  - Files opened for writing MUST be closed before they are renamed, replaced, or deleted.
  - Tests SHOULD use the same helpers where they rename, replace, or delete files that frit may hold open, as another
    program written to these rules would.
- New and modified code that is subject to these rules SHOULD have tests that show it is safe for concurrent use, such
  as tests checking that locks are held, or tests running several threads or processes at once.

## Handling dependencies and version compatibility

- The minimum required Python version MUST NOT be altered without direct instructions from the user allowing it.
- Every native Rust extension, including prototypes, MUST support the shared minimum Rust version (MSRV) in
  `.github/ci.yml` and declare it through `rust-version` in its Cargo manifest. Changes to the MSRV MUST update
  the CI setting, all affected manifests, and the build documentation together.
- When updating dependencies, determine the newest packaged stable Rust toolchain in each of the following
  sources. The MSRV SHOULD track the oldest of those versions. Deviations MUST have explicit user approval.
  - The highest versioned stable Alpine Linux release.
  - Debian oldstable, including backports.
  - Ubuntu's previous LTS release, including backports.
  - Fedora's previous release.
  - The `repo-oss` repository of the oldest supported openSUSE Leap release.
  - FreeBSD's official `pkg` repositories.
- New runtime or tooling dependencies MUST only be added with confirmation from the user, except Python standard library
  modules and backports of them, which MAY be added without it. Backports SHOULD be used when possible to keep the
  minimum required Python version supported, and MUST be used conditionally on the running Python version so that the
  standard library module is used when available.
- Existing dependencies SHOULD only be upgraded when the user explicitly requests it, or when the requested work
  requires a newer version of the existing dependency.
- Transitive dependencies SHOULD be ignored for these constraints.

## Testing

- Code coverage MUST be measured using the percentage reported by `coverage` when invoked through pytest with
  `--cov`, using the repository's coverage configuration.
- Code coverage MUST only consider deterministic tests.
- Coverage MUST be evaluated from the combined coverage data for all platforms available for testing. Combine the
  recorded statements and branch outcomes for the same source revision before reporting percentages.
- The coverage goal SHOULD be 100% for each module.
- Platform-specific paths that cannot be exercised on any available test platform MUST NOT be considered in the coverage
  assessment. Tests for those paths SHOULD still be written when possible, so they can run on the applicable platform when it is available. Sections
  that are not covered due to these constraints MUST be noted in the commit description and the report returned to the user at the end of the task.
- For each module with reported coverage below 90%, the associated commit and the report returned to the user at the end of the task MUST
  explain why the module does not have complete coverage.
- If a change causes a previously passing test to be skipped without explicitly marking it as skipped, the agent MUST
  investigate the cause and fix it if possible. If the agent cannot fix it, the agent MUST report the affected tests
  and the cause of the skip, if known, to the user.
- Every new or changed test MUST also be run inside the agent's standard command sandbox. Each test, or each
  parametrized case, that passes outside the sandbox but fails inside it MUST be marked with
  `pytest.mark.sandbox_unsafe`, applied with `pytest.param(..., marks=pytest.mark.sandbox_unsafe)` when only some
  parametrized cases fail. Tests that pass inside the sandbox MUST NOT carry the mark. If the agent has no
  sandbox, it MUST report to the user that this check could not be done.
- If the detect-secrets check fails, the agent MUST ask the user to review each finding, identify its file and line,
  and explain what the flagged value does and why it is needed, or state when its need cannot be established. The agent
  MUST obtain the user’s decision for each finding before adding an exclusion.
- The `typos` configuration MUST exclude every Git submodule and all other vendored code. Update its exclusions when
  adding or moving third-party sources.
- Every required check except pytest MUST be configured as a pre-commit hook through Prek.
- Install the pre-commit and commit-msg hooks with `uv run --no-group pex-bootstrap prek install` after syncing the development environment.
- From the repository root in a configured development environment, every required check whose condition is met MUST
  pass before each commit and before any work, committed or not, is handed back. Conditions are evaluated against the
  changes being committed or, for work handed back uncommitted, against all uncommitted changes relative to `HEAD`. A
  check run by the pre-commit hook while making a commit counts as run before that commit; a required check that the
  hook did not run MUST be run separately.
- In these conditions, a file has changed if it was added, modified, removed, or renamed. Python code is `.py` and
  `.pyi` files, and Cython code is `.pyx` and `.pxd` files, anywhere in the repository.
- A check MUST also be run if its own configuration has changed, even when its condition is not otherwise met. This
  includes its configuration file, its section of a `pyproject.toml` file, its hook in `.pre-commit-config.yaml`, and its
  version in `uv.lock` or `.pre-commit-config.yaml`.
- The required checks and their conditions are:
  - `uv run --no-group pex-bootstrap --locked pytest` (skipped tests MUST NOT be treated as failures) if any file has changed other than:
    - Markdown files outside of `tests/`;
    - `REUSE.toml` and files under `LICENSES/`;
    - files under `.github/` other than those under `.github/scripts/`;
    - configuration files used only by other checks: `.bandit`, `.gersemirc`, `.pre-commit-config.yaml`, `.rumdl.toml`,
      `.yamllint.yml`, and `_typos.toml`.
  - `uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r .` if any Python code has changed
  - `uv run --no-group pex-bootstrap --locked ruff check` if any Python code or `pyproject.toml` file has changed
  - `uv run --no-group pex-bootstrap --locked mypy` if any Python or Cython code has changed
  - `uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files` for all changes
  - `uv run --no-group pex-bootstrap --locked yamllint .` if YAML files have changed
  - `uv run --no-group pex-bootstrap --locked prek run actionlint --all-files` if any file under `.github/workflows/` has changed
  - `uv run --no-group pex-bootstrap --locked prek run hadolint --all-files` if `Dockerfile`, `pyproject.toml`, or
    `uv.lock` has changed. Hosts without a `hadolint-bin` wheel MUST report that Linux CI runs the check.
  - `uv run --no-group pex-bootstrap --locked rumdl check .` if Markdown files have changed
  - `uv run --no-group pex-bootstrap --locked typos .` for all changes
  - `uv run --no-group pex-bootstrap --locked .github/scripts/check-labels.py` if `.github/labels.yml`, `.github/labeler.yml`,
    `.github/dependabot.yml`, or the script itself has changed, or if any file has been removed or renamed
  - `uv run --no-group pex-bootstrap --locked .github/scripts/ci-config.py check` if `.github/ci.yml`, the script itself, or the `Cargo.toml` or
    `pyproject.toml` file of a `frit.native` distribution has changed
  - `uv lock --check` if any `pyproject.toml` file or `uv.lock` has changed
  - `uv run --no-group pex-bootstrap --locked reuse lint` for all changes
- `uv run --no-group pex-bootstrap --locked pytest`, including the runs with other Python versions and free-threaded builds required below,
  MAY be skipped when the only changes to code files are to docstrings or comments.
- The pre-commit hooks and the CI workflows MUST run the required checks with the commands listed here. CI MAY instead
  run them with `uv run --no-sync` after a `uv sync --no-group pex-bootstrap --locked`, Prek MAY add options that only change output, and
  `pytest` MAY be given additional coverage reporting options.
- Every bandit run MUST use `[tool.bandit]` in the root `pyproject.toml` through `-c pyproject.toml`. Bandit also reads
  `.bandit` from the directory it scans, including runs that specify a configuration, so `.bandit` MUST be kept
  consistent with `[tool.bandit]`.
- Other `AGENTS.md` files MAY add required checks, and the rules in this section apply to those checks as well.
- Checks run through Prek MUST be run with `--all-files`, so that changes that are not staged are also checked.
- `uv run --no-group pex-bootstrap --locked reuse lint` MUST be run only after every other required check, including those added by other
  `AGENTS.md` files, has finished. Temporary files that other checks leave in the repository MUST be removed or ignored
  by Git before it runs, so that it does not flag them.
- All required checks MUST be run in the primary development environment. If more than one Python minor version is
  supported, `uv run --no-group pex-bootstrap --locked pytest` MUST also pass with every other supported minor version whenever Python or Cython
  code has changed, run as described in [Development Environment](#development-environment).
- Whenever Python or Cython code has changed, the test suite MUST also pass on a supported free-threaded CPython
  build. Run `uv run --no-group pex-bootstrap --locked --isolated --python X.Yt --all-extras pytest` with the newest supported free-threaded
  build and verify that its GIL is disabled at startup.
