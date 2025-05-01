# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.file.container.canonical_path'''

from __future__ import annotations

from pathlib import Path
from typing import Final

import pytest

from pyrmtk.file.container.canonical_path import CanonicalPath, select_archive_member

BASIC_CASES: Final = (
    (Path('test.zip'), None),
    (Path('/test.zip'), None),
    (Path('C:\\test.zip'), None),
    (Path('test#1.zip'), None),
    (Path('test.zip'), Path('test.dat')),
    (Path('/test.zip'), Path('test.dat')),
    (Path('C:\\test.zip'), Path('test.dat')),
    (Path('test#1.zip'), Path('test.dat')),
)


@pytest.mark.parametrize('a,m', BASIC_CASES)
def test_CanonicalPath_init(a: Path, m: Path | None) -> None:
    '''Test basic initialization of CanonicalPath objects.'''
    c = CanonicalPath(a, m)

    assert c.archive == a

    if m is None:
        assert c.member == Path('.')
        assert not c.full
    else:
        assert c.member == m
        assert c.full


@pytest.mark.parametrize('a,m', BASIC_CASES)
def test_CanonicalPath_from_path(a: Path, m: Path | None) -> None:
    '''Test CanonicalPath.from_path().'''
    if m is None:
        c = CanonicalPath.from_path(a)
    else:
        c = CanonicalPath.from_path(Path(f'{a}#{m}'))

    assert c.archive == a

    if m is None:
        assert c.member == Path('.')
        assert not c.full
    else:
        assert c.member == m
        assert c.full


@pytest.mark.parametrize('a,m', BASIC_CASES)
def test_CanonicalPath_str(a: Path, m: Path | None) -> None:
    '''Test string conversion of CanonicalPath objects.'''
    c = CanonicalPath(a, m)

    if m is None:
        assert str(c) == str(a)
    else:
        assert str(c) == f'{a}#{m}'


@pytest.mark.parametrize('a,m', BASIC_CASES)
def test_CanonicalPath_eq(a: Path, m: Path | None) -> None:
    '''Test equality checking of CanonicalPath objects.'''
    c1 = CanonicalPath(a, m)
    c2 = CanonicalPath(a, m)

    assert c1 == c2


@pytest.mark.parametrize('a,m,e', (
    (
        Path('/test.zip'),
        [
            'test.dat',
        ],
        'test.dat',
    ),
    (
        Path('C:\\test.zip'),
        [
            'test.dat',
        ],
        'test.dat',
    ),
    (
        Path('/test#1.zip'),
        [
            'test.dat',
        ],
        'test.dat',
    ),
    (
        Path('/test.zip'),
        [
            'test#1.dat',
        ],
        'test#1.dat',
    ),
    (
        Path('/test.zip'),
        [
            'test.dat',
            'test.ips',
            'test.bps',
            'test.ups',
            'test.txt',
            'test.nfo',
            'test.xdelta',
        ],
        'test.dat',
    ),
    (
        Path('/test.zip#test1.dat'),
        [
            'test1.dat',
            'test2.dat',
        ],
        'test1.dat',
    ),
    (
        Path('/test.zip#test2.dat'),
        [
            'test1.dat',
            'test2.dat',
        ],
        'test2.dat',
    ),
))
def test_select_archive_member(a: Path, m: list[str], e: str) -> None:
    '''Test archive member selection logic.'''
    assert select_archive_member(a, m) == e
