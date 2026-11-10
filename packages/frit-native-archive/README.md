# frit-native-archive: Native libarchive bindings for FRIT

`frit-native-archive` provides the `frit.native.archive` Python package, a Cython extension that gives FRIT (Ferroin’s
ROM Inspection Tool) read-only access to archives through [libarchive](https://www.libarchive.org/).

It is an optional accelerator for [`frit-core`](https://pypi.org/project/frit-core/), installed through the
`frit-core[libarchive]` extra. The API is tailored to FRIT and is not a general purpose libarchive binding.

It requires Python 3.14 or newer.

## Building

libarchive is built from the copy vendored as a git submodule under `vendor/libarchive` and linked statically into
the extension module, so the system copy of libarchive is never used. Building from a git checkout requires the
submodule to be initialized:

```sh
git submodule update --init --recursive
```

The build additionally requires a C compiler, CMake, and the development files of zlib, bzip2, liblzma, and zstd,
which are linked dynamically.

## Licensing

The bindings are distributed under the same 2-clause BSD license as libarchive itself. The bundled libarchive
code is covered by the terms in its `COPYING` file, which is included in built distributions.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.
