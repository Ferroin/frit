# Shared build support for `frit.native` packages

This directory holds what the `frit.native` distributions under `packages/` have in common at build time. It is
not a package and is never installed.

| Path | Contents |
|------|----------|
| `cmake/FritNativeDependencies.cmake` | CMake module that builds the vendored libraries statically and exposes them to a package |
| `cmake/bzip2/` | CMake build for bzip2, which does not ship one |
| `vendor/` | Git submodules pinning the releases of the third-party libraries shared between packages |

A package uses it through a `native` symbolic link to this directory in its own project directory, which keeps the
shared files inside the project so that they are included in its source distribution:

```cmake
include("${CMAKE_CURRENT_SOURCE_DIR}/native/cmake/FritNativeDependencies.cmake")
frit_native_require(zlib zstd)
target_link_libraries(_module PRIVATE FritNative::zlib FritNative::zstd)
```

Libraries used by a single package are vendored under the `vendor/` directory of that package instead.
