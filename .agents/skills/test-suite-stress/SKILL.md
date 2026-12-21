---
name: test-suite-stress
description: >-
  Stress test the frit pytest suite to find flaky, order-dependent, timing-sensitive, environment-dependent, and leaky
  tests by running it many times under varied parallelism, order, environment, network, and optional-dependency
  conditions, then triaging and reporting the results without changing the repository. Use only when the user
  explicitly asks to stress test the test suite or to hunt for flaky tests. Takes an optional depth: quick, standard
  (the default), or deep.
---

# Test suite stress test

This skill runs the test suite repeatedly under conditions that the normal required `uv run --no-group pex-bootstrap --locked pytest` check
never exercises, and reports every test whose result depends on something other than the code under test. It finds
problems; it does not fix them.

## Rules

- The repository MUST NOT be modified by this skill. Tests, code, configuration, and `.gitignore` MUST NOT be changed,
  tests MUST NOT be marked as skipped or as expected failures, and nothing MUST be committed. Fixes for the findings
  require separate approval from the user, as described in the root `AGENTS.md`.
- Every rule in the root `AGENTS.md` and in `tests/AGENTS.md` that concerns the development environment and running the
  tests MUST be followed. In particular, every run MUST use the primary development environment unless a stage below
  says otherwise, and its interpreter version MUST be verified before the first run.
- All results MUST be written to a new directory outside the repository, called `$RESULTS` below: the agent's
  scratchpad or session temporary directory if it has one, otherwise a new one under the system temporary directory,
  such as one created with `mktemp -d`. `run.py` refuses a directory inside the repository.
- Every run MUST go through `scripts/run.py`, directly or through `scripts/isolation.py`, so that it is recorded,
  isolated from the user's configuration, cache, and temporary directories, and checked for leaked files.
- Stages SHOULD be run one at a time, since the load of one stage changes the timing of another. Only the module
  isolation stage runs several pytest processes at once, on purpose.
- New Python interpreters MUST NOT be downloaded, and new virtual environments that need packages built from source
  MUST NOT be created, without asking the user first. Building the development dependencies from source can take many
  minutes.
- Tests that need network access MUST NOT be given credentials. In particular the RetroAchievements API key from the
  local rules MUST NOT be passed to any run.
- A stage that cannot run on the current platform, such as the network isolation stage outside Linux, MUST be
  reported as not run, with the reason, rather than silently dropped.
- A permission error raised while creating a socket, such as `PermissionError: [Errno 1] Operation not permitted` from
  `socket.socket()`, indicates an environment error, not a problem with the tests: something outside the suite, such as
  the command sandbox of an agent, forbids sockets. The process pools of the CLI and MCP frontends need one on Linux,
  where `multiprocessing` starts worker processes through a forkserver connected by a Unix domain socket, so tests that
  use them fail wherever Unix domain sockets are forbidden. Such failures MUST be reported as an environment error
  rather than as findings, and the affected runs SHOULD be repeated where sockets are allowed, after asking the user
  if that needs their permission.

## Platforms and shells

The skill runs on Linux, macOS, and Windows. Every command below works unchanged in a POSIX shell, including Git Bash
on Windows, and in Windows PowerShell 5.1 and PowerShell 7, except where a stage gives separate forms. When writing
other commands, keep these differences in mind:

- Arguments are quoted with single quotes, which both kinds of shell treat literally. PowerShell treats an unquoted
  argument starting with `@` as splatting, so such arguments MUST be quoted.
- PowerShell does not expand wildcards in the arguments of other programs, so none of the commands rely on that.
- In Windows PowerShell 5.1, `>` writes UTF-16 text. Output that is saved to a file MUST be piped to
  `Out-File -Encoding utf8` instead, or written by an option of the script, such as `--output`.
- Paths MAY use `/` on every platform.

## Depth

The user MAY give a depth; `standard` is the default. The numbers below are the runs of each stage at each depth. A
dash means the stage is not run at that depth.

| Stage | quick | standard | deep |
|-------|-------|----------|------|
| 1. Baseline | 1 | 1 | 1 |
| 2. Repetition | 2 | 5 | 20 |
| 3. Overload | 1 | 2 | 5 |
| 4. Serial | - | 1 | 2 |
| 5. Shuffled order | 1 serial | 3 serial, 2 parallel | 10 serial, 5 parallel |
| 6. Distribution modes | - | 1 each | 2 each |
| 7. Module isolation | - | 1 | 1 |
| 8. Environment perturbation | 1 | 2 | 4 |
| 9. Network isolation | 1 | 1 | 1 |
| 10. Optional native modules | - | 1 (all blocked) | 1 (all blocked), 1 per module |
| 11. Other interpreters | - | - | 1 per available interpreter |

