# CHD prototype benchmark

At four workers, libchdr had the highest read throughput on 7 of 14 fixtures. Rust led on 5 of the 10
compressed V5 writes. Rust wrote Zstandard at 452.6 MiB/s and CD Zstandard at 346.4 MiB/s. On the four-worker
LZMA read, libchdr peaked at 1,277.1 MiB of virtual memory. The prototypes were between 253.8 and 318.4 MiB
for the same read.

## Test conditions

- AMD Ryzen 9 3950X on Linux. Both one- and four-worker processes were confined to logical CPUs 0–3, which map
  to four physical cores. CPython 3.15.2, GCC 16.2.1, Cython 3.3.1, Rust 1.99.0, Maturin 1.16.0, and
  chdman 0.284. C builds used zlib 1.4, liblzma 5.8.4, libFLAC 1.5.0, and libzstd 1.5.7.
- Each fixture has 256 hunks. Raw disk hunks are 16 KiB, CD hunks are 19,584 bytes, and A/V hunks are 9,356 bytes.
  Images contain synthetic disk data, CD sectors with valid ECC, stereo PCM, or FFmpeg test video. The V3 and
  V4 fixtures use Deflate. The child fixture includes unaligned references into its parent. chdman generated it
  with two workers after the one-worker setup stalled. Fixture generation runs before timing.
- Each cell reports one worker / four workers. Throughput divides logical MiB by the median wall time of three
  fresh processes. Memory is the largest Linux `VmPeak` of those three processes, including the interpreter,
  libraries, address space reserved by the allocator, and thread stacks. It measures virtual address space.
- Read timing includes opening the decoder, decoding and delivering complete hunks, and computing a SHA-256
  digest. Fixtures were generated before timing and read from the filesystem cache.
  libchdr uses its own batch API with up to 64 hunks per call. The other backends partition batches across
  independent readers. Each implementation uses its existing hunk checksum policy.
- Write timing includes compression, metadata and map writing, and publishing the completed file. The test uses
  buffered filesystem I/O. chdman verifies compressed outputs and extracts every result for digest comparison
  after timing. Codec presets and compressed sizes can differ between implementations.
- The Python baseline disables FRIT's optional native CHD helpers and selects its Python FLAC implementation.
  Codecs backed by Python's compression libraries still use those libraries. libchdr has no writer, and neither
  baseline implements AVHU. A dash indicates unavailable functionality.

