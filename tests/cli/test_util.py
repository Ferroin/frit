# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CLI utility import behavior.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'pathlib',
    'subprocess',
    'sys',
    'typing',
)

import subprocess
import sys

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final


def test_runtime_imports() -> None:
    '''Runtime dependencies MUST be deferred on 3.15+, with type-only imports absent.'''
    source = Path(__file__).parents[2] / 'frit' / 'cli' / 'util.py'
    script = '''
import importlib.util
import sys
import types

spec = importlib.util.spec_from_file_location('cli_util', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

assert module.TYPE_CHECKING is False
assert 'Any' not in vars(module)
assert 'Final' not in vars(module)

if sys.version_info >= (3, 15):
    assert isinstance(vars(module)['yaml'], types.LazyImportType)
    assert isinstance(vars(module)['click'], types.LazyImportType)
    assert 'yaml' not in sys.modules
    assert 'click' not in sys.modules
else:
    assert isinstance(vars(module)['yaml'], types.ModuleType)
    assert isinstance(vars(module)['click'], types.ModuleType)
    assert 'yaml' in sys.modules
    assert 'click' in sys.modules

assert module.dump_yaml({'answer': 42}) == 'answer: 42\\n'
assert isinstance(vars(module)['yaml'], types.ModuleType)
assert 'yaml' in sys.modules
'''
    result = subprocess.run((sys.executable, '-c', script, str(source)), capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
