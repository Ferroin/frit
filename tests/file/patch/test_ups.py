# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.patch.ups'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.patch.ups',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.file.patch.ups import UPSPatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from gzip import GzipFile
    from pathlib import Path
    from typing import Final

    from frit.types.file import RWBinaryFile

VALID_PATCHES: Final = (
    (
        1024 * 1024,
        '1m-case1.ups',
        (
            (
                0x0000,
                4,
                b'\0\0\0\0',
            ),
            (
                0x00ff,
                4,
                b'\xff\xff\xff\xff',
            ),
            (
                0xff00,
                0x100,
                b'\x55' * 0x100,
            ),
        ),
    ),
)


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_UPSPatch_verify(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    compressed_empty_file: Callable[[int], GzipFile]
) -> None:
    '''Test UPSPatch.verify() with known valid patches.'''
    source = compressed_empty_file(s)
    patch = get_test_data(p)
    ups = UPSPatch(patch, source)
    ups.verify()


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_UPSPatch_apply(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    empty_file: Callable[[int], RWBinaryFile]
) -> None:
    '''Test UPSPatch.apply() with known valid patches.'''
    source = empty_file(s)
    patch = get_test_data(p)
    ups = UPSPatch(patch)
    ups.apply(source)

    for offset, size, value in e:
        source.seek(offset)
        data = source.read(size)
        assert data == value


@pytest.mark.parametrize('s, p, e', VALID_PATCHES)
def test_UPSPatch_read(
    s: int,
    p: str,
    e: tuple[tuple[int, int, bytes], ...],
    get_test_data: Callable[[str], Path],
    compressed_empty_file: Callable[[int], GzipFile]
) -> None:
    '''Test UPSPatch.read() with known valid patches.'''
    source = compressed_empty_file(s)
    patch = get_test_data(p)
    ups = UPSPatch(patch, source)

    for offset, size, value in e:
        ups.seek(offset)
        data = ups.read(size)
        assert data == value
