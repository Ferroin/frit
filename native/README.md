# Shared build support for `frit.native` packages

This directory holds shared build support for the Cython extensions under `packages/`. It is
not a package and is never installed.

| Path | Contents |
|------|----------|
| `cmake/FritNativeDependencies.cmake` | CMake module that builds the vendored libraries statically and exposes them to a package. The current Cython packages use the package-specific helpers below. |
| `cmake/FritNativeCheckGenerated.cmake` | CMake script that rejects generated modules keeping Python objects in C globals |
| `cmake/FritNativeModule.cmake` | CMake module that builds a Cython extension module against CPython's Limited API (`abi3`) when `wheel.py-api` is set, or for one Python version otherwise, as for free-threaded builds |
| `cmake/FritNativeSevenZip.cmake` | Builds the vendored 7-Zip engine for `frit-native-7z` |
| `cmake/FritNativeLhasa.cmake` | Builds the vendored Lhasa library for `frit-native-lhasa` |
| `cmake/bzip2/` | CMake build for bzip2, which does not ship one |
| `cmake/zlib-1.1.3/` | Builds the deflate code used by `frit-native-zip` |
| `tsan.supp` | ThreadSanitizer suppressions for `.github/scripts/native-tsan.py`, which runs the tests of each package under ThreadSanitizer |
| `include/LICENSE.md` | The MITNFA license of the helpers under `include/`, which every package linking them ships |
| `include/frit_native_once.h` | Process-wide one-time initialization for the handwritten C sources of extension modules |
| `vendor/` | Git submodules pinning the releases of the third-party libraries shared between packages |

A Cython package uses it through a `native` symbolic link to this directory in its own project directory, which keeps the
shared files inside the project so that they are included in its source distribution. For example, the Lhasa package uses:

```cmake
include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeLhasa.cmake")
frit_native_add_lhasa("${CMAKE_CURRENT_SOURCE_DIR}/vendor/lhasa")
frit_native_add_module(_lhasa PACKAGE frit.native.lhasa)
target_link_libraries(_lhasa PRIVATE frit_lhasa)
```

Libraries used by a single package are vendored under the `vendor/` directory of that package instead.
