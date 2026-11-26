# CHD native prototypes

The three backends read V3, V4, and V5 images, including parent chains, and write V5 images. The read API accepts
one to four decoders and returns hunks in request order. The writer also accepts one to four workers for compressed
images.

| Backend | Container and hunk handling | Codec implementation |
| ------- | --------------------------- | -------------------- |
| C | FRIT header, map, and metadata routines with a handwritten CPython extension for positional reads, checksums, and compression selection | zlib, liblzma, libzstd, libFLAC, and shared C implementations of CHD Huffman, A/V Huffman, and CD framing |
| Cython | Same layout and codec routines, with the read, checksum, and compression selection entry points written in Cython | Same libraries and codec routines as the C backend |
| Rust | PyO3 extension over the `chd` crate with native map handling, parent range resolution, and V5 output | Pure-Rust zlib-rs, lzma-rust2, zrip, Claxon, flacenc, and the CHD codec implementations in `chd` |

The shared C CD codec code uses the ECC routines from FRIT's existing libchdr submodule. The C and Cython container
adapters also use FRIT's optional fast map decoder when installed. They call their own hunk decoder for stored hunks.
Both use FRIT's existing uncompressed V5 writer. The experiment is built separately from the uv workspace packages.

The supported codec tags are `zlib`, `zstd`, `lzma`, `huff`, `flac`, `cdzl`, `cdzs`, `cdlz`, `cdfl`, and `avhu`.
Uncompressed V5 images are supported. Writers accept up to four codec tags and store an uncompressed hunk when
compression does not reduce its size. A/V inputs use chdman's raw `chav` hunk layout and can carry AVAV metadata.
The adapter accepts a nearest-first list of parent image paths for reads. Each decoder owns its stream or native read
state. `prototype.py` contains the Python entry points.

## Build and run

Run from the FRIT worktree root on Linux. Use the FRIT development virtual environment, initialized submodules, a
C11 compiler, the development headers and libraries for zlib, liblzma, libFLAC, and libzstd, and pkg-config. Building
the Rust extension requires Rust 1.89.0 or later, Cargo, and Maturin. Generating the interoperability fixtures
requires chdman with all ten codecs and FFmpeg.

```sh
experiments/chd/build.sh
.venv/bin/python experiments/chd/verify.py
.venv/bin/python experiments/chd/benchmark.py run --hunks 256 --repeat 3 --results /tmp/chd-results.json
```

Use `--build` before `run` or with `verify.py` to select an alternate build directory. Use `--fixture` after `run` to
limit timed cases and `--hunks 16 --repeat 1` for a quick complete run. The benchmark generates its fixtures and
places them in a temporary directory. It checks all read digests and uses chdman to extract and compare every timed
write.

Run `cargo fmt --check` and `cargo clippy --locked -- -D warnings` from `experiments/chd/rust` when editing Rust.
Follow rustfmt formatting and standard Rust naming conventions. Keep the `chd` features that select C codec libraries
disabled.

See [the benchmark results](RESULTS.md) for the measurements and test conditions.
