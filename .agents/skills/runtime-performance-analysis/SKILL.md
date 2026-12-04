---
name: runtime-performance-analysis
description: >-
  Run a detailed runtime performance analysis of frit's user-facing code paths, through the frontends (the CLI and the
  MCP server) and directly through the public Python APIs, using both synthetic and real test data, and write the
  results to a dated Markdown report without changing the repository. Use only when the user explicitly asks for a
  performance analysis, benchmarking, or profiling of frit.
---

# Runtime performance analysis

This skill measures how fast frit does the work its users ask of it, finds where the time and memory go, and reports
the results. It gives the outline of the process, not a fixed list of benchmarks: the agent chooses the workloads from
what the code currently offers, guided by the rules below. It finds problems; it does not fix them.

## Rules

- The repository MUST NOT be modified by this skill. Code, tests, configuration, and `.gitignore` MUST NOT be changed,
  and nothing MUST be committed. Benchmark scripts, generated data, caches, profiles, and logs MUST be kept in a work
  directory outside the repository, called `$WORK` below: the agent's scratchpad or session temporary directory if it
  has one, otherwise one created with `mktemp -d`. Fixes and optimizations suggested by the findings require separate
  approval from the user, as described in the root `AGENTS.md`.
- Trial changes to the code, made to confirm that an optimization helps, MUST be made only in a separate prototype
  worktree as the local rules for prototyping require, MUST NOT be committed, and MUST be reported as trials.
- Every rule in the root `AGENTS.md` and in `tests/AGENTS.md` that concerns the development environment MUST be
  followed. Measurements MUST use the primary development environment, and its interpreter version MUST be verified
  before the first measurement.
- Measurements MUST focus on user-facing runtime code paths: commands of `frit.frontend.cli`, tools of
  `frit.frontend.mcp`, and the public (non-underscore, documented) Python APIs of `frit.core` and `frit.config` that a
  library user would call. Internal helpers MAY be profiled to explain a result, but MUST NOT be benchmarked as
  workloads of their own. The test suite itself MUST NOT be used as a benchmark.
- Every run MUST be isolated from the user's own configuration and cache, for example by pointing the XDG base
  directories at `$WORK`, and caches MUST be cleared or kept warm deliberately, with the state recorded for each
  measurement.
- Real test data MUST be read in place and MUST NOT be modified, moved, or copied into the repository. Any outputs a
  workload writes, such as converted files or new DATs, MUST go to `$WORK`. The local rules on test data apply.
- Network access MUST NOT be part of a measured workload unless the user asks for it. If it is, the rate limits and
  credential rules in the local rules MUST be followed, and network time MUST be reported separately from local time.
- New tools and dependencies MUST NOT be installed without asking the user. Profilers already available, such as
  `cProfile`, `tracemalloc`, `perf`, `/usr/bin/time -v`, `hyperfine`, or `py-spy`, MAY be used; which were used MUST be
  recorded.
- Each number in the report MUST come from a measurement made in this run. Estimates, extrapolations, and results from
  earlier reports MUST be marked as such.

## Inputs from the user

Before starting, the agent MUST know:

1. **Where real test data is.** If the user has not named a local source of real ROMs, DATs, patches, or other inputs,
   the agent MUST ask for one, mentioning any locations the local rules already describe. The user MAY decline; the
   analysis then runs with synthetic data only, and the report MUST say so prominently in its summary and in its
   description of the workloads.
2. **Where to write the report.** If the user has not named a directory, the agent MUST ask for one. The report MUST NOT
   be written inside a worktree of the repository unless the user explicitly asks for that.
3. **Anything to focus on or skip** (OPTIONAL), such as a frontend, a format family, or a particular command. Without
   it, the analysis covers the whole user-facing surface at the breadth described below.

These questions SHOULD be asked together, once, before any measurement. When running non-interactively and the
answers are not given, the agent MUST proceed with synthetic data only and write the report to `$WORK`, and MUST state
both in the report.

## Process

### 1. Preparation

1. Follow the worktree and branch rules that apply to the agent, then run `uv sync --all-extras` and confirm the
   interpreter with `.venv/bin/python -VV`.
