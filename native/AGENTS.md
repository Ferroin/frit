# AGENTS.md: native code

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

They apply to `native/` and every `frit.native` distribution under `packages/frit-native-*/`, whose `AGENTS.md` files
are symbolic links to `native/AGENTS.md`.

## Building and Vendoring

- Distributions for `frit.native` packages MUST use scikit-build-core for Cython builds and Maturin for
  PyO3 builds. They MUST be installed in the development environment as built wheels. uv rebuilds them when
  the files listed under
  `tool.uv.cache-keys` in their `pyproject.toml` change; that list MUST cover every file that affects the build.
- Third-party C and C++ libraries MUST be vendored as git submodules pinned to tagged upstream releases.
  Third-party Rust crates MUST be pinned in `Cargo.lock`, which MUST be included in source distributions and
  enforced in Cargo builds. Third-party libraries MUST be linked statically into the extension on every platform.
  Extension modules MUST NOT
  link dynamically against anything other than the platform's C runtime and system libraries, so that wheels are
  self-contained and functionality does not vary between builds. Vendoring a new library counts as adding a new
  dependency.
- A vendored library that only one distribution can reasonably use belongs under the `vendor/` directory of that
  distribution. General purpose libraries, such as compression libraries, MUST instead be vendored under
  `native/vendor/` and built through a shared CMake module under `native/cmake/`, so that every `frit.native`
  distribution uses the same copy and build configuration. The only exceptions are the copies of zlib and zstd under
  `packages/frit-native-zip/vendor/`, which MUST remain pinned to the releases required by the TorrentZip and RVZSTD
  formats, and MUST NOT be used by any other distribution. Only the deflate code of that zlib, built through
  `native/cmake/zlib-1.1.3/`, MAY be linked.
- Cython extension modules MUST be added with `frit_native_add_module()` from `native/cmake/FritNativeModule.cmake`, which
  applies the build requirements below to all of them.
- Each Cython distribution MUST reach the shared build support through a `native` symbolic link to `native/` in
  its project directory, so that the shared files are part of its source distribution, and its build MUST also work when
  that link is not usable.
- Vendored sources MUST NOT be modified in place, and MUST be excluded from this project's linters. When a vendored
  library has no usable build system for CMake, one MUST be added under `native/cmake/` instead.
- Rust extension modules MUST be built against CPython's Limited API for the minimum supported Python version and
  tagged as both `abi3` and `abi3t`, so that one wheel per platform serves every supported version, with and without
  the GIL. They MUST NOT use any C API outside of it, and their file name MUST use a suffix that every supported version
  recognizes for the stable ABI.
- Cython extension modules MUST be built against CPython's Limited API for the minimum supported Python version and
  tagged as `abi3`, with `wheel.py-api` in the `[tool.scikit-build]` configuration of their distribution, so that one
  wheel per platform serves every supported version with the GIL. They MUST NOT use any C API outside of it. For as
  long as the Cython release the project uses cannot build Limited API extensions for free-threaded builds (`abi3t`),
  no wheels are built for free-threaded builds, and builds from source with a free-threaded interpreter MUST produce
  version-specific extensions that still support free-threaded Python.
- When the project is updated to a Cython release that can build `abi3t` extensions, Cython extension modules MUST be
  moved in the same change to Limited API builds tagged as both `abi3` and `abi3t`, under the same rules as Rust
  extension modules, and the rule above MUST be removed.
- Each `frit.native` distribution MUST carry a `[tool.cibuildwheel]` configuration that builds and tests its wheels. The
  `test-sources` in it MUST be exactly the test directory of the package and the files listed in the docstring of its
  `conftest.py`.

## Licensing

- A `frit.native` distribution with a license different from the one used for the code MUST carry its own `LICENSE.md`
  with the text of that license instead of a symbolic link to the root `LICENSE.md`. It MUST also list the license files
  of every library linked into its extension modules in `license-files`, and its `license` expression MUST cover the
  licenses under which those libraries are used.
