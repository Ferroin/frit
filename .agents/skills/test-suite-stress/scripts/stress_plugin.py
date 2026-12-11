# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Pytest plugin used by the test-suite-stress skill.

   Load it with `-p stress_plugin` after adding this directory to `PYTHONPATH`. It adds these options:

   --stress-seed=N      Shuffle the collected tests by sorting them on a hash of the seed and their node ID. Every
                        pytest-xdist worker shuffles with the same seed, so all workers agree on the collection order.
   --stress-record=PATH Append one JSON object per test phase report to PATH, recording the run label from
                        --stress-label, the node ID, the phase, the outcome, and the duration. Only the controlling
                        process writes, since pytest-xdist forwards worker reports to it. PATH is opened once and
                        kept open until pytest exits, and each line is flushed as it is written.
   --stress-block=MOD   Make MOD and its submodules unimportable in the pytest processes, as if MOD were not installed:
                        importing either raises ModuleNotFoundError naming MOD, importlib.util.find_spec() returns
                        None for MOD and raises ModuleNotFoundError for its submodules, and modules already imported
                        are forgotten. May be repeated. Files on disk are not hidden, and subprocesses started by
                        tests are not affected.
'''

from typing import TYPE_CHECKING
lazy import importlib.util
lazy import json
lazy import sys

lazy from hashlib import blake2b
lazy from pathlib import Path

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from importlib.machinery import ModuleSpec
    from types import ModuleType

    import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup('stress', 'test-suite-stress skill')
    group.addoption('--stress-seed', type=int, default=None, help='shuffle collected tests with this seed')
    group.addoption('--stress-record', type=Path, default=None, help='append JSON lines describing each test report here')
    group.addoption('--stress-label', default='unlabeled', help='run label written to each recorded line')
    group.addoption('--stress-block', action='append', default=[], help='make this module unimportable')


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    seed = config.getoption('stress_seed')

    if seed is not None:
        salt = seed.to_bytes(16, signed=True)
        items.sort(key=lambda item: blake2b(item.nodeid.encode(), salt=salt).digest())


def pytest_report_header(config: pytest.Config) -> str | None:
    seed = config.getoption('stress_seed')
    return None if seed is None else f'stress: shuffled with seed {seed}'


def pytest_configure(config: pytest.Config) -> None:
    blocked = tuple(config.getoption('stress_block'))

    if blocked:
        _Blocker(blocked).install()

    path = config.getoption('stress_record')

    # Workers forward their reports to the controller, which is the only process that writes.
    if path is not None and not hasattr(config, 'workerinput'):
        config.pluginmanager.register(_Recorder(path, config.getoption('stress_label')), 'stress-recorder')


class _Recorder:
    '''Appends test reports to a JSON lines file. Only used from the pytest main thread.

       The file is opened once rather than for each report: on Windows, another program that has it open for a moment,
       such as a virus scanner, can make opening it fail, which would abort the run.'''
    __slots__ = ('file', 'label')

    def __init__(self: _Recorder, path: Path, label: str) -> None:
        # Line buffered, so that the records of a run that is killed are kept up to its last report.
        self.file = open(path, 'a', encoding='utf-8', buffering=1)
        self.label = label

    def pytest_unconfigure(self: _Recorder) -> None:
        self.file.close()

    def pytest_runtest_logreport(self: _Recorder, report: pytest.TestReport) -> None:
        line = json.dumps({
            'duration': report.duration,
            'label': self.label,
            'nodeid': report.nodeid,
            'outcome': report.outcome,
            'when': report.when,
            'xfail': hasattr(report, 'wasxfail'),
        }, sort_keys=True)

        self.file.write(f'{line}\n')


class _Blocker:
    '''Makes modules unimportable for the rest of the process, as if they were not installed.

       A None entry in sys.modules would also make a module unimportable, but importing a submodule then raises an
       error naming the submodule rather than the missing package, and formatting that error makes the traceback
       module import the package again, raising from within the formatting. This instead works like a missing package:
       the import system asks the finders for the package before its submodules, and the first finder, this one,
       raises.

       Installed once from the pytest main thread, before any test runs; after that it is only read.
    '''
    __slots__ = ('names', 'original_find_spec', 'prefixes')

    def __init__(self: _Blocker, names: Sequence[str]) -> None:
        self.names = frozenset(names)
        self.prefixes = tuple(f'{name}.' for name in names)
        self.original_find_spec: Callable[[str, str | None], ModuleSpec | None] = importlib.util.find_spec

    def install(self: _Blocker) -> None:
        '''Forget the blocked modules that were already imported, then block them.'''
        for name in [name for name in sys.modules if self.blocks(name)]:
            del sys.modules[name]
            parent, _, child = name.rpartition('.')
            module = sys.modules.get(parent)

            # `from parent import child` uses an attribute of the parent without importing the child.
            if module is not None and getattr(module, child, None) is not None:
                delattr(module, child)

        sys.meta_path.insert(0, self)
        importlib.util.find_spec = self.util_find_spec

    def blocks(self: _Blocker, name: str) -> bool:
        '''Return whether name is a blocked module or one of its submodules.'''
        return name in self.names or name.startswith(self.prefixes)

    def blocked_package(self: _Blocker, name: str) -> str | None:
        '''Return the outermost blocked package that contains name, if any, not counting name itself.'''
        package = ''

        for part in name.split('.')[:-1]:
            package = f'{package}.{part}' if package else part

            if package in self.names:
                return package

        return None

    def find_spec(self: _Blocker, name: str, path: Sequence[str] | None = None, target: ModuleType | None = None) -> None:
        '''Raise for a blocked module, and defer to the other finders for any other.'''
        if self.blocks(name):
            raise ModuleNotFoundError(f'No module named {name!r}', name=name)

    def util_find_spec(self: _Blocker, name: str, package: str | None = None) -> ModuleSpec | None:
        '''Replace importlib.util.find_spec(), returning what it returns for modules that are not installed.'''
        full = importlib.util.resolve_name(name, package) if name.startswith('.') else name
        missing = self.blocked_package(full)

        if missing is not None:
            raise ModuleNotFoundError(f'No module named {missing!r}', name=missing)

        return None if full in self.names else self.original_find_spec(name, package)
