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
  scratchpad or session temporary directory if it has one, otherwise one created with `mktemp -d`. `run.sh` refuses
  a directory inside the repository.
- Every run MUST go through `scripts/run.sh`, so that it is recorded, isolated from the user's configuration, cache,
  and temporary directories, and checked for leaked files.
- Stages SHOULD be run one at a time, since the load of one stage changes the timing of another. Only the module
  isolation stage runs several pytest processes at once, on purpose.
- New Python interpreters MUST NOT be downloaded, and new virtual environments that need packages built from source
  MUST NOT be created, without asking the user first. Building the development dependencies from source can take many
  minutes.
- Tests that need network access MUST NOT be given credentials. In particular the RetroAchievements API key from the
  local rules MUST NOT be passed to any run.
- A stage that cannot run on the current platform, such as the network isolation stage without `unshare`, MUST be
  reported as not run, with the reason, rather than silently dropped.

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

The baseline takes about a minute on a 32-thread machine, so `standard` takes roughly half an hour and `deep` a few
hours. The expected duration SHOULD be stated to the user before starting a `deep` stress test.

## Preparation

1. Follow the worktree and branch rules that apply to the agent, then read the `AGENTS.md` files listed above if they
   are not already loaded.
2. From the repository root, run `uv sync --no-group pex-bootstrap --all-extras` and confirm with `.venv/bin/python -VV` that the interpreter is
   the one required for the primary development environment.
3. Save `git status --porcelain=v1 --ignored` to `$RESULTS/git-status-before.txt`.
4. Read the `timeout` value from `[tool.pytest.ini_options]` in `pyproject.toml`; it is called `$TIMEOUT` below.
5. Set `RUN=.agents/skills/test-suite-stress/scripts/run.sh` and `ANALYZE=.agents/skills/test-suite-stress/scripts/analyze.py`.
   All commands below are run from the repository root.

`run.sh RESULTS LABEL [PYTEST_ARGS...]` runs the suite once and prints one summary line. Its header comment documents
the `STRESS_*` variables that change how the suite is run and the files it leaves in `$RESULTS/runs/LABEL.N/`. The
pytest plugin it loads, `scripts/stress_plugin.py`, adds `--stress-seed` to shuffle the tests and `--stress-block` to
make a module unimportable. Runs that share a label are treated as repeats of one configuration by `analyze.py`, so a
label MUST name exactly one configuration.

## Stages

1. **Baseline**: `$RUN $RESULTS baseline`. This is the configuration of the required pytest check. Its failures are
   preexisting failures, and are reported as such rather than as stress test findings.

2. **Repetition**: `$RUN $RESULTS baseline` again, for the number of runs in the table. Tests that fail in only some
   of these runs are flaky under the normal configuration.

3. **Overload**: `$RUN $RESULTS overload -n $W --maxprocesses $W`, where `$W` is twice the number of logical CPUs
   (`nproc`). This exposes tests whose timing or timeouts depend on the machine being otherwise idle.

4. **Serial**: `$RUN $RESULTS serial -n 0`. Tests are run in one process in collection order, which exposes tests that
   rely on running in a fresh worker process.

5. **Shuffled order**: `$RUN $RESULTS shuffled-serial -n 0 --stress-seed $SEED` and
   `$RUN $RESULTS shuffled-parallel --stress-seed $SEED`, each with a new random seed per run (for example from
   `od -An -N4 -tu4 /dev/urandom`). Every seed used MUST be recorded, since it is needed to reproduce a failure.

6. **Distribution modes**: `$RUN $RESULTS dist-load --dist load`, `$RUN $RESULTS dist-loadfile --dist loadfile`, and
   `$RUN $RESULTS two-workers -n 2`. These group tests into workers differently from the default.

7. **Module isolation**: run every test module on its own, eight at a time, so that a module that only passes because
   another module ran first in the same process is found:

   ```sh
   find tests -name 'test_*.py' | sort |
       xargs -P 8 -I '{}' "$RUN" "$RESULTS" isolation -n 0 '{}' > "$RESULTS/isolation.txt"
   ```

   An exit status of 5 means that a module collected no tests, which is itself worth reporting.

8. **Environment perturbation**: runs with interpreter development mode, resource warnings as errors, and unusual
   time zones, locales, hash seeds, and umask. Each variant has its own label. The `quick` depth runs the first
   variant, `standard` the first two, and `deep` all four:

   ```sh
   STRESS_PYTHON_FLAGS='-X dev' STRESS_ENV='TZ=Pacific/Chatham LC_ALL=C PYTHONHASHSEED=1' \
       $RUN $RESULTS env-dev-c -W error::ResourceWarning
   STRESS_ENV='TZ=America/St_Johns LC_ALL=C.UTF-8 PYTHONHASHSEED=4294967295' $RUN $RESULTS env-utf8
   (umask 077 && STRESS_ENV='TZ=Pacific/Kiritimati PYTHONHASHSEED=2' $RUN $RESULTS env-umask077)
   STRESS_PYTHON_FLAGS='-X dev' STRESS_ENV='TZ=UTC LANG=C PYTHONHASHSEED=3' $RUN $RESULTS env-dev-utc -n 0
   ```

   Before using a locale, confirm with `locale -a` that it is installed.

