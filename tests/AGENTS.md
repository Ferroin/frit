# AGENTS.md: test suite

These rules supplement the root `AGENTS.md`, whose requirement language and rules also apply here.

- The internal test suite MUST run successfully without any external network access. Tests that require network access
  SHOULD be avoided when possible. If a dependency on external network services cannot be avoided for a test, it MUST be
  marked with the custom `network` mark for pytest, and MUST be automatically skipped if the required external services
  cannot be accessed for any reason.
- Tests that require optional dependencies MUST skip automatically with a reason identifying the unavailable dependency.
  Apply the skip to the affected cases, and guard imports so that a missing dependency cannot fail test collection.
  Tests of fallback behavior and tests using substitutes for those dependencies MUST still run.
- Individual tests MUST be completely deterministic unless otherwise indicated in these rules. Tests MAY depend on the
  specific platform they are running on or the status of external network services to determine whether they should be
  skipped or not.
- Tests that are nondeterministic MUST be marked with the `nondeterministic` mark.
- Tests for parsing of externally documented file formats and file name conventions MUST be based on external
  documentation of the format, not on the implementation of the standard in the project. In cases where the external
  documentation is ambiguous or incomplete, tests covering those parts that are ambiguous or incomplete MAY be based on
  the implementation within the project. When sources for this documentation conflict, the user MUST be asked to confirm
  which sources take precedence.
- When testing parsing of ROM files and headers, legally redistributable homebrew ROM files of the required type SHOULD
  be used when available for public download instead of synthetic data, unless the individual required ROM files are
  larger than 8 MiB in size uncompressed.
- Third-party ROM files and other third-party test data MUST have their source, authors, and license recorded in
  `tests/data/roms.json`, and MUST comply with the requirements for third-party files in the Licensing section. When no
  ROM file of the required type with an acceptable license is available, synthetic data MUST be used instead.
- Tests SHOULD be grouped into modules by the module they test, named `test_<name>.py` after the file containing that
  module, and the directory structure under `tests/` SHOULD mirror that of the `frit` namespace package.
- Binary test data files larger than 16 MiB MUST NOT be stored in the repository.
- All binary test data files MUST be marked as binary in `.gitattributes` prior to being staged or committed. Matching for this purpose in
  `.gitattributes` SHOULD be performed by file extension if possible, and by full file path within the repository if not.
- All binary test data files that are not already compressed (either as an inherent aspect of their file format, or via an external compression
  mechanism) and are larger than or equal to 16 KiB in size uncompressed MUST be compressed using `zstd --ultra --long -22`. If the compressed
  file is larger than the original uncompressed file, it MAY be stored uncompressed.
- Tests that depend on file system timestamps MUST NOT assume any particular timestamp resolution or that the clock used
  for timestamps advances between operations. A test depends on file system timestamps if it checks them directly, or if
  the code it exercises relies on them directly or indirectly, such as through `frit.core.util.path_fingerprint()`,
  `frit.core.util.record_path_dependency()`, or any cache that is invalidated by a change to the modification time of a
  file or directory. This includes tests that expect such code to notice a file rewritten in place with the same size, a
  file replaced by one with the same size, or an entry added to, renamed into, or removed from a directory, as these
  changes can only be detected from modification times, and directory sizes are not recorded by all file systems.
  - A test that relies on a later operation getting a later timestamp MUST call `wait_for_new_timestamp()` from
    `tests/helpers.py` on the path whose timestamp must change before that operation. The helper handles paths on a
    different file system than the temporary directory by also waiting for the coarsest common timestamp resolution, so
    tests MUST NOT replace it with their own timestamp barriers.
  - A test that relies on a timestamp settling after an operation that other programs can delay, such as deleting a file
    on Windows, MUST call `wait_for_stable_fingerprint()` from the same module.
  - Tests MAY instead avoid the dependency, such as by writing to a new path rather than rewriting an existing one, or
    MAY set timestamps explicitly, such as with `os.utime()`. Explicitly set timestamps that a test expects to differ
    MUST differ by at least 2 seconds, and explicitly set timestamps that a test reads back MUST be whole multiples of
    2 seconds.
  - Tests MUST NOT use `time.sleep()` to wait for timestamps to change.
- Tests of file autodetection across plugin load orders MUST compare sets of matches. Equal-priority matches MAY be
  returned in any relative order.
- Test modules SHOULD NOT import other test modules. Shared helpers should be defined either using conftest.py, or in a
  dedicated file for shared helper code.
- All new tests MUST be profiled in isolation over three runs (for example with
  `uv run --no-group pex-bootstrap pytest -o addopts='--import-mode=importlib' <test>`), and any test whose average runtime exceeds 20 seconds
  MUST be marked with `@pytest.mark.timeout(<seconds>)` for an extended timeout equal to 50% longer than its average
  runtime.
- Marking tests as skipped or as expected failures when not explicitly required by the other requirements MUST be
  approved by the user.
