# CHD prototype benchmark

At four workers, libchdr had the highest read throughput on 9 of 14 fixtures. Rust led on 6 of the 10 compressed
V5 writes, including Zstandard at 424.6 MiB/s and CD Zstandard at 349.4 MiB/s. Cython led FLAC compression at
122.2 MiB/s. On the four-worker LZMA read, libchdr peaked at 1,277.1 MiB of virtual memory. The prototypes were
between 317.5 and 318.6 MiB for the same read.

## Test conditions

- AMD Ryzen 9 3950X on Linux. Both one- and four-worker processes were confined to logical CPUs 0–3, which map
  to four physical cores. CPython 3.15.2, GCC 16.2.1, Cython 3.3.1, Rust 1.99.0, Maturin 1.16.0, and
  chdman 0.284. C builds used zlib 1.4, liblzma 5.8.4, libFLAC 1.5.0, and libzstd 1.5.7.
- Each fixture has 256 hunks. Raw disk hunks are 16 KiB, CD hunks are 19,584 bytes, and A/V hunks are 9,356 bytes.
  Images contain synthetic disk data, CD sectors with valid ECC, stereo PCM, or FFmpeg test video. The V3 and
  V4 fixtures use Deflate. The child fixture includes unaligned references into its parent.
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
| none | 857.9 / 514.2 | 842.0 / 543.4 | 903.6 / 570.8 | 474.1 / 328.1 | 782.3 / 477.1 |
| zlib | 144.4 / 216.5 | 140.6 / 167.9 | 128.1 / 192.3 | 221.5 / 156.5 | 201.0 / 128.1 |
| zstd | 146.1 / 300.0 | 155.8 / 301.8 | 292.5 / 392.5 | 286.1 / 503.1 | 257.3 / 193.3 |
| lzma | 135.2 / 286.5 | 135.7 / 264.7 | 243.4 / 423.5 | 243.0 / 450.1 | 205.2 / 192.9 |
| huff | 79.1 / 206.1 | 78.4 / 192.4 | 49.3 / 159.8 | 148.7 / 305.5 | 3.2 / 3.2 |
| flac | 123.1 / 250.0 | 120.7 / 289.3 | 162.0 / 405.3 | 212.5 / 463.2 | 2.1 / 1.9 |
| cdzl | 82.1 / 239.3 | 83.8 / 232.3 | 166.8 / 367.6 | 144.7 / 375.6 | 25.8 / 25.0 |
| cdzs | 84.7 / 236.0 | 86.6 / 236.8 | 168.1 / 375.2 | 144.1 / 371.3 | 25.8 / 24.2 |
| cdlz | 79.5 / 224.5 | 81.0 / 226.7 | 157.8 / 363.7 | 136.2 / 355.1 | 25.4 / 24.6 |
| cdfl | 106.2 / 233.0 | 106.1 / 251.3 | 102.1 / 265.7 | 135.0 / 267.6 | 0.8 / 0.7 |
| avhu | 29.3 / 89.8 | 29.4 / 92.5 | 32.8 / 96.8 | — | — |
| parent | 86.8 / 226.1 | 87.0 / 224.5 | 173.6 / 361.1 | 174.1 / 408.1 | 213.0 / 189.7 |
| v3 | 578.7 / 678.3 | 583.7 / 662.2 | 314.9 / 463.0 | 753.1 / 704.1 | 542.0 / 510.2 |
| v4 | 563.3 / 684.0 | 565.8 / 664.2 | 315.6 / 511.3 | 746.4 / 717.8 | 533.4 / 521.6 |

## Read peak virtual memory (MiB)

