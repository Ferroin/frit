#!/usr/bin/env python3

# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Check that the interpreter bundled into a standalone executable can load every native extension module.

   This is run by the bundled interpreter itself, through the PEX_INTERPRETER environment variable, as in
   ``PEX_INTERPRETER=1 frit -c "$(cat check-standalone.py)"``. It fails if the interpreter is a free-threaded build,
   or if any extension module shipped in ``frit.native`` cannot be imported, which is what happens when the extension
   modules were built for a different ABI than the bundled interpreter.'''

from typing import TYPE_CHECKING
lazy import sys
lazy import sysconfig

lazy from importlib import import_module
lazy from pathlib import Path

if TYPE_CHECKING:
    from collections.abc import Iterable


def extension_modules(paths: Iterable[str], package: str) -> list[str]:
    '''Return the names of the extension module files under *paths*, whatever ABI they were built for.

    The file suffixes of the running interpreter are deliberately not used, as modules built for another ABI would not
    match them and would be silently skipped.'''
    names = set()
    for path in map(Path, paths):
        for file in (*path.rglob('*.so'), *path.rglob('*.pyd')):
            parts = (*file.relative_to(path).parent.parts, file.name.split('.', 1)[0])
            names.add('.'.join((package, *parts)))
    return sorted(names)


def check(paths: Iterable[str], package: str) -> list[str]:
    '''Import every extension module under *paths* and return a description of each problem found.'''
    problems = []
    if sysconfig.get_config_var('Py_GIL_DISABLED'):
        problems.append(f'the bundled interpreter is a free-threaded build: {sys.version}')
    modules = extension_modules(paths, package)
    if not modules:
        problems.append(f'no extension modules were found in {package}')
    for name in modules:
        try:
            import_module(name)
        except ImportError as error:
            problems.append(f'{name} cannot be imported: {error}')
    return problems


def main() -> None:
    native = import_module('frit.native')
    problems = check(native.__path__, native.__name__)
    for problem in problems:
        sys.stderr.write(f'error: {problem}\n')
    if problems:
        sys.exit(1)
    sys.stdout.write(f'{sys.version}: all extension modules in {native.__name__} load\n')


if __name__ == '__main__':
    main()
