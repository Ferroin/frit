# AGENTS.md: native code

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

They apply to `native/` and every `frit.native` distribution under `packages/frit-native-*/`, whose `AGENTS.md` files
are symbolic links to `native/AGENTS.md`.

## Building and Vendoring

- Distributions for `frit.native` packages are built with scikit-build-core and installed into the development
  environment as built wheels, not as editable installs. uv rebuilds them when the files listed under
  `tool.uv.cache-keys` in their `pyproject.toml` change; that list MUST cover every file that affects the build.
- Third-party native code MUST be vendored as a git submodule pinned to a tagged upstream release, and MUST be linked
  statically into the extension module on every platform rather than loaded from the system. Extension modules MUST NOT
  link dynamically against anything other than the platform's C runtime and system libraries, so that wheels are
  self-contained and functionality does not vary between builds. Vendoring a new library counts as adding a new
  dependency.
- A vendored library that only one distribution can reasonably use belongs under the `vendor/` directory of that
  distribution. General purpose libraries, such as compression libraries, MUST instead be vendored under
  `native/vendor/` and built through `native/cmake/FritNativeDependencies.cmake`, so that every `frit.native`
  distribution uses the same copy and build configuration. The only exceptions are the copies of zlib and zstd under
  `packages/frit-native-zip/vendor/`, which MUST remain pinned to the releases required by the TorrentZip and RVZSTD
  formats, and MUST NOT be used by any other distribution. Only the deflate code of that zlib, built through
  `native/cmake/zlib-1.1.3/`, MAY be linked.
- Extension modules MUST be added with `frit_native_add_module()` from `native/cmake/FritNativeModule.cmake`, which
  applies the build requirements below to all of them.
- Each `frit.native` distribution MUST reach the shared build support through a `native` symbolic link to `native/` in
  its project directory, so that the shared files are part of its source distribution, and its build MUST also work when
  that link is not usable.
- Vendored sources MUST NOT be modified in place, and MUST be excluded from this project's linters. When a vendored
  library has no usable build system for CMake, one MUST be added under `native/cmake/` instead.
- Extension modules MUST be built against CPython's Limited API for the minimum supported Python version and tagged as
  `abi3`, so that one wheel per platform serves every supported version. They MUST NOT use any C API outside of it, and
  their file name MUST use a suffix that every supported version recognizes for the stable ABI.
- Each `frit.native` distribution MUST carry a `[tool.cibuildwheel]` configuration that builds and tests its wheels. The
  `test-sources` in it MUST be exactly the test directory of the package and the files listed in the docstring of its
  `conftest.py`.

## Licensing

- A `frit.native` distribution with a license different from the one used for the code MUST carry its own `LICENSE.md`
  with the text of that license instead of a symbolic link to the root `LICENSE.md`. It MUST also list the license files
  of every library linked into its extension modules in `license-files`, and its `license` expression MUST cover the
  licenses under which those libraries are used.
- A `frit.native` package that binds a vendored third-party library MUST use the main license of that library for its
  own code, so that `frit-native-archive` is `BSD-2-Clause`. Its tests remain under the license for the test suite.

## Native Code

- Cython is the only language currently in use for native extensions. Introducing handwritten C, C++, or Rust sources
  requires adding style and linting rules for that language to this document in the same change.
- The Python Code rules below apply to Cython code wherever the construct exists in Cython, with these exceptions:
  - type hints are replaced by C type declarations in `cdef` signatures and are OPTIONAL elsewhere; the complete public
    interface MUST instead be typed in a `.pyi` stub next to the module, alongside a `py.typed` marker, and the stub
    MUST be kept in sync with the implementation;
  - explicit lazy imports, `Final`, and `__slots__` do not apply to `.pyx` and `.pxd` files; `cdef class` types MUST NOT
    allow instance dictionaries;
  - compile-time constants MUST be all-caps, with a leading underscore when nonpublic.
- Extension modules MUST be private (`_name.pyx`) and re-exported from the `__init__.py` of their package, which is
  ordinary Python code.
- The GIL MUST be released around calls into native libraries that can block or run for long, and any callback such a
  call makes into Python MUST reacquire it, MUST NOT let an exception escape into native code, and MUST preserve the
  exception so that it is raised to the caller once the native call returns.
- Native resources MUST be released deterministically through `close()` and context manager support, with `__dealloc__`
  only as a fallback that MUST NOT call into Python.
- Misuse from Python, including concurrent or reentrant use of an object and use after it is closed, MUST raise an
  exception and MUST NOT be able to corrupt memory. Modules that rely on the GIL for this MUST NOT be declared
  compatible with free-threaded builds.
- Errors reported by a native library MUST be raised as a dedicated exception type deriving from the closest built-in
  exception.
- Only functionality that the linked build actually provides MUST be exposed; features that a native library would
  implement by running external programs MUST NOT be exposed.
- Extensions MUST build without warnings from Cython or, for the generated module, from the C compiler at `-Wall` (`/W3`
  for MSVC), which the `FRIT_NATIVE_WERROR` CMake option enforces. Warnings in vendored code are exempt.
- CMake files under `native/` and `packages/frit-native-*/` MUST be formatted with gersemi using the configuration in
  `.gersemirc`.
- Coverage is not measured for compiled code. Every branch of a native extension that can be reached through its public
  interface SHOULD still be exercised by tests, and those tests MUST go through the public interface of the package.

## Testing

- Native code or its build configuration has changed if any file other than a Markdown file has changed under `native/`
  or `packages/frit-native-*/`, including Python code, `pyproject.toml` files, and Git submodule revisions. The root
  `AGENTS.md` defines when a file has changed and which changes to a check's configuration also require it.
- Whenever native code or its build configuration has changed, all of the following required checks MUST also pass,
  under the same rules as the required checks in the root `AGENTS.md`:
  - `uv run --locked cython-lint packages`
  - `git ls-files -z '*CMakeLists.txt' '*.cmake' | xargs -0 uv run --locked gersemi --check`
  - `uv build --package <distribution> -C cmake.define.FRIT_NATIVE_WERROR=ON` for each affected `frit.native`
    distribution; the output directory MAY be redirected with `-o`, and the built artifacts MUST NOT be committed.
- A `frit.native` distribution is affected by changes to files under its own `packages/frit-native-*/` directory and by
  changes to the files under `native/` that its build uses. Files under `native/` are used as follows, and a changed
  file under `native/` whose users are not listed here or are otherwise unclear affects every `frit.native`
  distribution:
  - `native/cmake/FritNativeModule.cmake`: every distribution;
  - `native/cmake/FritNativeDependencies.cmake` and `native/cmake/FritNativeWolfCrypt.cmake`, which it includes:
    `frit-native-archive`, `frit-native-chd`, and `frit-native-dolphin`;
  - `native/vendor/zlib` and `native/vendor/zstd`: `frit-native-archive` and `frit-native-chd`;
  - `native/vendor/bzip2`, `native/vendor/xz`, and `native/cmake/bzip2/`: `frit-native-archive`;
  - `native/vendor/wolfssl`: `frit-native-dolphin`;
  - `native/cmake/zlib-1.1.3/`: `frit-native-zip`.
- The users listed above MUST be kept in sync with the CMake files of each distribution and with the file filters of
  the build hooks in `.pre-commit-config.yaml`.