| Fixture | C | Cython | Rust | libchdr | Python |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | 36.8 / 317.1 | 36.8 / 253.3 | 38.5 / 254.6 | 39.7 / 317.7 | 36.3 / 252.7 |
| zlib | 37.3 / 253.8 | 37.4 / 253.9 | 38.8 / 256.2 | 37.6 / 316.7 | 36.4 / 316.7 |
| zstd | 37.3 / 317.5 | 37.4 / 254.0 | 38.5 / 254.7 | 37.7 / 316.8 | 36.4 / 252.9 |
| lzma | 37.3 / 317.5 | 37.4 / 317.6 | 38.5 / 318.6 | 293.8 / 1,277.1 | 36.4 / 252.9 |
| huff | 37.3 / 253.9 | 37.4 / 254.0 | 38.7 / 318.4 | 38.2 / 253.9 | 36.6 / 254.3 |
| flac | 37.4 / 253.8 | 37.4 / 254.0 | 38.5 / 318.5 | 37.8 / 253.1 | 36.5 / 316.7 |
| cdzl | 37.3 / 317.5 | 37.4 / 254.0 | 39.1 / 258.0 | 38.0 / 253.1 | 36.4 / 253.0 |
| cdzs | 37.3 / 254.1 | 37.4 / 317.6 | 38.6 / 255.1 | 38.1 / 253.3 | 36.4 / 253.0 |
| cdlz | 37.3 / 317.5 | 37.4 / 254.0 | 38.8 / 320.0 | 294.0 / 1,277.2 | 36.4 / 316.7 |
| cdfl | 37.3 / 253.9 | 37.4 / 253.9 | 38.8 / 256.5 | 38.9 / 255.0 | 36.4 / 254.2 |
| avhu | 37.6 / 254.1 | 37.6 / 317.7 | 39.2 / 255.5 | — | — |
| parent | 37.3 / 254.3 | 37.4 / 254.4 | 39.1 / 321.6 | 37.8 / 253.1 | 36.4 / 317.2 |
| v3 | 36.8 / 317.1 | 36.8 / 253.3 | 38.8 / 320.0 | 37.8 / 253.0 | 36.3 / 316.6 |
| v4 | 36.8 / 253.2 | 36.8 / 253.3 | 38.8 / 320.0 | 37.8 / 316.7 | 36.3 / 252.7 |

## Write throughput (MiB/s)

| Codec | C | Cython | Rust | Python |
| --- | ---: | ---: | ---: | ---: |
| none | 601.4 / 508.5 | 530.6 / 556.2 | 281.8 / 278.3 | 605.3 / 517.6 |
| zlib | 87.9 / 77.2 | 85.9 / 89.1 | 133.1 / 211.8 | 123.3 / 117.2 |
| zstd | 132.2 / 175.7 | 132.5 / 186.6 | 221.6 / 424.6 | 187.3 / 151.1 |
| lzma | 20.7 / 50.9 | 20.7 / 58.7 | 15.1 / 46.6 | 22.4 / 85.0 |
| huff | 85.1 / 156.1 | 88.9 / 120.8 | 88.6 / 191.8 | 2.8 / 2.7 |
| flac | 45.9 / 118.5 | 46.8 / 122.2 | 12.0 / 42.7 | 25.6 / 18.2 |
| cdzl | 48.4 / 119.1 | 49.1 / 119.5 | 48.5 / 138.6 | 20.3 / 22.9 |
| cdzs | 83.0 / 178.9 | 82.8 / 183.9 | 142.6 / 349.4 | 24.5 / 22.9 |
| cdlz | 14.6 / 44.8 | 14.7 / 47.0 | 13.2 / 40.3 | 12.6 / 15.6 |
| cdfl | 39.5 / 102.4 | 38.9 / 100.8 | 18.5 / 61.7 | 21.4 / 17.6 |
| avhu | 47.7 / 102.0 | 46.9 / 99.6 | 43.1 / 120.7 | — |

## Write peak virtual memory (MiB)

| Codec | C | Cython | Rust | Python |
| --- | ---: | ---: | ---: | ---: |
| none | 36.3 / 36.3 | 36.3 / 36.3 | 38.5 / 38.5 | 36.3 / 36.3 |
| zlib | 37.1 / 253.2 | 37.1 / 316.9 | 38.8 / 301.1 | 36.7 / 252.7 |
| zstd | 37.1 / 317.4 | 37.2 / 317.4 | 38.5 / 300.4 | 36.7 / 253.7 |
| lzma | 38.1 / 258.2 | 38.1 / 258.2 | 39.4 / 320.4 | 37.8 / 257.7 |
| huff | 37.0 / 253.1 | 37.1 / 253.1 | 38.5 / 300.5 | 36.4 / 252.4 |
| flac | 37.0 / 253.1 | 37.1 / 316.9 | 38.6 / 300.4 | 39.6 / 317.8 |
| cdzl | 37.1 / 316.8 | 37.1 / 253.2 | 39.1 / 301.5 | 36.6 / 252.8 |
| cdzs | 37.3 / 317.3 | 37.4 / 317.4 | 38.5 / 300.5 | 37.0 / 254.1 |
| cdlz | 38.3 / 258.8 | 38.4 / 258.9 | 39.9 / 301.1 | 38.1 / 316.3 |
| cdfl | 37.1 / 253.2 | 37.2 / 253.3 | 39.0 / 301.3 | 39.6 / 316.3 |
| avhu | 37.0 / 253.0 | 37.0 / 253.1 | 38.6 / 300.4 | — |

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
