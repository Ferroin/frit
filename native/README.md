# Shared build support for `frit.native` packages

This directory holds what the `frit.native` distributions under `packages/` have in common at build time. It is
not a package and is never installed.

| Path | Contents |
|------|----------|
| `cmake/FritNativeCrypto.cmake` | CMake module that builds the library under `fritcrypto/` statically for a package |
| `cmake/FritNativeDependencies.cmake` | CMake module that builds the vendored libraries statically and exposes them to a package |
| `cmake/FritNativeCheckGenerated.cmake` | CMake script that rejects generated modules keeping Python objects in C globals |
| `cmake/FritNativeModule.cmake` | CMake module that builds a Cython extension module against the stable ABI |
| `cmake/bzip2/` | CMake build for bzip2, which does not ship one |
| `tsan.supp` | ThreadSanitizer suppressions for `.github/scripts/native-tsan.py`, which runs the tests of each package under ThreadSanitizer |
| `fritcrypto/` | SHA-1 and AES-128-CBC for the handwritten C of extension modules, with implementations for processor features that are selected at runtime |
| `include/LICENSE.md` | The MITNFA license of the helpers under `include/` and `fritcrypto/`, which every package linking them ships |
| `include/frit_native_once.h` | Process-wide one-time initialization for the handwritten C sources of extension modules |
| `vendor/` | Git submodules pinning the releases of the third-party libraries shared between packages |

A package uses it through a `native` symbolic link to this directory in its own project directory, which keeps the
shared files inside the project so that they are included in its source distribution:

```cmake
include("${CMAKE_CURRENT_SOURCE_DIR}/native/cmake/FritNativeDependencies.cmake")
include("${CMAKE_CURRENT_SOURCE_DIR}/native/cmake/FritNativeModule.cmake")
frit_native_require(zlib zstd)
frit_native_add_module(_module PACKAGE frit.native.example)
target_link_libraries(_module PRIVATE FritNative::zlib FritNative::zstd)
```

Libraries used by a single package are vendored under the `vendor/` directory of that package instead.