The baseline takes about a minute on a 32-thread Linux machine, so `standard` takes roughly half an hour and `deep` a
few hours. On a 24-thread Windows machine the baseline takes one to one and a half minutes, and the module isolation
stage about two minutes. The expected duration SHOULD be stated to the user before starting a `deep` stress test.

## Preparation

1. Follow the worktree and branch rules that apply to the agent, then read the `AGENTS.md` files listed above if they
   are not already loaded.

2. From the repository root, run `uv sync --no-group pex-bootstrap --all-extras`, then run
   `uv run --no-group pex-bootstrap --locked python -c 'import os, sys; print(sys.version); print(os.process_cpu_count())'`
   and confirm that the interpreter is the one required for the primary development environment. Record its version
   and the number of usable logical CPUs for the report.

3. Set the `RESULTS` shell variable to the results directory, then save `git status --porcelain=v1 --ignored` to
   `$RESULTS/git-status-before.txt`.

4. Read the `timeout` value from `[tool.pytest.ini_options]` in `pyproject.toml`; it is called `$TIMEOUT` below.

5. Define a `stress` shell function that runs a script of this skill in the primary development environment. All
   commands below are run from the repository root in the same shell. In a POSIX shell:

   ```sh
   stress() { uv run --no-group pex-bootstrap --locked python .agents/skills/test-suite-stress/scripts/"$@"; }
   ```

   In PowerShell:

   ```powershell
   function stress {
       $script, $rest = $args
       uv run --no-group pex-bootstrap --locked python ".agents/skills/test-suite-stress/scripts/$script" @($rest)
   }
   ```

`stress run.py [OPTIONS] RESULTS LABEL [PYTEST_ARGS...]` runs the suite once and prints one summary line. Options MUST
come before `RESULTS`, and everything after `LABEL` is passed to pytest. Its docstring documents the options that change
how the suite is run and the files it leaves in `$RESULTS/runs/LABEL.N/`. The pytest plugin it loads,
`scripts/stress_plugin.py`, adds `--stress-seed` to shuffle the tests and `--stress-block` to make a module
unimportable, which `run.py` passes for its `--seed` and `--block-native` options. Runs that share a label are treated as
repeats of one configuration by `analyze.py`, so a label MUST name exactly one configuration.

## Stages

1. **Baseline**: `stress run.py "$RESULTS" baseline`. This is the configuration of the required pytest check. Its
   failures are preexisting failures, and are reported as such rather than as stress test findings.

2. **Repetition**: `stress run.py "$RESULTS" baseline` again, for the number of runs in the table. Tests that fail in
   only some of these runs are flaky under the normal configuration.

3. **Overload**: `stress run.py --overload 2 "$RESULTS" overload`, which runs twice as many pytest-xdist workers as
   there are usable logical CPUs. This exposes tests whose timing or timeouts depend on the machine being otherwise
   idle.

4. **Serial**: `stress run.py "$RESULTS" serial -n 0`. Tests are run in one process in collection order, which
   exposes tests that rely on running in a fresh worker process.

5. **Shuffled order**: `stress run.py --seed random "$RESULTS" shuffled-serial -n 0` and
   `stress run.py --seed random "$RESULTS" shuffled-parallel`. Each run picks a new random seed, prints it in its
   summary line, and records it in its `command.txt`. Every seed used MUST be recorded, since it is needed to reproduce
   a failure; `--seed N` reruns with seed `N`.

6. **Distribution modes**: `stress run.py "$RESULTS" dist-load --dist load`,
   `stress run.py "$RESULTS" dist-loadfile --dist loadfile`, and `stress run.py "$RESULTS" two-workers -n 2`. These
   group tests into workers differently from the default.

7. **Module isolation**: run every test module on its own, eight at a time, so that a module that only passes because
   another module ran first in the same process is found:

   ```sh
   stress isolation.py "$RESULTS"
   ```

   The summary line of every module is written to `$RESULTS/isolation.txt`. An exit status of 5 means that a module
   collected no tests, which is itself worth reporting.

