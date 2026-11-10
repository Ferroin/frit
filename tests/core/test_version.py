# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.version.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.version',
    'typing',
)

from typing import TYPE_CHECKING

import frit.core.version as export_module

from frit.core.version import COMPAT, VERSION

if TYPE_CHECKING:
    from typing import Final


def test_VERSION() -> None:
    '''Test that VERSION string is valid.'''
    assert isinstance(VERSION, str)


def test_COMPAT() -> None:
    '''Test that the COMPAT tuple is valid.'''
    assert len(COMPAT) == 3
    assert isinstance(COMPAT[0], int)
    assert isinstance(COMPAT[1], int)
    assert isinstance(COMPAT[2], int)
    assert COMPAT[0] >= 0
    assert COMPAT[1] >= 0
    assert COMPAT[2] >= 0


def test_version_compat_match() -> None:
    '''Test that VERSION and COMPAT are consistent.'''
    assert VERSION.startswith('.'.join(tuple(map(lambda x: str(x), COMPAT))))


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name
