# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Run the test suite once for the test-suite-stress skill.

   Usage, from the repository root: run.py [OPTIONS] RESULTS_DIR LABEL [PYTEST_ARGS...]

   Options MUST come before RESULTS_DIR; everything after LABEL is passed to pytest. Each run gets its own directory,
   RESULTS_DIR/runs/LABEL.N, holding:
     output.log    the pytest output
     record.jsonl  the per-test record written by stress_plugin.py
     basetemp/     the pytest base temporary directory
     tmp/          the temporary directory the tests ran with (TMPDIR, and also TEMP and TMP on Windows)
     xdg/          the XDG base directories the tests ran with
     appdata/      on Windows only, the roaming (APPDATA) and local (LOCALAPPDATA) application data directories the
                   tests ran with, which platformdirs also uses there
     leaks.txt     anything the tests left in tmp/, xdg/, or appdata/, which should all be left empty, if they left
                   anything
     command.txt   the command that was run

   These options change how the suite is run:
     --wrapper CMD         command prefix wrapped around uv, such as 'unshare -n --map-current-user'
     --uv-args ARGS        extra arguments for `uv run`, such as '--offline'
     --python-flags FLAGS  interpreter options, such as '-X dev'
     --env NAME=VALUE      extra environment variable for the tests, such as 'TZ=UTC'; may be repeated
     --umask MODE          octal umask for the tests, such as 077; not supported on Windows
     --seed SEED           shuffle the tests with this seed, or with a new random seed if SEED is `random`
     --overload FACTOR     run FACTOR times as many workers as there are usable logical CPUs
     --block-native NAME   make the frit.native.NAME package unimportable, or, if NAME is `all`, every frit.native
                           package and the frit.native namespace itself, as without any of them installed; may be
                           repeated

   CMD, ARGS, and FLAGS are split into words with POSIX shell rules. Prints one summary line and exits with the pytest
   exit status.
'''

import re
import sys

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
lazy import os
lazy import secrets
lazy import shlex

# Only uv and the wrapper command given on the command line are run, never through a shell.
lazy import subprocess  # nosec B404

lazy from argparse import REMAINDER, ArgumentParser

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

SCRIPTS: Final = Path(__file__).resolve().parent
WINDOWS: Final = sys.platform == 'win32'
LABEL_PATTERN: Final = re.compile(r'[A-Za-z0-9_.-]+')
SUMMARY_PATTERN: Final = re.compile(r'^(?:=+ )?[0-9]+ (?:passed|failed|error|skipped|deselected)|no tests ran')

# Directories, relative to the run directory, that the tests are pointed at and that are checked for leaked files, each
# with the environment variables naming it. The XDG variables are also set on Windows, since some database plugins honor
# them on every platform, and platformdirs uses the application data directories there instead.
XDG_HOMES: Final = (
    ('xdg/cache', ('XDG_CACHE_HOME',)),
    ('xdg/config', ('XDG_CONFIG_HOME',)),
    ('xdg/data', ('XDG_DATA_HOME',)),
    ('xdg/state', ('XDG_STATE_HOME',)),
)
WINDOWS_HOMES: Final = (
    ('tmp', ('TMPDIR', 'TEMP', 'TMP')),
    *XDG_HOMES,
    ('appdata/roaming', ('APPDATA', 'WIN_PD_OVERRIDE_APPDATA')),
    ('appdata/local', ('LOCALAPPDATA', 'WIN_PD_OVERRIDE_LOCAL_APPDATA')),
)
POSIX_HOMES: Final = (('tmp', ('TMPDIR',)), *XDG_HOMES)


class UsageError(Exception):
    '''Raised for invalid arguments to run.py.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class RunOptions:
    '''How to run the suite, other than the pytest arguments.'''
    wrapper: tuple[str, ...] = ()
    uv_args: tuple[str, ...] = ()
    python_flags: tuple[str, ...] = ()
    env: tuple[str, ...] = ()
    umask: int | None = None
    seed: int | None = None
    blocked: tuple[str, ...] = ()


