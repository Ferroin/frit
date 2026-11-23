# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Pytest plugin used by the test-suite-stress skill.

   Load it with `-p stress_plugin` after adding this directory to `PYTHONPATH`. It adds these options:

   --stress-seed=N      Shuffle the collected tests by sorting them on a hash of the seed and their node ID. Every
                        pytest-xdist worker shuffles with the same seed, so all workers agree on the collection order.
   --stress-record=PATH Append one JSON object per test phase report to PATH, recording the run label from
                        --stress-label, the node ID, the phase, the outcome, and the duration. Only the controlling
                        process writes, since pytest-xdist forwards worker reports to it.
   --stress-block=MOD   Make MOD unimportable in the pytest processes, as if it were not installed: importing it
                        raises ModuleNotFoundError and importlib.util.find_spec() returns None. May be repeated.
                        Subprocesses started by tests are not affected.
'''

from typing import TYPE_CHECKING
lazy import json
lazy import sys

lazy from hashlib import blake2b
lazy from pathlib import Path
lazy from typing import cast

if TYPE_CHECKING:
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
    # A None entry in sys.modules is how the import system marks a module as unimportable, though typeshed does not
    # allow for it.
    for name in config.getoption('stress_block'):
        sys.modules[name] = cast('ModuleType', None)

    path = config.getoption('stress_record')

    # Workers forward their reports to the controller, which is the only process that writes.
    if path is not None and not hasattr(config, 'workerinput'):
        config.pluginmanager.register(_Recorder(path, config.getoption('stress_label')), 'stress-recorder')


class _Recorder:
    '''Appends test reports to a JSON lines file. Only used from the pytest main thread.'''
    __slots__ = ('label', 'path')

    def __init__(self: _Recorder, path: Path, label: str) -> None:
        self.path = path
        self.label = label

    def pytest_runtest_logreport(self: _Recorder, report: pytest.TestReport) -> None:
        line = json.dumps({
            'duration': report.duration,
            'label': self.label,
            'nodeid': report.nodeid,
            'outcome': report.outcome,
            'when': report.when,
            'xfail': hasattr(report, 'wasxfail'),
        }, sort_keys=True)

        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(f'{line}\n')