9. **Network isolation** (Linux only): `tests/AGENTS.md` requires the suite to pass without network access.

   ```sh
   STRESS_WRAPPER='unshare -n --map-current-user' STRESS_UV_ARGS='--offline' $RUN $RESULTS no-network
   ```

   `--map-current-user` keeps the tests running as the current user without capabilities, so that tests of permission
   errors behave as usual; `unshare -rn` MUST NOT be used instead. Before relying on the result, confirm that
   `unshare -n --map-current-user sh -c 'id -u; cat /proc/net/dev'` prints the usual user ID and only the loopback
   interface. Tests marked `network` are expected to be skipped here, and any test that fails here but passes elsewhere
   is a finding.

10. **Optional native modules**: the root `AGENTS.md` requires `frit.core` and `frit.frontend.cli` to keep working
    without the `frit.native` packages. From the repository root, derive the import names from the distribution
    directory names, mapping `frit-native-7z` to `frit.native.seven_zip`. Block them all in one run, and at `deep` depth block each on its own:

    ```sh
    (
        set --
        for manifest in packages/frit-native-*/pyproject.toml; do
            package=${manifest%/pyproject.toml}
            module=${package##*/frit-native-}
            case "$module" in
                7z) module=seven_zip ;;
            esac
            module=frit.native.$module
            set -- "$@" --stress-block "$module"
        done
        $RUN $RESULTS no-native "$@"
    )
    $RUN $RESULTS no-native-zip --stress-block frit.native.zip
    ```

    Blocking only affects the pytest processes, not subprocesses started by tests. Failures in tests that exist to
    exercise a native module directly, such as those under `tests/native/`, are expected and MUST be listed separately
    from failures elsewhere, which suggest a missing fallback or a missing skip condition.

11. **Other interpreters** (`deep` only): if a free-threaded build of a supported Python version, or another supported
    minor version, is already installed (`uv python list --only-installed`), run the suite with it through
    `STRESS_UV_ARGS='--isolated --python X.Y --all-extras'` (with `X.Yt` for a free-threaded build). If creating the
    environment would download an interpreter or build packages from source, ask the user first. Without a
    free-threaded interpreter, this MUST be reported as a gap in coverage of the concurrency rules in the root
    `AGENTS.md`.

## Analysis

1. Run `uv run --no-group pex-bootstrap --locked python $ANALYZE --timeout $TIMEOUT $RESULTS/runs/*/record.jsonl`, and save its output to
   `$RESULTS/analysis.md`. It lists consistent failures, tests that are flaky within one configuration, tests that
   depend on the configuration, and tests whose slowest run took at least half of the timeout.
2. Collect every `leaks.txt` file. Each one lists files that tests left in the temporary or XDG base directories
   instead of their own `tmp_path`, or that bypassed the `config_home` and `cache_home` fixtures.
3. Check `output.log` of every run for crashed xdist workers, timeouts, `ImportCycleError`, unraisable exception and
   thread exception warnings, and `ResourceWarning`, since these are often the cause of failures elsewhere in the run.
4. Save `git status --porcelain=v1 --ignored` to `$RESULTS/git-status-after.txt` and compare it with the copy saved
   before. Any difference means that a test wrote into the repository, and is a finding.

## Triage

Every test flagged by the analysis SHOULD be triaged before reporting, cheapest step first:

1. Run the test on its own ten times (`$RUN $RESULTS triage-NAME -n 0 'NODEID'`). A test that fails on its own is
   flaky in itself; one that never does depends on other tests or on load.
2. For a test that only fails under load, rerun its module under the overload configuration and compare its durations
   in the records with `$TIMEOUT`.
3. For a test that only fails in a shuffled serial run, find the test that pollutes it by bisection. The lines of that
   run's `record.jsonl` are in execution order. Write the node IDs that ran before the failing test, one per line, to
   an arguments file, and run `$RUN $RESULTS bisect -n 0 @ARGSFILE 'NODEID'` with halves of that list, keeping a half
   that still makes the test fail. Without `--stress-seed`, pytest runs node IDs in the order given; this MUST be
   confirmed for the arguments file with `--collect-only -q` before trusting the bisection.
4. For a configuration-dependent test, rerun it alone under the configuration it failed in, then with one change to the
   configuration at a time, until the responsible condition is known.

Triage MUST stop at identifying the cause. It MUST NOT continue into fixing it.

## Report

Write the report to `$RESULTS/report.md` and summarize it for the user. It MUST contain:

- the depth, the commit tested (`git rev-parse HEAD`), the interpreter version, `nproc`, and the stages that were run,
  skipped, or could not run, with reasons;
- preexisting failures from the baseline, kept apart from the stress test findings;
- each finding, with its node ID, classification (flaky, order-dependent, load or timing dependent,
  environment-dependent, missing native fallback, leaked files, repository modified), failure rate, the cause found
  by triage or a statement that it is unknown, and an exact command that reproduces it, including any seed;
- tests close to the timeout, with their slowest duration;
- suggested fixes, clearly marked as suggestions that need the user's approval.

The full path of `$RESULTS` MUST be given to the user, since the run directories hold the logs needed to act on the
report.
