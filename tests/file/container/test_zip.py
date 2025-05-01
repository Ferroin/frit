# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.file.container.zip'''

from __future__ import annotations

import os

from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from pyrmtk.file.container.canonical_path import CanonicalPath, select_archive_member
from pyrmtk.file.container.zip import Zip
from pyrmtk.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable

BLK_SZ: Final = 65536
DATA_SZ: Final = 1024 * 1024
CASES: Final = (
    (
        'case1.zip',
        None,
        ['test.dat'],
    ),
    (
        'case1.zip',
        'test.dat',
        ['test.dat'],
    ),
    (
        'case2.zip',
        None,
        [
            'test.bps',
            'test.dat',
            'test.ips',
            'test.nfo',
            'test.txt',
            'test.ups',
        ],
    ),
    (
        'case2.zip',
        'test.dat',
        [
            'test.bps',
            'test.dat',
            'test.ips',
            'test.nfo',
            'test.txt',
            'test.ups',
        ],
    ),
)


@pytest.mark.parametrize('d,i,m', CASES)
def test_Zip_valid_file_match(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file matching of Zip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    assert Zip.file_match(p) == FormatMatch.FULL_MATCH


@pytest.mark.parametrize('d,i,m', CASES)
def test_Zip_read(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file reads of Zip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = Zip(p)
    expected = b'\0' * BLK_SZ

    for _ in range(0, DATA_SZ // BLK_SZ):
        assert container.read(BLK_SZ) == expected


@pytest.mark.parametrize('d,i,m', CASES)
def test_Zip_seek(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test seek/tell of Zip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = Zip(p)
    expected = b'\0' * BLK_SZ

    assert container.tell() == 0

    assert container.seek(0, os.SEEK_END) == DATA_SZ

    assert container.tell() == DATA_SZ

    assert container.seek(0, os.SEEK_SET) == 0

    assert container.read(BLK_SZ) == expected


@pytest.mark.parametrize('d,i,m', CASES)
def test_Zip_extract(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
    tmp_path: Path,
) -> None:
    '''Test extracting Zip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    target = tmp_path / 'test.dat'
    Zip.extract(p, target)

    assert target.read_bytes() == (b'\0' * DATA_SZ)


@pytest.mark.parametrize('d,i,m', CASES)
def test_Zip_members(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test member lookups for Zip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    members = Zip.members(p)

    assert isinstance(members, list)
    assert set(members) == set(m)


@pytest.mark.parametrize('d,i,m', CASES)
def test_Zip_canonical_path(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test canonical_path property of Zip files.'''
    p = get_test_data(d)
    bp = p

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = Zip(p)
    member = select_archive_member(p, m)

    assert container.canonical_path == CanonicalPath(bp, Path(member))
