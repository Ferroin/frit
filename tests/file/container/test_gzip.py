# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.file.container.gzip'''

from __future__ import annotations

import os

from typing import TYPE_CHECKING, Final

import pytest

from pyrmtk.file.container.canonical_path import CanonicalPath
from pyrmtk.file.container.gzip import GZip
from pyrmtk.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

BLK_SZ: Final = 65536
DATA_SZ: Final = 1024 * 1024
CASES: Final = (
    'case1.gz',
)


@pytest.mark.parametrize('d', CASES)
def test_GZip_valid_file_match(d: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test file matching of GZip files.'''
    assert GZip.file_match(get_test_data(d)) == FormatMatch.FULL_MATCH


@pytest.mark.parametrize('d', CASES)
def test_GZip_read(d: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test file reads of GZip files.'''
    container = GZip(get_test_data(d))
    expected = b'\0' * BLK_SZ

    for _ in range(0, DATA_SZ // BLK_SZ):
        assert container.read(BLK_SZ) == expected


@pytest.mark.parametrize('d', CASES)
def test_GZip_seek(d: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test seek/tell of GZip files.'''
    container = GZip(get_test_data(d))
    expected = b'\0' * BLK_SZ

    assert container.tell() == 0

    assert container.seek(0, os.SEEK_END) == DATA_SZ

    assert container.tell() == DATA_SZ

    assert container.seek(0, os.SEEK_SET) == 0

    assert container.read(BLK_SZ) == expected


@pytest.mark.parametrize('d', CASES)
def test_GZip_extract(d: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Test extracting GZip files.'''
    target = tmp_path / 'test.dat'
    GZip.extract(get_test_data(d), target)

    assert target.read_bytes() == (b'\0' * DATA_SZ)


@pytest.mark.parametrize('d', CASES)
def test_GZip_members(d: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test member lookups for GZip files.'''
    members = GZip.members(get_test_data(d))

    assert isinstance(members, list)
    assert members == []


@pytest.mark.parametrize('d', CASES)
def test_GZip_canonical_path(d: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test canonical_path property of GZip files.'''
    data = get_test_data(d)
    container = GZip(data)

    assert container.canonical_path == CanonicalPath.from_path(data)
