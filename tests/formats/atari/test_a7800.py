# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

from __future__ import annotations

import pytest

import frit.formats.atari.a7800 as format_module


def test_public_format_alias() -> None:
    '''Original imports MUST resolve to the same registered format.'''
    assert format_module.Atari7800 is format_module.ATARI_7800
    with pytest.raises(AttributeError, match='has no attribute'):
        getattr(format_module, 'missing_format')
