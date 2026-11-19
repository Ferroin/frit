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
  - they MUST pass when run that way with plain `pytest`, and this MUST be verified whenever they or the listed files
    change.
