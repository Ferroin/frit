# frit-native-chd

`frit-native-chd` provides `frit.native.chd`, a Rust extension for reading V3–V5 CHD files and writing V5 CHD
files. It supports parent images for reads, parallel hunk decoding, and the ten chdman codecs. The Python
bindings accept paths and seekable binary streams for reading. The writer accepts paths or binary streams for
the raw input, and paths or seekable binary streams for the CHD output.

FRIT uses the extension as an optional accelerator. Install the `frit-core[chd]` extra to enable it.
The extension supports both regular and free-threaded CPython and uses PyO3, which disallows loading it in
subinterpreters.

## Build

Building requires Rust 1.89.0 or later, Cargo, and Python 3.15 or later. The build uses Maturin and the
versions in `Cargo.lock` to produce a stable-ABI wheel. The codec implementations are Rust crates linked
into the extension.

Run these commands from the repository root.

```sh
uv build --package frit-native-chd
uv run --no-group pex-bootstrap --locked pytest tests/native/chd
```

For platform wheel builds and isolated wheel tests, run `cibuildwheel packages/frit-native-chd`.

The CHD extension and its Python bindings are licensed under GPL-3.0-or-later. The package preserves the BSD notice
for the earlier Python bindings and includes the licenses of the linked Rust crates.
