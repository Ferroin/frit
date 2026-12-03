#!/usr/bin/env python3

# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Run the tests of frit.native distributions under ThreadSanitizer.

   Each distribution is built as a wheel with its C or Rust sources and
   vendored libraries instrumented for ThreadSanitizer, and its
   tests are run from a standalone environment in the same way as the
   required check in tests/native/AGENTS.md, with the ThreadSanitizer
   runtime preloaded into the uninstrumented interpreter. Any data race that
   is not covered by native/tsan.supp fails the run.

   Only Linux on x86-64 and aarch64 with GCC or Clang is supported. The
   debug symbols of the C library SHOULD be installed, as some of the
   suppressions match functions internal to it.'''

from pathlib import Path
from typing import Final
lazy import os
lazy import shutil
lazy import subprocess  # nosec B404 - only fixed commands are run, never through a shell.
lazy import sys
lazy import tempfile
lazy import tomllib

lazy from argparse import ArgumentParser

SRC_DIR: Final = Path(__file__).resolve().parent.parent.parent
SUPPRESSIONS: Final = SRC_DIR / 'native' / 'tsan.supp'
# Every frit.native distribution, by the name of its package under frit.native.
PACKAGES: Final = tuple(sorted(path.name.removeprefix('frit-native-')
                              for path in (SRC_DIR / 'packages').glob('frit-native-*') if path.is_dir()))
# Without C11 threads, Cython locks its module state lookup with a pthread mutex, which ThreadSanitizer understands,
# instead of a C11 mutex, which the C library implements with calls that ThreadSanitizer does not intercept.
FLAGS: Final = '-fsanitize=thread -g -D__STDC_NO_THREADS__'
# halt_on_error makes the first report fail the run, and exitcode makes that failure recognizable. Reports are written
# to files under log_path, as pytest captures the output of the tests and loses it when the process is halted.
TSAN_EXIT_CODE: Final = 66
TSAN_OPTIONS: Final = f'halt_on_error=1 exitcode={TSAN_EXIT_CODE} second_deadlock_stack=1 suppressions={SUPPRESSIONS}'


def run(*command: str | Path, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    '''Run a command, and exit with its status if it fails.'''
    sys.stdout.write(f"+ {' '.join(map(str, command))}\n")
    sys.stdout.flush()
    result = subprocess.run(command, cwd=cwd, env=env, check=False)  # nosec B603 - see the import.

    if result.returncode != 0:
        if result.returncode == TSAN_EXIT_CODE:
            sys.stderr.write('ThreadSanitizer reported a data race.\n')

        sys.exit(result.returncode)


def tsan_runtime() -> str:
    '''Return the path of the shared ThreadSanitizer runtime of the C compiler that builds the extensions.'''
    compiler = os.environ.get('CC', 'cc')
    path = subprocess.run(  # nosec B603 - see the import.
        (compiler, '-print-file-name=libtsan.so'), check=True, capture_output=True, text=True,
    ).stdout.strip()

    if not Path(path).is_absolute():
        sys.exit(f'{compiler} does not provide a shared ThreadSanitizer runtime.')

    return path


def check(package: str, runtime: str, tmp: Path) -> None:
    '''Build one distribution with ThreadSanitizer, and run its tests from a standalone environment.'''
    distribution = f'frit-native-{package}'
    project = tomllib.loads((SRC_DIR / 'packages' / distribution / 'pyproject.toml').read_text())
    config = project['tool']['cibuildwheel']
    dist, src, venv = tmp / 'dist', tmp / 'src', tmp / 'venv'

    if project['build-system']['build-backend'] == 'maturin':
        # Target flags apply to the extension and its libraries, but not to host build scripts or macros.
        version = subprocess.run(('rustc', '-vV'), check=True, capture_output=True, text=True).stdout  # nosec B603
        target = next(line.removeprefix('host: ') for line in version.splitlines() if line.startswith('host: '))
        build_env = os.environ | {
            'CARGO_BUILD_TARGET': target,
            'RUSTFLAGS': '-Zsanitizer=thread -Zexternal-clangrt -Cdebuginfo=2',
        }
        run(
            'uv', 'build', '--wheel', '--package', distribution, '-o', dist,
            '-C', 'maturin.build-args=-Zbuild-std', cwd=SRC_DIR, env=build_env,
        )
    else:
        # The symbols are kept, as the suppressions match function names.
        run(
            'uv', 'build', '--wheel', '--package', distribution, '-o', dist,
            '-C', f'cmake.define.CMAKE_C_FLAGS={FLAGS}',
            '-C', f'cmake.define.CMAKE_CXX_FLAGS={FLAGS}',
            '-C', 'cmake.define.CMAKE_SHARED_LINKER_FLAGS=-fsanitize=thread',
            '-C', 'install.strip=false',
            cwd=SRC_DIR,
        )

    for source in config['test-sources']:
        origin, target = SRC_DIR / source, src / source
        target.parent.mkdir(parents=True, exist_ok=True)

        if origin.is_dir():
            shutil.copytree(origin, target, ignore=shutil.ignore_patterns('__pycache__'))
        else:
            shutil.copy2(origin, target)

    run('uv', 'venv', '--python', f'{sys.version_info.major}.{sys.version_info.minor}', venv)
    run('uv', 'pip', 'install', '--python', venv, *dist.glob('*.whl'), *config['test-requires'])

    command, *arguments = config['test-command'].split()
    logs = tmp / 'logs'
    logs.mkdir()
    # Objects are allocated with malloc(), whose reuse of memory ThreadSanitizer tracks, instead of the allocator of the
    # interpreter, whose reuse of memory in another thread would appear as a race.
    env = os.environ | {
        'LD_PRELOAD': runtime,
        'PYTHONMALLOC': 'malloc',
        'TSAN_OPTIONS': f'{TSAN_OPTIONS} log_path={logs / "tsan"}',
    }

    try:
        # The command is run as a module of the interpreter, which ThreadSanitizer is preloaded into.
        run(venv / 'bin' / 'python', '-m', command, '-p', 'no:cacheprovider', *arguments, cwd=src, env=env)
    finally:
        for log in sorted(logs.iterdir()):
            sys.stderr.write(f'--- {log.name}\n{log.read_text(errors="replace")}')


def main() -> None:
    '''Check the distributions named on the command line, or all of them.'''
    parser = ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('packages', nargs='*', choices=PACKAGES, metavar='PACKAGE', help=f'one of {", ".join(PACKAGES)}')
    parser.add_argument('--keep', action='store_true', help='keep the build, tests, and environment of each distribution')
    arguments = parser.parse_args()

    if not sys.platform.startswith('linux'):
        sys.exit('ThreadSanitizer checks are only supported on Linux.')

    runtime = tsan_runtime()

    for package in arguments.packages or PACKAGES:
        with tempfile.TemporaryDirectory(prefix=f'frit-tsan-{package}-', delete=not arguments.keep) as tmp:
            if arguments.keep:
                sys.stdout.write(f'Keeping {tmp}\n')

            check(package, runtime, Path(tmp))


if __name__ == '__main__':
    main()
