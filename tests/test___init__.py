# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the minimum supported Python version.'''

from __future__ import annotations

import sys

from pathlib import Path
from runpy import run_path

import pytest

import frit as export_module


@pytest.mark.parametrize('version', ((3, 12), (3, 13)))
def test_unsupported_python(version: tuple[int, int], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Importing frit MUST reject interpreters below Python 3.14.'''
    source = Path(__file__).parents[1] / 'frit' / '__init__.py'

    with monkeypatch.context() as patch:
        patch.setattr(sys, 'version_info', version)

        with pytest.raises(RuntimeError, match=r'frit requires Python 3\.14 or newer\.'):
            run_path(str(source))


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name