2. Record the environment: the commit (`git rev-parse HEAD`), whether the worktree is clean, the interpreter build
   (including whether the GIL is enabled), the installed `frit.native` packages, the OS and kernel, the CPU model,
   `nproc`, total memory, and the file system the data lives on.
3. Check that the machine is otherwise idle enough to measure. Load from other processes SHOULD be noted and, if
   heavy, reported to the user before continuing.

### 2. Survey the user-facing surface

Build an inventory of what users can do, from the CLI help text and `doc/user/cli/`, the MCP server's tool list and
`doc/user/mcp/`, and the public APIs in the docstrings of `frit.core` and `frit.config`. Group it into workloads by the
kind of work done, for example identifying and describing ROMs, hashing and verifying, matching against DATs and
building or loading DAT indexes, reading containers and archives, converting and recompressing, applying and creating
patches, and cache use. Every group SHOULD be covered by at least one workload; groups left out MUST be listed in the
report with the reason.

### 3. Assemble test data

- **Synthetic data** SHOULD be generated in `$WORK` to control size and shape precisely: from tiny inputs, where
  startup and detection dominate, to inputs large enough that throughput dominates, and from single files to large
  batches and deep directory trees. Synthetic data SHOULD also cover the awkward cases a real collection holds, such as
  nested containers, highly compressible and incompressible data, and many small files. Fixtures from `tests/` MAY be
  reused as inputs.
- **Real data** SHOULD be sampled for variety rather than volume: many platforms, every container and compression
  format available, the smallest and largest files of each, and both small and very large DATs. The sample MUST be
  described in the report by platform, format, count, and total size, never by individual titles.

### 4. Measure

For each workload:

1. Measure it through every path a user can take to it: the CLI, the MCP server (through a real MCP client session
   over its transport, not by calling the tool functions directly), and the public Python API. Differences between
   these paths are themselves findings.
2. Separate fixed costs from per-item costs: process startup and import time, plugin and format registration,
   configuration loading, and first use of each cache, versus the time per file or per byte.
3. Repeat each measurement enough times to judge its spread (at least three, more for short runs), report the median
   and the spread, and discard warm-up runs only when cold-start time is measured separately.
4. Record wall time, CPU time, and peak memory (of the whole process tree for worker processes), and the throughput
   where it applies.
5. Vary the conditions that users control and that the code claims to use: `concurrency.readers` and
   `concurrency.workers` (see `doc/user/CONFIG.md`) and cold and warm caches. The native extensions and free-threading
   are compared separately, as described in the next sections.
6. Check that the output is the same under every condition. A speed-up that changes the output is a bug, not an
   optimization.

### 5. Compare with and without the native extensions

The `frit.native` packages are optional, and frit is required to keep working without them, with reduced performance
or functionality where that cannot be avoided. Their effect MUST be measured explicitly:

1. List the installed `frit.native` packages
   (`uv run python -c 'import frit.native, pkgutil; print([m.name for m in pkgutil.iter_modules(frit.native.__path__)])'`),
   which can differ from the source directories (`frit.native.seven_zip` is installed as `frit.native.7z`), and, for
   each, find the user-facing workloads whose code paths use it and what frit falls back to without it.
2. Run every workload that uses a native package at least twice under otherwise identical conditions: with all native
   packages available, and with all of them disabled. Each workload that uses more than one package SHOULD also be run
   with each of those packages disabled on its own, so that the effect of each is known.
3. A package MUST be disabled by making it unimportable in every process the workload runs in, including worker
   processes and the MCP server, for example with an import blocker installed through a `sitecustomize` module in
   `$WORK`, or with a separate environment that lacks the package. The installed packages and `.venv` MUST NOT be
   modified to do this. Before trusting a disabled run, the agent MUST confirm in that run that the package was really
   unavailable and that the fallback path, not the native code, was taken.
4. The comparison MUST include the fixed costs as well as the per-item costs, since native packages change import
   time, and MUST use the same inputs, cache state, and concurrency settings on both sides.
5. The output MUST be the same with and without each package, except where a feature is documented as needing it.
   Workloads that fail or lose features without a package MUST be listed with the error or the missing feature.
   Unexpected differences are correctness findings.
6. Fallback paths that are much slower than the native path, or that scale worse with input size or concurrency,
   SHOULD be investigated like any other slow workload. Native paths that are no faster than the fallback, or slower,
   are findings as well.

