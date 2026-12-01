# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for compressed and spooled temporary stream lifecycles.'''

from typing import cast
lazy import os

lazy from pathlib import Path
lazy from unittest.mock import Mock

import pytest

lazy from frit.core.file.tempfile import (
    DEFAULT_COMPRESSION_LEVEL,
    DEFAULT_MAX_MEMORY_SIZE,
    CompressedTempFile,
    SpooledCompressedTempFile,
    get_compression_level,
    get_max_memory_size,
    set_compression_level,
    set_max_memory_size,
)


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


@pytest.mark.parametrize('max_size', (4, 1))
def test_spooled_seek_and_truncate_bounds(max_size: int, tmp_path: Path) -> None:
    '''Invalid arguments and negative relative seeks MUST behave the same after rollover.'''
    with SpooledCompressedTempFile(dir=str(tmp_path), max_size=max_size) as file:
        file.write(b'ab')
        assert _in_memory(file) == (max_size >= 2)
        assert file.seek(-1, os.SEEK_CUR) == 1

        for offset, whence in ((-1, os.SEEK_SET), (-3, os.SEEK_END), (0, 99)):
            with pytest.raises(ValueError):
                file.seek(offset, whence)
            assert file.tell() == 1

        with pytest.raises(ValueError, match='Negative size'):
            file.truncate(-1)
        assert file.tell() == 1
        assert file.seek(-3, os.SEEK_CUR) == 0
        assert file.read() == b'ab'


def test_spooled_disk_error_propagates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A rolled file MUST propagate errors from its disk backend.'''
    with SpooledCompressedTempFile(dir=str(tmp_path), max_size=1) as file:
        file.write(b'ab')
        error = OSError('disk read failed')
        monkeypatch.setattr(CompressedTempFile, 'read', Mock(side_effect=error))
        with pytest.raises(OSError) as raised:
            file.read()
        assert raised.value is error


def test_spooled_in_memory_creates_nothing(tmp_path: Path) -> None:
    '''A spooled file MUST NOT create anything on disk until it rolls over or its name is requested.'''
    file = SpooledCompressedTempFile(dir=str(tmp_path), max_size=4)
    file.write(b'ab')
    file.flush()
    assert _in_memory(file)
    assert not any(tmp_path.iterdir())

    file.write(b'cdef')
    assert not _in_memory(file)
    assert [p.name.startswith('frit-') for p in tmp_path.iterdir()] == [True]

    file.close()
    assert not any(tmp_path.iterdir())


def test_spooled_name_creates_storage(tmp_path: Path) -> None:
    '''Requesting the name of a spooled file MUST create its on-disk storage, while keeping its data in memory.'''
    with SpooledCompressedTempFile(dir=str(tmp_path), max_size=4) as file:
        file.write(b'ab')
        name = Path(file.name)
        assert name.is_dir()
        assert name.parent == tmp_path
        assert _in_memory(file)
        file.write(b'cdef')
        assert Path(file.name) == name
        file.seek(0)
        assert file.read() == b'abcdef'

    assert not name.exists()


@pytest.mark.parametrize('storage', ('memory', 'named', 'rolled'))
def test_spooled_closed(storage: str, tmp_path: Path) -> None:
    '''Closed spool I/O MUST raise ValueError without allocating storage.'''
    file = SpooledCompressedTempFile(dir=str(tmp_path), max_size=1 if storage == 'rolled' else 4)
    file.write(b'ab')
    name = None if storage == 'memory' else Path(file.name)
    assert _in_memory(file) == (storage != 'rolled')
    file.close()
    file.close()
    assert file.closed

    for call in (file.read, lambda: file.seek(0), file.tell, file.truncate, lambda: file.write(b''), file.flush):
        with pytest.raises(ValueError, match='closed file'):
            call()

    if name is None:
        with pytest.raises(ValueError, match='closed file'):
            _ = file.name
    else:
        assert Path(file.name) == name
    assert not any(tmp_path.iterdir())


def test_defaults() -> None:
    '''The compression level and rollover threshold MUST default to the documented values.'''
    assert get_compression_level() == DEFAULT_COMPRESSION_LEVEL == -16
    assert get_max_memory_size() == DEFAULT_MAX_MEMORY_SIZE == 128 << 20


@pytest.mark.parametrize('level', (-1 << 30, 1 << 30, True, 1.5, '3'))
def test_set_compression_level_invalid(level: object) -> None:
    '''Compression levels outside of the bounds of zstd, and non-integers, MUST be rejected.'''
    with pytest.raises(ValueError, match='compression level'):
        set_compression_level(cast('int', level))

    assert get_compression_level() == DEFAULT_COMPRESSION_LEVEL


@pytest.mark.parametrize('size', (-1, True, 1.5, '4'))
def test_set_max_memory_size_invalid(size: object) -> None:
    '''Negative and non-integer rollover thresholds MUST be rejected.'''
    with pytest.raises(ValueError, match='maximum memory size'):
        set_max_memory_size(cast('int', size))

    assert get_max_memory_size() == DEFAULT_MAX_MEMORY_SIZE


def test_spooled_uses_configured_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Spooled files that are not given a limit or level MUST use the ones set when they are created.'''
    from collections.abc import Callable

    import frit.core.file.tempfile as tempfile_module

    from frit.core.file.chunked import ChunkedFile

    levels: list[object] = []

    def record(**kwargs: object) -> ChunkedFile:
        levels.append(kwargs['compression_level'])
        return cast('Callable[..., ChunkedFile]', ChunkedFile)(**kwargs)

    monkeypatch.setattr(tempfile_module, 'ChunkedFile', record)
    set_compression_level(-5)
    set_max_memory_size(4)

    with SpooledCompressedTempFile(dir=str(tmp_path)) as file:
        set_compression_level(9)
        set_max_memory_size(1 << 20)
        file.write(b'1234')
        assert not any(tmp_path.iterdir())
        file.write(b'5')
        assert any(tmp_path.iterdir())
        file.seek(0)
        assert file.read() == b'12345'

    with SpooledCompressedTempFile(dir=str(tmp_path), max_size=0, compression_level=7) as file:
        file.write(b'x')

    with CompressedTempFile(dir=str(tmp_path)) as plain:
        plain.write(b'y')

    assert levels == [-5, 7, 9]
