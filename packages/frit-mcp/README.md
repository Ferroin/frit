# frit-mcp: MCP server frontend for FRIT

`frit-mcp` provides the `frit-mcp` command and the `frit.mcp` Python package, the MCP server frontend for FRIT
(Ferroin’s ROM Indexing Tool). It is built on [`frit-core`](https://pypi.org/project/frit-core/), which provides
the underlying `frit.core` library.

It requires Python 3.14 or newer.

Each release of `frit-mcp` requires the release of `frit-core` with the same version number. Optional features
of the library are enabled by installing the matching extras of `frit-core` alongside `frit-mcp`, for example
`pip install frit-mcp 'frit-core[chd]'`.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.
