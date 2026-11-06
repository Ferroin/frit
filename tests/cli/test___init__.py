# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for optional CLI dependency detection.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.cli',
    'pytest',
    'sys',
    'typing',
)

import sys

from typing import TYPE_CHECKING

import pytest

import frit.cli as export_module

from frit.cli import _click_available

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('available', (False, True))
def test_cli_optional_dependency(monkeypatch: pytest.MonkeyPatch, available: bool) -> None:
    '''CLI availability MUST reflect whether Click can be imported.'''
    if not available:
        monkeypatch.setitem(sys.modules, 'click', None)

    assert _click_available() is available


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name
