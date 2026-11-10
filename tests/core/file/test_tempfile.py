# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for compressed and spooled temporary stream lifecycles.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.tempfile',
    'os',
    'pathlib',
    'pytest',
    'typing',
)

import os

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from frit.core.file.tempfile import CompressedTempFile, SpooledCompressedTempFile

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('spooled', (False, True))
def test_temporary_file(tmp_path: Path, spooled: bool) -> None:
    '''Temporary streams MUST support positioning, truncation, and repeated close.'''
    file = SpooledCompressedTempFile(dir=str(tmp_path), max_size=4) if spooled else CompressedTempFile(dir=str(tmp_path), block_size=4)
    name = Path(file.name)
    assert name.is_dir()
    assert not file.closed
    assert file.write(b'ab') == 2
    assert file.tell() == 0x2
    file.seek(0)
    assert file.read() == b'ab'
    file.truncate(1)
    file.seek(0)
    assert file.read() == b'a'
    file.seek(0, os.SEEK_END)
    assert file.write(b'bcdefgh') == 7
    assert file.tell() == 0x8
    file.seek(0)
    assert file.read() == b'abcdefgh'
    assert file.write(b'') == 0
    file.seek(0x3)
    file.truncate()
    assert file.tell() == 0x3
    file.seek(0)
    assert file.read() == b'abc'
    file.flush()
    file.close()
    file.close()
    assert bool(file.closed)
    assert not name.exists()


def test_spooled_truncate_rollover(tmp_path: Path) -> None:
    '''Extending past the spool threshold MUST preserve bytes, position, and zero-filled space.'''
    file = SpooledCompressedTempFile(dir=str(tmp_path), max_size=4)
    try:
        file.write(b'ab')
        file.truncate(0x8)
        assert file.tell() == 0x2
        file.seek(0)
        assert file.read() == b'ab' + b'\0' * 6
    finally:
        file.close()


def test_invalid_parameters_clean_up(tmp_path: Path) -> None:
    '''Invalid storage parameters MUST NOT leave a temporary directory behind.'''
    with pytest.raises(ValueError, match='power of two'):
        CompressedTempFile(dir=str(tmp_path), block_size=1000)
    assert not any(tmp_path.iterdir())


def _in_memory(file: SpooledCompressedTempFile) -> bool:
    return not getattr(file, '_SpooledCompressedTempFile__mem').closed


def test_spooled_truncate_extends_in_memory(tmp_path: Path) -> None:
    '''Extending within the spool threshold MUST zero-fill without rolling over.'''
    with SpooledCompressedTempFile(dir=str(tmp_path), max_size=8) as file:
        file.write(b'ab')
        file.truncate(0x6)
        assert _in_memory(file)
        assert file.seek(0, os.SEEK_END) == 0x6
        file.seek(0)
        assert file.read() == b'ab' + b'\0' * 4
        file.seek(0x1)
        assert file.read(0x2) == b'b\0'
        assert file.tell() == 0x3
        file.seek(0x9)
        assert file.read() == b''
        file.truncate(0x1)
        file.seek(0)
        assert file.read() == b'a'


def test_spooled_truncate_defers_rollover(tmp_path: Path) -> None:
    '''Extending past the spool threshold MUST defer rollover until data is written.'''
    with SpooledCompressedTempFile(dir=str(tmp_path), max_size=4) as file:
        file.write(b'ab')
        file.truncate(0x8)
        assert _in_memory(file)
        assert file.write(b'') == 0
        assert _in_memory(file)
        file.seek(0x1)
        assert file.write(b'X') == 1
        assert not _in_memory(file)
        assert file.tell() == 0x2
        file.seek(0)
        assert file.read() == b'aX' + b'\0' * 6
        assert file.seek(0, os.SEEK_END) == 0x8


def test_spooled_truncate_negative(tmp_path: Path) -> None:
    '''Truncating to a negative size MUST fail.'''
    with SpooledCompressedTempFile(dir=str(tmp_path)) as file, pytest.raises(ValueError):
        file.truncate(-1)
