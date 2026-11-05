# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.version.'''

from __future__ import annotations

from frit.version import COMPAT, VERSION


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
