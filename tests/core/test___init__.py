# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the minimum supported Python version.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core',
    'pathlib',
    'pytest',
    'runpy',
    'subprocess',
    'sys',
    'typing',
)

import subprocess
import sys

from pathlib import Path
from runpy import run_path
from typing import TYPE_CHECKING

import pytest

import frit.core as export_module

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('version', ((3, 12), (3, 13)))
def test_unsupported_python(version: tuple[int, int], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Importing frit MUST reject interpreters below Python 3.14.'''
    source = Path(__file__).parents[2] / 'packages' / 'frit-core' / 'frit' / 'core' / '__init__.py'

    with monkeypatch.context() as patch:
        patch.setattr(sys, 'version_info', version)

        with pytest.raises(RuntimeError, match=r'frit requires Python 3\.14 or newer\.'):
            run_path(str(source))


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_registration_and_lazy_exports() -> None:
    '''A fresh import MUST register supported files while deferring ordinary exports.'''
    script = '''
import sys
import types

import frit.core

from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY

assert {'.a26', '.a52', '.a78', '.vec', '.gb', '.gba', '.n64', '.nes', '.min', '.sfc', '.md', '.sg', '.sms'} <= FORMAT_REGISTRY.extensions.keys()
assert {'.bz2', '.gz', '.7z', '.xz', '.zip', '.zst'} <= CONTAINER_REGISTRY.extensions.keys()
assert {'.bdf', '.bps', '.bsdiff', '.ips', '.ppf', '.rup', '.ups', '.vcd', '.vcdiff', '.xdelta', '.xdelta3'} == PATCH_REGISTRY.extensions.keys()

if sys.version_info >= (3, 15):
    assert isinstance(vars(frit.core)['__version__'], types.LazyImportType)
    assert 'frit.core.version' not in sys.modules

assert isinstance(frit.core.__version__, str)
assert 'frit.core.version' in sys.modules
'''
    result = subprocess.run((sys.executable, '-c', script), capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