- A `frit.native` package that binds a vendored third-party library MUST use the main license of that library for its
  own code, so that `frit-native-lhasa` is `ISC`. Its tests remain under the license for the test suite.
- Helper code that is shared between `frit.native` distributions and compiled or linked into their extension modules,
  such as the headers under `native/include/`, MUST use the `MITNFA` license unless
  that would make it incompatible with the license of a distribution that uses it, in which case the user MUST be
  asked which license to use. Its license text, with its copyright notice, is `native/include/LICENSE.md`, which every
  distribution using such code MUST list in its `license-files`, and its `license` expression MUST include `MITNFA`.

## Native Code

- Rust extensions MUST follow rustfmt and standard Rust naming conventions. They MUST pass `cargo fmt --check`
  and `cargo clippy --locked -- -D warnings`. Hooks MUST run both checks for Rust source or build changes.
- Rust extension APIs MUST have a typed `.pyi` stub and a `py.typed` marker alongside the extension.
  Rust bindings MUST use PyO3's Limited API feature matching the minimum supported CPython version.
- The Python Code rules below apply to Cython code wherever the construct exists in Cython, with these exceptions:
  - type hints are replaced by C type declarations in `cdef` signatures and are OPTIONAL elsewhere; the complete public
    interface MUST instead be typed in a `.pyi` stub next to the module, alongside a `py.typed` marker, and the stub
    MUST be kept in sync with the implementation;
  - explicit lazy imports, `Final`, and `__slots__` do not apply to `.pyx` and `.pxd` files; `cdef class` types MUST NOT
    allow instance dictionaries;
  - compile-time constants MUST be all-caps, with a leading underscore when nonpublic.
- Extension modules MUST have private import names. Their public API MUST be re-exported from the ordinary
  Python `__init__.py` of their package.
- The GIL MUST be released around calls into native libraries that can block or run for long, and any callback such a
  call makes into Python MUST reacquire it, MUST NOT let an exception escape into native code, and MUST preserve the
  exception so that it is raised to the caller once the native call returns.
- Native resources MUST be released deterministically through `close()` and context manager support, with finalization
  as a fallback. A Cython `__dealloc__` method MUST NOT call into Python.
- Misuse from Python, including concurrent or reentrant use of an object and use after it is closed, MUST raise an
  exception and MUST NOT be able to corrupt memory, including when the GIL is disabled. Every extension MUST
  support free-threaded Python and MUST declare that support so importing it leaves the GIL disabled.
- Errors reported by a native library MUST be raised as a dedicated exception type deriving from the closest built-in
  exception.
- Every custom exception defined in a `frit.native` package MUST round-trip through `pickle.loads(pickle.dumps(exc))`, so
  that it can cross process boundaries, and the tests of the package MUST verify this. Exceptions defined with PyO3's
  `create_exception!` MUST therefore be given the full dotted name of their extension module, such as
  `frit.native.chd._chd`.
- Only functionality that the linked build actually provides MUST be exposed; features that a native library would
  implement by running external programs MUST NOT be exposed.
- Extensions MUST build without warnings from Cython or, for the generated module, from the C compiler at `-Wall` (`/W3`
  for MSVC), which the `FRIT_NATIVE_WERROR` CMake option enforces. Warnings in vendored code are exempt.
- CMake files under `native/` and `packages/frit-native-*/` MUST be formatted with gersemi using the configuration in
  `.gersemirc`.
- The C globals of an extension module and of the libraries linked into it are shared by every interpreter of the
  process. Global state that a linked library initializes lazily on first use without synchronization MUST be
  initialized through `frit_native_call_once()` from `native/include/frit_native_once.h` while the module is executed
  and before anything else can use the library.
- Cython modules MUST NOT call builtins by name, or use any other construct for which Cython keeps Python objects in C
  globals. Builtins MUST instead be reached through a module, such as `io.open`, or replaced with a
  C expression, such as `<size_t><void *>obj` in place of `id(obj)`. `frit_native_add_module()` enforces this by
  failing the build when the generated C source declares a Python object at file scope with static storage, through
  `native/cmake/FritNativeCheckGenerated.cmake`; that check MUST NOT be weakened to let such a declaration through.
