# frit-native-archive: Native libarchive bindings for FRIT

`frit-native-archive` provides the `frit.native.archive` Python package, a Cython extension that gives FRIT (Ferroin’s
ROM Inspection Tool) read-only access to archives through [libarchive](https://www.libarchive.org/).

It is an optional accelerator for [`frit-core`](https://pypi.org/project/frit-core/), installed through the
`frit-core[libarchive]` extra. The API is tailored to FRIT and is not a general purpose libarchive binding.

It requires Python 3.14 or newer.

## Building

libarchive and the compression libraries it uses (zlib, bzip2, liblzma, and zstd) are built from copies vendored as
git submodules and linked statically into the extension module, so copies provided by the system are never used.
Building from a git checkout requires the submodules to be initialized:

```sh
git submodule update --init --recursive
```

The build additionally requires a C compiler and CMake 3.26 or newer, and nothing else from the system.

The extension is built against the stable ABI of CPython 3.14, so a single wheel per platform works with every
supported Python version. Release wheels are built and tested with [cibuildwheel](https://cibuildwheel.pypa.io/),
which has to be run from the root of the repository:

```sh
cibuildwheel packages/frit-native-archive
```

## Licensing

The bindings are distributed under the same 2-clause BSD license as libarchive itself. The libraries linked into
the extension are covered by their own terms, which are included in built distributions.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.
