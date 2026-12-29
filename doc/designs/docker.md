# FRIT Docker images

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-28

--------------------------------------------------------------------------------

## Overview

Distribute FRIT as a single Docker image for the command line and MCP server. The primary audience is people configuring an MCP client on a host that
has Docker but lacks Python or uv. The image also gives CLI users another way to install and run FRIT.
[GitHub issue #66](https://github.com/Ferroin/frit/issues/66)

## The Problem

An MCP client needs a FRIT command it can launch. On a Docker-capable host without Python or uv, installing the Python packages requires setting up
additional host tooling. A prebuilt image packages the runtime and native extensions with FRIT so the client can launch the server through Docker.
Users who pass ROM or DAT paths need examples that show how to mount host directories and refer to their paths inside the container.

## Goals

- Use the FRIT CLI as the entrypoint. Include the MCP server, native extensions, remote database access, and the other optional CLI capabilities
  within scope.
- Publish stable releases for Linux `amd64` and `arm64`. Provide a full-version tag, a moving major tag, a moving minor tag, and `latest`. Each
  moving tag follows the highest stable release in its scope.
- Start separate Docker Hub and Quay.io publishing jobs after the PyPI packages are published. Run them in parallel with each other and with creation
  of the draft GitHub release. Both registries must serve the same verified image index and platform digests. Publish to `ahferroin7/frit` on Docker
  Hub and `quay.io/ahferroin7/frit` on Quay.io.
- Provide anonymous volumes by default for FRIT's cache, state, and configuration. Document how to preserve those directories across container runs.
- Document a pipe-based stdio MCP launch, a sample client configuration, and an example that bind-mounts a host directory and passes a container path
  to FRIT.
- Use `python:3.15.3-trixie` for the build stage and `python:3.15.3-slim-trixie` for the runtime stage. Lint the Dockerfile with Hadolint from
  `hadolint-bin`. [Official Python image catalog](https://github.com/docker-library/official-images/blob/master/library/python)

## Non-Goals

- FUSE mounting through `frit rom fs mount`.
- Docker images for prereleases or platforms beyond the two initial Linux architectures.
- Implementing the MCP roots capability. Docker file access uses bind mounts and explicit container paths.

## Technical Plan

### Build and verify one image

The release workflow already builds common wheels and native wheels for Linux x86-64 and AArch64. Use those exact artifacts as the first-party
inputs for the Docker image, selecting the matching `manylinux` wheels for Debian. Fail if a required first-party wheel is missing. Include the MCP
frontend and all core extras. [Wheel artifacts and standalone staging](../../.github/workflows/artifacts.yml#L208)

Resolve third-party inputs from the lockfile. When there is no compatible wheel for a locked dependency, build one in the first Docker stage from
its locked source distribution for the target architecture. Constrain and record the build inputs for those wheels. Install the resulting wheels
into the virtual environment in that stage. Only the assembled runtime and its required runtime libraries go into the slim image. The current
lockfile requires this source-build path for `lz4`, `inflate64`, and `pybcj`.

The Dockerfile assembles the FRIT installation in the full Python image and copies it to the slim Python image. Use an exec-form entrypoint for the
FRIT CLI so Docker passes the MCP subcommand and its standard streams directly to FRIT. Use separate writable locations for cache, state, and
configuration. Host data is accessed through explicit bind mounts to container paths. Run as root by default. Document that files created on writable
bind mounts can be root-owned on Linux, and show how to pass a UID/GID override with directories writable by that identity.

Build both platforms from the same Dockerfile and pinned base image indexes, with one Buildx job on each native Linux runner. Test the final image
on each architecture by loading the expected native distributions and extensions,
checking the FRIT release version, and opening an MCP session over pipes. Verify that an MCP tool can read a file from a read-only bind mount and
that diagnostics appear on stderr. Assemble both native build outputs into one OCI image index and archive. Verify each platform from that archive,
then make the verified archive available as a GitHub Actions artifact. Both publishing jobs download that artifact and reuse it for retries while it
is retained.

### Release workflow

Keep the existing PyPI publish job in [`build.yml`](../../.github/workflows/build.yml). For stable releases, build and verify the Docker images from
the same run's wheels. Each publishing job depends on both successful PyPI publication and the verified image artifact. Draft GitHub release creation
depends on PyPI publication and can run alongside the Docker path. Prereleases skip the Docker release jobs.

```mermaid
flowchart LR
    Wheels[Release wheels] --> PyPI[Publish PyPI packages]
    Wheels --> Image[Build and verify both image platforms]
    PyPI --> Release[Create GitHub draft release]
    PyPI --> Hub[Publish to Docker Hub]
    PyPI --> Quay[Publish to Quay.io]
    Image --> Hub
    Image --> Quay
```

Each registry job takes the same image index and blobs, pushes the full-version tag, and verifies the index and both platform digests against the
saved artifact. A failed job can retry with the original artifact. It succeeds when a matching full-version tag is already present and reports a
conflict if that tag points to different content. Record the release version, commit, and expected and published digests.

### Promote moving tags per registry

Each publishing job can advance a moving tag only to its own release image, after verifying the full-version tag against that run's artifact. Hold
the same per-registry lock for full-version publication and for moving-tag checks and updates, including runs from different refs.

Skip a moving tag if a newer stable full-version tag exists in that tag's scope, even if the moving tag is missing or still points to an older
release. The newer tag's presence is enough to defer promotion. Only the newer release's own job can verify and promote that image. For example, a
`v1.2.0` retry can restore its full-version tag, but it leaves `v1.2` alone if `v1.2.1` is present. Retry the `v1.2.1` job to finish promotion.

Each registry makes this decision independently. One registry can finish publishing while the other needs a retry, so their moving tags can
temporarily point to different releases.

## Alternatives Considered

### Add MCP roots support

Client roots could help FRIT discover a workspace directory. Docker would still need a mount that makes the directory visible, and FRIT would need to
handle client paths that differ from container paths. The author removed roots from scope after review. The selected design uses bind mounts and
explicit container paths for file access. The July 2026 MCP revision deprecated roots.
[MCP Python SDK documentation](https://py.sdk.modelcontextprotocol.io/v2/handlers/sampling-and-roots/)

### Publish separate CLI and MCP images

A narrow MCP image could be smaller if it omitted CLI-specific dependencies. Two images would add another set of tags, publishing jobs, and user
instructions. The author approved one image with a shared CLI entrypoint so the same release supports both uses.

### Rebuild FRIT's first-party native packages in the Docker builder

Building from source inside Docker could support an architecture without published wheels. It would duplicate native build work and make it possible
for the container build to differ from the PyPI release. The plan uses wheels from the same release run, then verifies the native extensions in the
slim runtime image.

### Publish images after the GitHub release becomes public

A public-release trigger would align image availability with the GitHub release announcement. It would also leave images unavailable while the GitHub
release is still a draft, even after PyPI has published the version. The author chose to start Docker publishing after PyPI succeeds and run it
alongside draft release creation.

### Wait for both registries before promoting moving tags

A shared promotion gate would hold back moving tags until both registries serve the full-version image. It would delay alias updates on a healthy
registry when the other registry has an outage. Alias writes could still finish at different times. The author chose independent promotion after each
registry verifies its full-version image.

## Release Recovery

Publish a corrective patch through the usual release workflow. Users who need immediate recovery can pin an earlier full-version tag. The workflow
keeps existing full-version tags in place and advances moving tags only to higher eligible versions.

## Detailed Implementation Plan

### Target files to create or modify

| File | Change |
| --- | --- |
| `Dockerfile` | Create the two-stage build. In the first stage, build wheels for locked third-party dependencies that lack compatible wheels. Install the locked third-party wheels and the exact first-party release wheels into a virtual environment at `/opt/frit`. Copy it at the same path into the slim runtime and use its `frit` executable as the entrypoint. Keep the default root identity. |
| `.dockerignore` | Limit the build context to the Dockerfile and staged wheel and dependency inputs. Exclude source checkouts, local environments, and credentials. |
| [`pyproject.toml`](../../pyproject.toml) and [`uv.lock`](../../uv.lock) | Add a Docker dependency group for `frit-frontend-cli[mcp]` and `frit-core[all]`. This retains optional hash and RAR support in addition to native extensions and network access. Keep the Docker group out of default development groups. Add `hadolint-bin==2.15.1` to the development group with markers matching its supported Linux and macOS wheels. |
| [`.github/ci.yml`](../../.github/ci.yml) and [`.github/scripts/ci-config.py`](../../.github/scripts/ci-config.py) | Add and validate the mapping from OCI platform to the existing Linux wheel artifact and native build and verification runner. Export it for the image workflow. Use the existing tool-version configuration for uv. |
| `.github/workflows/docker-image.yml` | Create a reusable build and verification workflow. Download the common and mapped platform wheels and export the locked third-party dependency set and stage pinned wheel or source distribution inputs for the Docker builder. Build and export each platform with Buildx on its native runner, then assemble the outputs into a single OCI archive. Verify the platform images from that archive in parallel on the native Linux runners. Expose the artifact name and expected digests to successful callers. |
| [`.github/workflows/build.yml`](../../.github/workflows/build.yml) | Keep the existing PyPI and GitHub draft jobs and add the Docker image workflow plus distinct Docker Hub and Quay.io jobs. Skip Docker release jobs for a non-stable version. Each publishing job requires successful PyPI publishing and image verification. Use distinct GitHub Actions environments and each environment's `REGISTRY_USERNAME` and `REGISTRY_TOKEN` secrets. Scope credentials to the destination repository. |
| [`.github/workflows/review.yml`](../../.github/workflows/review.yml) | Build and verify images without registry credentials when a pull request changes image inputs or requests all artifact checks. Ensure the existing wheel build runs for those inputs. Map `hadolint-bin` changes to the Hadolint hook. |
| [`.pre-commit-config.yaml`](../../.pre-commit-config.yaml) | Add the required Hadolint hook for `Dockerfile`. Invoke the locked tool on supported hosts and report that the Linux CI job runs the check when the local host has no wheel. |
| `.github/scripts/publish-image.py` | Share the registry logic between jobs. Validate the release version, read the expected OCI digests, copy all manifests with digest preservation, and apply the tag rules below. Use Skopeo from the Ubuntu publishing runner. [Skopeo copy options](https://github.com/podman-container-tools/skopeo/blob/main/docs/skopeo-copy.1.md) |
| `.github/scripts/check-docker.py` | Verify the release version and expected native and optional features, exercise MCP over stdio, and test the mount and volume behavior of the final image. Reuse the existing native module import check and compare the installed distributions with the CI native inventory so a missing wheel cannot pass. |
| `tests/test_publish_image.py` | Exercise version selection and publish decisions against simulated registry responses. Cover missing and conflicting full-version tags, partial retries, stable tag scopes, paginated lists, unreadable or unknown alias targets, and older jobs deferring to a newer full-version tag even when an alias is absent. |
| [`README.md`](../../README.md) and [`doc/user/cli/README.md`](../../doc/user/cli/README.md) | Link to both image repositories from the installation instructions. Give an example CLI invocation, tag and architecture choices, volume locations, and the UID/GID and writable mount requirements. |
| [`doc/user/mcp/README.md`](../../doc/user/mcp/README.md) | Show the stdio Docker invocation and equivalent client command and arguments. Include a read-only ROM mount, a tool call using its container path, and a writable output mount for operations that create files. Link to the shared container instructions for persistence and ownership. |

### Runtime and publishing details

Set the Linux XDG cache, state, and config base directories to `/var/cache`, `/var/lib`, and `/etc`. Declare volumes at `/var/cache/frit`,
`/var/lib/frit`, and `/etc/frit`. FRIT's existing directory selection appends the `frit` component. Document that a caller overriding the UID/GID
must supply writable mounts for directories it needs to write. Use the same defaults for the CLI and MCP server.

Derive `vMAJOR.MINOR.PATCH` from a stable three-component release version. Each registry job uses its own concurrency group across release refs and
queues pending publishers rather than replacing them. Under that lock, publish or check the current full-version tag and verify its index and both
platform digests against the current artifact.

Read every page of the registry's tag list and consider only canonical stable full-version tags. Compare the numeric version components within the
same major series for `vMAJOR`, the same major and minor series for `vMAJOR.MINOR`, and all stable releases for `latest`. For each alias, skip if
any listed full-version tag in scope is newer than the current release. Log the newer tag so the maintainer can retry the run that owns it. Leave
aliases alone when listing is incomplete or fails.

When no newer full-version tag blocks promotion, inspect the alias. If the alias already points to the expected digest, the update is complete. If
it is absent, or its digest can be associated unambiguously with an older full-version tag in scope, point it to the current verified index. Leave
aliases with an unknown, ambiguous, out-of-scope, or newer target unchanged and report the reason. Treat only a confirmed missing alias as absent.
Check older releases in scope first. When exactly one matches, inspect the remaining full-version tags to confirm uniqueness. Reuse the results
across aliases within the same publish attempt. If promotion requires an alias or historical tag that cannot be read, leave the affected alias
unchanged, process the other eligible aliases, and fail the job so it can be retried. Copy the current index without digest conversion and verify
each updated alias against the artifact's expected digest.

For Docker Hub, look up historical manifest digests with OCI Distribution `HEAD` requests. Reuse a pull-only token for the public repository and
read `Docker-Content-Digest` with OCI and Docker v2 media types in `Accept`. Docker Hub counts manifest downloads toward its pull quota and
exempts `HEAD` requests. If a historical digest cannot be obtained, apply the read-failure policy above. Historical lookup MUST NOT fall back
to `GET` on Docker Hub. Skopeo still copies and verifies the current release and the updated aliases.
[Docker Hub pull limits](https://docs.docker.com/docker-hub/usage/pulls/)

[GitHub Actions concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)

Record the image's build revision, version, and index and platform digests with the artifact. A retry during the artifact's retention period can
re-run just the affected publishing job. If the artifact expires and the exact image cannot be recovered, report the blocked publication and use a
corrective patch instead of replacing any published full-version tag.

### Verification plan

1. Run Hadolint through Prek, validate the CI configuration and workflows, and run the repository checks required by the files changed.
2. Build from the release wheel artifacts and check both final images on their native Linux architectures. Check the CLI and MCP help, full release
   version, native imports, and optional feature inventory. Exercise the first-stage source build for the locked dependencies without compatible
   wheels and confirm their packages load in the slim image.
3. Use an MCP client to launch Docker over pipes, initialize, list tools, and inspect a mounted synthetic ROM. Verify protocol-only stdout. Check
   read-only input and writable output, anonymous volume defaults, and reuse of named volumes after recreating the container. Exercise the documented
   UID/GID override with pre-owned mounts.
4. Use disposable registry repositories or tags to demonstrate digest parity, independent promotion, and recovery after one registry push fails.
   Publish a newer full-version tag and interrupt its alias update. Retry an older release and check that absent and stale aliases stay untouched in
   the newer tag's scope, then retry the newer job and verify that it advances those aliases to its own digest. Verify that a prerelease skips Docker
   publishing. Use the released platform images in both registries for the final pull and digest checks.

<!-- rumdl-disable-next-line MD036 -->
*Drafted with EGM*
