# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.fairchild',
    'typing',
)

from typing import TYPE_CHECKING

import frit.core.formats.fairchild as export_module

if TYPE_CHECKING:
    from typing import Final


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name
