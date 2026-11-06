# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.patch'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.patch',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

import frit.file.patch as export_module

from frit.file.patch import get_autopatches

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('b, f, e', (
    (
        'test.base',
        (
            'test.ips',
            'test.ips1',
            'test.ips2',
        ),
        (
            'test.ips',
            'test.ips1',
            'test.ips2',
        ),
    ),
    (
        'test.base',
        (
            'test.ips',
            'test.bps',
            'test.ups',
        ),
        (
            'test.bps',
            'test.ips',
            'test.ups',
        ),
    ),
    (
        'test.base',
        (
            'test.ips',
            'test1.ips',
        ),
        (
            'test.ips',
        ),
    ),
    (
        'test.base',
        (
            'test.ips',
            'test.7z',
        ),
        (
            'test.ips',
        ),
    ),
))
def test_get_autopatches(b: str, f: tuple[str, ...], e: tuple[str, ...], tmp_path: Path) -> None:
    '''Test autopatch selection.'''
    p = tmp_path / b
    p.touch()

    for item in f:
        (tmp_path / item).touch()

    get_autopatches.cache_clear()
    result = tuple(x.name for x in get_autopatches(p))

    assert result == e


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name
