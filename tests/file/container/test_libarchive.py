# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.file.container.libarchive'''

from __future__ import annotations

import os

from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from pyrmtk.file.container.canonical_path import CanonicalPath, select_archive_member
from pyrmtk.file.container.libarchive import LHA, RAR, XAR, SevenZip
from pyrmtk.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable

BLK_SZ: Final = 65536
DATA_SZ: Final = 1024 * 1024
CASES_7Z: Final = (
    (
        'case1.7z',
        None,
        ['test.dat'],
    ),
    (
        'case1.7z',
        'test.dat',
        ['test.dat'],
    ),
    (
        'case2.7z',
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
        'case2.7z',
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
CASES_RAR: Final = ()
CASES_XAR: Final = ()
CASES_LHA: Final = ()


@pytest.mark.skipif(not SevenZip.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_7Z)
def test_SevenZip_valid_file_match(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file matching of SevenZip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    assert SevenZip.file_match(p) == FormatMatch.FULL_MATCH


@pytest.mark.skipif(not SevenZip.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_7Z)
def test_SevenZip_read(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file reads of SevenZip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = SevenZip(p)
    expected = b'\0' * BLK_SZ

    for _ in range(0, DATA_SZ // BLK_SZ):
        assert container.read(BLK_SZ) == expected


@pytest.mark.skipif(not SevenZip.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_7Z)
def test_SevenZip_seek(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test seek/tell of SevenZip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = SevenZip(p)
    expected = b'\0' * BLK_SZ

    assert container.tell() == 0

    assert container.seek(0, os.SEEK_END) == DATA_SZ

    assert container.tell() == DATA_SZ

    assert container.seek(0, os.SEEK_SET) == 0

    assert container.read(BLK_SZ) == expected


@pytest.mark.skipif(not SevenZip.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_7Z)
def test_SevenZip_extract(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
    tmp_path: Path,
) -> None:
    '''Test extracting SevenZip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    target = tmp_path / 'test.dat'
    SevenZip.extract(p, target)

    assert target.read_bytes() == (b'\0' * DATA_SZ)


@pytest.mark.skipif(not SevenZip.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_7Z)
def test_SevenZip_members(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test member lookups for SevenZip files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    members = SevenZip.members(p)

    assert isinstance(members, list)
    assert set(members) == set(m)


@pytest.mark.skipif(not SevenZip.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_7Z)
def test_SevenZip_canonical_path(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test canonical_path property of SevenZip files.'''
    p = get_test_data(d)
    bp = p

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = SevenZip(p)
    member = select_archive_member(p, m)

    assert container.canonical_path == CanonicalPath(bp, Path(member))


@pytest.mark.skipif(not RAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_RAR)
def test_RAR_valid_file_match(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file matching of RAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    assert RAR.file_match(p) == FormatMatch.FULL_MATCH


@pytest.mark.skipif(not RAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_RAR)
def test_RAR_read(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file reads of RAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = RAR(p)
    expected = b'\0' * BLK_SZ

    for _ in range(0, DATA_SZ // BLK_SZ):
        assert container.read(BLK_SZ) == expected


@pytest.mark.skipif(not RAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_RAR)
def test_RAR_seek(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test seek/tell of RAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = RAR(p)
    expected = b'\0' * BLK_SZ

    assert container.tell() == 0

    assert container.seek(0, os.SEEK_END) == DATA_SZ

    assert container.tell() == DATA_SZ

    assert container.seek(0, os.SEEK_SET) == 0

    assert container.read(BLK_SZ) == expected


@pytest.mark.skipif(not RAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_RAR)
def test_RAR_extract(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
    tmp_path: Path,
) -> None:
    '''Test extracting RAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    target = tmp_path / 'test.dat'
    RAR.extract(p, target)

    assert target.read_bytes() == (b'\0' * DATA_SZ)


@pytest.mark.skipif(not RAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_RAR)
def test_RAR_members(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test member lookups for RAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    members = RAR.members(p)

    assert isinstance(members, list)
    assert set(members) == set(m)


@pytest.mark.skipif(not RAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_RAR)
def test_RAR_canonical_path(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test canonical_path property of RAR files.'''
    p = get_test_data(d)
    bp = p

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = RAR(p)
    member = select_archive_member(p, m)

    assert container.canonical_path == CanonicalPath(bp, Path(member))


@pytest.mark.skipif(not XAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_XAR)
def test_XAR_valid_file_match(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file matching of XAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    assert XAR.file_match(p) == FormatMatch.FULL_MATCH


@pytest.mark.skipif(not XAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_XAR)
def test_XAR_read(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file reads of XAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = XAR(p)
    expected = b'\0' * BLK_SZ

    for _ in range(0, DATA_SZ // BLK_SZ):
        assert container.read(BLK_SZ) == expected


@pytest.mark.skipif(not XAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_XAR)
def test_XAR_seek(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test seek/tell of XAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = XAR(p)
    expected = b'\0' * BLK_SZ

    assert container.tell() == 0

    assert container.seek(0, os.SEEK_END) == DATA_SZ

    assert container.tell() == DATA_SZ

    assert container.seek(0, os.SEEK_SET) == 0

    assert container.read(BLK_SZ) == expected


@pytest.mark.skipif(not XAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_XAR)
def test_XAR_extract(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
    tmp_path: Path,
) -> None:
    '''Test extracting XAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    target = tmp_path / 'test.dat'
    XAR.extract(p, target)

    assert target.read_bytes() == (b'\0' * DATA_SZ)


@pytest.mark.skipif(not XAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_XAR)
def test_XAR_members(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test member lookups for XAR files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    members = XAR.members(p)

    assert isinstance(members, list)
    assert set(members) == set(m)


@pytest.mark.skipif(not XAR.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_XAR)
def test_XAR_canonical_path(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test canonical_path property of XAR files.'''
    p = get_test_data(d)
    bp = p

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = XAR(p)
    member = select_archive_member(p, m)

    assert container.canonical_path == CanonicalPath(bp, Path(member))


@pytest.mark.skipif(not LHA.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_LHA)
def test_LHA_valid_file_match(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file matching of LHA files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    assert LHA.file_match(p) == FormatMatch.FULL_MATCH


@pytest.mark.skipif(not LHA.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_LHA)
def test_LHA_read(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test file reads of LHA files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = LHA(p)
    expected = b'\0' * BLK_SZ

    for _ in range(0, DATA_SZ // BLK_SZ):
        assert container.read(BLK_SZ) == expected


@pytest.mark.skipif(not LHA.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_LHA)
def test_LHA_seek(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test seek/tell of LHA files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = LHA(p)
    expected = b'\0' * BLK_SZ

    assert container.tell() == 0

    assert container.seek(0, os.SEEK_END) == DATA_SZ

    assert container.tell() == DATA_SZ

    assert container.seek(0, os.SEEK_SET) == 0

    assert container.read(BLK_SZ) == expected


@pytest.mark.skipif(not LHA.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_LHA)
def test_LHA_extract(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
    tmp_path: Path,
) -> None:
    '''Test extracting LHA files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    target = tmp_path / 'test.dat'
    LHA.extract(p, target)

    assert target.read_bytes() == (b'\0' * DATA_SZ)


@pytest.mark.skipif(not LHA.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_LHA)
def test_LHA_members(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test member lookups for LHA files.'''
    p = get_test_data(d)

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    members = LHA.members(p)

    assert isinstance(members, list)
    assert set(members) == set(m)


@pytest.mark.skipif(not LHA.supported(), reason='Requires libarchive')
@pytest.mark.parametrize('d,i,m', CASES_LHA)
def test_LHA_canonical_path(
    d: str,
    i: str | None,
    m: list[str],
    get_test_data: Callable[[str], Path],
) -> None:
    '''Test canonical_path property of LHA files.'''
    p = get_test_data(d)
    bp = p

    if i is not None:
        p = p.with_name(f'{p.name}#{i}')

    container = LHA(p)
    member = select_archive_member(p, m)

    assert container.canonical_path == CanonicalPath(bp, Path(member))
