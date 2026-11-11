# AGENTS.md

## Requirement Language

Durable AI-facing artifacts (instruction files, specs, skills) SHOULD state enforceable rules with these words:

- **MUST** / **REQUIRED** / **MUST NOT**: mandatory or prohibited. Violating work is not acceptable unless the user explicitly changes the
  requirement.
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
- Existing code SHOULD only be brought into compliance with this document on lines already being modified, unless the user asks for such changes in
  general. Supplementary changes required to do this cleanly, such as reindenting surrounding code, MAY be made without being requested.
- Comments and docstrings in modified files SHOULD be audited for spelling and grammar mistakes, which SHOULD be fixed in a separate commit before
  other changes to the file are committed.
- Observed bugs unrelated to the requested changes SHOULD be reported to the user, SHOULD NOT be fixed without explicit approval for each bug, and
  SHOULD be fixed as independent commits when possible.
- Fixes for preexisting check or test failures MUST be a separate commit before any other commit that modifies code. They still require user
  approval, but MAY be treated collectively as a single ‘bug’ for approval and commit grouping. Without approval the work MAY be returned as done
  uncommitted, the fixes MUST NOT be committed, and preexisting failures MUST be ignored when determining if tests pass.

## Development Environment

- The primary development environment is the uv-managed `.venv` at the repository root. It MUST be created with `uv sync --all-extras --python X.Y`,
  where `X.Y` is the newest Python release on the system PATH that fits the supported version constraints, and MUST be recreated the same way if it
  uses a different version. Development work MUST use that Python version.
- An existing uv virtualenv SHOULD be made consistent with `uv.lock` by running `uv sync --all-extras` before any work is done in it.
- `uv.lock` MUST be kept consistent with `pyproject.toml`. This SHOULD be verified with `uv lock --check`.
- Each Python major/minor version under test MUST use its own uv-managed virtualenv. Compatibility tests MAY use older supported interpreters
  without changing the primary interpreter, and tests with any interpreter other than the primary one MUST be run with `uv run --isolated --python
  X.Y --all-extras`, which leaves `.venv` unchanged.
- Tests MUST run with the target environment's interpreter and dependencies, through `uv run` or its interpreter directly (for example
  `.venv/bin/python -m pytest`). The interpreter version MUST be verified before testing. Another interpreter's dependencies MUST NOT be reused
  through `PYTHONPATH`, `sys.path` changes, or similar workarounds.
- If environment selection changes during compatibility testing, the primary development environment SHOULD be restored afterward.
- If the newest installed supported Python release cannot install the locked development dependencies, development MAY use the newest
  installed release that can. The incompatibility MUST be reported, and dependency versions and package Python constraints MUST NOT be
  changed without authorization.
- Mypy MAY target the approved development interpreter when checking an older target would require dependencies intentionally absent
  from that interpreter’s environment. This choice MUST be disclosed and MUST NOT be represented as verification of older supported
  Python versions.
- In the automatic labeling configuration, a new top-level package in the `frit` namespace MUST get a `package/` label, and a new sub-package under
  `frit.core` SHOULD get a `component/` label. The `frit.native` namespace is exempt and MUST NOT get a label of its own; instead, each new
  package under it MUST get a `package/native/` label, such as `package/native/archive` for `frit.native.archive`.

## Repository structure

The repository is a uv workspace containing independently publishable distributions that share the `frit` namespace package.

| Path | Contents |
|------|----------|
| `pyproject.toml` | Not a package; workspace definition, development dependencies, shared linting and testing configuration |
| `packages/frit-core/` | `frit-core` distribution, with `frit.core` under `frit/core/`; all package code other than the CLI |
| `packages/frit-cli/` | `frit-cli` distribution, with `frit.cli` under `frit/cli/`; the CLI code; depends on `frit-core` |
| `packages/frit-core/frit/core/formats/` | ROM format implementations |
| `packages/frit-native-archive/` | `frit-native-archive` distribution, with `frit.native.archive` under `frit/native/archive/`; Cython libarchive bindings |
| `packages/frit-native-archive/vendor/libarchive/` | Git submodule pinning the libarchive release that is linked into `frit.native.archive` |
| `packages/frit-native-chd/` | `frit-native-chd` distribution, with `frit.native.chd` under `frit/native/chd/`; Cython libchdr bindings |
| `packages/frit-native-chd/vendor/libchdr/` | Git submodule pinning the libchdr release that is linked into `frit.native.chd` |
| `packages/frit-native-zip/` | `frit-native-zip` distribution, with `frit.native.zip` under `frit/native/zip/`; Cython zlib and zstd compressors for deterministic ZIP archives |
| `packages/frit-native-zip/vendor/zlib/`, `packages/frit-native-zip/vendor/zstd/` | Git submodules pinning the zlib and zstd releases that TorrentZip and RVZSTD archives require, which are linked into `frit.native.zip` |
| `native/` | Not a package; build support shared by all `frit.native` distributions (see `native/README.md`) |
| `native/cmake/` | CMake modules that build the shared vendored libraries and Cython extension modules, and build files for vendored libraries that lack a usable one |
| `native/vendor/` | Git submodules pinning the third-party libraries that are shared between `frit.native` distributions |
| `tests/` | Test suite shared by all distributions: `tests/core/` for `frit.core`, `tests/cli/` for `frit.cli`, `tests/native/` for `frit.native` |
| `doc/` | Documentation for user-facing APIs (currently only the CLI) |
| `.github/labels.yml`, `.github/labeler.yml` | Automatic labeling configuration |

