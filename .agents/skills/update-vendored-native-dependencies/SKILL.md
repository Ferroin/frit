---
name: update-vendored-native-dependencies
description: Update FRIT's existing vendored native libraries and verify the affected native builds and full test suite.
---

# Update vendored native dependencies

Read `native/AGENTS.md` for vendoring, build, licensing, and verification requirements. Use `.gitmodules` and the tracked
Git submodule commits to identify the requested libraries and their current pins.

## Protect the ZIP codec pins

- The zlib and zstd dependencies of `frit.native.zip` MUST NOT be updated under any circumstances. Preserve the recorded
  Git commits at `packages/frit-native-zip/vendor/zlib` (zlib 1.1.3 for TorrentZip) and
  `packages/frit-native-zip/vendor/zstd` (zstd 1.5.5 for RVZSTD). These versions define the compressed output.
- The ZIP build MUST continue to use those exact sources. It MUST NOT switch to shared or system copies. The separate
  submodules at `native/vendor/zlib` and `native/vendor/zstd` are eligible for updates when in scope.
- Check out releases by explicit submodule path. Before committing, verify that both ZIP gitlinks in the index and their
  checked-out revisions match the pre-update gitlinks, and that the ZIP build still selects those sources.

## Update and verify

1. Select the requested tagged upstream releases and review the changes for compatibility with FRIT. Update only the
   selected submodule pins and any necessary FRIT build, binding, or packaging changes. Keep the vendored libraries
   statically linked and confirm that wheel cache keys and license metadata still cover the updated sources.
2. Rebuild every affected distribution from the updated sources and run the required native checks in `native/AGENTS.md`.
   Builds MUST continue to use link-time optimization (LTO) when the toolchain supports it. Preserve the IPO support
   check and enablement in `native/cmake/FritNativeModule.cmake` and propagation to separately configured vendor builds
   in `native/cmake/FritNativeDependencies.cmake`. Check the effective compile and final link commands or equivalent
   build output for LTO in the affected extensions and linked vendored code. If the toolchain lacks LTO support, report
   the failed capability check. An upstream build overriding IPO on a capable toolchain MUST be corrected.
3. Install the rebuilt wheels in the repository's primary development environment and verify that the tests load the
   rebuilt extensions. After the final changes, run the full suite from the repository root with `uv run --locked pytest`.
   The full suite MUST pass before the update is considered verified. Focused native tests and wheel tests cannot
   substitute for this run. Report the full suite result, the affected builds, and the LTO verification.
