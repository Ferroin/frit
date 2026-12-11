# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Summarize the JSON lines files written by stress_plugin.py for the test-suite-stress skill.

   Usage: uv run --no-group pex-bootstrap --locked python analyze.py [--timeout SECONDS] [--slow-fraction F] [--output FILE]
          PATH...

   Each PATH is either a record file or a results directory of run.py, which stands for the record files of all of
   its runs, so that shells that do not expand wildcards for other programs, such as PowerShell, need no wildcard. The
   report is written to FILE in UTF-8 if given, as well as to standard output.

   Each test's outcome in each run is derived from its phase reports: `error` if setup or teardown failed, `failed` if
   the call failed (or an expected failure passed under strict xfail), `xfail` for expected failures, `skipped` if it was
   skipped, and `passed` otherwise. Runs are grouped by their label, so that repeated runs of one configuration share a
   label and can be told apart from runs of other configurations.

   The report lists, in order:
   - tests that did not pass in any run (consistent failures);
   - tests that both succeeded and did not in runs with the same label (flaky);
   - tests that were stable within each label, but succeeded under some labels and not others
     (configuration-dependent);
   - tests whose slowest run took at least the given fraction of the timeout (timing risks);
   - the number of runs and tests seen per label.

   Passing, skipping, and expected failures all count as succeeding, so a test that is only skipped in some runs, such
   as a network test run without network access, is not reported.
'''

from typing import TYPE_CHECKING
lazy import json
lazy import sys

lazy from argparse import ArgumentParser
lazy from collections import defaultdict
lazy from pathlib import Path

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Final

GOOD: Final = frozenset({'passed', 'skipped', 'xfail'})
RANK: Final = ('error', 'failed', 'xfail', 'skipped', 'passed')

# Each run of a label is identified by the record file it was written to.
type Outcomes = dict[str, dict[str, dict[Path, str]]]


def phase_outcome(when: str, outcome: str, xfail: bool) -> str:
    '''Map one phase report to the outcome it implies for the whole test.'''
    if outcome == 'failed':
        return 'failed' if when == 'call' else 'error'

    if xfail:
        return 'xfail'

    return 'skipped' if outcome == 'skipped' else 'passed'


def load(paths: Iterable[Path]) -> tuple[Outcomes, dict[str, float]]:
    '''Read the records, returning outcomes by test, label, and run, and the slowest total duration of each test.'''
    outcomes: Outcomes = defaultdict(lambda: defaultdict(dict))
    durations: dict[tuple[Path, str], float] = defaultdict(float)

    for path in paths:
        with open(path, encoding='utf-8') as f:
            for line in f:
                r = json.loads(line)
                runs = outcomes[r['nodeid']][r['label']]
                new = phase_outcome(r['when'], r['outcome'], r['xfail'])
                old = runs.get(path, 'passed')
                runs[path] = min(old, new, key=RANK.index)
                durations[path, r['nodeid']] += r['duration']

    slowest: dict[str, float] = defaultdict(float)

    for (_, nodeid), duration in durations.items():
        slowest[nodeid] = max(slowest[nodeid], duration)

    return outcomes, slowest


def mixed(outcomes: Iterable[str]) -> bool:
    '''Return whether the outcomes include both a good and a bad outcome.'''
    kinds = {o in GOOD for o in outcomes}
    return len(kinds) > 1


def describe(runs: dict[str, dict[Path, str]]) -> str:
    '''Describe the outcome counts of a test for each label.'''
    parts = []

    for label in sorted(runs):
        counts: dict[str, int] = defaultdict(int)

        for outcome in runs[label].values():
            counts[outcome] += 1

        parts.append(f'{label}: ' + ', '.join(f'{counts[o]} {o}' for o in RANK if counts[o]))

    return '; '.join(parts)


def main(argv: list[str]) -> int:
    parser = ArgumentParser(description='Summarize test-suite-stress records.')
    parser.add_argument('--timeout', type=float, default=30.0, help='per-test timeout in seconds (default: 30)')
    parser.add_argument('--slow-fraction', type=float, default=0.5, help='fraction of the timeout to flag (default: 0.5)')
    parser.add_argument('--output', type=Path, default=None, help='also write the report to this file')
    parser.add_argument('paths', nargs='+', type=Path, metavar='PATH', help='record file or results directory')
    args = parser.parse_args(argv)
    records = [record for path in args.paths for record in (sorted(path.glob('runs/*/record.jsonl')) if path.is_dir() else (path,))]

    outcomes, slowest = load(records)
    consistent, flaky, dependent = [], [], []

    for nodeid in sorted(outcomes):
        runs = outcomes[nodeid]
        seen = {o for label in runs.values() for o in label.values()}

        # Differences between good outcomes, such as a test skipped only without network access, are not findings.
        if not seen & GOOD:
            consistent.append(nodeid)
        elif any(mixed(label.values()) for label in runs.values()):
            flaky.append(nodeid)
        elif mixed(seen):
            dependent.append(nodeid)

    threshold = args.timeout * args.slow_fraction
    slow = sorted((n for n, d in slowest.items() if d >= threshold), key=lambda n: -slowest[n])

    sections = (
        ('Consistent failures', consistent, False),
        ('Flaky within a configuration', flaky, False),
        ('Configuration-dependent', dependent, False),
        (f'Timing risks (slowest run >= {threshold:g}s)', slow, True),
    )

    out: list[str] = []

    for title, nodeids, timing in sections:
        out.append(f'## {title}: {len(nodeids)}\n\n')

        for nodeid in nodeids:
            detail = f'{slowest[nodeid]:.2f}s' if timing else describe(outcomes[nodeid])
            out.append(f'- `{nodeid}`: {detail}\n')

        out.append('\n')

    runs_by_label: dict[str, set[Path]] = defaultdict(set)
    tests_by_label: dict[str, set[str]] = defaultdict(set)

    for nodeid, runs in outcomes.items():
        for label, by_run in runs.items():
            runs_by_label[label].update(by_run)
            tests_by_label[label].add(nodeid)

    out.append('## Runs\n\n')

    for label in sorted(runs_by_label):
        out.append(f'- {label}: {len(runs_by_label[label])} run(s), {len(tests_by_label[label])} test(s)\n')

    report = ''.join(out)
    sys.stdout.write(report)

    if args.output is not None:
        args.output.write_text(report, encoding='utf-8')

    return 1 if consistent or flaky or dependent else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