def native_modules(root: Path) -> tuple[str, ...]:
    '''Return the names of the packages in the `frit.native` namespace provided by the distributions in the repository.'''
    return tuple(sorted(
        path.name for path in root.glob('packages/frit-native-*/frit/native/*')
        if path.is_dir() and not path.name.startswith(('_', '.'))
    ))


def blocked_modules(root: Path, names: Sequence[str]) -> tuple[str, ...]:
    '''Map --block-native values to the modules to block.

       `all` also blocks the `frit.native` namespace package, which is only provided by the native distributions, so
       that the run sees what an installation without any of them would see.
    '''
    available = native_modules(root)
    blocked: list[str] = []

    for name in names:
        if name == 'all':
            blocked.extend(('', *available))
        elif name in available:
            blocked.append(name)
        else:
            raise UsageError(f'unknown frit.native package {name!r}; known packages: {", ".join(available)}')

    return tuple(f'frit.native.{name}' if name else 'frit.native' for name in dict.fromkeys(blocked))


def check_root(root: Path) -> None:
    '''Raise UsageError unless root looks like the repository root.'''
    if not (root / 'pyproject.toml').is_file() or not (root / 'tests').is_dir():
        raise UsageError('must be run from the repository root')


def prepare_results(results: Path, root: Path) -> Path:
    '''Create the results directory if needed, returning its absolute path. It MUST be outside the repository.'''
    results = results.resolve()

    if Path(os.path.normcase(results)).is_relative_to(os.path.normcase(root.resolve())):
        raise UsageError('RESULTS_DIR must be outside the repository')

    results.joinpath('runs').mkdir(parents=True, exist_ok=True)
    return results


def new_run_directory(results: Path, label: str) -> Path:
    '''Create and return the next free run directory for label.'''
    if not LABEL_PATTERN.fullmatch(label):
        raise UsageError("LABEL may only contain letters, digits, '_', '.', and '-'")

    n = 1

    # mkdir fails if the directory exists, so concurrent runs with one label still get distinct directories.
    while True:
        run = results / 'runs' / f'{label}.{n}'

        try:
            run.mkdir()
        except FileExistsError:
            n += 1
        else:
            return run


def command_line(command: Sequence[str]) -> str:
    '''Quote a command for the platform's usual shell.'''
    return subprocess.list2cmdline(command) if WINDOWS else shlex.join(command)


def summarize(log: Path) -> str | None:
    '''Return the last pytest summary line in the log, without its decoration.'''
    summary = None

    with open(log, encoding='utf-8', errors='replace') as f:
        for line in f:
            if SUMMARY_PATTERN.match(line):
                summary = line.strip().strip('=').strip()

    return summary


