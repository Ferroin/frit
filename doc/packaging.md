# Building a standalone executable

The PEX build bundles CPython 3.15, both FRIT frontends, and all optional dependencies into a native executable. Running
it starts the `frit` CLI. The embedded interpreter works offline, including on first launch.

On the target Linux, Windows, or macOS machine, use a regular CPython 3.15 installation, uv, a C/C++ compiler, CMake
3.26 or later, and Rust 1.89.0 or later. On Windows, enable Git symlink support before checking out the repository.
From the repository root, install the locked runtime dependencies and workspace packages into a dedicated virtual
environment. PEX uses that environment as its package source and bundles the native pexrc runtime.

On Linux or macOS:

```sh
git submodule update --init --recursive
UV_PROJECT_ENVIRONMENT=dist/pex-venv uv sync --python 3.15 --locked --only-group packages --no-editable
uv run --python 3.15 build-pex.py
```

On Windows PowerShell:

```powershell
git submodule update --init --recursive
$env:UV_PROJECT_ENVIRONMENT = 'dist/pex-venv'
uv sync --python 3.15 --locked --only-group packages --no-editable
uv run --python 3.15 build-pex.py
```

With a macOS `universal2` Python, select the executable architecture with `--scie-platform macos-aarch64` or
`--scie-platform macos-x86_64`. PEX infers the pexrc runtime libraries from the installed wheel tags.

CI builds Linux standalone executables for glibc using manylinux wheels. The musllinux wheels are published separately
for Python environments on musl-based distributions.

PEX writes the executable under `dist/`, for example `dist/frit-linux-x86_64`,
`dist/frit-windows-x86_64.exe`, or `dist/frit-macos-aarch64`. Run it with `--help` to verify the CLI and with
`mcp --help` to verify the bundled MCP frontend.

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

### Publishing Docker images

For stable releases, the workflow builds the Docker image from the release wheels and checks both platforms from the
exported OCI archive. The Docker Hub and Quay.io publisher jobs run independently after PyPI and image verification succeed.
Configure the `docker-hub` and `quay` GitHub environments with `REGISTRY_USERNAME` and `REGISTRY_TOKEN` secrets for their
respective repositories. Give each credential read and write access to its FRIT repository so that the job can publish
images and inspect existing tags.

If one registry job fails, rerun that job on the original workflow run while its `docker-verified-*` artifact is retained.
It reuses the exact image and checks any existing full-version tag before promoting aliases. If an older run defers an alias
because a newer stable full-version tag is present, rerun the newer release's publisher for that registry to finish promotion.
If the exact archive is unavailable, publish a corrective patch version to recover.