- The tests of every `frit.native` distribution MUST pass under ThreadSanitizer, as run by
  `.github/scripts/native-tsan.py`, which the `native-tsan` job of the review workflow runs for each of them. It
  SHOULD also be run on Linux before work on native code is handed back, with `uv run --no-group pex-bootstrap --locked
  .github/scripts/native-tsan.py [<package>...]`, and its output MUST be reported if it is not run or fails.
- Entries in `native/tsan.supp` MUST only cover races outside of the code of this repository that cannot be fixed here,
  or reports caused by the parts of the process that are not instrumented, and each MUST explain why it is safe. New
  entries MUST NOT be added without confirmation from the user.
- Coverage is not measured for compiled code. Every branch of a native extension that can be reached through its public
  interface SHOULD still be exercised by tests, which `tests/native/AGENTS.md` governs.

## Handwritten C

- Handwritten C MUST only be used for what Cython cannot express, such as synchronization shared by every interpreter of
  the process, or code that is shared between extension modules or compiled for specific processor features. It MUST
  NOT use the Python C API; everything that touches Python objects belongs in the Cython module.
- Handwritten C sources of an extension module MUST be placed next to its `.pyx` file, named after the module with a
  suffix for their purpose, such as `_chd_prepare.c`, and MUST be listed in the `SOURCES` of its
  `frit_native_add_module()` call. Headers shared by several distributions MUST be placed under `native/include/`,
  except those of a library of handwritten C shared by several distributions, which MUST be placed with its sources in
  a directory of its own under `native/` and built as a static library by a CMake module under `native/cmake/` with the
  options in `FRIT_NATIVE_HANDWRITTEN_OPTIONS`.
- Every function or variable that is not declared in a header for use by another file MUST be `static`. Functions with
  external linkage MUST be named `frit_native_<package>_<name>`, and MUST be declared in a header next to the source
  with the same name, which the source includes first. Functions in shared headers MUST be `static inline`, and their
  names MUST start with `frit_native_`. The rule for shared headers does not apply to the headers of a shared library,
  which declare its functions with external linkage and whose name takes the place of `<package>`.
- Headers MUST use include guards named `FRIT_NATIVE_<NAME>_H`, where `<NAME>` is the file name of the header in
  all-caps without its extension, leading underscore, or `frit_native_` prefix, such as `FRIT_NATIVE_CHD_PREPARE_H` for
  `_chd_prepare.h` and `FRIT_NATIVE_ONCE_H` for `frit_native_once.h`. They MUST NOT rely on being included after any
  other header.
- Sources MUST be C11 without compiler extensions. Platform-specific code MUST be selected with preprocessor
  conditionals on macros predefined by the compiler, and every supported platform MUST be handled.
- Identifiers MUST be `snake_case`, and macros and enumeration constants MUST be all-caps with a `FRIT_NATIVE_`
  prefix, except macros that configure system headers, such as `WIN32_LEAN_AND_MEAN`.
- Each file MUST start with a block comment holding its copyright and license header, and each function or variable
  declared in a header MUST be documented with a block comment preceding it. Comments MUST use the block comment
  syntax.
- Code MUST be indented with 4 spaces, without tabs, and lines MUST NOT exceed 149 characters. The opening brace of a
  function MUST be on a line of its own, other opening braces MUST end the line of their statement, and the bodies of
  `if`, `else`, `for`, `while`, and `do` MUST always be enclosed in braces. Preprocessor directives nested in
  conditionals MUST be indented by 2 spaces per level after the `#`.
- Results of calls that are deliberately ignored MUST be cast to `void`, with a comment stating why ignoring them is
  safe.
