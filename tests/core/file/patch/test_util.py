# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.patch.util'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file',
    'frit.core.file.patch.util',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.file import open_file
from frit.core.file.patch.util import diff_runs, read_padded, read_patch_data

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def test_read_patch_data_path(tmp_path: Path) -> None:
    '''Paths are read completely.'''
    path = tmp_path / 'patch.bin'
    path.write_bytes(b'patch data')
    assert read_patch_data(path) == b'patch data'


def test_read_patch_data_file_info(tmp_path: Path) -> None:
    '''FileObjectInfo streams are read from the start and their position is restored.'''
    path = tmp_path / 'patch.bin'
    path.write_bytes(b'patch data')
    info = open_file(path)
    info.file.seek(6)
    assert read_patch_data(info) == b'patch data'
    assert info.file.tell() == 6


def _expected_runs(source: bytes, target: bytes, length: int) -> list[range]:
    '''Reference implementation comparing one byte at a time.'''
    runs: list[range] = []
    start = None

    for idx in range(length + 1):
        a = source[idx] if idx < len(source) else 0
        b = target[idx] if idx < len(target) else 0

        if idx < length and a != b:
            start = idx if start is None else start
        elif start is not None:
            runs.append(range(start, idx))
            start = None

    return runs


@pytest.mark.parametrize('source, target', (
    (b'abcdefgh', b'abcdefgh'),
    (b'abcdefgh', b'abcXefgh'),
    (b'abcdefgh', b'abcDEFgh'),
    (b'abcdefgh', b'ABCDEFGH'),
    (b'abcdefgh', b'Abcdefgh'),
    (b'abcdefgh', b'abcdefgH'),
    (b'abcdefgh', b'abXdeXgh'),
    (b'abcdefgh', b'abcdXXXXXXXX'),
    (b'abcdefgh', b'abc'),
    (b'', b'\0\0x\0'),
    (b'abcd', b'abcd\0\0'),
))
@pytest.mark.parametrize('block_size', (1, 3, 4, 64))
def test_diff_runs(source: bytes, target: bytes, block_size: int) -> None:
    '''Differing ranges MUST be maximal regardless of block boundaries, reading past either end as zero.'''
    length = max(len(source), len(target))
    runs = list(diff_runs(BytesIO(source), len(source), BytesIO(target), len(target), length, block_size=block_size))
    assert runs == _expected_runs(source, target, length)


def test_read_padded() -> None:
    '''Reads MUST be padded with zeros past the given size.'''
    data = BytesIO(b'abc')
    assert read_padded(data, 3, 1, 4) == b'bc\0\0'
    assert read_padded(data, 3, 5, 2) == b'\0\0'
