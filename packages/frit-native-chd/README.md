# frit-native-chd: Native libchdr bindings for FRIT

`frit-native-chd` provides the `frit.native.chd` Python package, a Cython extension that gives FRIT (Ferroin’s ROM
Indexing Tool) fast decompression of MAME CHD (Compressed Hunks of Data) files through
[libchdr](https://github.com/rtissera/libchdr).

It is an optional accelerator for [`frit-core`](https://pypi.org/project/frit-core/), installed through the
`frit-core[libchdr]` extra. The API is tailored to FRIT and is not a general purpose libchdr binding.

Besides decompressing single hunks, it decompresses batches of hunks on several threads at once, each with a libchdr
handle of its own, and provides native versions of the parts of reading CHDs that FRIT otherwise does in Python:
decoding the compressed hunk maps of version 5 CHDs, computing the CRC-16 of hunks, and extracting sector data from
CD frames.

It requires Python 3.15 or newer.

## Building

libchdr, zlib, and zstd are built from copies vendored as git submodules and linked statically into the extension
module, together with the LZMA SDK and dr_flac sources that libchdr bundles, so copies provided by the system are
never used. Building from a git checkout requires the submodules to be initialized:

```sh
git submodule update --init --recursive
```

The build additionally requires a C compiler and CMake 3.26 or newer, and nothing else from the system.

The extension is built against the stable ABI of CPython 3.15, so a single wheel per platform works with every
supported Python version. Release wheels are built and tested with [cibuildwheel](https://cibuildwheel.pypa.io/),
which has to be run from the root of the repository:

```sh
cibuildwheel packages/frit-native-chd
```

## Licensing

The bindings are distributed under the same 3-clause BSD license as libchdr itself. The libraries linked into the
extension are covered by their own terms, which are included in built distributions.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.
