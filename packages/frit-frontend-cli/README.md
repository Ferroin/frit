# frit-frontend-cli: Command-line interface for FRIT

`frit-frontend-cli` provides the `frit` command and the `frit.frontend.cli` Python package, the command-line interface
for FRIT (Ferroin’s ROM Indexing Tool). It is built on [`frit-core`](https://pypi.org/project/frit-core/), which
provides the underlying `frit.core` library.

It requires Python 3.15 or newer.

Each release of `frit-frontend-cli` requires the release of `frit-core` with the same version number. Optional features
of the library are enabled by installing the matching extras of `frit-core` alongside `frit-frontend-cli`, for example
`pip install frit-frontend-cli 'frit-core[chd]'`.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.

Use `frit rom fs ls`, `stat`, `cat`, and `cp` to inspect and extract embedded filesystems, and `frit rom fs mount` to
mount them read-only, which requires the `mount` extra (`frit-frontend-cli[mount]`) on UNIX-like systems and Dokany 2.x
on Windows. See [ROM filesystem commands](../../doc/user/cli/rom-fs.md) for path rules, output, copying, and mounting.

See the [CLI user guide](../../doc/user/cli/README.md) for configuration, output formats, and the command reference.