The codec set follows the [chdman manual](https://docs.mamedev.org/tools/chdman.html). The Rust implementation
uses the pure-Rust features of the [chd crate](https://docs.rs/chd/0.4.0/chd/).

## Read throughput (MiB/s)

| Fixture | C | Cython | Rust | libchdr | Python |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | 957.7 / 617.4 | 928.9 / 609.8 | 1,082.1 / 577.9 | 579.2 / 420.9 | 866.9 / 591.9 |
| zlib | 155.8 / 335.3 | 158.1 / 337.8 | 301.3 / 495.8 | 292.9 / 561.6 | 252.0 / 230.6 |
| zstd | 167.8 / 345.6 | 165.7 / 349.4 | 312.4 / 562.6 | 309.5 / 572.7 | 280.4 / 231.4 |
| lzma | 142.4 / 321.9 | 142.4 / 332.8 | 255.6 / 545.4 | 263.7 / 522.2 | 217.1 / 212.0 |
| huff | 79.1 / 186.6 | 81.2 / 218.6 | 49.1 / 166.4 | 152.3 / 310.8 | 3.3 / 3.3 |
| flac | 132.2 / 288.8 | 129.8 / 298.4 | 163.5 / 410.0 | 212.4 / 474.5 | 2.1 / 1.9 |
| cdzl | 83.8 / 221.0 | 82.6 / 236.2 | 167.1 / 358.0 | 141.0 / 382.8 | 25.6 / 24.3 |
| cdzs | 84.8 / 238.6 | 87.0 / 236.6 | 167.8 / 390.1 | 146.1 / 359.6 | 25.9 / 24.9 |
| cdlz | 80.0 / 227.9 | 78.8 / 227.0 | 156.3 / 381.5 | 137.2 / 342.3 | 25.5 / 24.0 |
| cdfl | 106.7 / 261.1 | 106.8 / 272.9 | 103.5 / 290.1 | 136.3 / 293.7 | 0.8 / 0.7 |
| avhu | 28.9 / 87.2 | 29.7 / 92.7 | 32.7 / 100.5 | — | — |
| parent | 87.4 / 225.3 | 87.0 / 224.5 | 174.6 / 361.1 | 174.7 / 384.8 | 214.1 / 189.9 |
| v3 | 582.1 / 679.2 | 579.1 / 661.2 | 307.7 / 512.1 | 759.6 / 627.6 | 529.0 / 473.2 |
| v4 | 568.5 / 605.1 | 555.7 / 657.0 | 310.4 / 521.8 | 751.3 / 628.2 | 536.5 / 502.6 |

## Read peak virtual memory (MiB)

| Fixture | C | Cython | Rust | libchdr | Python |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | 36.8 / 253.2 | 36.8 / 253.3 | 38.5 / 254.6 | 39.7 / 255.2 | 36.3 / 252.7 |
| zlib | 37.3 / 253.8 | 37.4 / 317.6 | 38.8 / 256.2 | 37.6 / 253.0 | 36.4 / 252.8 |
| zstd | 37.3 / 253.9 | 37.4 / 317.6 | 38.5 / 318.4 | 37.7 / 316.8 | 36.4 / 252.9 |
| lzma | 37.3 / 253.8 | 37.4 / 253.9 | 38.5 / 318.4 | 293.8 / 1,277.1 | 36.4 / 252.9 |
| huff | 37.3 / 253.9 | 37.4 / 254.0 | 38.7 / 254.9 | 38.2 / 253.9 | 36.6 / 316.7 |
| flac | 37.4 / 253.8 | 37.4 / 254.0 | 38.5 / 254.6 | 37.8 / 316.8 | 36.5 / 316.7 |
| cdzl | 37.3 / 253.9 | 37.4 / 254.0 | 39.1 / 258.0 | 38.0 / 253.1 | 36.4 / 253.0 |
| cdzs | 37.3 / 317.5 | 37.4 / 317.6 | 38.6 / 255.1 | 38.1 / 253.3 | 36.4 / 316.7 |
| cdlz | 37.3 / 254.0 | 37.4 / 254.0 | 38.8 / 320.0 | 294.0 / 1,277.2 | 36.4 / 253.0 |
| cdfl | 37.3 / 317.5 | 37.4 / 253.9 | 38.8 / 256.5 | 38.9 / 317.6 | 36.4 / 254.2 |
| avhu | 37.6 / 254.1 | 37.6 / 254.2 | 39.2 / 255.5 | — | — |
| parent | 37.3 / 254.3 | 37.4 / 254.4 | 39.1 / 257.9 | 37.8 / 253.3 | 36.4 / 253.4 |
| v3 | 36.8 / 317.1 | 36.8 / 253.3 | 38.8 / 320.0 | 37.8 / 253.0 | 36.3 / 316.6 |
| v4 | 36.8 / 317.1 | 36.8 / 253.3 | 38.8 / 320.0 | 37.8 / 253.0 | 36.3 / 252.7 |

## Write throughput (MiB/s)

| Codec | C | Cython | Rust | Python |
| --- | ---: | ---: | ---: | ---: |
| none | 655.8 / 665.6 | 665.4 / 643.5 | 309.8 / 316.7 | 630.8 / 628.2 |
| zlib | 104.8 / 197.7 | 107.0 / 198.4 | 164.2 / 340.2 | 143.6 / 166.5 |
| zstd | 141.7 / 239.6 | 143.4 / 232.5 | 245.8 / 452.6 | 214.1 / 177.1 |
| lzma | 22.5 / 62.7 | 22.4 / 64.0 | 15.6 / 51.2 | 22.6 / 85.7 |
| huff | 95.1 / 178.9 | 92.9 / 184.8 | 96.5 / 251.4 | 3.2 / 3.0 |
| flac | 46.6 / 118.7 | 46.2 / 120.7 | 12.2 / 42.6 | 24.7 / 20.0 |
| cdzl | 49.1 / 120.7 | 49.1 / 122.0 | 48.6 / 118.2 | 20.5 / 21.8 |
| cdzs | 83.9 / 183.5 | 82.2 / 175.2 | 143.3 / 346.4 | 24.3 / 22.6 |
| cdlz | 14.8 / 45.9 | 14.7 / 43.9 | 13.1 / 40.2 | 12.6 / 14.9 |
| cdfl | 39.0 / 103.1 | 39.6 / 105.1 | 18.6 / 64.5 | 21.0 / 16.3 |
| avhu | 47.4 / 102.6 | 47.6 / 102.2 | 43.1 / 120.8 | — |

## Write peak virtual memory (MiB)

| Codec | C | Cython | Rust | Python |
| --- | ---: | ---: | ---: | ---: |
| none | 36.3 / 36.3 | 36.3 / 36.3 | 38.5 / 38.5 | 36.3 / 36.3 |
| zlib | 37.1 / 253.2 | 37.1 / 316.9 | 38.8 / 302.5 | 36.7 / 252.7 |
| zstd | 37.1 / 317.4 | 37.2 / 317.2 | 38.5 / 300.4 | 36.7 / 253.4 |
| lzma | 38.1 / 318.4 | 38.1 / 318.4 | 39.4 / 300.4 | 37.8 / 257.7 |
| huff | 37.0 / 316.8 | 37.1 / 316.9 | 38.5 / 300.4 | 36.4 / 252.4 |
| flac | 37.0 / 253.1 | 37.1 / 253.2 | 38.6 / 300.4 | 39.6 / 316.5 |
| cdzl | 37.1 / 253.2 | 37.1 / 253.2 | 39.1 / 301.5 | 36.6 / 252.8 |
| cdzs | 37.3 / 254.7 | 37.4 / 254.8 | 38.5 / 300.5 | 37.0 / 316.4 |
| cdlz | 38.3 / 318.3 | 38.4 / 258.9 | 39.9 / 301.1 | 38.1 / 258.5 |
| cdfl | 37.1 / 253.2 | 37.2 / 253.3 | 39.0 / 301.1 | 39.6 / 260.0 |
| avhu | 37.0 / 316.7 | 37.0 / 253.1 | 38.6 / 300.4 | — |

## V5 output size (KiB)

The table reports the median file size at one worker. It includes the V5 header, metadata, and map.

| Codec | C | Cython | Rust | Python |
| --- | ---: | ---: | ---: | ---: |
| none | 4,112.0 | 4,112.0 | 4,112.0 | 4,112.0 |
| zlib | 57.1 | 57.1 | 57.1 | 57.1 |
| zstd | 35.8 | 35.8 | 37.2 | 35.8 |
| lzma | 57.8 | 57.8 | 57.8 | 59.2 |
| huff | 1,589.1 | 1,589.1 | 1,586.2 | 1,586.2 |
| flac | 469.7 | 469.7 | 454.0 | 2,052.3 |
| cdzl | 47.6 | 47.6 | 47.6 | 47.6 |
| cdzs | 66.0 | 66.0 | 67.1 | 66.0 |
| cdlz | 45.3 | 45.3 | 48.0 | 46.7 |
| cdfl | 3,848.8 | 3,848.8 | 3,886.2 | 4,717.1 |
| avhu | 745.8 | 745.8 | 717.3 | — |