### 6. Compare with and without free-threading

frit is required to be thread safe on free-threaded builds, and its reader threads can only run Python code in
parallel there, so the effect of free-threading SHOULD be measured whenever it is possible:

1. Find the newest supported free-threaded build of the same minor version as the primary interpreter, or failing
   that the newest supported free-threaded build of any minor version, with `uv python list --only-installed`. If none
   is installed, or creating its environment would download an interpreter or build packages from source, the agent
   MUST ask the user before doing so. If no free-threaded build can be used, the comparison MUST be reported as not
   run, with the reason.
2. Run it through `uv run --locked --isolated --python X.Yt --all-extras`, which leaves `.venv` unchanged, and confirm
   in each run that the GIL is really disabled (`sys._is_gil_enabled()` returns `False`), since importing an extension
   that does not support free-threading can enable it again. A run in which the GIL was enabled MUST NOT be reported as
   a free-threaded result, and the module that enabled it MUST be reported.
3. Compare it with a GIL-enabled build of the same minor version when one is available, so that the difference is
   caused by free-threading alone; a comparison with a different minor version MUST be labelled as such. If the same
   free-threaded build can be run with `PYTHON_GIL=1`, that SHOULD also be measured, to separate the cost of the
   free-threaded build itself from the effect of running threads in parallel.
4. Run the workloads that use reader threads, worker processes, or both, with the same inputs, cache state, and
   settings on both sides, and sweep `concurrency.readers` from one thread up to `nproc`, so that the single-thread
   overhead of the free-threaded build and its scaling with threads are both visible. Native extensions that are not
   available for, or not compatible with, the free-threaded build MUST be recorded, since they change what is compared.
5. The output MUST be the same on both builds. Differences, crashes, deadlocks, and hangs are correctness findings and
   MUST be reported with the command that reproduces them.
6. Workloads that do not scale on the free-threaded build when they should, such as those limited by lock contention
   or by code that serializes work, SHOULD be investigated like any other slow workload.

### 7. Investigate

For the slowest workloads, the worst scaling, and every surprising result, profile to find where the time or memory
goes, down to the responsible function or native call. The investigation SHOULD name the cause and estimate how much
could be gained; it MAY confirm a promising idea with a trial as described in the rules, measuring it the same way as
the baseline.

## Report

Write the report to the directory the user chose, named
`runtime-performance-YYYY-MM-DD-<agent>.md`, where `YYYY-MM-DD` is the date the analysis finished and `<agent>` is a
short lowercase identifier of the AI that ran it, naming both the agent and the model, for example
`claude-opus-5-5` or `codex-gpt-5`. An existing file MUST NOT be overwritten; add a numeric suffix instead. The report
MUST contain:

- a summary of the most important findings, first, including a prominent statement if no real test data was used;
- the environment recorded in preparation, the agent and model that ran the analysis, and the tools used to measure;
- the workloads, the test data (synthetic and real, described as above), and the surface groups that were not covered,
  with reasons;
- results per workload and per path (CLI, MCP, Python API), with the conditions varied, as tables of medians and
  spread, wall and CPU time, peak memory, and throughput;
- the scaling observed with input size, batch size, and concurrency settings;
- a native extension comparison: for each `frit.native` package, the workloads it affects, the results with and
  without it side by side with the speed-up and the change in peak memory and fixed costs, how it was disabled and how
  that was confirmed, and any failures, lost features, or output differences without it;
- a free-threading comparison: the builds compared and how the GIL state was confirmed, the results on each side by
  workload and reader count with the single-thread overhead and the scaling, any native extensions that were missing
  or re-enabled the GIL, and any failures or output differences; or a statement that it was not run, with the reason;
- the investigation of each finding: its cause, the evidence, and the expected gain, with trial results marked as
  trials;
- correctness problems found while measuring, such as output that differs between conditions, kept apart from the
  performance findings;
- suggested optimizations, ranked by expected benefit against cost, clearly marked as suggestions that need the user's
  approval;
- the commands needed to reproduce the main measurements, and the full path of `$WORK`, which holds the scripts and raw
  results.

If the analysis was started from an interactive chat, the agent MUST also reply with a short summary of the results:
the main findings, whether real data was used, and the full path of the report.