- Each distribution's `pyproject.toml` holds only its packaging metadata and its own dependencies.
- Code in `frit.core` MUST NOT import from `frit.cli`, and code in `frit.native` MUST NOT import from `frit.core` or `frit.cli`.
- The `frit` namespace package MUST NOT contain an `__init__.py` or any other files directly, as it is shared by all distributions.
- `frit.native` is a namespace package nested in the `frit` namespace. It is reserved for packages that provide native extensions, written in
  C, C++, or Rust, that accelerate specific parts of frit. Each package under it MUST be its own independently publishable distribution, and
  `frit.native` itself MUST NOT contain an `__init__.py` or any other files directly.
- Packages under `frit.native` MUST be optional: code in `frit.core` and `frit.cli` MUST keep working, with reduced performance or reduced
  functionality where unavoidable, when they are not installed.
- Dependencies MUST be declared by each distribution that imports them directly.
- All distributions MUST use the same version, which MUST match `frit.core.version.VERSION`. `frit-cli` MUST depend on exactly that version of
  `frit-core`, and any dependency of `frit-core` on a `frit.native` distribution MUST be on exactly that version and MUST be an optional extra.
- Distributions for `frit.native` packages are built with scikit-build-core and installed into the development environment as built wheels,
  not as editable installs. uv rebuilds them when the files listed under `tool.uv.cache-keys` in their `pyproject.toml` change; that list MUST
  cover every file that affects the build.
- Third-party native code MUST be vendored as a git submodule pinned to a tagged upstream release, and MUST be linked statically into the
  extension module on every platform rather than loaded from the system. Extension modules MUST NOT link dynamically against anything
  other than the platform's C runtime and system libraries, so that wheels are self-contained and functionality does not vary between
  builds. Vendoring a new library counts as adding a new dependency.
- A vendored library that only one distribution can reasonably use belongs under the `vendor/` directory of that distribution. General
  purpose libraries, such as compression libraries, MUST instead be vendored under `native/vendor/` and built through
  `native/cmake/FritNativeDependencies.cmake`, so that every `frit.native` distribution uses the same copy and build configuration.
  The only exceptions are the copies of zlib and zstd under `packages/frit-native-zip/vendor/`, which MUST remain pinned to the
  releases required by the TorrentZip and RVZSTD formats, and MUST NOT be used by any other distribution. Only the deflate code of that
  zlib, built through `native/cmake/zlib-1.1.3/`, MAY be linked.
- Extension modules MUST be added with `frit_native_add_module()` from `native/cmake/FritNativeModule.cmake`, which applies the build
  requirements below to all of them.
- Code in `frit.core` that uses a `frit.native` package as an accelerator MUST produce the same results and errors whether or not the
  package is installed, and its tests MUST run against both cases.
- Each `frit.native` distribution MUST reach the shared build support through a `native` symbolic link to `native/` in its project
  directory, so that the shared files are part of its source distribution, and its build MUST also work when that link is not usable.
- Vendored sources MUST NOT be modified in place, and MUST be excluded from this project's linters. When a vendored library has no usable
  build system for CMake, one MUST be added under `native/cmake/` instead. Submodules MUST be initialized
  (`git submodule update --init --recursive`) before the development environment is created.
- Extension modules MUST be built against CPython's Limited API for the minimum supported Python version and tagged as `abi3`, so that one
  wheel per platform serves every supported version. They MUST NOT use any C API outside of it, and their file name MUST use a suffix that
  every supported version recognizes for the stable ABI.
- Each `frit.native` distribution MUST carry a `[tool.cibuildwheel]` configuration that builds and tests its wheels. The `test-sources` in
  it MUST be exactly the test directory of the package and the files listed in the docstring of its `conftest.py`.
