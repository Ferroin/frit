# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

from __future__ import annotations

import frit.rom.header.fields as export_module


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name
