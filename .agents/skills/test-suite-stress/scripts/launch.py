# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Start pytest for run.py of the test-suite-stress skill, from inside the environment selected by `uv run`.

   Usage: launch.py [--umask MODE] [--env NAME=VALUE]... -- PYTHON_ARGS...

   Sets `PYTHONPATH` to this directory so that `-p stress_plugin` finds the plugin, applies the given environment
   variables and umask, then runs this interpreter with PYTHON_ARGS and exits with its exit status. They are applied
   here rather than to `uv run` itself so that the cache and temporary directories of uv are not redirected with those
   of the tests.
'''

lazy import os

# Only this interpreter is run, never through a shell.
lazy import subprocess  # nosec B404
lazy import sys

lazy from argparse import ArgumentParser
lazy from pathlib import Path


def main(argv: list[str]) -> int:
    parser = ArgumentParser(description='Run this interpreter with a modified environment.')
    parser.add_argument('--umask', type=lambda value: int(value, 8), default=None, help='octal umask for the run')
    parser.add_argument('--env', action='append', default=[], metavar='NAME=VALUE', help='environment variable to set')
    parser.add_argument('python_args', nargs='+', help='interpreter arguments, after --')
    args = parser.parse_args(argv)
    env = dict(os.environ)

    for assignment in args.env:
        name, sep, value = assignment.partition('=')

        if not name or not sep:
            parser.error(f'--env needs NAME=VALUE, not {assignment!r}')

        env[name] = value

    # Any inherited value is replaced, so that nothing outside the environment under test can be imported.
    env['PYTHONPATH'] = str(Path(__file__).resolve().parent)

    if args.umask is not None:
        os.umask(args.umask)

    return subprocess.run((sys.executable, *args.python_args), env=env, check=False).returncode  # nosec B603


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
