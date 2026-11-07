# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for compressed and spooled temporary stream lifecycles.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.tempfile',
    'os',
    'pathlib',
    'pytest',
    'typing',
)

import os

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from frit.file.tempfile import CompressedTempFile, SpooledCompressedTempFile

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
