# frit-native-zip: Native compressors for deterministic ZIP archives in FRIT

`frit-native-zip` provides the `frit.native.zip` Python package, a Cython extension with the streaming compressors
that FRIT (Ferroin’s ROM Indexing Tool) needs to write reproducible
[TorrentZip](https://igir.io/misc/torrentzip/) and [RVZSTD](https://wiki.romvault.com/doku.php?id=rvzstd) archives:
raw deflate streams compressed by [zlib](https://zlib.net/) 1.1.3, and frames compressed by
[zstd](https://github.com/facebook/zstd) 1.5.5 in its multithreaded mode.

It is an optional extension for [`frit-core`](https://pypi.org/project/frit-core/), installed through the
`frit-core[zip]` extra. The API is tailored to FRIT and is not a general purpose binding for either library.

It requires Python 3.15 or newer.

## Building

zlib and zstd are built from copies vendored as git submodules and linked statically into the extension module, so
copies provided by the system are never used. zlib is pinned to release 1.1.3, which the TorrentZip format requires,
and only its deflate code is built. zstd is pinned to release 1.5.5, which the RVZSTD format requires, and is built
with support for threads. Building from a git checkout requires the submodules to be initialized:

```sh
git submodule update --init --recursive
```

The build additionally requires a C compiler and CMake 3.26 or newer, and nothing else from the system.

One Limited API (`abi3`) wheel per platform serves CPython 3.15 and later. No wheels are built for free-threaded
builds, because Cython cannot yet build Limited API extensions for them; building from source with a free-threaded
interpreter produces an extension for that Python version only. Release wheels are built and tested with [cibuildwheel](https://cibuildwheel.pypa.io/),
which has to be run from the root of the repository:

```sh
cibuildwheel packages/frit-native-zip
```

## Licensing

The bindings are distributed under the 3-clause BSD license, one of the licenses offered for zstd itself. The
libraries linked into the extension are covered by their own terms, which are included in built distributions.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.