8. **Environment perturbation**: runs with interpreter development mode, resource warnings as errors, and unusual
   time zones, text encodings, hash seeds, and umask. Each variant has its own label. The `quick` depth runs the first
   variant, `standard` the first two, and `deep` all four. On Linux and macOS:

   ```sh
   stress run.py --python-flags='-X dev' --env 'TZ=Pacific/Chatham' --env 'LC_ALL=C' --env 'PYTHONHASHSEED=1' \
       "$RESULTS" env-dev-c -W error::ResourceWarning
   stress run.py --env 'TZ=America/St_Johns' --env 'LC_ALL=C.UTF-8' --env 'PYTHONHASHSEED=4294967295' "$RESULTS" env-utf8
   stress run.py --umask 077 --env 'TZ=Pacific/Kiritimati' --env 'PYTHONHASHSEED=2' "$RESULTS" env-umask077
   stress run.py --python-flags='-X dev' --env 'TZ=UTC' --env 'LANG=C' --env 'PYTHONHASHSEED=3' "$RESULTS" env-dev-utc -n 0
   ```

   Before using a locale, confirm with `locale -a` that it is installed.

   Windows ignores the locale variables and supports neither the umask nor time zone names in `TZ`, only a name and
   an offset that takes effect without daylight saving time. The Windows variants instead switch Python's UTF-8 mode
   off with `PYTHONUTF8=0`, so that the ANSI code page becomes the default text encoding and code that relies on UTF-8
   being the default is found. In a POSIX shell, put a `\` at the end of a continued line instead of the
   backtick used by PowerShell:

   ```powershell
   stress run.py --python-flags='-X dev' --env 'TZ=CHT-12:45' --env 'PYTHONUTF8=0' --env 'PYTHONHASHSEED=1' `
       "$RESULTS" env-dev-ansi -W error::ResourceWarning
   stress run.py --env 'TZ=NST3:30' --env 'PYTHONUTF8=1' --env 'PYTHONHASHSEED=4294967295' "$RESULTS" env-utf8
   stress run.py --env 'TZ=LIT-14' --env 'PYTHONHASHSEED=2' "$RESULTS" env-tz-east
   stress run.py --python-flags='-X dev' --env 'TZ=UTC0' --env 'PYTHONUTF8=0' --env 'PYTHONHASHSEED=3' "$RESULTS" env-dev-utc -n 0
   ```

9. **Network isolation** (Linux only): `tests/AGENTS.md` requires the suite to pass without network access.

   ```sh
   loopback_command='ip link set lo up &&
       exec setpriv --inh-caps=-all --ambient-caps=-all --bounding-set=-all --no-new-privs "$@"'
   namespace_wrapper="unshare -n --map-current-user --keep-caps sh -c '$loopback_command' sh"
   stress run.py --wrapper="$namespace_wrapper" --uv-args='--offline' "$RESULTS" no-network
   ```

   The wrapper uses `ip` to bring up loopback for tests that start local servers. `--map-current-user` preserves the
   current user ID, and `setpriv` drops the capabilities used to configure loopback before pytest starts.
   `unshare -rn` MUST NOT be used instead. Before relying on the result, verify the namespace and privileges:

   ```sh
   unshare -n --map-current-user --keep-caps sh -c "$loopback_command" sh \
       sh -c 'id -u; ip -brief address; sed -n "/^Cap[A-Z]/p" /proc/self/status'
   ```

   Expect the usual user ID, only loopback with a local address, and zero capability masks. Tests marked
   `network` are expected to be skipped here. A test that fails here but passes elsewhere is a finding. If the host
   cannot create the namespace, configure loopback, or drop capabilities, report the stage as not run and give the reason.
   On other platforms this stage MUST be reported as not run.

10. **Optional native modules**: the root `AGENTS.md` requires `frit.core` and `frit.frontend.cli` to keep working
    without the `frit.native` packages. `--block-native all` blocks every package found in
    `packages/frit-native-*/frit/native/`, and `--block-native NAME` blocks `frit.native.NAME` alone; an unknown name
    is rejected with the list of known names. Block them all in one run, and at `deep` depth block each on its own,
    with a label naming it:

    ```sh
    stress run.py --block-native all "$RESULTS" no-native
    stress run.py --block-native zip "$RESULTS" no-native-zip
    ```

    `--block-native all` also blocks the `frit.native` namespace, since only the native distributions provide it, so
    the run sees what an installation without any of them would see. Blocking only affects imports in the pytest
    processes. It does not hide the files of the blocked packages, and it does not affect subprocesses started by
    tests. Failures in tests that exist to exercise a native module directly, such as those under `tests/native/`,
    are expected and MUST be listed separately from failures elsewhere, which suggest a missing fallback or a missing
    skip condition. When packages are blocked one at a time, a failure of
    `tests/test_packaging.py::test_standalone_check_passes` is also expected and MUST be listed with them: the check
    it runs finds the extension modules of the installed packages from their files, and reports the blocked ones as
    failing to import.

