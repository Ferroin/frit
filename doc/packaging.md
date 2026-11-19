# Building a standalone executable

The PEX build bundles CPython 3.15, both FRIT frontends, and all optional dependencies into a native executable. Running it starts the
`frit` CLI. The embedded interpreter works offline, including on first launch.

On the target Linux, Windows, or macOS machine, use a regular CPython 3.15 installation, uv, a C/C++ compiler, and CMake 3.26 or newer. On Windows,
enable Git symlink support before checking out the repository. From the repository root, build the wheels and capture the target interpreter’s wheel
tags and environment markers.

```sh
git submodule update --init --recursive
uv build --python 3.15 --all-packages --wheel --out-dir dist/wheels
uv export --locked --only-group packages --no-emit-workspace --no-emit-package cryptography -o dist/requirements.txt
uvx --python 3.15 --from pip pip wheel --no-deps -r dist/requirements.txt -w dist/wheels
uvx --python 3.15 --from pex==2.107.1 pex3 interpreter inspect --markers --tags -o dist/platform.json
```

PEX selects the locked regular-ABI cryptography wheel during assembly. The separate wheel build covers dependencies distributed as source archives.

To assemble the executable on a different build host, copy the target’s `dist/wheels` and `dist/platform.json` to the same paths in a checkout
of the same revision. Use a fresh wheel directory for each target OS, architecture, and ABI.

```sh
uv run build-pex.py --complete-platform dist/platform.json
```

PEX writes the executable under `dist/<platform>/`, for example `dist/linux-x86_64/frit`, `dist/windows-x86_64/frit.exe`, or
`dist/macos-aarch64/frit`. Run it with `--help` to verify the CLI and with `mcp --help` to verify the bundled MCP frontend.
