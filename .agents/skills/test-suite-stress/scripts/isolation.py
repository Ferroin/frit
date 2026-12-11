# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Run every test module on its own for the test-suite-stress skill.

   Usage, from the repository root: isolation.py [--jobs N] RESULTS_DIR

   Each module under `tests/` is run in one pytest process with `-n 0` through run.py, under the label `isolation`, N
   at a time (default 8). The summary line of each run is written to RESULTS_DIR/isolation.txt, prefixed with the
   module and sorted by it, and the lines of runs that did not exit with status 0 are also printed. Exits with status 1
   if any run did not.
'''

lazy import sys

lazy from argparse import ArgumentParser
lazy from concurrent.futures import ThreadPoolExecutor
lazy from pathlib import Path

lazy from run import RunOptions, UsageError, check_root, prepare_results, run_once


def main(argv: list[str]) -> int:
    parser = ArgumentParser(description='Run every test module on its own.')
    parser.add_argument('--jobs', type=int, default=8, help='runs at a time (default: 8)')
    parser.add_argument('results', type=Path)
    args = parser.parse_args(argv)
    root = Path.cwd()

    try:
        check_root(root)
        results = prepare_results(args.results, root)
    except UsageError as e:
        parser.error(str(e))

    modules = sorted(path.relative_to(root).as_posix() for path in (root / 'tests').rglob('test_*.py'))

    def isolate(module: str) -> tuple[int, str]:
        status, summary = run_once(root, results, 'isolation', ('-n', '0', module), RunOptions())
        return status, f'{module}: {summary}'

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        outcomes = list(pool.map(isolate, modules))

    (results / 'isolation.txt').write_text(''.join(f'{line}\n' for _, line in outcomes), encoding='utf-8')
    failed = [line for status, line in outcomes if status != 0]
    sys.stdout.writelines(f'{line}\n' for line in failed)
    sys.stdout.write(f'{len(modules)} module(s), {len(failed)} with a nonzero exit status; see {results / "isolation.txt"}\n')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