- Formats should be sorted into modules by manufacturer and platform, such as `frit.core.formats.nintendo.nes` or `frit.core.formats.sony.psx`. A
  new format manufacturer MUST get a new label in the labeling configuration.
- Documentation for developer-facing APIs is located in docstrings and comments in the Python code.

## Licensing

- The repository MUST comply with version 3.3 of the [REUSE Specification](https://reuse.software/spec-3.3/): every tracked file other than empty
  files and the license texts MUST have both copyright and licensing information.
- Files that support comments MUST carry a comment header at the top, after any shebang line: `Copyright (c) <years> <copyright holder>` followed by
  an `SPDX-License-Identifier:` tag with a valid SPDX license expression. Files that cannot (binary, JSON, Markdown, and generated files such as
  `uv.lock`) MUST instead be covered by an annotation in the root `REUSE.toml`; annotations sharing copyright holder, years, and license SHOULD be
  grouped.
- Every license in use MUST have its text at `LICENSES/<SPDX identifier>.txt`, and unused license texts MUST be removed. SPDX-listed license texts
  SHOULD be added with `uv run reuse download --all` and MUST NOT be modified.
- New files authored for this project MUST use the following licenses unless the user explicitly specifies otherwise:
  - `GPL-3.0-or-later` for code, including the code of the test suite.
  - `CC-BY-SA-4.0` for documentation, including this file.
  - `CC0-1.0` for configuration files, lockfiles, empty files, and self-generated test fixtures.
- The license of an existing file MUST NOT be changed without explicit approval from the user.
- Third-party files MUST record the copyright holders and license given by their original source, and MUST NOT be added if that license cannot be
  expressed as an SPDX expression of SPDX-listed licenses. If a file's copyright holder or license is unclear, the user MUST be asked about that
  specific file; this information MUST NOT be guessed.
- `LICENSE.md` at the repository root, and the symbolic links to it from each distribution, MUST contain the text of the license used for the code.
  A `frit.native` distribution with a different license MUST instead carry its own `LICENSE.md` with the text of that license. It MUST also
  list the license files of every library linked into its extension modules in `license-files`, and its `license` expression MUST cover the
  licenses under which those libraries are used.
- A `frit.native` package that binds a vendored third-party library MUST use the main license of that library for its own code, so that
  `frit-native-archive` is `BSD-2-Clause`. Its tests remain under the license for the test suite.

## Coding Style

- Copyright notices at the top of code files, and in `REUSE.toml` annotations for the files they cover, MUST be updated whenever those files are
  modified. Existing start years MUST be preserved, and the ending year MUST include the year of the modification. Historical corrections MUST use
  Git history, following renames, to determine the years in which each file was modified.
- Lines in all textual file types MUST NOT exceed 150 characters including the newline (assume a single line feed unless the file format explicitly
  requires another line ending), except:
  - character sequences that cannot be broken across multiple lines;
  - Markdown table rows;
  - license texts under `LICENSES/` and programmatically generated text files, including `uv.lock`.
- Inline documentation MUST accurately describe, and supplementary documentation MUST be kept in sync with, the current implementation of the code.
- Hexadecimal literals SHOULD be used when hard-coding integer offsets within binary data, except for zero. Zero offsets MAY be written
  as `0`.
- All code not covered by a more specific subsection below SHOULD follow standard formatting and style rules for that language except where
  overridden by the above rules.

### Native Code

- Cython is the only language currently in use for native extensions. Introducing handwritten C, C++, or Rust sources requires adding
  style and linting rules for that language to this document in the same change.
- The Python Code rules below apply to Cython code wherever the construct exists in Cython, with these exceptions:
  - type hints are replaced by C type declarations in `cdef` signatures and are OPTIONAL elsewhere; the complete public interface MUST instead
    be typed in a `.pyi` stub next to the module, alongside a `py.typed` marker, and the stub MUST be kept in sync with the implementation;
  - `__lazy_modules__`, `Final`, and `__slots__` do not apply to `.pyx` and `.pxd` files; `cdef class` types MUST NOT allow instance
    dictionaries;
  - compile-time constants MUST be all-caps, with a leading underscore when nonpublic.
- Extension modules MUST be private (`_name.pyx`) and re-exported from the `__init__.py` of their package, which is ordinary Python code.
- The GIL MUST be released around calls into native libraries that can block or run for long, and any callback such a call makes into
  Python MUST reacquire it, MUST NOT let an exception escape into native code, and MUST preserve the exception so that it is raised to the
  caller once the native call returns.
- Native resources MUST be released deterministically through `close()` and context manager support, with `__dealloc__` only as a fallback
  that MUST NOT call into Python.
- Misuse from Python, including concurrent or reentrant use of an object and use after it is closed, MUST raise an exception and MUST NOT
  be able to corrupt memory. Modules that rely on the GIL for this MUST NOT be declared compatible with free-threaded builds.
- Errors reported by a native library MUST be raised as a dedicated exception type deriving from the closest built-in exception.
- Only functionality that the linked build actually provides MUST be exposed; features that a native library would implement by running
  external programs MUST NOT be exposed.
- Extensions MUST build without warnings from Cython or, for the generated module, from the C compiler at `-Wall` (`/W3` for MSVC), which
  the `FRIT_NATIVE_WERROR` CMake option enforces. Warnings in vendored code are exempt.
- CMake files MUST be formatted with gersemi using the configuration in `.gersemirc`.
- Coverage is not measured for compiled code. Every branch of a native extension that can be reached through its public interface SHOULD
  still be exercised by tests, and those tests MUST go through the public interface of the package.

### Python Code

- All Python code MUST utilize a PEP 8 compliant coding style except where otherwise specified in this document.
- Imports MUST be sorted consistently with the isort configuration in `pyproject.toml`; `uv run isort .` from the repository root does this.
- Strings MUST use single quotes unless double quotes avoid the need to escape characters. Double-quoted literals MAY be used inside f-string
  expressions when required by the configured quote linter’s delimiter or escape-avoidance rules.
- Digit grouping with `_` in integer and float literals is OPTIONAL. When used:
  - groups MUST be 3 digits for decimal and octal, 4 for hexadecimal, and 8 for binary;
  - integral groups MUST be counted from the right and fractional groups from the left; the leading integral group and trailing fractional group MAY
    contain fewer digits;
  - floats MAY group their integral and fractional parts independently, and exponents are exempt;
  - `_` MUST NOT be used between a base prefix and the digits.
- Inline ternary if/else assignments SHOULD be utilized for conditional assignments where the possible assigned values consist of single
  variables or literals and the condition consists of a single variable, a single function invocation with no more than two arguments, or a single
  expression using a single comparison operator unless doing so would violate the max line length limit.
- When filtering or bulk-modifying all values of a sequence or set, or all keys or values of a mapping, where in-place mutation is not required, a
  list, set, or dictionary comprehension respectively SHOULD be used instead of an explicit loop, unless it would have to span more than one line
  under the other formatting rules. For sequences, `map()` and `filter()` with a lambda SHOULD be used instead when the lambda fits on a single line
  within the other constraints and the result is not directly returned from the enclosing function.
- Type hints MUST be provided for all function parameters and function return types, including the `self` and `cls` parameters that are
  normally inferred for instance and class methods.
- Definitions of variables at the module level other than type declarations which are not expected to be rebound at runtime MUST be flagged
  with a `Final` annotation, and MUST have a name in all-caps.
- Module-level type declarations, including type aliases and type variables, MUST instead follow PEP8 class naming conventions
  (`CapWords`, with a leading underscore permitted for nonpublic declarations).
- Python-defined special names, such as `__all__` and `__version__`, MUST retain their prescribed spelling. Immutable module-level
  definitions using these names MUST still use `Final` where applicable.
- Sequences that are not mutated at runtime SHOULD be tuples unless some other sequence type is specifically required. Temporary list results from
  APIs such as `sorted()` MAY remain lists when converting them would add an otherwise unnecessary copy.
- Mappings that are not mutated at runtime SHOULD be frozendict.frozendict instances unless some other mapping type is specifically required.
- Type hints other than `Final` MUST NOT be provided for variables unless they are required to ensure correct analysis by type checkers.
- `Any` in type hints SHOULD be avoided, even if it means using `cast()`. It MAY be used:
  - when the only valid alternative annotation would be `object`;
  - for forwarded metadata keyword arguments whose accepted types vary by subclass, when precise typing would require redesigning the metadata
    interface; the boundary and reason MUST be documented;
  - in variadic plugin interfaces where concrete subclass signatures require gradual typing to remain valid overrides; other parameters and return
    values MUST retain precise annotations;
  - for callback parameter types in arity-checking type guards, when inspection establishes parameter count but not parameter domains; callback
    return types SHOULD remain generic or concrete.
- Imports from a module MUST be under an `if TYPE_CHECKING:` guard when all of them are used only for type checking, and MUST all remain outside it
  in that file if any is used at runtime. The import of `TYPE_CHECKING` itself counts as a runtime import.
- Runtime imports at module scope MUST be flagged as lazy using `__lazy_modules__`, except imports required to register formats,
  containers, or patches. Registration imports MUST remain eager, including imports that transitively populate those registries.
  `__lazy_modules__` MUST be a tuple of fully qualified module names, resolving relative imports and using the source module for
  `from` imports. Future imports and imports inside functions, class bodies, or `try`/`except`/`finally` blocks are exempt because
  Python does not support lazy imports in those contexts. Imports guarded by `if TYPE_CHECKING:` MUST NOT be listed solely for typing.
- Classes MUST use `__slots__` unless doing so would prevent the code from working correctly. `__dict__` MAY be included in `__slots__` when
  required by cached properties or another demonstrated runtime requirement; the reason MUST be documented.
- Dataclasses SHOULD use `slots=True` to meet the `__slots__` rule, `kw_only=True`, and `frozen=True` unless there is a specific need for
  mutability. Dataclass protocols MAY omit `frozen=True` when freezing would prevent recognizing supported mutable dataclasses; tests MUST cover
  both mutable and frozen implementations.
- New and modified code SHOULD have 100% branch coverage in tests, ignoring cases excluded by the `tool.coverage` configuration in `pyproject.toml`.
  Behavior-preserving mechanical edits MAY retain preexisting uncovered branches; the affected scope, justification, and measured coverage MUST be
  documented in the commit description.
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
- Tests SHOULD be grouped into modules by the module they test, named `test_<name>.py` after the file containing that module, and the directory
  structure under `tests/` SHOULD mirror that of the `frit` namespace package.
- All binary test data files that are larger than or equal to 512 KiB in size uncompressed MUST be compressed using `zstd --ultra --long -22`.
  Smaller binary test data SHOULD be similarly compressed unless the compressed file is larger than the original uncompressed file or the original
  uncompressed file is less than 16 KiB in size. If the data is already compressed, it should be decompressed or recompressed as required to comply
  with this requirement. This requirement does not apply to container files such as ZIP or TAR archives.
- Binary files MUST be marked for Git LFS storage in `.gitattributes` prior to being staged or committed. Matching for this purpose in
  `.gitattributes` SHOULD be performed by file extension if possible, and by full file path within the repository if not.
- `frit.core.file.tempfile.SpooledCompressedTempFile()` SHOULD be used for temporary storage in a file-like object, and
  `frit.core.util.copy_file_data()` SHOULD be used to copy data between file-like objects.
- The tests of every `frit.native` package MUST be runnable in isolation, in an environment where that package, pytest, and their dependencies
  are the only distributions installed, so that built wheels can be tested on platforms where the other `frit` packages are not available.
  Specifically:
  - they MUST NOT import any other `frit` package, and MUST NOT use fixtures, helpers, plugins, or pytest configuration defined outside of
    `tests/native/<package>/`; marks they use MUST be registered by the `conftest.py` in that directory;
  - files they need from outside of that directory MUST be located relative to the repository root and MUST be listed in the docstring of
    that `conftest.py`, so that copying the directory and the listed files to the same relative paths elsewhere is enough to run the tests;
  - they MUST pass when run that way with plain `pytest`, and this MUST be verified whenever they or the listed files change.
- Test modules SHOULD NOT import other test modules. Shared helpers should be defined either using conftest.py, or in a dedicated file for shared helper code.

## Handling dependencies and version compatibility

- The minimum required Python version MUST NOT be altered without direct instructions from the user allowing it.
- New runtime or tooling dependencies MUST only be added with confirmation from the user, except Python standard library modules and backports of
  them, which MAY be added without it. Backports SHOULD be used when possible to keep the minimum required Python version supported, and MUST be
  used conditionally on the running Python version so that the standard library module is used when available.
- Existing dependencies SHOULD only be upgraded when the user explicitly requests it, or when the requested work requires a newer version of
  the existing dependency.
- Transitive dependencies SHOULD be ignored for these constraints.

## Testing

- From the repository root in a configured development environment, all of the following MUST pass before each commit and before handing back
  uncommitted work whenever code, configuration, or included data has changed:
  - `uv run pytest` (skipped tests MUST NOT be treated as failures)
  - `uv run mypy`
  - `uv run flake8`
  - `uv run bandit -r .`
  - `uv run yamllint .`
  - `uv run reuse lint`
- Whenever native code or its build configuration has changed, all of the following MUST also pass:
  - `uv run cython-lint packages`
  - `git ls-files -z '*CMakeLists.txt' '*.cmake' | xargs -0 uv run gersemi --check`
  - `uv build --package <distribution> -C cmake.define.FRIT_NATIVE_WERROR=ON` for each changed `frit.native` distribution; the output
    directory MAY be redirected with `-o`, and the built artifacts MUST NOT be committed.
