# AGENTS.md: native tests

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

They also supplement `tests/AGENTS.md` and `native/AGENTS.md`; the latter governs the `[tool.cibuildwheel]`
`test-sources` that these tests are run from.

- The tests of every `frit.native` package MUST be runnable in isolation, in an environment where that package, pytest,
  and their dependencies are the only distributions installed, so that built wheels can be tested on platforms where the
  other `frit` packages are not available. Specifically:
  - they MUST NOT import any other `frit` package, and MUST NOT use fixtures, helpers, plugins, or pytest configuration
    defined outside of `tests/native/<package>/`; marks they use MUST be registered by the `conftest.py` in that
    directory;
  - files they need from outside of that directory MUST be located relative to the repository root and MUST be listed in
    the docstring of that `conftest.py`, so that copying the directory and the listed files to the same relative paths
    elsewhere is enough to run the tests;
  - they MUST pass when run that way with plain `pytest`, and this MUST be verified whenever any file in
    `tests/native/<package>/`, including its `conftest.py`, or any of the listed files changes.
- The tests of every `frit.native` package MUST exercise its extension modules through the public interface of the
  package.
- The tests of a package whose extension is declared compatible with subinterpreters that have a GIL of their own MUST
  include a test of its first import and first use in a new process, by two such subinterpreters at the same time, as
  `run_first_use()` does, as that is where lazily initialized global state is set up. The test MUST NOT use the
  extension in the main interpreter of that process, so that ThreadSanitizer can see races in that initialization.
- That verification is a required check under the rules of the root `AGENTS.md`, and MUST be performed from the
  repository root with the following procedure, where `<tmp>` is a new directory outside of the repository and `X.Y` is
  the Python version of the primary development environment:
  1. Build the wheel: `uv build --wheel --package frit-native-<package> -o <tmp>/dist`.
  2. Copy `tests/native/<package>/`, without any `__pycache__` directories, and the files listed in its `conftest.py`
     to the same relative paths under `<tmp>/src`. These are also the `test-sources` in the `[tool.cibuildwheel]`
     configuration of the distribution.
  3. Create an environment containing only the wheel, pytest, and their dependencies:
     `uv venv --python X.Y <tmp>/venv`, then `uv pip install --python <tmp>/venv <tmp>/dist/<wheel> pytest`.
  4. From `<tmp>/src`, run the `test-command` in the `[tool.cibuildwheel]` configuration of the distribution with the
     `pytest` of that environment, such as `<tmp>/venv/bin/pytest -W error tests/native/<package>`.
  5. Remove `<tmp>`.
