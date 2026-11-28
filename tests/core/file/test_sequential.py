# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.sequential.'''

from typing import TYPE_CHECKING
lazy import os
lazy import zipfile

import pytest

from frit.core.file.sequential import FILL_SIZE, SpooledSequentialFile

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType
    from typing import Self


class _ForwardOnly:
    '''A stream that only supports sequential reads, recording how much is read at once.'''
    __slots__ = ('closed', 'data', 'name', 'pos', 'reads')

    def __init__(self: Self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.reads: list[int] = []
        self.closed = False
        self.name = 'member.bin'

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        self.close()

    def read(self: Self, size: int = -1) -> bytes:
        ret = self.data[self.pos:] if size < 0 else self.data[self.pos:self.pos + size]
        self.pos += len(ret)
        self.reads.append(size)
        return ret

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        raise AssertionError('The source does not support seeking')

    def tell(self: Self) -> int:
        return self.pos

    def close(self: Self) -> None:
        self.closed = True


def _data(size: int) -> bytes:
    return bytes(i * 7 % 256 for i in range(size))


def test_random_access_reads_source_once() -> None:
    data = _data(3 * FILL_SIZE + 123)
    source = _ForwardOnly(data)
    file = SpooledSequentialFile(source, len(data))
    assert file.name == 'member.bin'

    # Seeking relative to the end does not read anything.
    assert file.seek(-10, os.SEEK_END) == len(data) - 10
    assert source.reads == []

    # Reads only fill as far as they need to, in blocks of at least FILL_SIZE.
    file.seek(5)
    assert file.read(10) == data[5:15]
    assert file.tell() == 15
    assert source.pos == FILL_SIZE

    file.seek(2 * FILL_SIZE)
    assert file.read(FILL_SIZE + 3) == data[2 * FILL_SIZE:3 * FILL_SIZE + 3]
    assert file.seek(-FILL_SIZE - 3, os.SEEK_CUR) == 2 * FILL_SIZE
    file.seek(0)
    assert file.read(-1) == data
    assert file.read(1) == b''
    assert file.read(0) == b''
    assert source.pos == len(data)
    assert sum(r for r in source.reads if r > 0) >= len(data)

    file.seek(len(data) + 5)
    assert file.read(4) == b''

    with file:
        pass

    assert file.closed
    assert source.closed


def test_short_source() -> None:
    source = _ForwardOnly(b'abcdef')
    file = SpooledSequentialFile(source, 10)
    file.seek(4)
    assert file.read() == b'ef'
    assert file.seek(0, os.SEEK_END) == 6
    file.seek(0)
    assert file.read(100) == b'abcdef'


def test_errors_and_close() -> None:
    file = SpooledSequentialFile(_ForwardOnly(b'abc'), 3)

    with pytest.raises(ValueError, match='Invalid whence'):
        file.seek(0, 99)

    with pytest.raises(ValueError, match='Negative seek position'):
        file.seek(-1)

    file.close()
    file.close()

    for call in (file.read, file.tell, lambda: file.seek(0)):
        with pytest.raises(ValueError, match='closed file'):
            call()


def test_zip_members(tmp_path: Path) -> None:
    from frit.core.file.container.zip import Zip

    data = _data(FILL_SIZE + 99)
    path = tmp_path / 'archive.zip'

    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('rom.bin', data)

    with Zip(path).open_member('rom.bin') as member:
        assert isinstance(member, SpooledSequentialFile)
        assert member.seek(0, os.SEEK_END) == len(data)
        member.seek(len(data) - 4)
        assert member.read() == data[-4:]
        member.seek(0)
        assert member.read(4) == data[:4]


def test_unknown_size_seek_end() -> None:
    '''Without a size, seeking relative to the end MUST read the rest of the source once to find it.'''
    data = bytes(range(0x100)) * (FILL_SIZE // 0x80)
    source = _ForwardOnly(data)
    file = SpooledSequentialFile(source, None)
    assert file.read(4) == data[:4]
    assert file.seek(-4, os.SEEK_END) == len(data) - 4
    assert source.pos == len(data)
    assert file.read() == data[-4:]
    assert file.seek(0) == 0
    assert file.read() == data
    assert file.seek(0, os.SEEK_END) == len(data)
    assert source.pos == len(data)


def test_unknown_size_reads() -> None:
    '''Without a size, sized reads MUST read only as far as needed, and reading the rest MUST read to the end.'''
    data = bytes(range(0x100)) * (FILL_SIZE // 0x80)
    source = _ForwardOnly(data)
    file = SpooledSequentialFile(source, None)
    assert file.read(0x10) == data[:0x10]
    assert source.pos < len(data)
    assert file.read() == data[0x10:]
    assert file.read(1) == b''
    file.seek(len(data) + 0x10)
    assert file.read(4) == b''
