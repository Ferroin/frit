# Building a standalone executable

The PEX build bundles CPython 3.15, both FRIT frontends, and all optional dependencies into a native executable. Running
it starts the `frit` CLI. The embedded interpreter works offline, including on first launch.

On the target Linux, Windows, or macOS machine, use a regular CPython 3.15 installation, uv, a C/C++ compiler, CMake
3.26 or later, and Rust 1.89.0 or later. On Windows, enable Git symlink support before checking out the repository.
From the repository root, build the wheels and capture the target interpreter’s wheel tags and environment markers.

```sh
git submodule update --init --recursive
uv build --python 3.15 --all-packages --wheel --out-dir dist/wheels
uv export --locked --only-group packages --no-emit-workspace --no-emit-package cryptography -o dist/requirements.txt
uvx --python 3.15 --from pip pip wheel --no-deps -r dist/requirements.txt -w dist/wheels
uvx --python 3.15 --from pex==2.107.1 pex3 interpreter inspect --markers --tags -o dist/platform.json
```

PEX selects the locked regular-ABI cryptography wheel during assembly. The separate wheel build covers dependencies
distributed as source archives.

The Rust extension wheels are tagged for both the regular and free-threaded stable ABIs (`abi3.abi3t`). PEX would
bundle a free-threaded interpreter for them, so `build-pex.py` retags copies of them as `abi3` before assembly.

Then assemble the executable:

```sh
uv run build-pex.py --complete-platform dist/platform.json --scie-name-style platform-file-suffix
```

When the target Python is a macOS `universal2` build, also pass `--scie-platform` with the target architecture, such as
`--scie-platform macos-aarch64`, so that PEX builds the executable for one architecture.

To assemble the executable on a different build host, copy the target’s `dist/wheels` and `dist/platform.json` to the
same paths in a checkout of the same revision, and run the command above there. Use a fresh wheel directory for each
target OS, architecture, and ABI.

PEX writes the executable under `dist/`, for example `dist/frit-linux-x86_64`,
`dist/frit-windows-x86_64.exe`, or `dist/frit-macos-aarch64`. Run it with `--help` to verify the CLI and with
`mcp --help` to verify the bundled MCP frontend.

Windows executables built with scie-jump 1.13.0, the version PEX currently uses, fail on their first launch because
scie-jump cannot decode the Windows paths it stores in its JSON env files, so CI does not build them until this is
fixed upstream.

## Publishing a release

The reusable **Build** workflow (`artifacts.yml`) builds every workspace distribution on every platform listed in
`.github/ci.yml`, tests the native wheels with cibuildwheel, and smoke-tests the standalone executables of the platforms
that it marks for them, using
`.github/scripts/check-standalone.py` to check that the bundled interpreter is not free-threaded and loads every native
extension module. The **Review** workflow runs it on
every pull request that changes code or build configuration, with compiler warnings in the Cython and C/C++ extensions
treated as errors (Rust warnings fail its Clippy job), and you can download the build artifacts from that run.

To publish, select the release ref under **Actions → Build and publish → Run workflow**. The workflow uses the version
in `frit-core` for the release tag (`v<version>`) and executable filenames. After the builds pass, it publishes all
workspace distributions to PyPI and opens a draft GitHub release with the executables and a changelog from git-cliff.

Each PyPI project needs a trusted publisher for this repository, the workflow filename `build.yml`, and the GitHub
environment `pypi`.