def run_once(root: Path, results: Path, label: str, pytest_args: Sequence[str], options: RunOptions) -> tuple[int, str]:
    '''Run the suite once, returning the pytest exit status and a one-line summary of the run.'''
    if options.umask is not None and WINDOWS:
        raise UsageError('--umask is not supported on Windows')

    run = new_run_directory(results, label)
    homes = WINDOWS_HOMES if WINDOWS else POSIX_HOMES
    env: list[str] = []

    for directory, names in homes:
        path = run / directory
        path.mkdir(parents=True)
        env.extend(f'{name}={path}' for name in names)

    launcher: list[str] = [str(SCRIPTS / 'launch.py')]

    if options.umask is not None:
        launcher.append(f'--umask={options.umask:o}')

    launcher.extend(f'--env={assignment}' for assignment in (*env, *options.env))

    seed_args = () if options.seed is None else (f'--stress-seed={options.seed}',)
    block_args = tuple(f'--stress-block={module}' for module in options.blocked)
    command = (
        *options.wrapper, 'uv', 'run', '--no-group', 'pex-bootstrap', '--locked', *options.uv_args, 'python', *launcher, '--',
        *options.python_flags, '-m', 'pytest', '-p', 'stress_plugin', '-p', 'no:cacheprovider', '-rfE',
        f'--basetemp={run / "basetemp"}', f'--stress-record={run / "record.jsonl"}', f'--stress-label={label}',
        *seed_args, *block_args, *pytest_args,
    )

    (run / 'command.txt').write_text(f'{command_line(command)}\n', encoding='utf-8')

    # The virtual environment of the calling `uv run`, if any, MUST NOT leak into one selected with --uv-args.
    child_env = {name: value for name, value in os.environ.items() if name not in {'VIRTUAL_ENV', 'VIRTUAL_ENV_PROMPT'}}

    with open(run / 'output.log', 'wb') as log:
        status = subprocess.run(  # nosec B603
            command, cwd=root, env=child_env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, check=False,
        ).returncode

    leaks = sorted(str(entry) for directory, _ in homes for entry in (run / directory).iterdir())

    if leaks:
        (run / 'leaks.txt').write_text(''.join(f'{leak}\n' for leak in leaks), encoding='utf-8')

    summary = summarize(run / 'output.log') or 'no pytest summary, see output.log'
    seed = '' if options.seed is None else f'; seed {options.seed}'
    return status, f'{run.name}: exit {status}; {summary}; {len(leaks)} leaked path(s){seed}'


def parser() -> ArgumentParser:
    '''Return the argument parser for run.py.'''
    p = ArgumentParser(description='Run the test suite once for the test-suite-stress skill.')
    p.add_argument('--wrapper', type=shlex.split, default=[], help='command prefix wrapped around uv')
    p.add_argument('--uv-args', type=shlex.split, default=[], help='extra arguments for uv run')
    p.add_argument('--python-flags', type=shlex.split, default=[], help='interpreter options')
    p.add_argument('--env', action='append', default=[], metavar='NAME=VALUE', help='extra environment variable for the tests')
    p.add_argument('--umask', type=lambda value: int(value, 8), default=None, help='octal umask for the tests')
    p.add_argument('--seed', default=None, help='shuffle seed, or "random"')
    p.add_argument('--overload', type=int, default=None, metavar='FACTOR', help='workers per usable logical CPU')
    p.add_argument('--block-native', action='append', default=[], metavar='NAME', help='frit.native package to block, or "all"')
    p.add_argument('results', type=Path)
    p.add_argument('label')
    p.add_argument('pytest_args', nargs=REMAINDER)
    return p


def main(argv: list[str]) -> int:
    p = parser()
    args = p.parse_args(argv)
    root = Path.cwd()

    try:
        for assignment in args.env:
            if '=' not in assignment or assignment.startswith('='):
                raise UsageError(f'--env needs NAME=VALUE, not {assignment!r}')

        if args.seed is None:
            seed = None
        elif args.seed == 'random':
            seed = secrets.randbits(32)
        elif args.seed.isdecimal():
            seed = int(args.seed)
        else:
            raise UsageError(f'--seed needs a non-negative integer or "random", not {args.seed!r}')

        pytest_args = list(args.pytest_args)

        if args.overload is not None:
            if args.overload < 1:
                raise UsageError('--overload needs a positive factor')

            workers = args.overload * (os.process_cpu_count() or 1)
            pytest_args[:0] = ['-n', str(workers), '--maxprocesses', str(workers)]

        check_root(root)
        options = RunOptions(
            wrapper=tuple(args.wrapper), uv_args=tuple(args.uv_args), python_flags=tuple(args.python_flags),
            env=tuple(args.env), umask=args.umask, seed=seed, blocked=blocked_modules(root, args.block_native),
        )
        status, summary = run_once(root, prepare_results(args.results, root), args.label, pytest_args, options)
    except UsageError as e:
        p.error(str(e))

    sys.stdout.write(f'{summary}\n')
    return status


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
