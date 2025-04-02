# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for pyrmtk.file.base'''

from __future__ import annotations

import os
import random
import zipfile

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pyrmtk.exceptions import PyRMTKException
from pyrmtk.file.base import REGION_NAME_MAP, ROMFile, ROMFileException

if TYPE_CHECKING:
    from collections.abc import Callable

TEST_SIZES = (
    4096,
    65536,
    1024 * 1024,
    4096 * 1024,
)


@pytest.fixture
def test_file(tmp_path: Path) -> Callable[[int, str], tuple[Path, bytes]]:
    '''Provide a function that creates a flat test file of the requested size with the requested extension.'''
    def f(size: int, name: str) -> tuple[Path, bytes]:
        p = tmp_path / name
        d = random.randbytes(size)
        p.write_bytes(d)

        return (p, d)

    return f


@pytest.fixture
def test_archive(tmp_path: Path) -> Callable[[int, str], tuple[Path, str, bytes]]:
    '''Same as test_file, but create a ZIP archive with a single member that meets the criteria.'''
    idx = 0

    def f(size: int, name: str) -> tuple[Path, str, bytes]:
        p = tmp_path / f'test-{idx}.zip'
        d = random.randbytes(size)
        m = name

        with zipfile.ZipFile(str(p), mode='w', compression=zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            with z.open(m, 'w') as e:
                e.write(d)

        return (p, m, d)

    return f


def test_ROMFileException_type() -> None:
    '''Ensure that the type hierarchy of ROMFileException is correct.'''
    assert issubclass(ROMFileException, PyRMTKException)


def test_ROMFile_static_properties(test_file: Callable[[int, str], tuple[Path, bytes]]) -> None:
    '''Test values of static properties of ROMFile objects.'''
    p, _ = test_file(256, 'test.dat')
    r = ROMFile(p)

    assert not r.isatty()
    assert r.readable()
    assert r.seekable()
    assert not r.writable()

    with pytest.raises(OSError):
        r.fileno()


def test_ROMFile_close(test_file: Callable[[int, str], tuple[Path, bytes]]) -> None:
    '''Test the close() method of ROMFile objects.'''
    p, _ = test_file(256, 'test.dat')
    r = ROMFile(p)

    assert not r.closed

    r.close()

    assert r.closed

    r.close()  # type: ignore

    assert r.closed


def test_ROMFile_default_flat_seek(test_file: Callable[[int, str], tuple[Path, bytes]]) -> None:
    '''Test that ROMFile instances start seeked to the start of flat files.'''
    p, _ = test_file(256, 'test.dat')
    r = ROMFile(p)

    assert r.tell() == 0


def test_ROMFile_default_archive_seek(test_archive: Callable[[int, str], tuple[Path, str, bytes]]) -> None:
    '''Test that ROMFile instances start seeked to the start of archive files.'''
    p, _, _ = test_archive(256, 'test.dat')
    r = ROMFile(p)

    assert r.tell() == 0


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_flat_size(n: int, test_file: Callable[[int, str], tuple[Path, bytes]]) -> None:
    '''Test the size attribute of ROMFile objects for flat files.'''
    p, _ = test_file(n, 'test.dat')

    with ROMFile(p) as f:
        assert f.size == n


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_archive_size(n: int, test_archive: Callable[[int, str], tuple[Path, str, bytes]]) -> None:
    '''Test the size attribute of ROMFile objects for archive files.'''
    p, _, _ = test_archive(n, 'test.dat')

    with ROMFile(p) as f:
        assert f.size == n


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_flat_read(n: int, test_file: Callable[[int, str], tuple[Path, bytes]]) -> None:
    '''Test reading data from a ROMFile of a flat file.'''
    p, d = test_file(n, 'test.dat')

    with ROMFile(p) as f:
        assert f.read() == d
        assert f.tell() == n


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_archive_read(n: int, test_archive: Callable[[int, str], tuple[Path, str, bytes]]) -> None:
    '''Test reading data from a ROMFile of an archive file.'''
    p, _, d = test_archive(n, 'test.dat')

    with ROMFile(p) as f:
        assert f.read() == d
        assert f.tell() == n


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_flat_seek(n: int, test_file: Callable[[int, str], tuple[Path, bytes]]) -> None:
    '''Test seeking within ROMFiles of flat files.'''
    p, _ = test_file(n, 'test.dat')

    with ROMFile(p) as f:
        f.seek(0)
        assert f.tell() == 0

        f.seek(0, os.SEEK_END)
        assert f.tell() == n

        f.seek(-8, os.SEEK_CUR)
        assert f.tell() == n - 8

        f.seek(2, os.SEEK_SET)
        assert f.tell() == 2

        f.seek(8, os.SEEK_CUR)
        assert f.tell() == 10

        f.seek(-4, os.SEEK_CUR)
        assert f.tell() == 6


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_archive_seek(n: int, test_archive: Callable[[int, str], tuple[Path, str, bytes]]) -> None:
    '''Test seeking within ROMFiles of archive files.'''
    p, _, _ = test_archive(n, 'test.dat')

    with ROMFile(p) as f:
        f.seek(0)
        assert f.tell() == 0

        f.seek(0, os.SEEK_END)
        assert f.tell() == n

        f.seek(-8, os.SEEK_CUR)
        assert f.tell() == n - 8

        f.seek(2, os.SEEK_SET)
        assert f.tell() == 2

        f.seek(8, os.SEEK_CUR)
        assert f.tell() == 10

        f.seek(-4, os.SEEK_CUR)
        assert f.tell() == 6


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_flat_peek(n: int, test_file: Callable[[int, str], tuple[Path, bytes]]) -> None:
    '''Test ROMFile.peek() on a flat file.'''
    p, d = test_file(n, 'test.dat')

    with ROMFile(p) as f:
        assert f.peek(256) == d[0:256]
        assert f.tell() == 0


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_archive_peek(n: int, test_archive: Callable[[int, str], tuple[Path, str, bytes]]) -> None:
    '''Test ROMFile.peek() on a flat file.'''
    p, _, d = test_archive(n, 'test.dat')

    with ROMFile(p) as f:
        assert f.peek(256) == d[0:256]
        assert f.tell() == 0


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_flat_path_lookup(n: int, test_file: Callable[[int, str], tuple[Path, bytes]]) -> None:
    '''Test ROMFile.path behavior for flat files.'''
    p, _ = test_file(n, 'test.dat')

    with ROMFile(p) as f:
        assert f.path == p
        assert f.canonical_path == p


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_auto_archive_path_lookup(n: int, test_archive: Callable[[int, str], tuple[Path, str, bytes]]) -> None:
    '''Test ROMFile.path behavior for archive files with automatic handling.'''
    p, m, _ = test_archive(n, 'test.dat')

    with ROMFile(p) as f:
        assert f.path == p
        assert f.canonical_path == p.with_name(f'{p.name}#{m}')


@pytest.mark.parametrize('n', TEST_SIZES)
def test_ROMFile_explicit_archive_path_lookup(n: int, test_archive: Callable[[int, str], tuple[Path, str, bytes]]) -> None:
    '''Test ROMFile.path behavior for archive files with explicit handling.'''
    p, m, _ = test_archive(n, 'test.dat')

    cp = p.with_name(f'{p.name}#{m}')

    with ROMFile(cp) as f:
        assert f.path == cp
        assert f.canonical_path == cp


@pytest.mark.parametrize('n, r', [
    (f'Test {x}.dat', REGION_NAME_MAP.get(x, 'Unknown')) for x in ['', '(Unknown)'] + list(REGION_NAME_MAP.keys())
])
def test_ROMFile_region_lookup(n: str, r: str, test_file: Callable[[int, str], tuple[Path, bytes]]) -> None:
    '''Test ROM region detection from file names.'''
    p, _ = test_file(256, n)

    with ROMFile(p) as f:
        assert f.region == r
