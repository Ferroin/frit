# frit-core: Core library for FRIT

`frit-core` provides the `frit.core` Python package, the library behind FRIT (Ferroin’s ROM Indexing Tool). It
covers ROM format detection, header parsing, file name parsing, hashing, archive handling, patch handling, and
parsing DAT files and matching ROMs against them and other databases in `frit.core.dat`.

It requires Python 3.15 or newer.

The command-line tool is distributed separately as [`frit-frontend-cli`](https://pypi.org/project/frit-frontend-cli/), which
provides the `frit.frontend.cli` package and the `frit` command.

## Optional extras

- `frit-core[7z]` reads and writes 7-Zip archives, and reads ARJ, Microsoft CAB, and XAR archives, with the official
  7-Zip engine. FRIT uses `py7zr` for reading 7-Zip archives when this extra is absent.
- `frit-core[lha]` reads LHA/LZH, LArc, and PMarc archives with lhasa.
- `frit-core[dolphin]` accelerates RVZ packing, WIA PURGE decoding, and Wii and NFS sector processing through
  `frit.native.dolphin`.
- `frit-core[dat]` accelerates XML and FDAT DAT parsing through `frit.native.dat`.
- `frit-core[ecm]` accelerates ECM disc image decoding through `frit.native.ecm`.
- `frit-core[rars]` reads RAR archives with [`rars`](https://pypi.org/project/rars/). FRIT uses the base `rarfile`
  backend when this extra is absent.
- `frit-core[chd]`: Native Rust acceleration for CHD files through
  [`frit-native-chd`](https://pypi.org/project/frit-native-chd/).
- `frit-core[blake3]`: Support for BLAKE3 hashes (`blake3`) through
  [`blake3`](https://pypi.org/project/blake3/).
- `frit-core[xxhash]`: Support for 64 and 128 bit XXH3 hashes (`xxh3_64` and `xxh3_128`) through
  [`xxhash`](https://pypi.org/project/xxhash/).
- `frit-core[remote]`: Downloading managed databases and querying the RetroAchievements web API through
  [`niquests`](https://pypi.org/project/niquests/).
- `frit-core[struct]` accelerates byte permutations, BEATS integer decoding, and compound fields through `frit.native.struct`.
- `frit-core[zip]` provides the zlib and zstd compressors used to write TorrentZip and RVZSTD archives through
  `frit.native.zip`.
- `frit-core[native]` installs all of the native extensions above, without the other optional libraries.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.
