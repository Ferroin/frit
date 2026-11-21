# frit-dat: DAT handling for FRIT

`frit-dat` provides the `frit.dat` Python package, which handles parsing DAT files and matching ROMs against DAT files
and other data sources for FRIT (Ferroin’s ROM Indexing Tool). It depends on `frit-core`, and is an optional dependency
of [`frit-core`](https://pypi.org/project/frit-core/), [`frit-frontend-cli`](https://pypi.org/project/frit-frontend-cli/), and
[`frit-frontend-mcp`](https://pypi.org/project/frit-frontend-mcp/), installed through their `dat` extras.

Support for libretro RDB databases requires the `libretro` extra (`frit-dat[libretro]`), which installs
[`msgpack`](https://pypi.org/project/msgpack/).

It requires Python 3.15 or newer.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.
