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
- The tests of every `frit.native` package MUST verify in a fresh process that importing the public package on a
  free-threaded build leaves the GIL disabled. The process MUST start with the GIL disabled by default so that it
  detects imports that enable the GIL.
- The tests of every `frit.native` package MUST exercise representative extension operations from multiple threads.
  When first use can initialize shared native state, the tests MUST synchronize at least two threads in a fresh
  process immediately before first use so ThreadSanitizer can detect races in that initialization.
- That verification is a required check under the rules of the root `AGENTS.md`, and MUST be performed from the
  repository root with the following procedure on both regular and free-threaded builds of the primary development
  Python version. Use `X.Y` for regular Python and `X.Yt` for free-threaded Python, replacing `<python>` below. Use
  a separate temporary directory `<tmp>` outside the repository for each build:
  1. Build the wheel: `uv build --wheel --python <python> --package frit-native-<package> -o <tmp>/dist`.
  2. Copy `tests/native/<package>/`, without any `__pycache__` directories, and the files listed in its `conftest.py`
     to the same relative paths under `<tmp>/src`. These are also the `test-sources` in the `[tool.cibuildwheel]`
     configuration of the distribution.
  3. Create an environment containing only the wheel, pytest, and their dependencies:
     `uv venv --python <python> <tmp>/venv`, then `uv pip install --python <tmp>/venv <tmp>/dist/<wheel> pytest`.
  4. From `<tmp>/src`, run the `test-command` in the `[tool.cibuildwheel]` configuration of the distribution with the
     `pytest` of that environment, such as `<tmp>/venv/bin/pytest -W error tests/native/<package>`.
  5. Remove `<tmp>`.