- `frit_native_add_module()` compiles handwritten sources with `-Wall -Wextra -Wpedantic -Wconversion
  -Wsign-conversion -Wshadow -Wstrict-prototypes -Wmissing-prototypes -Wundef -Wcast-qual -Wwrite-strings` on GCC and
  Clang and `/W4` on MSVC, and they MUST build without warnings under them, which the `FRIT_NATIVE_WERROR` CMake option
  enforces. These warning sets MUST NOT be reduced, and warnings MUST NOT be disabled within the sources.

## Handwritten C++

- C++ bridge sources MUST use C++17 or later without compiler extensions. Only their C interfaces may be called from Cython.
- Sources MUST follow the formatting and naming conventions for handwritten C where they apply, except identifiers in vendored
  interfaces retain their upstream spelling. Internal declarations MUST use an unnamed namespace.
- Use RAII to manage resources and translate C++ exceptions before they cross a C callback or exported bridge boundary.
- C++ bridges MUST compile with `-Wall -Wextra -Wpedantic` on GCC and Clang and `/W4` on MSVC.
  The native wheel build with `FRIT_NATIVE_WERROR` enabled checks these requirements.

## Testing

- Native code or its build configuration has changed if any file other than a Markdown file has changed under `native/`
  or `packages/frit-native-*/`, including Python code, `pyproject.toml` files, and Git submodule revisions. The root
  `AGENTS.md` defines when a file has changed and which changes to a check's configuration also require it.
- Whenever native code or its build configuration has changed, all of the following required checks MUST also pass,
  under the same rules as the required checks in the root `AGENTS.md`:
  - `uv run --no-group pex-bootstrap --locked cython-lint packages`
  - `git ls-files -z '*CMakeLists.txt' '*.cmake' | xargs -0 uv run --no-group pex-bootstrap --locked gersemi --check`
  - `uv build --package <distribution>` for each affected `frit.native` distribution, with
    `-C cmake.define.FRIT_NATIVE_WERROR=ON` for CMake-based distributions. The output directory MAY be
    redirected with `-o`. Built artifacts MUST NOT be committed.
  - `cargo fmt --check` and `cargo clippy --locked -- -D warnings` for each affected Rust-based distribution. The
    `cargo clippy` check MUST be run both with the newest Rust toolchain available on the development system and with
    the minimum supported Rust version, `rust-msrv` in `.github/ci.yml`, as Clippy releases differ in what they report:
    - If a local toolchain for the minimum supported Rust version is not available but an OCI-compatible container
      runtime is, the check with that version MUST be run in the official `rust` image tagged with that version, such as
      `docker run --rm -v "$PWD":/src -w /src -e PYO3_NO_PYTHON=1 -e PYO3_BUILD_EXTENSION_MODULE=1
      docker.io/library/rust:<version> sh -c
      'rustup component add clippy && cargo clippy --manifest-path <manifest> --locked -- -D warnings'`. The image
      lacks the minimum supported CPython version, so PyO3 MUST be configured without an interpreter as shown.
    - If neither is available, the check with the minimum supported Rust version MAY be skipped, but the user MUST be
      told that it was skipped when the work is handed back.
- A `frit.native` distribution is affected by changes to files under its own `packages/frit-native-*/` directory and by
  changes to the files under `native/` that its build uses. Files under `native/` are used as follows, and a changed
  file under `native/` whose users are not listed here or are otherwise unclear affects every `frit.native`
  distribution:
  - `native/cmake/FritNativeModule.cmake` and `native/cmake/FritNativeCheckGenerated.cmake`, which it runs: every
    Cython-based distribution;
  - `native/tsan.supp`: none, as it is only used by `.github/scripts/native-tsan.py`;
  - `native/include/`: none currently;
  - `native/cmake/FritNativeSevenZip.cmake`: `frit-native-7z`;
  - `native/cmake/FritNativeLhasa.cmake`: `frit-native-lhasa`;
  - `native/cmake/zlib-1.1.3/`: `frit-native-zip`.
- The users listed above MUST be kept in sync with the CMake files of each distribution and with the file filters of
  the build hooks in `.pre-commit-config.yaml`.