11. **Other interpreters** (`deep` only): if a free-threaded build of a supported Python version, or another supported
    minor version, is already installed (`uv python list --only-installed`), run the suite with it through
    `stress run.py --uv-args='--isolated --python X.Y --all-extras' "$RESULTS" LABEL` (with `X.Yt` for a free-threaded
    build), with a label naming the interpreter, such as `py3.15t`. If creating the environment would download an
    interpreter or build packages from source, ask the user first. Without a free-threaded interpreter, this MUST be
    reported as a gap in coverage of the concurrency rules in the root `AGENTS.md`.

## Analysis

1. Run `stress analyze.py --timeout $TIMEOUT --output "$RESULTS/analysis.md" "$RESULTS"`, which reads the records of
   every run and saves its output to `$RESULTS/analysis.md`. It lists consistent failures, tests that are flaky within
   one configuration, tests that depend on the configuration, and tests whose slowest run took at least half of the
   timeout.
2. Collect every `leaks.txt` file. Each one lists files that tests left in the temporary or XDG base directories
   instead of their own `tmp_path`, or that bypassed the `config_home` and `cache_home` fixtures. On Windows this
   includes the application data directories, which `platformdirs` uses there instead of the XDG base directories.
3. Check `output.log` of every run for crashed xdist workers, timeouts, `ImportCycleError`, unraisable exception and
   thread exception warnings, and `ResourceWarning`, since these are often the cause of failures elsewhere in the run.
   Check them for permission errors from creating sockets too, which are environment errors as described in
   [Rules](#rules). Also check the log of every run with a nonzero exit status but no failed test for errors raised
   after the last test, such as by the cleanup of the pytest base temporary directory. The records hold no trace of
   these, so `analyze.py` does not report them, and each one is a finding.
4. Save `git status --porcelain=v1 --ignored` to `$RESULTS/git-status-after.txt` and compare it with the copy saved
   before. Any difference means that a test wrote into the repository, and is a finding.

## Triage

Every test flagged by the analysis SHOULD be triaged before reporting, cheapest step first:

1. Run the test on its own ten times (`stress run.py "$RESULTS" triage-NAME -n 0 'NODEID'`). A test that fails on its
   own is flaky in itself; one that never does depends on other tests or on load.
2. For a test that only fails under load, rerun its module under the overload configuration and compare its durations
   in the records with `$TIMEOUT`.
3. For a test that only fails in a shuffled serial run, find the test that pollutes it by bisection. The lines of that
   run's `record.jsonl` are in execution order. Write the node IDs that ran before the failing test, one per line, to
   an arguments file, and run `stress run.py "$RESULTS" bisect -n 0 '@ARGSFILE' 'NODEID'` with halves of that list,
   keeping a half that still makes the test fail. Without `--seed`, pytest runs node IDs in the order given; this MUST be
   confirmed for the arguments file with `--collect-only -q` before trusting the bisection.
4. For a configuration-dependent test, rerun it alone under the configuration it failed in, then with one change to the
   configuration at a time, until the responsible condition is known.

Triage MUST stop at identifying the cause. It MUST NOT continue into fixing it.

## Report

Write the report to `$RESULTS/report.md` and summarize it for the user. It MUST contain:

- the depth, the commit tested (`git rev-parse HEAD`), the operating system, the interpreter version, the number of
  usable logical CPUs, and the stages that were run, skipped, or could not run, with reasons;
- preexisting failures from the baseline, kept apart from the stress test findings;
- each finding, with its node ID, classification (flaky, order-dependent, load or timing dependent,
  environment-dependent, missing native fallback, leaked files, repository modified), failure rate, the cause found
  by triage or a statement that it is unknown, and an exact command that reproduces it, including any seed;
- tests close to the timeout, with their slowest duration;
- suggested fixes, clearly marked as suggestions that need the user's approval.

The full path of `$RESULTS` MUST be given to the user, since the run directories hold the logs needed to act on the
report.
